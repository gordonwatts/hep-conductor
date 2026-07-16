# hep-conductor

`hep-conductor` is a deterministic orchestration engine for agent-driven HEP
analysis workflows. It loads workflow packs, compiles phase modules, assembles
auditable prompts, invokes worker backends, validates artifacts, records
append-only provenance events, and persists resumable workflow state.

The v1 implementation intentionally keeps scientific judgement out of the
engine. Physics methodology, role instructions, technology choices, schemas,
and review policy live in workflow packs such as `hep-packs`.

## Development

```powershell
uv sync --dev
uv run pytest
uv run hep-conductor validate-pack path\to\pack
```

## First Run: Hello World

These commands assume this repository sits next to `hep-packs`:

```text
agent-driven-analysis/
  hep-conductor/
  hep-packs/
```

From `hep-conductor`, install the package and test dependencies:

```powershell
uv sync --dev
```

Validate the example workflow pack:

```powershell
uv run hep-conductor validate-pack ..\hep-packs\packs\iris-hep-analysis
```

Create a disposable analysis workspace:

```powershell
$workspace = "$env:TEMP\hep-conductor-hello"
if (Test-Path $workspace) { Remove-Item -Recurse -Force $workspace }

$prompt = "$env:TEMP\hep-conductor-hello-prompt.md"
@'
# Hello World

Sketch a tiny HEP analysis workflow.
'@ | Set-Content -Encoding UTF8 $prompt

uv run hep-conductor init `
  $workspace `
  ..\hep-packs\packs\iris-hep-analysis `
  hello-001 `
  --prompt $prompt
```

Run the first phase with the configured worker backend. Scaffolded and example
packs default to the mock backend:

```powershell
uv run hep-conductor run-phase `
  $workspace `
  strategy
```

The mock backend does not call a real LLM. It writes placeholder output so you
can inspect the orchestration path end to end. Backend choice lives on each
phase worker, so different phases can use different runtimes while reusing the
same role prompt:

```yaml
workers:
  - role: executor
    backend: mock
```

Useful files to inspect:

```powershell
Get-Content "$workspace\inputs\prompt.md"
Get-ChildItem "$workspace\inputs" -Recurse
Get-Content "$workspace\prompts\strategy_executor_001.md"
Get-Content "$workspace\outputs\phase1_strategy\STRATEGY.md"
Get-Content "$workspace\.hep-conductor\workflow_state.json"
Get-Content "$workspace\.hep-conductor\events.jsonl"
```

Check status and artifacts:

```powershell
uv run hep-conductor status $workspace
uv run hep-conductor list-artifacts $workspace
```

To try the generic command-template backend from phase configuration, set the
worker backend and command template in `phase.yaml`. The command should consume
the assembled prompt path and write the expected output paths:

```yaml
workers:
  - role: executor
    backend: command_template
    command_template: "python worker.py {expected_outputs}"
```

For an ad hoc run, `--command-template` still overrides the configured worker
backend. This example uses Python as the worker command:

```powershell
$writer = "$env:TEMP\hep-conductor-write-output.py"
@'
import pathlib
import sys

for output in sys.argv[1:]:
    pathlib.Path(output).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(output).write_text("hello from command-template backend\n")
'@ | Set-Content -Encoding UTF8 $writer

$workspace = "$env:TEMP\hep-conductor-command-hello"
if (Test-Path $workspace) { Remove-Item -Recurse -Force $workspace }

uv run hep-conductor init `
  $workspace `
  ..\hep-packs\packs\iris-hep-analysis `
  hello-command-001 `
  --prompt $prompt

uv run hep-conductor run-phase `
  $workspace `
  strategy `
  --command-template "python $writer {expected_outputs}"
```

Define reusable container environments in `pack.yaml`. They centralize provider
setup, image tags, managed runtime state, optional mounts, and build-on-first-use:

```yaml
worker_environments:
  codex:
    provider: codex
    image: hep-conductor-worker:codex-local
    auto_build: true
    managed_state_path: /root/.codex
    managed_state_env: CODEX_HOME
```

Create that starter entry in an editable workspace pack with:

```powershell
uv run hep-conductor add-worker-environment $workspace codex --provider codex
```

It creates `hep-conductor-worker:codex-local`, uses the conductor's bundled
worker image context, enables build-on-first-use, and stores Codex state in a
workspace-specific Docker volume. Run `codex login` from
`worker-shell` once to authenticate that managed runtime. Personal Codex
configuration, credentials, MCP servers, and SQLite state are not mounted.
For a custom provider, add its credential mount or environment passthrough
explicitly.

Reference that environment from any phase worker. If `backend` is omitted, a
worker with `worker_environment` becomes a container worker automatically:

```yaml
workers:
  - role: executor
    worker_environment: codex
    provider_profile: strategy
