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
  --user-prompt-file $prompt
```

Run the first phase with the built-in mock backend:

```powershell
uv run hep-conductor run-phase `
  $workspace `
  ..\hep-packs\packs\iris-hep-analysis `
  strategy
```

The mock backend does not call a real LLM. It writes placeholder output so you
can inspect the orchestration path end to end.

Useful files to inspect:

```powershell
Get-Content "$workspace\prompt.md"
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

To try the generic command-template backend, pass a command that writes the
expected output paths. This example uses Python as the worker command:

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
  --user-prompt-file $prompt

uv run hep-conductor run-phase `
  $workspace `
  ..\hep-packs\packs\iris-hep-analysis `
  strategy `
  --command-template "python $writer {expected_outputs}"
```

That command-template backend is the first real backend seam: later Codex,
Claude Code, or another local agent CLI can be wired in by providing a command
that consumes `{prompt_path}` and writes the declared `{expected_outputs}`.

## Drafting a New Workflow

Use `scaffold-workspace` when you want to start a new workflow from scratch.
It creates an editable draft workflow pack inside the workspace under
`workflow_source/`, initializes the analysis workspace, and creates one dummy
phase.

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
  --user-prompt-file $prompt `
  --phase-id first_phase `
  --phase-name "First Phase"
```

The editable source files are created under:

```text
$workspace\workflow_source\
```

Run the dummy phase with the mock backend:

```powershell
uv run hep-conductor run-phase `
  $workspace `
  "$workspace\workflow_source" `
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
