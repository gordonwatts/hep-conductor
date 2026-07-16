"""High-level workflow execution operations."""

from __future__ import annotations

import logging
from pathlib import Path

from .backend import WorkerBackend, backend_for_worker
from .checks import run_check
from .compiler import compile_workflow
from .input_bundle import input_bundle_files, validate_input_bundle
from .models import ArtifactRecord, CompiledPhase, CompiledWorkflow, WorkerInvocation, WorkflowState
from .prompt import assemble_prompt
from .workspace import AnalysisWorkspace

logger = logging.getLogger(__name__)


def _phase_by_id(compiled: CompiledWorkflow, phase_id: str) -> CompiledPhase:
    for phase in compiled.phases:
        if phase.id == phase_id:
            return phase
    known_phases = ", ".join(phase.id for phase in compiled.phases) or "none"
    raise ValueError(f"Unknown phase: {phase_id}. Known phases: {known_phases}")


def prepare_phase(
    workspace_root: Path | str,
    phase_id: str,
    *,
    workflow: str | None = None,
) -> tuple[AnalysisWorkspace, CompiledWorkflow, WorkflowState, CompiledPhase, Path, str]:
    """Perform the phase setup shared by automatic and interactive execution."""

    workspace = AnalysisWorkspace(workspace_root)
    compiled = compile_workflow(workspace.resolve_pack_root(), workflow)
    state = workspace.load_state()
    input_bundle = validate_input_bundle(workspace.inputs_dir)
    user_prompt = (input_bundle / "prompt.md").read_text(encoding="utf-8")
    phase = _phase_by_id(compiled, phase_id)
    state.current_phase = phase.id
    workspace.save_state(state)
    workspace.recorder.record("phase_started", state.analysis_id, phase_id=phase.id)
    logger.info("phase started", extra={"phase_id": phase.id, "analysis_id": state.analysis_id})
    return workspace, compiled, state, phase, input_bundle, user_prompt


def run_phase(
    workspace_root: Path | str,
    phase_id: str,
    *,
    workflow: str | None = None,
    backend: WorkerBackend | None = None,
) -> WorkflowState:
    workspace, compiled, state, phase, input_bundle, user_prompt = prepare_phase(
        workspace_root, phase_id, workflow=workflow
    )

    for worker in phase.workers:
        role = worker.role
        prompt_path = workspace.prompts_dir / f"{phase.id}_{role}_001.md"
        assemble_prompt(
            compiled,
            phase,
            role,
            state,
            user_prompt,
            prompt_path,
            input_files=[
                path.relative_to(input_bundle).as_posix()
                for path in input_bundle_files(input_bundle)
            ],
        )
        expected_outputs = [
            workspace.root / artifact.path for artifact in phase.produced_artifacts if artifact.path
        ]
        invocation = WorkerInvocation(
            analysis_id=state.analysis_id,
            workflow_id=state.workflow_name,
            phase_id=phase.id,
            role=role,
            prompt_path=prompt_path,
            workspace_path=workspace.root,
            allowed_read_paths=[input_bundle],
            allowed_write_paths=[workspace.root],
            expected_outputs=expected_outputs,
            timeout_seconds=worker.timeout_seconds,
            environment=worker.environment,
        )
        selected_backend = backend or backend_for_worker(worker)
        result = selected_backend.run_worker(invocation)
        state.worker_results.append(result)
        workspace.recorder.record(
            "worker_completed",
            state.analysis_id,
            phase_id=phase.id,
            role=role,
            payload=result.model_dump(mode="json"),
        )
        if result.status != "succeeded":
            workspace.save_state(state)
            transcript = f" See transcript: {result.transcript_path}" if result.transcript_path else ""
            raise RuntimeError(f"Worker failed for phase {phase.id}: {result.error_message}.{transcript}")

    artifact_records = [
        ArtifactRecord(
            name=artifact.name,
            type=artifact.type,
            path=workspace.root / artifact.path,
            phase_id=phase.id,
            required=artifact.required,
        )
        for artifact in phase.produced_artifacts
        if artifact.path
    ]
    workspace.record_artifacts(state, phase.id, artifact_records)

    phase_checks = [run_check(check, workspace.root, phase, state) for check in phase.checks]
    state.check_results.extend(phase_checks)
    workspace.recorder.record(
        "checks_completed",
        state.analysis_id,
        phase_id=phase.id,
        payload={"checks": [check.model_dump() for check in phase_checks]},
    )
    failed = [check for check in phase_checks if not check.passed]
    if failed:
        workspace.save_state(state)
        raise RuntimeError(f"Checks failed for phase {phase.id}: {[check.message for check in failed]}")

    if phase.id not in state.completed_phases:
        state.completed_phases.append(phase.id)
    next_phase = None
    for index, candidate in enumerate(compiled.phases):
        if candidate.id == phase.id and index + 1 < len(compiled.phases):
            next_phase = compiled.phases[index + 1].id
            break
    state.current_phase = next_phase
    workspace.save_state(state)
    workspace.recorder.record("phase_completed", state.analysis_id, phase_id=phase.id)
    return state


def run_all(
    workspace_root: Path | str,
    *,
    workflow: str | None = None,
    backend: WorkerBackend | None = None,
) -> WorkflowState:
    workspace = AnalysisWorkspace(workspace_root)
    compiled = compile_workflow(workspace.resolve_pack_root(), workflow)
    state = workspace.load_state()
    remaining = [phase for phase in compiled.phases if phase.id not in state.completed_phases]
    for phase in remaining:
        state = run_phase(workspace_root, phase.id, workflow=workflow, backend=backend)
    return state
