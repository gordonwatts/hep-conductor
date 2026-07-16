"""Command-line interface for hep-conductor."""

from __future__ import annotations

import json
import logging
import shlex
from pathlib import Path

import typer
from rich.console import Console

from .backend import CommandTemplateBackend, ContainerBackend, MockBackend, WorkerBackend, build_worker_image
from .compiler import compile_workflow
from .engine import prepare_phase, run_all, run_phase as run_one_phase
from .input_bundle import InputBundleError
from .input_bundle import input_bundle_files
from .models import CompiledPhase, WorkerConfig, WorkerInvocation
from .prompt import assemble_prompt
from .scaffold import add_phase_to_workflow, add_worker_environment, scaffold_workspace
from .workspace import AnalysisWorkspace, init_workspace

app = typer.Typer(no_args_is_help=True)
console = Console()


def _backend_override(
    backend: str | None,
    command_template: str | None,
    provider: str | None,
    image: str,
    provider_args: list[str] | None,
) -> WorkerBackend | None:
    if command_template:
        if backend not in (None, "command_template"):
            raise typer.BadParameter("Use --command-template only with --backend command_template")
        return CommandTemplateBackend(command_template)
    if backend is None:
        return None
    if backend == "mock":
        return MockBackend()
    if backend == "command_template":
        raise typer.BadParameter("--backend command_template requires --command-template")
    if backend == "container":
        if provider is None:
            raise typer.BadParameter("--backend container requires --provider")
        return ContainerBackend(
            WorkerConfig(
                role="override",
                backend="container",
                provider=provider,
                image=image,
                provider_args=provider_args or [],
            )
        )
    raise typer.BadParameter(f"Unknown backend: {backend}")


def _resolve_prompt_source(prompt: str) -> str | Path:
    """Resolve inline prompt text, a prompt file, or an input directory."""

    candidate = Path(prompt).expanduser()
    return candidate if candidate.exists() else prompt


def _container_worker_for_phase(
    workspace_path: Path,
    phase_id: str,
    role: str,
    workflow: str | None,
) -> tuple[ContainerBackend, CompiledPhase, WorkerConfig]:
    workspace = AnalysisWorkspace(workspace_path)
    compiled = compile_workflow(workspace.resolve_pack_root(), workflow)
    phase = next((candidate for candidate in compiled.phases if candidate.id == phase_id), None)
    if phase is None:
        known_phases = ", ".join(candidate.id for candidate in compiled.phases) or "none"
        typer.echo(f"Error: Unknown phase: {phase_id}. Known phases: {known_phases}", err=True)
        raise typer.Exit(2)
    workers = [worker for worker in phase.workers if worker.role == role]
    if not workers:
        known_roles = ", ".join(worker.role for worker in phase.workers) or "none"
        typer.echo(
            f"Error: Phase '{phase_id}' has no worker with role '{role}'. Known roles: {known_roles}",
            err=True,
        )
        raise typer.Exit(2)
    if len(workers) > 1:
        raise typer.BadParameter(
            f"Phase '{phase_id}' has multiple workers with role '{role}'; use distinct role names."
        )
    worker = workers[0]
    if worker.backend != "container":
        raise typer.BadParameter(
            f"Worker '{role}' in phase '{phase_id}' uses backend '{worker.backend}', not container."
        )
    return ContainerBackend(worker), phase, worker


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    """Configure CLI logging verbosity."""

    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO)


@app.command("validate-pack")
def validate_pack(
    pack: Path = typer.Argument(..., help="Path to a workflow pack directory containing pack.yaml."),
) -> None:
    """Validate that a workflow pack can be loaded."""

    compiled = compile_workflow(pack)
    console.print(f"Valid pack: {compiled.pack.name} {compiled.pack.version}")


@app.command("validate-workflow")
def validate_workflow(
    pack: Path = typer.Argument(..., help="Path to the workflow pack directory."),
    workflow: str | None = typer.Argument(
        None,
        help="Optional workflow path inside the pack, for example workflows/default.yaml.",
    ),
) -> None:
    """Validate one workflow definition from a pack."""

    compiled = compile_workflow(pack, workflow)
    console.print(f"Valid workflow: {compiled.workflow.workflow.name} ({len(compiled.phases)} phases)")


