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
