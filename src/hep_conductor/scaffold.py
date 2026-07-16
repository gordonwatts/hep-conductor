"""Scaffold editable draft workflow packs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from textwrap import dedent

import yaml

from .workspace import init_workspace

PHASE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
WORKER_ENVIRONMENT_PATTERN = re.compile(r"^[a-z][a-z0-9_-]*$")
DEFAULT_INPUT_PROMPT = "# User Prompt\n\nDescribe the analysis task here.\n"
DEFAULT_PROVIDER_STATE: dict[str, tuple[str, str]] = {
    "codex": ("/root/.codex", "CODEX_HOME"),
}


class ScaffoldError(ValueError):
    """Raised when a draft workflow cannot be scaffolded."""


def validate_phase_id(phase_id: str) -> None:
    if not PHASE_ID_PATTERN.match(phase_id):
        raise ScaffoldError(
            "Phase IDs must start with a lowercase letter and contain only "
            "lowercase letters, digits, and underscores"
        )


def validate_worker_environment_name(name: str) -> None:
    if not WORKER_ENVIRONMENT_PATTERN.match(name):
        raise ScaffoldError(
            "Worker environment names must start with a lowercase letter and contain only "
            "lowercase letters, digits, underscores, and hyphens"
        )


def write_text(path: Path, text: str, *, overwrite: bool = False) -> None:
    if path.exists() and not overwrite:
        raise ScaffoldError(f"Refusing to overwrite existing file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(text).lstrip(), encoding="utf-8")


def default_source_pack_path(workspace: Path | str) -> Path:
    return Path(workspace).resolve() / "workflow_source"


def scaffold_phase(
    pack_root: Path,
    phase_id: str,
    *,
    name: str | None = None,
    worker_environment: str | None = None,
) -> None:
    validate_phase_id(phase_id)
    phase_name = name or phase_id.replace("_", " ").title()
    phase_dir = pack_root / "phases" / phase_id
    if phase_dir.exists():
        raise ScaffoldError(f"Phase already exists: {phase_id}")

    worker_config = (
        f"- role: executor\n          backend: container\n          worker_environment: {worker_environment}"
        if worker_environment
        else "- role: executor\n          backend: mock"
    )

    write_text(
        phase_dir / "phase.yaml",
        f"""
        # Phase module contract for `{phase_id}`.
        # This file is read by hep-conductor; it is not sent to the LLM verbatim.
        # The conductor uses it to find prompts, roles, artifacts, checks, and gates.

        id: {phase_id}
        name: {phase_name}

        # Human-facing summary of the phase. The conductor may show this in
        # status output or include it in future summaries, but v1 does not send
        # this field directly to the worker prompt.
        description: Draft placeholder phase. Replace this contract as the workflow evolves.

        # Phase-specific long-form prompt. This Markdown file is rendered with
        # variables such as {{{{ analysis_id }}}} and {{{{ user_prompt }}}}, then
        # assembled with the role prompt and runtime context before the worker
        # backend is invoked.
        prompt: prompt.md

        # Worker roles name prompt files from the pack-level `roles` mapping.
        # The default mock worker can be replaced with a named container environment.
        workers:
        {worker_config}

        # Variables and artifacts the conductor expects to have available before
        # running this phase. The original user prompt is stored in the analysis
        # workspace input bundle as `inputs/prompt.md`.
        requires:
          variables:
            - user_prompt

        # Artifacts the worker should create. The mock backend writes these
        # paths automatically; a real worker backend should write them itself.
        produces:
          artifacts:
            - name: {phase_id}_output
              type: draft_report
              path: outputs/{phase_id}/DUMMY.md
              required: true

        # Deterministic conductor checks run after the worker returns. These are
        # code-level checks, not LLM prompts.
        checks:
          - required_artifacts_exist
          - required_file_nonempty

        # Gates block phase completion. This draft has no gates yet; add review
        # or human-approval gates when the phase becomes real.
        gates: []
        """,
    )
    write_text(
        phase_dir / "prompt.md",
        f"""
        # {phase_name}

        ## What This File Is

        This is the phase-specific prompt for `{phase_id}`. `hep-conductor`
        renders this Markdown with runtime variables, then combines it with:

        - the worker role prompt from `roles/executor.md`,
        - the original user prompt stored in the workspace input bundle as
          `inputs/prompt.md`,
        - runtime context such as the analysis ID and expected output paths,
        - any technology policy selected by the workflow.

        That assembled prompt is written to the workspace under `prompts/` and
        handed to the configured worker backend.

        ## Draft Instructions

        Replace this with the actual task instructions, expected reasoning,
        artifact requirements, and review criteria for this phase.

        Analysis ID: `{{{{ analysis_id }}}}`

        Original user prompt:

        {{{{ user_prompt }}}}

        Produce `outputs/{phase_id}/DUMMY.md`.
        """,
    )
    write_text(
        phase_dir / "README.md",
        f"""
        # {phase_name}

        This directory is a draft phase module.

        Start here:

        - Edit `prompt.md` to describe what the LLM worker should do.
        - Edit `phase.yaml` to declare inputs, outputs, checks, gates, workers,
          and reviewers.
        - Replace `outputs/{phase_id}/DUMMY.md` with meaningful artifact names
          once the phase has a real contract.

        `phase.yaml` is conductor configuration. `prompt.md` is the long text
        that becomes part of the assembled worker prompt.
        """,
    )


def scaffold_draft_pack(
    pack_root: Path | str,
    *,
    workflow_name: str,
    pack_name: str,
    phase_id: str,
    phase_name: str | None = None,
) -> Path:
    root = Path(pack_root).resolve()
    if root.exists() and any(root.iterdir()):
        raise ScaffoldError(f"Pack directory is not empty: {root}")
    root.mkdir(parents=True, exist_ok=True)

    write_text(
        root / "pack.yaml",
        f"""
        # Workflow pack manifest.
        # hep-conductor reads this file to discover workflows, roles, policies,
        # and schemas. It is configuration, not LLM prompt text.

        name: {pack_name}
        version: 0.1.0

        # Human-facing summary for this pack. Useful in CLI output, docs, and
        # provenance. This is not sent to workers by default.
        description: Draft workflow pack scaffolded by hep-conductor.

        # Workflow files available in this pack. `default` is used when a CLI
        # command does not pass an explicit workflow path.
        workflows:
          default: workflows/{workflow_name}.yaml
          workflows:
            - workflows/{workflow_name}.yaml

        # Role names used by phase modules. Each role resolves to a Markdown
        # prompt that is assembled with the phase prompt before invoking a
        # worker or reviewer backend.
        roles:
          executor: roles/executor.md

        # Add policy and schema paths here as the draft workflow becomes real.
        policies: {{}}
        schemas: {{}}
        """,
    )
    write_text(
        root / "workflows" / f"{workflow_name}.yaml",
        f"""
        # Workflow composition file.
        # This orders reusable phase modules. It does not contain the phase
        # prompt text; each phase points to its own prompt in `phases/*/prompt.md`.

        workflow:
          name: {workflow_name}

          # Human-facing workflow summary for docs/provenance. v1 does not send
          # this field directly to the worker prompt.
          description: Draft workflow scaffolded by hep-conductor.
          pack: {pack_name}

          # Phases run in this order. `hep-conductor add-phase` appends another
          # `- use: phases/<phase_id>` entry here.
          phases:
            - use: phases/{phase_id}
        """,
    )
    write_text(
        root / "roles" / "executor.md",
        """
        # Executor

        ## What This File Is

        This is a role prompt. `hep-conductor` combines it with the selected
        phase prompt and runtime context before handing the assembled prompt to
        the worker backend.

        ## Draft Role

        You are the worker responsible for this draft phase. Follow the phase
        prompt, write the declared artifacts, and keep outputs inspectable.
        """,
    )
    scaffold_phase(root, phase_id, name=phase_name)
    return root


def scaffold_workspace(
    workspace: Path | str,
    *,
    analysis_id: str,
    prompt_source: str | Path | None = None,
    workflow_name: str = "draft_workflow",
    pack_name: str = "draft-pack",
    phase_id: str = "draft_phase",
    phase_name: str | None = None,
) -> tuple[Path, Path]:
    workspace_path = Path(workspace).resolve()
    pack_root = default_source_pack_path(workspace_path)
    scaffold_draft_pack(
        pack_root,
        workflow_name=workflow_name,
        pack_name=pack_name,
        phase_id=phase_id,
        phase_name=phase_name,
    )
    init_workspace(
        workspace_path,
        pack_root,
        f"workflows/{workflow_name}.yaml",
        analysis_id,
        prompt_source if prompt_source is not None else DEFAULT_INPUT_PROMPT,
    )
    return workspace_path, pack_root


def add_phase_to_workflow(
    workspace: Path | str,
    phase_id: str,
    *,
    phase_name: str | None = None,
    pack_root: Path | str | None = None,
    workflow: str | None = None,
    worker_environment: str | None = None,
) -> Path:
    workspace_path = Path(workspace).resolve()
    source_path_file = workspace_path / ".hep-conductor" / "source_pack_path.txt"
    root = Path(pack_root).resolve() if pack_root else default_source_pack_path(workspace_path)
    if pack_root is None and source_path_file.exists():
        root = Path(source_path_file.read_text(encoding="utf-8").strip()).resolve()
    if not root.exists():
        raise ScaffoldError(f"Pack root does not exist: {root}")

    if worker_environment is not None:
        manifest = yaml.safe_load((root / "pack.yaml").read_text(encoding="utf-8"))
        environments = manifest.get("worker_environments", {}) if isinstance(manifest, dict) else {}
        if not isinstance(environments, dict) or worker_environment not in environments:
            raise ScaffoldError(f"Unknown worker environment '{worker_environment}' in {root / 'pack.yaml'}")

    scaffold_phase(root, phase_id, name=phase_name, worker_environment=worker_environment)
    workflow_path = root / (workflow or _default_workflow(root))
    data = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("workflow"), dict):
        raise ScaffoldError(f"Invalid workflow file: {workflow_path}")
    phases = data["workflow"].setdefault("phases", [])
    if not isinstance(phases, list):
        raise ScaffoldError(f"Workflow phases must be a list: {workflow_path}")
    phases.append({"use": f"phases/{phase_id}"})
    _append_phase_reference(workflow_path, phase_id)
    return root / "phases" / phase_id


def add_worker_environment(
    workspace: Path | str,
    name: str,
    *,
    provider: str,
    image: str | None = None,
    build_context: str | None = None,
    auto_build: bool = True,
    pack_root: Path | str | None = None,
) -> Path:
    """Append a named container environment to an editable pack manifest."""

    validate_worker_environment_name(name)
    workspace_path = Path(workspace).resolve()
    source_path_file = workspace_path / ".hep-conductor" / "source_pack_path.txt"
    root = Path(pack_root).resolve() if pack_root else default_source_pack_path(workspace_path)
    if pack_root is None and source_path_file.exists():
        root = Path(source_path_file.read_text(encoding="utf-8").strip()).resolve()
    manifest_path = root / "pack.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ScaffoldError(f"Invalid pack manifest: {manifest_path}")
    environments = manifest.get("worker_environments", {})
    if not isinstance(environments, dict):
        raise ScaffoldError(f"worker_environments must be a mapping in {manifest_path}")
    if name in environments:
        raise ScaffoldError(f"Worker environment already exists: {name}")

    image_name = image or f"hep-conductor-worker:{name.replace('_', '-')}-local"
    entry_lines = [
        f"  {name}:",
        f"    provider: {json.dumps(provider)}",
        f"    image: {json.dumps(image_name)}",
    ]
    if build_context is not None:
        entry_lines.append(f"    build_context: {json.dumps(build_context)}")
    entry_lines.append(f"    auto_build: {str(auto_build).lower()}")
    default_state = DEFAULT_PROVIDER_STATE.get(provider)
    if default_state is not None:
        state_path, state_env = default_state
        entry_lines.extend(
            [
                f"    managed_state_path: {json.dumps(state_path)}",
                f"    managed_state_env: {json.dumps(state_env)}",
            ]
        )
    entry = "\n".join(entry_lines)
    text = manifest_path.read_text(encoding="utf-8")
    empty_block = re.compile(r"^worker_environments:\s*\{\}\s*$", re.MULTILINE)
    if empty_block.search(text):
        text = empty_block.sub(f"worker_environments:\n{entry}", text, count=1)
    elif re.search(r"^worker_environments:\s*$", text, re.MULTILINE):
        lines = text.splitlines(keepends=True)
        start = next(index for index, line in enumerate(lines) if line.strip() == "worker_environments:")
        end = start + 1
        while end < len(lines):
            line = lines[end]
            if line and not line[0].isspace() and line.strip() and not line.lstrip().startswith("#"):
                break
            end += 1
        lines.insert(end, f"{entry}\n")
        text = "".join(lines)
    else:
        text = text.rstrip() + f"\n\nworker_environments:\n{entry}\n"
    manifest_path.write_text(text, encoding="utf-8")
    return manifest_path


def _default_workflow(pack_root: Path) -> str:
    pack_path = pack_root / "pack.yaml"
    data = yaml.safe_load(pack_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ScaffoldError(f"Invalid pack manifest: {pack_path}")
    workflows = data.get("workflows")
    if not isinstance(workflows, dict) or not isinstance(workflows.get("default"), str):
        raise ScaffoldError(f"pack.yaml must define workflows.default: {pack_path}")
    default = workflows["default"]
    if not isinstance(default, str):
        raise ScaffoldError(f"pack.yaml workflows.default must be a string: {pack_path}")
    return default


def _append_phase_reference(workflow_path: Path, phase_id: str) -> None:
    text = workflow_path.read_text(encoding="utf-8")
    if "\n          phases:\n" not in text and "\n  phases:\n" not in text:
        raise ScaffoldError(f"Could not find a phases list in workflow file: {workflow_path}")
    if f"- use: phases/{phase_id}" in text:
        raise ScaffoldError(f"Workflow already references phase: {phase_id}")
    with workflow_path.open("a", encoding="utf-8") as stream:
        stream.write(f"    - use: phases/{phase_id}\n")