@app.command("build-worker-image")
def build_worker_image_command(
    image: str = typer.Option(
        "hep-conductor-worker:local",
        "--image",
        help="Docker image tag to build for container workers.",
    ),
    context: Path | None = typer.Option(
        None,
        "--context",
        help="Docker build context. Defaults to the bundled docker/worker image.",
    ),
    docker_command: str = typer.Option("docker", "--docker-command", help="Docker executable to run."),
    workspace: Path | None = typer.Option(
        None,
        "--workspace",
        help="Workspace whose pack defines --worker-environment.",
    ),
    worker_environment: str | None = typer.Option(
        None,
        "--worker-environment",
        help="Named container environment from the workspace pack to build.",
    ),
) -> None:
    """Build the local Docker image used by container workers."""

    if (workspace is None) != (worker_environment is None):
        raise typer.BadParameter("Use --workspace and --worker-environment together")
    if workspace is not None and worker_environment is not None:
        compiled = compile_workflow(AnalysisWorkspace(workspace).resolve_pack_root())
        environment = compiled.pack.worker_environments.get(worker_environment)
        if environment is None:
            raise typer.BadParameter(f"Unknown worker environment: {worker_environment}")
        image = environment.image
        context = Path(environment.build_context) if environment.build_context else None
        docker_command = environment.docker_command
    completed = build_worker_image(context, image=image, docker_command=docker_command)
    if completed.returncode != 0:
        console.print(completed.stdout)
        console.print(completed.stderr)
        raise typer.Exit(completed.returncode)
    console.print(f"Built worker image: {image}")


@app.command("worker-shell")
def worker_shell(
    workspace: Path = typer.Argument(..., help="Workspace whose configured worker should be opened."),
    phase_id: str = typer.Argument(..., help="Phase ID containing the configured container worker."),
    role: str = typer.Option(..., "--role", help="Role of the container worker to debug."),
    workflow: str | None = typer.Option(
        None,
        "--workflow",
        help="Optional workflow path inside the linked pack.",
    ),
) -> None:
    """Open an interactive shell matching one configured container worker."""

    backend, phase, worker = _container_worker_for_phase(workspace, phase_id, role, workflow)
    analysis_workspace, compiled, state, phase, input_bundle, user_prompt = prepare_phase(
        workspace, phase_id, workflow=workflow
    )
    prompt_path = analysis_workspace.prompts_dir / f"{phase.id}_{role}_001.md"
    assemble_prompt(
        compiled,
        phase,
        role,
        state,
        user_prompt,
        prompt_path,
        input_files=[path.relative_to(input_bundle).as_posix() for path in input_bundle_files(input_bundle)],
    )
    invocation = WorkerInvocation(
        analysis_id=state.analysis_id,
        workflow_id=state.workflow_name,
        phase_id=phase.id,
        role=role,
        prompt_path=prompt_path,
        workspace_path=analysis_workspace.root,
        allowed_read_paths=[analysis_workspace.inputs_dir],
        allowed_write_paths=[analysis_workspace.root],
        expected_outputs=[
            analysis_workspace.root / artifact.path
            for artifact in phase.produced_artifacts
            if artifact.path
        ],
        timeout_seconds=worker.timeout_seconds,
        environment=worker.environment,
    )
    build = backend.build_image()
    if build is not None and build.returncode != 0:
        console.print(build.stdout)
        console.print(build.stderr)
        raise typer.Exit(build.returncode)
    console.print(
        "Opening worker shell. Log in here to authenticate the workspace-managed provider runtime."
    )
    console.print(
        "Automatic phase command: "
        + shlex.join(backend.docker_run_command(invocation))
    )
    console.print("Provider command (inside the worker shell): " + backend.provider_shell_command(invocation))
    completed = backend.run_shell(analysis_workspace.root, state.analysis_id)
    if completed.returncode != 0:
        raise typer.Exit(completed.returncode)


@app.command()
def init(
    workspace: Path = typer.Argument(..., help="Path where the analysis workspace will be created."),
    pack: Path = typer.Argument(..., help="Path to the source workflow pack to snapshot into the workspace."),
    analysis_id: str = typer.Argument(..., help="Stable analysis identifier to record in workspace state."),
    prompt: str = typer.Option(
        ...,
        "--prompt",
        help="Inline prompt text, a text file, or a directory containing root prompt.md.",
    ),
    workflow: str | None = typer.Argument(
        None,
        help="Optional workflow path inside the pack, for example workflows/default.yaml.",
    ),
) -> None:
    """Initialize a workspace from a workflow pack."""

    try:
        _, _, state = init_workspace(
            workspace,
            pack,
            workflow,
            analysis_id,
            _resolve_prompt_source(prompt),
        )
    except InputBundleError as exc:
        raise typer.BadParameter(str(exc), param_hint="--prompt") from exc
    console.print(f"Initialized {state.analysis_id} at {workspace}")


