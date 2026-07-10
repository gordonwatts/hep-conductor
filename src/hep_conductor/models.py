"""Pydantic contracts for workflow packs and run state."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class SourceInfo(StrictModel):
    repo: str | None = None
    path: str | None = None
    commit: str | None = None
    url: str | None = None


class RoleRef(StrictModel):
    role: str


class WorkerMountConfig(StrictModel):
    source: str
    target: str
    read_only: bool = False


class WorkerEnvironmentConfig(StrictModel):
    provider: str
    provider_args: list[str] = Field(default_factory=list)
    env_passthrough: list[str] = Field(default_factory=list)
    environment: dict[str, str] = Field(default_factory=dict)
    image: str = "hep-conductor-worker:local"
    container_workspace: str = "/workspace"
    mounts: list[WorkerMountConfig] = Field(default_factory=list)
    docker_args: list[str] = Field(default_factory=list)
    docker_command: str = "docker"
    build_context: str | None = None
    auto_build: bool = False
    managed_state_path: str | None = None
    managed_state_env: str | None = None
    profiles: dict[str, str] = Field(default_factory=dict)
    default_profile: str | None = None


class WorkerConfig(StrictModel):
    role: str
    backend: Literal["mock", "command_template", "container"] = "mock"
    worker_environment: str | None = None
    provider: str | None = None
    command_template: str | None = None
    provider_args: list[str] = Field(default_factory=list)
    env_passthrough: list[str] = Field(default_factory=list)
    environment: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: int | None = None
    image: str = "hep-conductor-worker:local"
    container_workspace: str = "/workspace"
    mounts: list[WorkerMountConfig] = Field(default_factory=list)
    docker_args: list[str] = Field(default_factory=list)
    docker_command: str = "docker"
    build_context: str | None = None
    auto_build: bool = False
    managed_state_path: str | None = None
    managed_state_env: str | None = None
    provider_profile: str | None = None
    provider_profile_path: Path | None = None

    @model_validator(mode="before")
    @classmethod
    def accept_role_shorthand(cls, value: Any) -> Any:
        if isinstance(value, str):
            return {"role": value}
        return value


class ArtifactRef(StrictModel):
    name: str
    type: str
    path: str | None = None
    schema_path: str | None = Field(default=None, alias="schema")
    required: bool = True


class VariableRequirements(StrictModel):
    variables: list[str] = Field(default_factory=list)
    artifacts: list[ArtifactRef] = Field(default_factory=list)


class ArtifactProduction(StrictModel):
    artifacts: list[ArtifactRef] = Field(default_factory=list)


class CheckConfig(StrictModel):
    id: str | None = None
    type: str
    path: str | None = None
    schema_path: str | None = Field(default=None, alias="schema")
    command: str | None = None
    heading: str | None = None


class GateConfig(StrictModel):
    id: str | None = None
    type: str
    name: str | None = None


class PhaseModule(StrictModel):
    id: str
    name: str
    description: str = ""
    prompt: str
    source: SourceInfo | None = None
    workers: list[WorkerConfig] = Field(default_factory=list)
    requires: VariableRequirements = Field(default_factory=VariableRequirements)
    produces: ArtifactProduction = Field(default_factory=ArtifactProduction)
    reviewers: list[RoleRef] = Field(default_factory=list)
    checks: list[CheckConfig | str] = Field(default_factory=list)
    gates: list[GateConfig | str] = Field(default_factory=list)
    exports: dict[str, Any] = Field(default_factory=dict)


class WorkflowPhaseUse(StrictModel):
    use: str
    overrides: dict[str, Any] = Field(default_factory=dict)


class WorkflowBody(StrictModel):
    name: str
    description: str = ""
    pack: str | None = None
    technology_policy: str | None = None
    phases: list[WorkflowPhaseUse]


class WorkflowDefinition(StrictModel):
    workflow: WorkflowBody


class PackManifest(StrictModel):
    name: str
    version: str
    description: str = ""
    workflows: dict[str, Any] = Field(default_factory=dict)
    roles: dict[str, str] = Field(default_factory=dict)
    policies: dict[str, str] = Field(default_factory=dict)
    schemas: dict[str, str] = Field(default_factory=dict)
    worker_environments: dict[str, WorkerEnvironmentConfig] = Field(default_factory=dict)


class TechnologyPolicy(StrictModel):
    name: str
    status: str = "available"
    instructions: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)


class CompiledPhase(StrictModel):
    id: str
    name: str
    phase_dir: Path
    prompt_path: Path
    workers: list[WorkerConfig]
    reviewers: list[str]
    required_artifacts: list[ArtifactRef]
    produced_artifacts: list[ArtifactRef]
    checks: list[CheckConfig]
    gates: list[GateConfig]


class CompiledWorkflow(StrictModel):
    pack_root: Path
    pack: PackManifest
    workflow_path: Path
    workflow: WorkflowDefinition
    phases: list[CompiledPhase]
    role_paths: dict[str, Path]
    policy_path: Path | None = None
    technology_policy: TechnologyPolicy | None = None


class WorkerInvocation(StrictModel):
    analysis_id: str = ""
    workflow_id: str
    phase_id: str
    role: str
    prompt_path: Path
    workspace_path: Path
    allowed_read_paths: list[Path] = Field(default_factory=list)
    allowed_write_paths: list[Path] = Field(default_factory=list)
    expected_outputs: list[Path] = Field(default_factory=list)
    timeout_seconds: int | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    model_policy: dict[str, Any] | None = None
    tool_policy: dict[str, Any] | None = None


class WorkerResult(StrictModel):
    status: Literal["succeeded", "failed", "timeout"] = "succeeded"
    invocation_id: str
    transcript_path: Path | None = None
    produced_outputs: list[Path] = Field(default_factory=list)
    modified_files: list[Path] = Field(default_factory=list)
    structured_output_path: Path | None = None
    error_message: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ArtifactRecord(StrictModel):
    name: str
    type: str
    path: Path
    phase_id: str
    required: bool = True


class CheckResult(StrictModel):
    id: str
    type: str
    passed: bool
    message: str = ""


class ReviewFinding(StrictModel):
    category: Literal["A", "B", "C"]
    message: str


class ReviewReport(StrictModel):
    reviewer: str
    verdict: Literal["pass", "fail"]
    findings: list[ReviewFinding] = Field(default_factory=list)


class WorkflowState(StrictModel):
    analysis_id: str
    workflow_name: str
    pack_name: str
    pack_version: str
    current_phase: str | None = None
    completed_phases: list[str] = Field(default_factory=list)
    artifacts: list[ArtifactRecord] = Field(default_factory=list)
    approvals: dict[str, bool] = Field(default_factory=dict)
    worker_results: list[WorkerResult] = Field(default_factory=list)
    check_results: list[CheckResult] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProvenanceEvent(StrictModel):
    event_type: str
    analysis_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    phase_id: str | None = None
    role: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
