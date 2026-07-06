"""Load workflow packs from local filesystem paths."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .models import PackManifest, PhaseModule, TechnologyPolicy, WorkflowDefinition


class PackLoadError(ValueError):
    """Raised when a workflow pack cannot be loaded."""


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise PackLoadError(f"Missing YAML file: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise PackLoadError(f"YAML file must contain a mapping: {path}")
    return data


class PackLoader:
    def __init__(self, pack_root: Path | str):
        self.pack_root = Path(pack_root).resolve()

    def load_manifest(self) -> PackManifest:
        return PackManifest.model_validate(load_yaml(self.pack_root / "pack.yaml"))

    def workflow_path(self, workflow: str | None = None) -> Path:
        manifest = self.load_manifest()
        selected = workflow
        if selected is None:
            default = manifest.workflows.get("default")
            if not isinstance(default, str):
                raise PackLoadError("pack.yaml must define workflows.default or pass workflow")
            selected = default
        path = (self.pack_root / selected).resolve()
        if not path.is_relative_to(self.pack_root):
            raise PackLoadError(f"Workflow path escapes pack root: {selected}")
        return path

    def load_workflow(self, workflow: str | None = None) -> tuple[Path, WorkflowDefinition]:
        path = self.workflow_path(workflow)
        return path, WorkflowDefinition.model_validate(load_yaml(path))

    def load_phase(self, phase_use: str) -> tuple[Path, PhaseModule]:
        phase_dir = (self.pack_root / phase_use).resolve()
        if not phase_dir.is_relative_to(self.pack_root):
            raise PackLoadError(f"Phase path escapes pack root: {phase_use}")
        phase_path = phase_dir / "phase.yaml"
        return phase_dir, PhaseModule.model_validate(load_yaml(phase_path))

    def resolve_role(self, role: str) -> Path:
        manifest = self.load_manifest()
        role_path = manifest.roles.get(role, f"roles/{role}.md")
        resolved = (self.pack_root / role_path).resolve()
        if not resolved.exists():
            raise PackLoadError(f"Role prompt for '{role}' does not exist: {resolved}")
        return resolved

    def resolve_policy(self, workflow_policy: str | None) -> tuple[Path | None, TechnologyPolicy | None]:
        if workflow_policy is None:
            return None, None
        resolved = (self.pack_root / workflow_policy).resolve()
        if not resolved.exists():
            raise PackLoadError(f"Technology policy does not exist: {resolved}")
        return resolved, TechnologyPolicy.model_validate(load_yaml(resolved))