@app.command("scaffold-workspace")
def scaffold_workspace_command(
    workspace: Path = typer.Argument(..., help="Workspace directory where the draft pack will live."),
    analysis_id: str = typer.Argument(..., help="Stable analysis identifier to record in workspace state."),
    prompt: str | None = typer.Option(
        None,
        "--prompt",
        help="Inline prompt text, a text file, or a directory containing root prompt.md. Defaults to a starter prompt.",
    ),
    workflow_name: str = typer.Option(
        "draft_workflow",
        "--workflow-name",
        help="Name to use for the generated workflow YAML file.",
    ),
    pack_name: str = typer.Option(
        "draft-pack",
        "--pack-name",
        help="Pack name written into the generated pack manifest.",
    ),
    phase_id: str = typer.Option(
        "draft_phase",
        "--phase-id",
        help="Phase ID for the initial draft phase scaffold.",
    ),
    phase_name: str | None = typer.Option(
        None,
        "--phase-name",
        help="Optional human-readable label for the initial draft phase.",
    ),
) -> None:
    """Create a draft workspace with a generated pack and one dummy phase."""

    try:
        workspace_path, pack_root = scaffold_workspace(
            workspace,
            analysis_id=analysis_id,
            prompt_source=_resolve_prompt_source(prompt) if prompt is not None else None,
            workflow_name=workflow_name,
            pack_name=pack_name,
            phase_id=phase_id,
            phase_name=phase_name,
        )
    except InputBundleError as exc:
        raise typer.BadParameter(str(exc), param_hint="--prompt") from exc
    console.print(f"Initialized draft workspace: {workspace_path}")
    console.print(f"Editable workflow source: {pack_root}")
    console.print(f"Run with: hep-conductor run-phase {workspace_path} {phase_id}")


@app.command("add-phase")
def add_phase(
    workspace: Path = typer.Argument(..., help="Workspace whose draft workflow should be extended."),
    phase_id: str = typer.Argument(..., help="Phase ID to append to the draft workflow."),
    phase_name: str | None = typer.Option(
        None,
        "--phase-name",
        help="Optional human-readable label for the new draft phase.",
    ),
    pack: Path | None = typer.Option(
        None,
        "--pack",
        help="Optional explicit path to the editable pack source. Defaults to the workspace-linked source pack.",
    ),
    workflow: str | None = typer.Option(
        None,
        "--workflow",
        help="Optional workflow file path inside the pack when the default should not be used.",
    ),
    worker_environment: str | None = typer.Option(
        None,
        "--worker-environment",
        help="Use this named container environment instead of the default mock worker.",
    ),
) -> None:
    """Append a dummy phase to the editable draft workflow."""

    phase_dir = add_phase_to_workflow(
        workspace,
        phase_id,
        phase_name=phase_name,
        pack_root=pack,
        workflow=workflow,
        worker_environment=worker_environment,
    )
    console.print(f"Added phase scaffold: {phase_dir}")


@app.command("add-worker-environment")
def add_worker_environment_command(
    workspace: Path = typer.Argument(..., help="Workspace whose editable pack should receive the environment."),
    name: str = typer.Argument(..., help="Name that phase workers use in worker_environment."),
    provider: str = typer.Option(..., "--provider", help="Provider CLI, such as codex, claude_code, or copilot."),
    image: str | None = typer.Option(None, "--image", help="Docker image tag. Defaults from the environment name."),
    build_context: str | None = typer.Option(
        None,
        "--build-context",
        help="Optional Docker build context, relative to the pack root unless absolute.",
    ),
    auto_build: bool = typer.Option(
        True,
        "--auto-build/--no-auto-build",
        help="Build the image automatically when its tag is not present locally.",
    ),
    pack: Path | None = typer.Option(
        None,
        "--pack",
        help="Optional explicit editable pack path. Defaults to the workspace-linked source pack.",
    ),
) -> None:
    """Add a named container environment to an editable workflow pack."""

    manifest_path = add_worker_environment(
        workspace,
        name,
        provider=provider,
        image=image,
        build_context=build_context,
        auto_build=auto_build,
        pack_root=pack,
    )
    console.print(f"Added worker environment '{name}' to {manifest_path}")


