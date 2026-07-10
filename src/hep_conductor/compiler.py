"""Compile pack configuration into an executable workflow plan."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .loader import PackLoadError, PackLoader
from .models import (
    CheckConfig,
    CompiledPhase,
    CompiledWorkflow,
    GateConfig,
    WorkerConfig,
    WorkerEnvironmentConfig,
)


BUILTIN_CHECKS: dict[str, CheckConfig] = {
    "required_artifacts_exist": CheckConfig(type="required_file_exists"),
    "required_file_nonempty": CheckConfig(type="required_file_nonempty"),
    "reviews_passed": CheckConfig(type="review_verdict_passes"),
    "no_category_a_or_b_findings": CheckConfig(type="no_blocking_findings"),
}

BUILTIN_GATES: dict[str, GateConfig] = {
    "reviews_passed": GateConfig(type="reviews_passed"),
    "no_category_a_or_b_findings": GateConfig(type="no_blocking_findings"),
    "human_approved": GateConfig(type="human_approved"),
}


def _check(value: CheckConfig | str) -> CheckConfig:
    if isinstance(value, CheckConfig):
        return value
    if value not in BUILTIN_CHECKS:
        raise PackLoadError(f"Unknown check '{value}'")
    configured = BUILTIN_CHECKS[value].model_copy()
    configured.id = value
    return configured


def _gate(value: GateConfig | str) -> GateConfig:
    if isinstance(value, GateConfig):
        return value
    if value not in BUILTIN_GATES:
        raise PackLoadError(f"Unknown gate '{value}'")
    configured = BUILTIN_GATES[value].model_copy()
    configured.id = value
    return configured


def _resolve_worker_environment(
    worker: WorkerConfig,
    worker_environments: dict[str, WorkerEnvironmentConfig],
    pack_root: Path,
) -> WorkerConfig:
    if worker.worker_environment is None:
        return worker
    configured = worker_environments.get(worker.worker_environment)
    if configured is None:
        raise PackLoadError(f"Unknown worker environment '{worker.worker_environment}'")
    resolved: dict[str, Any] = configured.model_dump(exclude={"profiles", "default_profile"})
    if configured.build_context is not None:
        context = Path(configured.build_context)
        resolved["build_context"] = str(
            context.resolve() if context.is_absolute() else (pack_root / context).resolve()
        )
    worker_values = worker.model_dump(exclude_unset=True)
    for field in ["environment", "env_passthrough", "mounts", "docker_args"]:
        if field in worker_values:
            if field == "environment":
                resolved[field] = resolved[field] | worker_values[field]
            else:
                resolved[field] = resolved[field] + worker_values[field]
            del worker_values[field]
    resolved.update(worker_values)
    resolved["backend"] = worker_values.get("backend", "container")
    profile = worker_values.get("provider_profile", configured.default_profile)
    if profile is not None:
        profile_source = configured.profiles.get(profile)
        if profile_source is None:
            raise PackLoadError(
                f"Worker environment '{worker.worker_environment}' has no profile '{profile}'"
            )
        profile_path = Path(profile_source)
        resolved_profile_path = (
            profile_path.resolve() if profile_path.is_absolute() else (pack_root / profile_path).resolve()
        )
        if not resolved_profile_path.exists():
            raise PackLoadError(
                f"Worker environment profile does not exist: {resolved_profile_path}"
            )
        resolved["provider_profile"] = profile
        resolved["provider_profile_path"] = str(resolved_profile_path)
    return WorkerConfig.model_validate(resolved)


def compile_workflow(pack_root: Path | str, workflow: str | None = None) -> CompiledWorkflow:
    loader = PackLoader(pack_root)
    manifest = loader.load_manifest()
    workflow_path, definition = loader.load_workflow(workflow)
    policy_path, policy = loader.resolve_policy(definition.workflow.technology_policy)

    produced: dict[str, str] = {}
    phases: list[CompiledPhase] = []
    role_paths = dict[str, Path]()
    output_paths: set[str] = set()

    for phase_ref in definition.workflow.phases:
        phase_dir, phase = loader.load_phase(phase_ref.use)
        prompt_path = (phase_dir / phase.prompt).resolve()
        if not prompt_path.exists():
            raise PackLoadError(f"Prompt file does not exist for phase '{phase.id}': {prompt_path}")

        for artifact in phase.requires.artifacts:
            if produced.get(artifact.name) != artifact.type:
                raise PackLoadError(
                    f"Phase '{phase.id}' requires artifact '{artifact.name}' of type "
                    f"'{artifact.type}', but no earlier phase produces it"
                )

        for artifact in phase.produces.artifacts:
            if artifact.name in produced:
                raise PackLoadError(f"Artifact '{artifact.name}' is produced more than once")
            if artifact.path:
                if artifact.path in output_paths:
                    raise PackLoadError(f"Artifact path '{artifact.path}' is used more than once")
                output_paths.add(artifact.path)
            produced[artifact.name] = artifact.type

        workers = [
            _resolve_worker_environment(worker, manifest.worker_environments, loader.pack_root)
            for worker in phase.workers
        ]
        for worker in workers:
            if worker.backend == "container" and worker.provider is None:
                raise PackLoadError(f"Container worker '{worker.role}' must set provider or worker_environment")

        roles = [worker.role for worker in workers]
        reviewers = [reviewer.role for reviewer in phase.reviewers]
        for role in roles + reviewers:
            role_paths.setdefault(role, loader.resolve_role(role))

        phases.append(
            CompiledPhase(
                id=phase.id,
                name=phase.name,
                phase_dir=phase_dir,
                prompt_path=prompt_path,
                workers=workers,
                reviewers=reviewers,
                required_artifacts=phase.requires.artifacts,
                produced_artifacts=phase.produces.artifacts,
                checks=[_check(check) for check in phase.checks],
                gates=[_gate(gate) for gate in phase.gates],
            )
        )

    return CompiledWorkflow(
        pack_root=Path(pack_root).resolve(),
        pack=manifest,
        workflow_path=workflow_path,
        workflow=definition,
        phases=phases,
        role_paths=role_paths,
        policy_path=policy_path,
        technology_policy=policy,
    )
