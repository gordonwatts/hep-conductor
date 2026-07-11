# AGENTS.md

Guidance for future agents working in `hep-conductor`.

## Repository Purpose

`hep-conductor` is the deterministic orchestration engine for agent-driven HEP
analysis workflows. It should load workflow packs, compile phase modules,
assemble prompts, invoke worker backends, validate artifacts, enforce checks and
gates, persist resumable state, and record provenance.

Keep scientific judgement out of this repo. Physics-specific prompts, roles,
methodology, technology policies, schemas, and conventions belong in workflow
packs such as the sibling `hep-packs` repository.

## Architectural Boundaries

- The conductor owns workflow execution semantics, state persistence, backend
  interfaces, checks, gates, logging, and provenance events.
- Workflow packs own phase prompts, role prompts, policies, schemas,
  conventions, and workflow composition data.
- Do not hard-code JFC or HEP-specific prompts into conductor code.
- Do not make lifecycle names imply prompt paths. Phase prompts are resolved
  from `phase.yaml`; lifecycle behavior is conductor-owned.
- Runtime trace output should use Python's built-in `logging`.
- Durable scientific provenance should use explicit append-only JSONL events,
  not incidental log lines.

## Current Implementation Shape

Important modules:

- `src/hep_conductor/models.py`: Pydantic contracts for packs, phases, workers,
  state, artifacts, checks, reviews, and provenance events.
- `src/hep_conductor/loader.py`: local workflow-pack loading.
- `src/hep_conductor/compiler.py`: resolves workflows into ordered executable
  phase plans and validates basic artifact compatibility.
- `src/hep_conductor/workspace.py`: workspace creation, pack snapshotting, and
  state persistence.
- `src/hep_conductor/prompt.py`: prompt assembly from role prompt, phase prompt,
  user prompt, technology policy, and runtime context.
- `src/hep_conductor/backend/`: backend factory plus mock, command-template,
  and Docker container worker implementations.
- `src/hep_conductor/checks.py`: deterministic checks.
- `src/hep_conductor/engine.py`: current linear runner.
- `src/hep_conductor/cli.py`: thin Typer CLI over library APIs.

The current runner is a simple persisted phase cursor, not yet the full
retry/regression state machine. If implementing retries, backtracking, fixer
loops, or human approval flows, follow the top-level workspace design note:
`2026-07-07 - State Machine Lifecycle Plan.md`.

## Container Workers

- Backend selection is phase-specific. A worker can use `mock`,
  `command_template`, or `container`; bare role entries remain mock workers for
  backward compatibility.
- `pack.yaml` owns named `worker_environments`. A phase worker selects one with
  `worker_environment`; the environment owns provider, image, mounts,
  environment variables, and build configuration.
- Managed provider state is provider-neutral: set `managed_state_path` and
  `managed_state_env` on an environment. The conductor creates a Docker named
  volume per analysis ID and worker environment, rather than mounting a user's
  personal provider home.
- For Codex, use `worker-shell` and run `codex login` once. Authentication,
  trust state, sessions, and SQLite databases then remain in the workspace
  volume. Never add a mount of a user's `~/.codex` to a generated environment.
- Pack-managed provider profiles support phase-specific MCP/tool setup. Declare
  profile files under `worker_environments.<name>.profiles`, then select one on
  a worker with `provider_profile`. The compiler validates and resolves the
  file before the container runs.
- Keep provider-specific CLI flags and configuration semantics in
  `docker/worker/worker-entrypoint.sh`; keep volume lifecycle, mounts, prompt
  paths, transcripts, and artifacts provider-neutral in Python.
- Codex is the validated adapter. Claude Code and Copilot support are tracked
  in GitHub issues #1 and #2; do not imply they have the same managed-login or
  profile behavior until their adapters are implemented and tested.

## Development Commands

Use `uv`.

```powershell
uv sync --dev
uv run pytest
uv run ruff check .
uv run mypy src tests
```

Validate the sibling pack:

```powershell
uv run hep-conductor validate-pack ..\hep-packs\packs\iris-hep-analysis
```

Run the README smoke path after changing CLI, workspace, backend, prompt, or
engine behavior.

For container runtime changes, also build the bundled image and use a harmless
Docker probe or `worker-shell`; do not send a real workspace prompt to an
external provider merely to test command construction.

## Testing Expectations

For conductor code changes:

- Add or update tests in `tests/`.
- Prefer small generated fake packs in tests for conductor behavior.
- Keep tests independent of network access.
- Use the sibling `hep-packs` pack for integration validation, not unit tests
  that should isolate conductor behavior.
- Verify state persistence, event JSONL, prompt files, artifacts, and resume
  behavior when changing execution flow.

## Git Hygiene

- The repo is independent from `hep-packs`.
- Do not commit generated analysis workspaces, `.venv`, caches, or temporary
  smoke-test output.
- Keep changes scoped. If the sibling `hep-packs` repo also needs changes,
  make them there in a separate commit.