```

Profiles support phase-specific tools such as MCP servers. Declare the profile
files on the environment, then select one from the phase worker:

```yaml
worker_environments:
  codex:
    provider: codex
    managed_state_path: /root/.codex
    managed_state_env: CODEX_HOME
    profiles:
      strategy: provider-config/codex/strategy.config.toml
```

Codex copies the selected profile into its managed state volume and invokes it
with Codex's profile support. This lets phase profiles provide different MCP
servers and tool policy without changing personal Codex configuration.

Build a named environment ahead of a run:

```powershell
uv run hep-conductor build-worker-image --workspace $workspace --worker-environment codex
```

`auto_build: true` is also supported. The conductor first checks whether the
configured image tag exists locally; it builds only when the image is absent,
so later workers using the same image do not rebuild it.

Container workers run a selected provider CLI inside Docker. The image uses
Pixi for the runtime environment and installs the `codex`, `claude`, and
`copilot` CLIs. Credentials are never baked into the image. The validated
Codex environment uses an isolated workspace Docker volume and an explicit
interactive login; custom providers can use runtime environment passthrough or
mounts when appropriate:

```yaml
workers:
  - role: executor
    backend: container
    worker_environment: codex
```

The built-in provider names dispatch to `codex`, `claude` for `claude_code`,
and `copilot` for `copilot`. Custom provider names are treated as executable
commands inside the container. With no `provider_args`, the worker entrypoint
uses each built-in CLI's non-interactive prompt mode. Set `provider_args` only
when the provider needs a custom full command-line invocation. Codex runs with
workspace-write sandboxing, no approval prompts, and no user/project rules so
normal phase execution does not stop for an interactive trust decision.

Use `worker-shell` to debug the exact container configuration a phase will use.
It applies the selected worker's image, workspace mount, `mounts`, environment,
environment passthrough, Docker arguments, and optional automatic image build,
then opens the same managed runtime used by phase execution without a timeout:

```powershell
uv run hep-conductor worker-shell $workspace strategy --role executor
```

For a Codex environment, use the shell once to run `codex login`; this stores
authentication only in the workspace-specific Docker volume. Then use
`codex mcp list` to inspect the selected configuration. `${NAME}` in a custom
mount source expands the host environment variable `NAME`; a missing variable
is reported before Docker is started.

Claude Code and Copilot provider adapters are planned, but their managed login,
profile, and non-interactive behavior is not implemented yet. Track progress in
GitHub issues #1 and #2.

Use the default mock worker when adding a draft phase, or opt into a named
container environment:

```powershell
uv run hep-conductor add-phase $workspace execution --worker-environment codex
```

## Drafting a New Workflow

Use `scaffold-workspace` when you want to start a new workflow from scratch.
It creates an editable draft workflow pack inside the workspace under
`workflow_source/`, initializes the analysis workspace, and creates one dummy
phase. The `--prompt` value can be inline text, a text file, or a directory
whose root contains `prompt.md`; all forms become the workspace's canonical
`inputs/` bundle. If omitted, scaffolding creates an editable starter
`inputs/prompt.md` so you can fill in the prompt and add files directly before
running the phase.

```powershell
$workspace = "$env:TEMP\hep-conductor-draft"
if (Test-Path $workspace) { Remove-Item -Recurse -Force $workspace }

$prompt = "$env:TEMP\hep-conductor-draft-prompt.md"
@'
# Draft Workflow

Draft a new workflow.
'@ | Set-Content -Encoding UTF8 $prompt

uv run hep-conductor scaffold-workspace `
  $workspace `
  draft-001 `
  --prompt $prompt `
  --phase-id first_phase `
  --phase-name "First Phase"
```

For additional PDFs, text files, images, or nested inputs, pass a directory
containing `prompt.md` at its root:

```text
user-inputs/
  prompt.md
  reference.pdf
  notes.txt
  figures/result.png
```

```powershell
uv run hep-conductor scaffold-workspace $workspace draft-002 --prompt .\user-inputs
```

The resulting workspace stores the complete bundle under `$workspace\inputs\`.
Container workers see it at `/workspace/inputs` as a read-only mount, while
their declared outputs remain writable.

The editable source files are created under:

```text
$workspace\workflow_source\
```

Run the dummy phase with the mock backend:

```powershell
uv run hep-conductor run-phase `
  $workspace `
  first_phase
```

Add another dummy phase to the end of the draft workflow:

```powershell
uv run hep-conductor add-phase `
  $workspace `
  second_phase `
  --phase-name "Second Phase"
```

The new phase appears under:

```text
$workspace\workflow_source\phases\second_phase\
```

The workflow file is updated so `second_phase` runs after `first_phase`. Normal
`run` and `resume` commands skip phases already recorded in
`completed_phases`, so you can work one phase at a time and then append the
next.