@app.command("run-phase")
def run_phase(
    workspace: Path = typer.Argument(..., help="Workspace whose recorded pack should be used."),
    phase_id: str = typer.Argument(..., help="Phase ID to execute."),
    workflow: str | None = typer.Argument(
        None,
        help="Optional workflow path inside the linked pack, for example workflows/default.yaml.",
    ),
    command_template: str | None = typer.Option(
        None,
        "--command-template",
        help="Override configured worker backends with a command-template backend.",
    ),
    backend: str | None = typer.Option(
        None,
        "--backend",
        help="Override configured worker backends with mock, command_template, or container.",
    ),
    provider: str | None = typer.Option(None, "--provider", help="Provider for --backend container."),
    image: str = typer.Option(
        "hep-conductor-worker:local",
        "--image",
        help="Container image for --backend container.",
    ),
    provider_args: list[str] | None = typer.Option(
        None,
        "--provider-arg",
        help="Provider CLI argument for --backend container. Can be passed more than once.",
    ),
) -> None:
    """Run one phase using the pack linked to the workspace."""

    state = run_one_phase(
        workspace,
        phase_id,
        workflow=workflow,
        backend=_backend_override(backend, command_template, provider, image, provider_args),
    )
    console.print(f"Completed phases: {', '.join(state.completed_phases)}")


@app.command("run")
def run(
    workspace: Path = typer.Argument(..., help="Workspace whose recorded pack should be executed."),
    workflow: str | None = typer.Argument(
        None,
        help="Optional workflow path inside the linked pack, for example workflows/default.yaml.",
    ),
    command_template: str | None = typer.Option(
        None,
        "--command-template",
        help="Override configured worker backends with a command-template backend.",
    ),
    backend: str | None = typer.Option(
        None,
        "--backend",
        help="Override configured worker backends with mock, command_template, or container.",
    ),
    provider: str | None = typer.Option(None, "--provider", help="Provider for --backend container."),
    image: str = typer.Option(
        "hep-conductor-worker:local",
        "--image",
        help="Container image for --backend container.",
    ),
    provider_args: list[str] | None = typer.Option(
        None,
        "--provider-arg",
        help="Provider CLI argument for --backend container. Can be passed more than once.",
    ),
) -> None:
    """Run every remaining phase in the linked workspace pack."""

    state = run_all(
        workspace,
        workflow=workflow,
        backend=_backend_override(backend, command_template, provider, image, provider_args),
    )
    console.print(f"Completed phases: {', '.join(state.completed_phases)}")


@app.command()
def resume(
    workspace: Path = typer.Argument(..., help="Workspace whose recorded pack should be resumed."),
    workflow: str | None = typer.Argument(
        None,
        help="Optional workflow path inside the linked pack, for example workflows/default.yaml.",
    ),
    command_template: str | None = typer.Option(
        None,
        "--command-template",
        help="Override configured worker backends with a command-template backend.",
    ),
    backend: str | None = typer.Option(
        None,
        "--backend",
        help="Override configured worker backends with mock, command_template, or container.",
    ),
    provider: str | None = typer.Option(None, "--provider", help="Provider for --backend container."),
    image: str = typer.Option(
        "hep-conductor-worker:local",
        "--image",
        help="Container image for --backend container.",
    ),
    provider_args: list[str] | None = typer.Option(
        None,
        "--provider-arg",
        help="Provider CLI argument for --backend container. Can be passed more than once.",
    ),
) -> None:
    """Resume execution from the current phase recorded in workspace state."""

    state = run_all(
        workspace,
        workflow=workflow,
        backend=_backend_override(backend, command_template, provider, image, provider_args),
    )
    console.print(f"Current phase: {state.current_phase}")


@app.command()
def status(
    workspace: Path = typer.Argument(..., help="Workspace whose recorded state should be shown."),
) -> None:
    """Print the current workspace state as JSON."""

    state = AnalysisWorkspace(workspace).load_state()
    console.print_json(state.model_dump_json(indent=2))


@app.command()
def approve(
    workspace: Path = typer.Argument(..., help="Workspace where the approval should be recorded."),
    gate: str = typer.Argument(..., help="Gate name to mark approved in the workspace state."),
) -> None:
    """Record a human approval for a named gate."""

    analysis_workspace = AnalysisWorkspace(workspace)
    state = analysis_workspace.load_state()
    state.approvals[gate] = True
    analysis_workspace.save_state(state)
    analysis_workspace.recorder.record("human_approval_recorded", state.analysis_id, payload={"gate": gate})
    console.print(f"Approved gate: {gate}")


@app.command("list-artifacts")
def list_artifacts(
    workspace: Path = typer.Argument(..., help="Workspace whose recorded artifacts should be listed."),
) -> None:
    """List artifacts recorded in workspace state."""

    state = AnalysisWorkspace(workspace).load_state()
    console.print(json.dumps([artifact.model_dump(mode="json") for artifact in state.artifacts], indent=2))
