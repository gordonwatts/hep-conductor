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

uv run hep-conductor init `
  $workspace `
  ..\hep-packs\packs\iris-hep-analysis `
  hello-001 `
  --user-prompt "Hello world: sketch a tiny HEP analysis workflow."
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
  --user-prompt "Hello world with a command backend."

uv run hep-conductor run-phase `
  $workspace `
  ..\hep-packs\packs\iris-hep-analysis `
  strategy `
  --command-template "python $writer {expected_outputs}"
```

That command-template backend is the first real backend seam: later Codex,
Claude Code, or another local agent CLI can be wired in by providing a command
that consumes `{prompt_path}` and writes the declared `{expected_outputs}`.
