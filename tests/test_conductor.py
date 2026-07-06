from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from hep_conductor.backend import CommandTemplateBackend, MockBackend
from hep_conductor.compiler import compile_workflow
from hep_conductor.engine import run_phase
from hep_conductor.loader import PackLoadError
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
    state = run_phase(workspace.root, pack, "strategy", backend=MockBackend("hello\n"))
    assert state.completed_phases == ["strategy"]
    assert (workspace.root / "outputs/strategy.md").read_text(encoding="utf-8") == "hello\n"
    assert (workspace.root / ".hep-conductor/events.jsonl").exists()
    assert (workspace.root / "workflow_pack/pack.yaml").exists()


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
    state = run_phase(workspace.root, pack, "strategy", backend=backend)
    assert state.worker_results[-1].status == "succeeded"
    assert (workspace.root / "outputs/strategy.md").read_text(encoding="utf-8") == "from command\n"


def test_state_can_be_loaded_after_run(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    workspace, _, _ = init_workspace(tmp_path / "analysis", pack, None, "analysis-003", "Prompt")
    run_phase(workspace.root, pack, "strategy", backend=MockBackend())
    loaded = AnalysisWorkspace(workspace.root).load_state()
    assert loaded.analysis_id == "analysis-003"
    assert loaded.artifacts[0].name == "strategy_report"
