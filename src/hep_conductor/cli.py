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
from .workspace import AnalysisWorkspace, init_workspace

app = typer.Typer(no_args_is_help=True)
console = Console()


def _backend(command_template: str | None) -> CommandTemplateBackend | MockBackend:
    return CommandTemplateBackend(command_template) if command_template else MockBackend()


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
    user_prompt: str = typer.Option(..., "--user-prompt"),
    workflow: str | None = None,
) -> None:
    _, _, state = init_workspace(workspace, pack, workflow, analysis_id, user_prompt)
    console.print(f"Initialized {state.analysis_id} at {workspace}")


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
