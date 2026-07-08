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
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO)


@app.command("validate-pack")
def validate_pack(pack: Path) -> None:
    compiled = compile_workflow(pack)
    console.print(f"Valid pack: {compiled.pack.name} {compiled.pack.version}")


@app.command("validate-workflow")
def validate_workflow(pack: Path, workflow: str | None = None) -> None:
    compiled = compile_workflow(pack, workflow)
    console.print(f"Valid workflow: {compiled.workflow.workflow.name} ({len(compiled.phases)} phases)")


@app.command()
def init(
    workspace: Path,
    pack: Path,
    analysis_id: str,
    user_prompt: str | None = typer.Option(None, "--user-prompt"),
    user_prompt_file: Path | None = typer.Option(None, "--user-prompt-file"),
    workflow: str | None = None,
) -> None:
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
    workspace: Path,
    analysis_id: str,
    user_prompt: str | None = typer.Option(None, "--user-prompt"),
    user_prompt_file: Path | None = typer.Option(None, "--user-prompt-file"),
    workflow_name: str = typer.Option("draft_workflow", "--workflow-name"),
    pack_name: str = typer.Option("draft-pack", "--pack-name"),
    phase_id: str = typer.Option("draft_phase", "--phase-id"),
    phase_name: str | None = typer.Option(None, "--phase-name"),
) -> None:
    """Create a draft workflow workspace with one dummy phase."""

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
    console.print(f"Run with: hep-conductor run-phase {workspace_path} {pack_root} {phase_id}")


@app.command("add-phase")
def add_phase(
    workspace: Path,
    phase_id: str,
    phase_name: str | None = typer.Option(None, "--phase-name"),
    pack: Path | None = typer.Option(None, "--pack"),
    workflow: str | None = typer.Option(None, "--workflow"),
) -> None:
    """Append a dummy phase to the end of the current draft workflow."""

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
    workspace: Path,
    pack: Path,
    phase_id: str,
    workflow: str | None = None,
    command_template: str | None = typer.Option(None, "--command-template"),
) -> None:
    state = run_one_phase(workspace, pack, phase_id, workflow=workflow, backend=_backend(command_template))
    console.print(f"Completed phases: {', '.join(state.completed_phases)}")


@app.command("run")
def run(
    workspace: Path,
    pack: Path,
    workflow: str | None = None,
    command_template: str | None = typer.Option(None, "--command-template"),
) -> None:
    state = run_all(workspace, pack, workflow=workflow, backend=_backend(command_template))
    console.print(f"Completed phases: {', '.join(state.completed_phases)}")


@app.command()
def resume(
    workspace: Path,
    pack: Path,
    workflow: str | None = None,
    command_template: str | None = typer.Option(None, "--command-template"),
) -> None:
    state = run_all(workspace, pack, workflow=workflow, backend=_backend(command_template))
    console.print(f"Current phase: {state.current_phase}")


@app.command()
def status(workspace: Path) -> None:
    state = AnalysisWorkspace(workspace).load_state()
    console.print_json(state.model_dump_json(indent=2))


@app.command()
def approve(workspace: Path, gate: str) -> None:
    analysis_workspace = AnalysisWorkspace(workspace)
    state = analysis_workspace.load_state()
    state.approvals[gate] = True
    analysis_workspace.save_state(state)
    analysis_workspace.recorder.record("human_approval_recorded", state.analysis_id, payload={"gate": gate})
    console.print(f"Approved gate: {gate}")


@app.command("list-artifacts")
def list_artifacts(workspace: Path) -> None:
    state = AnalysisWorkspace(workspace).load_state()
    console.print(json.dumps([artifact.model_dump(mode="json") for artifact in state.artifacts], indent=2))
