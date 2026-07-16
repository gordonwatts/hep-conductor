from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from hep_conductor.backend import CommandTemplateBackend, ContainerBackend, MockBackend, build_worker_image
from hep_conductor.cli import _resolve_prompt_source, app
from hep_conductor.compiler import compile_workflow
from hep_conductor.engine import run_phase
from hep_conductor.input_bundle import InputBundleError
from hep_conductor.loader import PackLoadError
from hep_conductor.models import WorkerConfig, WorkerInvocation, WorkerMountConfig
from hep_conductor.scaffold import add_phase_to_workflow, add_worker_environment, scaffold_workspace
from hep_conductor.workspace import AnalysisWorkspace, init_workspace


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_pack(root: Path) -> Path:
    pack = root / "pack"
    write(
        pack / "pack.yaml",
        """
name: fake-pack
version: 0.1.0
description: Test pack
workflows:
  default: workflows/tiny.yaml
roles:
  executor: roles/executor.md
policies:
  iris_hep_python: policies/iris_hep_python.yaml
schemas:
  result: schemas/result.schema.json
""",
    )
    write(
        pack / "workflows/tiny.yaml",
        """
workflow:
  name: tiny
  pack: fake-pack
  technology_policy: policies/iris_hep_python.yaml
  phases:
    - use: phases/strategy
    - use: phases/documentation
""",
    )
    write(pack / "roles/executor.md", "You are the executor.\n")
    write(
        pack / "policies/iris_hep_python.yaml",
        """
name: iris_hep_python
status: enforced_initial_default
instructions:
  - Prefer uproot for ROOT file I/O.
dependencies:
  - uproot
""",
    )
    write(
        pack / "schemas/result.schema.json",
        json.dumps(
            {
                "type": "object",
                "required": ["analysis_id"],
                "properties": {"analysis_id": {"type": "string"}},
            }
        ),
    )
    write(
        pack / "phases/strategy/phase.yaml",
        """
id: strategy
name: Strategy
prompt: prompt.md
workers:
  - role: executor
requires:
  variables:
    - user_prompt
produces:
  artifacts:
    - name: strategy_report
      type: strategy_report
      path: outputs/strategy.md
      required: true
checks:
  - required_artifacts_exist
  - required_file_nonempty
gates: []
""",
    )
    write(pack / "phases/strategy/prompt.md", "Write strategy for {{ analysis_id }}.\n")
    write(
        pack / "phases/documentation/phase.yaml",
        """
id: documentation
name: Documentation
prompt: prompt.md
workers:
  - role: executor
requires:
  artifacts:
    - name: strategy_report
      type: strategy_report
produces:
  artifacts:
    - name: final_note
      type: note
      path: outputs/final.md
      required: true
checks:
  - required_artifacts_exist
  - required_file_nonempty
gates: []
""",
    )
    write(pack / "phases/documentation/prompt.md", "Document known artifacts.\n")
    return pack


