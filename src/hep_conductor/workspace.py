"""Workspace creation, state persistence, and pack snapshotting."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from .compiler import compile_workflow
from .events import EventRecorder
from .input_bundle import prepare_input_bundle
from .models import ArtifactRecord, CompiledWorkflow, WorkflowState


class WorkspaceError(ValueError):
    """Raised when an analysis workspace is invalid."""


class AnalysisWorkspace:
    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self.meta_dir = self.root / ".hep-conductor"
        self.state_path = self.meta_dir / "workflow_state.json"
        self.events_path = self.meta_dir / "events.jsonl"
        self.source_pack_path = self.meta_dir / "source_pack_path.txt"
        self.inputs_dir = self.root / "inputs"
        self.prompts_dir = self.root / "prompts"
        self.logs_dir = self.root / "logs"
        self.outputs_dir = self.root / "outputs"
        self.snapshot_dir = self.root / "workflow_pack"
        self.recorder = EventRecorder(self.events_path)

    def create(
        self,
        compiled: CompiledWorkflow,
        analysis_id: str,
        prompt_source: str | Path,
    ) -> WorkflowState:
        self.root.mkdir(parents=True, exist_ok=True)
        for path in [self.meta_dir, self.prompts_dir, self.logs_dir, self.outputs_dir]:
            path.mkdir(parents=True, exist_ok=True)
        prepare_input_bundle(self.inputs_dir, prompt_source)
        self.source_pack_path.write_text(str(compiled.pack_root), encoding="utf-8")
        if self.snapshot_dir.exists():
            shutil.rmtree(self.snapshot_dir)
        shutil.copytree(
            compiled.pack_root,
            self.snapshot_dir,
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", ".pytest_cache"),
        )
        shutil.copy2(compiled.workflow_path, self.meta_dir / "resolved_workflow.yaml")
        (self.meta_dir / "pack_manifest.json").write_text(
            compiled.pack.model_dump_json(indent=2), encoding="utf-8"
        )
        state = WorkflowState(
            analysis_id=analysis_id,
            workflow_name=compiled.workflow.workflow.name,
            pack_name=compiled.pack.name,
            pack_version=compiled.pack.version,
            current_phase=compiled.phases[0].id if compiled.phases else None,
        )
        self.save_state(state)
        self.recorder.record(
            "workspace_created",
            analysis_id,
            payload={"workflow": state.workflow_name, "pack": state.pack_name},
        )
        return state

    def load_state(self) -> WorkflowState:
        if not self.state_path.exists():
            raise WorkspaceError(f"No workflow state found at {self.state_path}")
        return WorkflowState.model_validate_json(self.state_path.read_text(encoding="utf-8"))

    def resolve_pack_root(self) -> Path:
        if self.source_pack_path.exists():
            resolved = Path(self.source_pack_path.read_text(encoding="utf-8").strip()).resolve()
            if resolved.exists():
                return resolved
        if self.snapshot_dir.exists():
            return self.snapshot_dir.resolve()
        raise WorkspaceError(
            f"No pack reference found in {self.root}; expected {self.source_pack_path} or {self.snapshot_dir}"
        )

    def save_state(self, state: WorkflowState) -> None:
        state.updated_at = datetime.now(UTC)
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(state.model_dump_json(indent=2), encoding="utf-8")

    def record_artifacts(self, state: WorkflowState, phase_id: str, artifacts: list[ArtifactRecord]) -> None:
        existing = {(artifact.phase_id, artifact.name) for artifact in state.artifacts}
        for artifact in artifacts:
            key = (artifact.phase_id, artifact.name)
            if key not in existing:
                state.artifacts.append(artifact)
        self.save_state(state)


def init_workspace(
    workspace: Path | str,
    pack_root: Path | str,
    workflow: str | None,
    analysis_id: str,
    prompt_source: str | Path,
) -> tuple[AnalysisWorkspace, CompiledWorkflow, WorkflowState]:
    compiled = compile_workflow(pack_root, workflow)
    analysis_workspace = AnalysisWorkspace(workspace)
    state = analysis_workspace.create(compiled, analysis_id, prompt_source)
    return analysis_workspace, compiled, state


def state_summary(state: WorkflowState) -> dict[str, object]:
    return cast(dict[str, object], json.loads(state.model_dump_json()))
