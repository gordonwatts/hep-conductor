from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from hep_conductor.backend import CommandTemplateBackend, MockBackend
from hep_conductor.cli import _resolve_user_prompt, app
from hep_conductor.compiler import compile_workflow
from hep_conductor.engine import run_phase
from hep_conductor.loader import PackLoadError
from hep_conductor.scaffold import add_phase_to_workflow, scaffold_workspace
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
    assert compiled.technology_policy is not None
    assert "uproot" in compiled.technology_policy.dependencies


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
        user_prompt="Start a new workflow",
        phase_id="hello_world",
        phase_name="Hello World",
    )
    compiled = compile_workflow(pack)
    assert [phase.id for phase in compiled.phases] == ["hello_world"]
    assert (pack / "phases/hello_world/phase.yaml").exists()
    assert (workspace / "workflow_pack/pack.yaml").exists()
    assert (workspace / ".hep-conductor/source_pack_path.txt").read_text(encoding="utf-8") == str(pack)

    state = run_phase(workspace, "hello_world", backend=MockBackend("hello\n"))
    assert state.completed_phases == ["hello_world"]
    assert (workspace / "outputs/hello_world/DUMMY.md").read_text(encoding="utf-8") == "hello\n"


def test_add_phase_appends_dummy_to_draft_workflow(tmp_path: Path) -> None:
    workspace, pack = scaffold_workspace(
        tmp_path / "draft",
        analysis_id="draft-002",
        user_prompt="Start a new workflow",
        phase_id="first_phase",
    )
    phase_dir = add_phase_to_workflow(workspace, "second_phase", phase_name="Second Phase")
    assert phase_dir == pack / "phases" / "second_phase"

    compiled = compile_workflow(pack)
    assert [phase.id for phase in compiled.phases] == ["first_phase", "second_phase"]
    assert compiled.phases[1].produced_artifacts[0].path == "outputs/second_phase/DUMMY.md"


def test_scaffold_files_explain_prompt_and_config_roles(tmp_path: Path) -> None:
    workspace, pack = scaffold_workspace(
        tmp_path / "draft",
        analysis_id="draft-003",
        user_prompt="Start a new workflow",
        phase_id="first_phase",
    )
    phase_yaml = (pack / "phases/first_phase/phase.yaml").read_text(encoding="utf-8")
    phase_prompt = (pack / "phases/first_phase/prompt.md").read_text(encoding="utf-8")
    workflow_yaml = (pack / "workflows/draft_workflow.yaml").read_text(encoding="utf-8")

    assert "configuration, not LLM prompt text" in (pack / "pack.yaml").read_text(encoding="utf-8")
    assert "This file is read by hep-conductor; it is not sent to the LLM verbatim" in phase_yaml
    assert "How this file is handed to the LLM" not in phase_yaml
    assert "assembled prompt is written to the workspace under `prompts/`" in phase_prompt
    assert "It does not contain the phase" in workflow_yaml

    add_phase_to_workflow(workspace, "second_phase")
    updated_workflow = (pack / "workflows/draft_workflow.yaml").read_text(encoding="utf-8")
    assert "Workflow composition file" in updated_workflow
    assert "- use: phases/first_phase" in updated_workflow
    assert "- use: phases/second_phase" in updated_workflow


def test_resolve_user_prompt_accepts_file(tmp_path: Path) -> None:
    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("# Long prompt\n\nDo the analysis.\n", encoding="utf-8")
    assert _resolve_user_prompt(None, prompt_file) == "# Long prompt\n\nDo the analysis.\n"


def test_resolve_user_prompt_rejects_inline_and_file(tmp_path: Path) -> None:
    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("Prompt\n", encoding="utf-8")
    with pytest.raises(typer.BadParameter):
        _resolve_user_prompt("inline", prompt_file)


def test_cli_help_documents_commands_and_arguments() -> None:
    runner = CliRunner()

    top_level = runner.invoke(app, ["--help"])
    assert top_level.exit_code == 0
    for command in [
        "validate-pack",
        "validate-workflow",
        "init",
        "scaffold-workspace",
        "add-phase",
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