def test_compile_workflow_resolves_pack(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    compiled = compile_workflow(pack)
    assert compiled.pack.name == "fake-pack"
    assert [phase.id for phase in compiled.phases] == ["strategy", "documentation"]
    assert compiled.phases[0].workers[0].role == "executor"
    assert compiled.phases[0].workers[0].backend == "mock"
    assert compiled.technology_policy is not None
    assert "uproot" in compiled.technology_policy.dependencies


def test_worker_config_accepts_role_shorthand_and_explicit_backend() -> None:
    shorthand = WorkerConfig.model_validate("executor")
    explicit = WorkerConfig.model_validate(
        {
            "role": "executor",
            "backend": "container",
            "provider": "codex",
            "provider_args": ["exec", "--prompt", "{prompt_path}"],
        }
    )

    assert shorthand.role == "executor"
    assert shorthand.backend == "mock"
    assert explicit.backend == "container"
    assert explicit.provider == "codex"


def test_worker_environment_resolves_to_container_worker(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    manifest = pack / "pack.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + """
worker_environments:
  codex:
    provider: codex
    image: hep-codex:local
    build_context: docker/worker
    auto_build: true
    environment:
      MODEL: gpt-5
""",
        encoding="utf-8",
    )
    phase_yaml = pack / "phases/strategy/phase.yaml"
    phase_yaml.write_text(
        phase_yaml.read_text(encoding="utf-8").replace(
            "  - role: executor", "  - role: executor\n    worker_environment: codex"
        ),
        encoding="utf-8",
    )

    compiled = compile_workflow(pack)
    worker = compiled.phases[0].workers[0]

    assert worker.backend == "container"
    assert worker.provider == "codex"
    assert worker.image == "hep-codex:local"
    assert worker.auto_build is True
    assert worker.environment == {"MODEL": "gpt-5"}
    assert worker.build_context == str((pack / "docker/worker").resolve())


def test_worker_environment_resolves_phase_profile(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    profile = pack / "provider-config/codex/strategy.config.toml"
    write(profile, "model = 'gpt-5'\n")
    manifest = pack / "pack.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + """
worker_environments:
  codex:
    provider: codex
    managed_state_path: /root/.codex
    managed_state_env: CODEX_HOME
    profiles:
      strategy: provider-config/codex/strategy.config.toml
""",
        encoding="utf-8",
    )
    phase_yaml = pack / "phases/strategy/phase.yaml"
    phase_yaml.write_text(
        phase_yaml.read_text(encoding="utf-8").replace(
            "  - role: executor",
            "  - role: executor\n    worker_environment: codex\n    provider_profile: strategy",
        ),
        encoding="utf-8",
    )

    worker = compile_workflow(pack).phases[0].workers[0]

    assert worker.provider_profile == "strategy"
    assert worker.provider_profile_path == profile.resolve()


def test_container_backend_uses_workspace_managed_state_volume(tmp_path: Path) -> None:
    profile = tmp_path / "strategy.config.toml"
    profile.write_text("model = 'gpt-5'\n", encoding="utf-8")
    backend = ContainerBackend(
        WorkerConfig(
            role="executor",
            backend="container",
            worker_environment="codex",
            provider="codex",
            image="hep-test:local",
            managed_state_path="/root/.codex",
            managed_state_env="CODEX_HOME",
            provider_profile="strategy",
            provider_profile_path=profile,
        )
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "inputs").mkdir()
    (workspace / "inputs" / "prompt.md").write_text("Prompt", encoding="utf-8")
    prompt = workspace / "prompts/prompt.md"
    prompt.parent.mkdir()
    prompt.write_text("Prompt", encoding="utf-8")

    command = backend._docker_run_command(
        WorkerInvocation(
            analysis_id="analysis-011",
            workflow_id="tiny",
            phase_id="strategy",
            role="executor",
            prompt_path=prompt,
            workspace_path=workspace,
        )
    )

    assert "hep-conductor-analysis-011-codex:/root/.codex" in command
    assert "CODEX_HOME=/root/.codex" in command
    assert f"{profile}:/opt/hep-conductor-profiles/profile.config.toml:ro" in command
    assert "HEP_CONDUCTOR_PROVIDER_PROFILE=strategy" in command


def test_compile_workflow_rejects_missing_artifact(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    phase_yaml = pack / "phases/documentation/phase.yaml"
    phase_yaml.write_text(
        phase_yaml.read_text(encoding="utf-8").replace("strategy_report", "missing_report"),
        encoding="utf-8",
    )
    with pytest.raises(PackLoadError):
        compile_workflow(pack)


def test_init_and_run_phase_with_mock_backend(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    workspace, _, state = init_workspace(
        tmp_path / "analysis", pack, None, "analysis-001", "Measure a toy process"
    )
    assert state.current_phase == "strategy"
    assert (workspace.root / ".hep-conductor/source_pack_path.txt").read_text(encoding="utf-8") == str(pack)
    state = run_phase(workspace.root, "strategy", backend=MockBackend("hello\n"))
    assert state.completed_phases == ["strategy"]
    assert (workspace.root / "outputs/strategy.md").read_text(encoding="utf-8") == "hello\n"
    assert (workspace.root / ".hep-conductor/events.jsonl").exists()
    assert (workspace.root / "workflow_pack/pack.yaml").exists()
    log_files = list((workspace.root / "logs").glob("strategy_executor_*.log"))
    assert len(log_files) == 1
    log_text = log_files[0].read_text(encoding="utf-8")
    assert "# Worker Role" in log_text
    assert "You are the executor." in log_text
    assert "# Phase Prompt" in log_text
    assert "Write strategy for analysis-001." in log_text
    assert "Original user prompt:\nMeasure a toy process" in log_text
    assert "Technology policy:\n- Prefer uproot for ROOT file I/O." in log_text
    assert "Expected outputs:\n- outputs/strategy.md" in log_text


def test_init_materializes_directory_prompt_bundle(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    source = tmp_path / "user-inputs"
    write(source / "prompt.md", "Analyze the attached reference.\n")
    write(source / "notes.txt", "Important context.\n")
    write(source / "figures" / "plot.png", "not really an image\n")

    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-inputs", source)

    assert (workspace.inputs_dir / "prompt.md").read_text(encoding="utf-8") == (
        "Analyze the attached reference.\n"
    )
    assert (workspace.inputs_dir / "notes.txt").exists()
    assert (workspace.inputs_dir / "figures" / "plot.png").exists()

    state = run_phase(workspace.root, "strategy", backend=MockBackend())
    assert state.completed_phases == ["strategy"]
    transcript = state.worker_results[-1].transcript_path
    assert transcript is not None
    transcript_text = transcript.read_text(encoding="utf-8")
    assert "inputs/notes.txt" in transcript_text
    assert "inputs/figures/plot.png" in transcript_text


def test_directory_prompt_source_requires_root_prompt_file(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    source = tmp_path / "missing-prompt"
    source.mkdir()

    with pytest.raises(InputBundleError, match="root prompt.md"):
        init_workspace(tmp_path / "analysis", pack, None, "analysis-inputs", source)


def test_command_template_backend_creates_expected_output(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-002", "Prompt")
    script = tmp_path / "write_outputs.py"
    script.write_text(
        "import pathlib, sys\n"
        "for arg in sys.argv[1:]: pathlib.Path(arg).write_text('from command\\n')\n",
        encoding="utf-8",
    )
    backend = CommandTemplateBackend(f"{sys.executable} {script} {{expected_outputs}}")
    state = run_phase(workspace.root, "strategy", backend=backend)
    assert state.worker_results[-1].status == "succeeded"
    assert (workspace.root / "outputs/strategy.md").read_text(encoding="utf-8") == "from command\n"


def test_phase_worker_config_selects_command_template_backend(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    script = tmp_path / "write_outputs.py"
    script.write_text(
        "import pathlib, sys\n"
        "for arg in sys.argv[1:]: pathlib.Path(arg).write_text('from configured backend\\n')\n",
        encoding="utf-8",
    )
    phase_yaml = pack / "phases/strategy/phase.yaml"
    phase_yaml.write_text(
        phase_yaml.read_text(encoding="utf-8").replace(
            "workers:\n  - role: executor",
            "workers:\n"
            "  - role: executor\n"
            "    backend: command_template\n"
            f"    command_template: '\"{sys.executable}\" \"{script}\" {{expected_outputs}}'",
        ),
        encoding="utf-8",
    )
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-004", "Prompt")

    state = run_phase(workspace.root, "strategy")

    assert state.worker_results[-1].status == "succeeded"
    assert (workspace.root / "outputs/strategy.md").read_text(encoding="utf-8") == (
        "from configured backend\n"
    )


def test_different_phases_can_use_different_configured_backends(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    script = tmp_path / "write_outputs.py"
    script.write_text(
        "import pathlib, sys\n"
        "for arg in sys.argv[1:]: pathlib.Path(arg).write_text('documentation command\\n')\n",
        encoding="utf-8",
    )
    phase_yaml = pack / "phases/documentation/phase.yaml"
    phase_yaml.write_text(
        phase_yaml.read_text(encoding="utf-8").replace(
            "workers:\n  - role: executor",
            "workers:\n"
            "  - role: executor\n"
            "    backend: command_template\n"
            f"    command_template: '\"{sys.executable}\" \"{script}\" {{expected_outputs}}'",
        ),
        encoding="utf-8",
    )
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-005", "Prompt")

    run_phase(workspace.root, "strategy")
    state = run_phase(workspace.root, "documentation")

    assert (workspace.root / "outputs/strategy.md").read_text(encoding="utf-8") == (
        "mock worker output\n"
    )
    assert (workspace.root / "outputs/final.md").read_text(encoding="utf-8") == (
        "documentation command\n"
    )
    assert [result.status for result in state.worker_results] == ["succeeded", "succeeded"]


def test_container_backend_builds_docker_command_and_captures_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = make_pack(tmp_path)
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-006", "Prompt")
    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        cwd = Path(kwargs["cwd"])
        (cwd / "outputs/strategy.md").write_text("from container\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "container stdout", "")

    monkeypatch.setattr("hep_conductor.backend.base.subprocess.run", fake_run)
    backend = ContainerBackend(
        WorkerConfig(
            role="executor",
            backend="container",
            provider="codex",
            image="hep-test:local",
            env_passthrough=["PATH"],
            environment={"EXTRA": "1"},
            provider_args=["exec", "--prompt", "{prompt_path}", "--outputs", "{expected_outputs}"],
        )
    )

    state = run_phase(workspace.root, "strategy", backend=backend)

    command = commands[0]
    assert command[:3] == ["docker", "run", "--rm"]
    assert "hep-test:local" in command
    assert "HEP_CONDUCTOR_PROVIDER=codex" in command
    assert "EXTRA=1" in command
    assert "/workspace/prompts/strategy_executor_001.md" in command
    assert "/workspace/outputs/strategy.md" in command
    assert state.worker_results[-1].metadata["backend"] == "container"
    assert (workspace.root / "outputs/strategy.md").read_text(encoding="utf-8") == "from container\n"


def test_container_backend_uses_entrypoint_default_without_provider_args(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-008", "Prompt")
    backend = ContainerBackend(
        WorkerConfig(role="executor", backend="container", provider="codex", image="hep-test:local")
    )
    command = backend._docker_run_command(
        WorkerInvocation(
            workflow_id="tiny",
            phase_id="strategy",
            role="executor",
            prompt_path=workspace.prompts_dir / "strategy_executor_001.md",
            workspace_path=workspace.root,
            expected_outputs=[workspace.root / "outputs/strategy.md"],
        )
    )

    assert command[-1] == "hep-test:local"


def test_container_backend_shell_uses_configured_mounts_and_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    backend = ContainerBackend(
        WorkerConfig(
            role="executor",
            backend="container",
            provider="codex",
            image="hep-test:local",
            env_passthrough=["PATH"],
            environment={"EXTRA": "1"},
            mounts=[
                WorkerMountConfig(
                    source="${CODEX_HOME}", target="/root/.codex", read_only=False
                )
            ],
        )
    )

    workspace = tmp_path / "workspace"
    (workspace / "inputs").mkdir(parents=True)
    (workspace / "inputs" / "prompt.md").write_text("Prompt", encoding="utf-8")
    command = backend.shell_command(workspace, "analysis-test")

    assert command[:3] == ["docker", "run", "--rm"]
    assert "HEP_CONDUCTOR_PROVIDER=codex" in command
    assert "EXTRA=1" in command
    assert f"{codex_home}:/root/.codex" in command
    assert f"{workspace / 'inputs'}:/workspace/inputs:ro" in command
    assert command[-5:] == [
        "--env",
        "HEP_CONDUCTOR_INTERACTIVE_SHELL=1",
        "--interactive",
        "--tty",
        "hep-test:local",
    ]


def test_container_auto_build_skips_existing_image(monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("hep_conductor.backend.base.subprocess.run", fake_run)
    backend = ContainerBackend(
        WorkerConfig(role="executor", backend="container", provider="codex", auto_build=True)
    )

    assert backend.build_image() is None
    assert commands == [["docker", "image", "inspect", "hep-conductor-worker:local"]]


def test_container_auto_build_builds_missing_image(monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 1 if command[1:3] == ["image", "inspect"] else 0, "", "")

    monkeypatch.setattr("hep_conductor.backend.base.subprocess.run", fake_run)
    backend = ContainerBackend(
        WorkerConfig(role="executor", backend="container", provider="codex", auto_build=True)
    )

    completed = backend.build_image()

    assert completed is not None
    assert commands == [
        ["docker", "image", "inspect", "hep-conductor-worker:local"],
        ["docker", "build", "-t", "hep-conductor-worker:local", str(Path(__file__).resolve().parents[1] / "docker/worker")],
    ]


def test_build_worker_image_reports_missing_explicit_context(tmp_path: Path) -> None:
    completed = build_worker_image(tmp_path / "missing-context", image="hep-test:local")

    assert completed.returncode == 2
    assert "Docker build context does not exist" in completed.stderr


def test_cli_worker_shell_resolves_configured_container_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = make_pack(tmp_path)
    phase_yaml = pack / "phases/strategy/phase.yaml"
    phase_yaml.write_text(
        phase_yaml.read_text(encoding="utf-8").replace(
            "  - role: executor", "  - role: executor\n    backend: container\n    provider: codex"
        ),
        encoding="utf-8",
    )
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-007", "Prompt")
    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("hep_conductor.backend.base.subprocess.run", fake_run)
    runner = CliRunner()

    result = runner.invoke(app, ["worker-shell", str(workspace.root), "strategy", "--role", "executor"])

    assert result.exit_code == 0
    assert "Automatic phase command: docker run --rm" in result.output
    assert "HEP_CONDUCTOR_PROMPT_PATH=/workspace/prompts/strategy_executor_001.md" in result.output
    assert "HEP_CONDUCTOR_PHASE_ID=strategy" in result.output
    assert "Provider command (inside the worker shell): codex exec" in result.output
    assert (workspace.root / "prompts/strategy_executor_001.md").exists()
    assert commands[0][-5:] == [
        "--env",
        "HEP_CONDUCTOR_INTERACTIVE_SHELL=1",
        "--interactive",
        "--tty",
        "hep-conductor-worker:local",
    ]


def test_worker_shell_unknown_phase_lists_known_phases(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-009", "Prompt")
    runner = CliRunner()

    result = runner.invoke(app, ["worker-shell", str(workspace.root), "stratgy", "--role", "executor"])

    assert result.exit_code != 0
    assert "Known phases: strategy, documentation" in result.output


def test_worker_shell_unknown_role_lists_known_roles(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-010", "Prompt")
    runner = CliRunner()

    result = runner.invoke(app, ["worker-shell", str(workspace.root), "strategy", "--role", "codex"])

    assert result.exit_code != 0
    assert "Known roles: executor" in result.output


def test_state_can_be_loaded_after_run(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-003", "Prompt")
    run_phase(workspace.root, "strategy", backend=MockBackend())
    loaded = AnalysisWorkspace(workspace.root).load_state()
    assert loaded.analysis_id == "analysis-003"
    assert loaded.artifacts[0].name == "strategy_report"


def test_scaffold_workspace_creates_runnable_dummy_phase(tmp_path: Path) -> None:
    workspace, pack = scaffold_workspace(
        tmp_path / "draft",
        analysis_id="draft-001",
        prompt_source="Start a new workflow",
        phase_id="hello_world",
        phase_name="Hello World",
    )
    compiled = compile_workflow(pack)
    assert [phase.id for phase in compiled.phases] == ["hello_world"]
    assert (pack / "phases/hello_world/phase.yaml").exists()
    assert (workspace / "workflow_pack/pack.yaml").exists()
    assert (workspace / "inputs/prompt.md").read_text(encoding="utf-8") == "Start a new workflow"
    assert (workspace / ".hep-conductor/source_pack_path.txt").read_text(encoding="utf-8") == str(pack)

    state = run_phase(workspace, "hello_world", backend=MockBackend("hello\n"))
    assert state.completed_phases == ["hello_world"]
    assert (workspace / "outputs/hello_world/DUMMY.md").read_text(encoding="utf-8") == "hello\n"


def test_add_phase_appends_dummy_to_draft_workflow(tmp_path: Path) -> None:
    workspace, pack = scaffold_workspace(
        tmp_path / "draft",
        analysis_id="draft-002",
        prompt_source="Start a new workflow",
        phase_id="first_phase",
    )
    phase_dir = add_phase_to_workflow(workspace, "second_phase", phase_name="Second Phase")
    assert phase_dir == pack / "phases" / "second_phase"

    compiled = compile_workflow(pack)
    assert [phase.id for phase in compiled.phases] == ["first_phase", "second_phase"]
    assert compiled.phases[1].produced_artifacts[0].path == "outputs/second_phase/DUMMY.md"


def test_add_phase_can_use_named_worker_environment(tmp_path: Path) -> None:
    workspace, pack = scaffold_workspace(
        tmp_path / "draft",
        analysis_id="draft-004",
        prompt_source="Start a new workflow",
        phase_id="first_phase",
    )
    manifest = pack / "pack.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + """
worker_environments:
  codex:
    provider: codex
    image: hep-codex:local
""",
        encoding="utf-8",
    )

    add_phase_to_workflow(workspace, "container_phase", worker_environment="codex")

    phase_yaml = (pack / "phases/container_phase/phase.yaml").read_text(encoding="utf-8")
    assert "backend: container" in phase_yaml
    assert "worker_environment: codex" in phase_yaml
    assert compile_workflow(pack).phases[1].workers[0].backend == "container"


def test_add_worker_environment_appends_valid_container_spec(tmp_path: Path) -> None:
    workspace, pack = scaffold_workspace(
        tmp_path / "draft",
        analysis_id="draft-005",
        prompt_source="Start a new workflow",
        phase_id="first_phase",
    )

    manifest_path = add_worker_environment(workspace, "codex", provider="codex")

    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    assert manifest_path == pack / "pack.yaml"
    assert manifest["worker_environments"]["codex"] == {
        "provider": "codex",
        "image": "hep-conductor-worker:codex-local",
        "auto_build": True,
        "managed_state_path": "/root/.codex",
        "managed_state_env": "CODEX_HOME",
    }
    add_phase_to_workflow(workspace, "container_phase", worker_environment="codex")
    assert compile_workflow(pack).phases[1].workers[0].provider == "codex"


def test_scaffold_files_explain_prompt_and_config_roles(tmp_path: Path) -> None:
    workspace, pack = scaffold_workspace(
        tmp_path / "draft",
        analysis_id="draft-003",
        prompt_source="Start a new workflow",
        phase_id="first_phase",
    )
    phase_yaml = (pack / "phases/first_phase/phase.yaml").read_text(encoding="utf-8")
    phase_prompt = (pack / "phases/first_phase/prompt.md").read_text(encoding="utf-8")
    workflow_yaml = (pack / "workflows/draft_workflow.yaml").read_text(encoding="utf-8")

    assert "configuration, not LLM prompt text" in (pack / "pack.yaml").read_text(encoding="utf-8")
    assert "This file is read by hep-conductor; it is not sent to the LLM verbatim" in phase_yaml
    assert "How this file is handed to the LLM" not in phase_yaml
    assert "assembled prompt is written to the workspace under `prompts/`" in phase_prompt
    assert "inputs/prompt.md" in phase_prompt
    assert "It does not contain the phase" in workflow_yaml

    add_phase_to_workflow(workspace, "second_phase")
    updated_workflow = (pack / "workflows/draft_workflow.yaml").read_text(encoding="utf-8")
    assert "Workflow composition file" in updated_workflow
    assert "- use: phases/first_phase" in updated_workflow
    assert "- use: phases/second_phase" in updated_workflow


def test_resolve_prompt_source_accepts_file(tmp_path: Path) -> None:
    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("# Long prompt\n\nDo the analysis.\n", encoding="utf-8")
    assert _resolve_prompt_source(str(prompt_file)) == prompt_file


def test_resolve_prompt_source_accepts_inline_text() -> None:
    assert _resolve_prompt_source("inline prompt") == "inline prompt"


def test_scaffold_workspace_accepts_directory_prompt_bundle(tmp_path: Path) -> None:
    source = tmp_path / "user-inputs"
    write(source / "prompt.md", "Start with these files.\n")
    write(source / "reference.pdf", "pdf bytes\n")

    workspace, _ = scaffold_workspace(
        tmp_path / "draft",
        analysis_id="draft-inputs",
        prompt_source=source,
    )

    assert (workspace / "inputs/prompt.md").read_text(encoding="utf-8") == "Start with these files.\n"
    assert (workspace / "inputs/reference.pdf").read_text(encoding="utf-8") == "pdf bytes\n"


def test_scaffold_workspace_creates_editable_starter_prompt(tmp_path: Path) -> None:
    workspace, _ = scaffold_workspace(tmp_path / "draft", analysis_id="draft-starter")

    assert (workspace / "inputs/prompt.md").read_text(encoding="utf-8") == (
        "# User Prompt\n\nDescribe the analysis task here.\n"
    )


def test_cli_help_documents_commands_and_arguments() -> None:
    runner = CliRunner()

    top_level = runner.invoke(app, ["--help"])
    assert top_level.exit_code == 0
    for command in [
        "validate-pack",
        "validate-workflow",
        "build-worker-image",
        "worker-shell",
        "init",
        "scaffold-workspace",
        "add-phase",
        "add-worker-environment",
        "run-phase",
        "run",
        "resume",
        "status",
        "approve",
        "list-artifacts",
    ]:
        assert command in top_level.output

    run_phase_help = runner.invoke(app, ["run-phase", "--help"])
    assert run_phase_help.exit_code == 0
    assert "Run one phase using the pack linked to the workspace." in run_phase_help.output
    assert "Workspace whose recorded pack should be used." in run_phase_help.output
    assert "Phase ID to execute." in run_phase_help.output
    assert "Optional workflow path inside the linked pack" in run_phase_help.output
    assert "--command-template" in run_phase_help.output
    assert "--backend" in run_phase_help.output

    init_help = runner.invoke(app, ["init", "--help"])
    assert init_help.exit_code == 0
    assert "--prompt" in init_help.output
    assert "root prompt.md" in init_help.output

    scaffold_help = runner.invoke(app, ["scaffold-workspace", "--help"])
    assert scaffold_help.exit_code == 0
    assert "--prompt" in scaffold_help.output

    worker_shell_help = runner.invoke(app, ["worker-shell", "--help"])
    assert worker_shell_help.exit_code == 0
    assert "Open an interactive shell matching one configured container worker." in worker_shell_help.output

    add_phase_help = runner.invoke(app, ["add-phase", "--help"])
    assert add_phase_help.exit_code == 0
    assert "--worker-environment" in add_phase_help.output

    add_environment_help = runner.invoke(app, ["add-worker-environment", "--help"])
    assert add_environment_help.exit_code == 0
    assert "--provider" in add_environment_help.output
