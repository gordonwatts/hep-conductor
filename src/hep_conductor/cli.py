"""Command-line interface for hep-conductor."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import typer
from rich.console import Console

from .backend import CommandTemplateBackend, MockBackend
from .compiler import compile_workflow
from .engine import run_all, run_phase as run_one_phase
from .scaffold import add_phase_to_workflow, scaffold_workspace
from .workspace import AnalysisWorkspace, init_workspace

app = typer.Typer(no_args_is_help=True)
console = Console()


def _backend(command_template: str | None) -> CommandTemplateBackend | MockBackend:
    return CommandTemplateBackend(command_template) if command_template else MockBackend()


def _resolve_user_prompt(user_prompt: str | None, user_prompt_file: Path | None) -> str:
    if user_prompt and user_prompt_file:
        raise typer.BadParameter("Use either --user-prompt or --user-prompt-file, not both")
    if user_prompt_file:
        if not user_prompt_file.exists():
            raise typer.BadParameter(f"Prompt file does not exist: {user_prompt_file}")
        return user_prompt_file.read_text(encoding="utf-8")
    if user_prompt is not None:
        return user_prompt
    raise typer.BadParameter("Provide --user-prompt or --user-prompt-file")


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


@app.command()
def init(
    workspace: Path = typer.Argument(..., help="Path where the analysis workspace will be created."),
    pack: Path = typer.Argument(..., help="Path to the source workflow pack to snapshot into the workspace."),
    analysis_id: str = typer.Argument(..., help="Stable analysis identifier to record in workspace state."),
    user_prompt: str | None = typer.Option(None, "--user-prompt", help="Inline prompt text for the analysis."),
    user_prompt_file: Path | None = typer.Option(
        None,
        "--user-prompt-file",
        help="Path to a file containing the original user prompt.",
    ),
    workflow: str | None = typer.Argument(
        None,
        help="Optional workflow path inside the pack, for example workflows/default.yaml.",
    ),
) -> None:
    """Initialize a workspace from a workflow pack."""

    _, _, state = init_workspace(
        workspace,
        pack,
        workflow,
        analysis_id,
        _resolve_user_prompt(user_prompt, user_prompt_file),
    )
    console.print(f"Initialized {state.analysis_id} at {workspace}")


@app.command("scaffold-workspace")
def scaffold_workspace_command(
    workspace: Path = typer.Argument(..., help="Workspace directory where the draft pack will live."),
    analysis_id: str = typer.Argument(..., help="Stable analysis identifier to record in workspace state."),
    user_prompt: str | None = typer.Option(None, "--user-prompt", help="Inline prompt text for the analysis."),
    user_prompt_file: Path | None = typer.Option(
        None,
        "--user-prompt-file",
        help="Path to a file containing the original user prompt.",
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

    workspace_path, pack_root = scaffold_workspace(
        workspace,
        analysis_id=analysis_id,
        user_prompt=_resolve_user_prompt(user_prompt, user_prompt_file),
        workflow_name=workflow_name,
        pack_name=pack_name,
        phase_id=phase_id,
        phase_name=phase_name,
    )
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
) -> None:
    """Append a dummy phase to the editable draft workflow."""

    phase_dir = add_phase_to_workflow(
        workspace,
        phase_id,
        phase_name=phase_name,
        pack_root=pack,
        workflow=workflow,
    )
    console.print(f"Added phase scaffold: {phase_dir}")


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
        help="Command template used by the mock worker backend instead of the built-in mock.",
    ),
) -> None:
    """Run one phase using the pack linked to the workspace."""

    state = run_one_phase(workspace, phase_id, workflow=workflow, backend=_backend(command_template))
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
        help="Command template used by the mock worker backend instead of the built-in mock.",
    ),
) -> None:
    """Run every remaining phase in the linked workspace pack."""

    state = run_all(workspace, workflow=workflow, backend=_backend(command_template))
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
        help="Command template used by the mock worker backend instead of the built-in mock.",
    ),
) -> None:
    """Resume execution from the current phase recorded in workspace state."""

    state = run_all(workspace, workflow=workflow, backend=_backend(command_template))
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
