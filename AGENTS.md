# Working on this repo

Built from the Valxel template for an MCP server exposing the product's capabilities as tools. README.md explains the design; this file
is what to know before changing it.

## Commands

```bash
uv sync
uv run pytest                        # starts the server on a free port and calls it over HTTP
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

Run all of them before you call a change done.

## Where a change goes

| To change | Edit |
| --- | --- |
| The tools | `server.py` |
| Who may call each tool (approved at G4) | `access.yaml`, read by `access.py` |
| The data behind the tools | `store.py` (in memory in the template; replace `Store`) |
| Caller checks, rate limits, the audit trail | `security.py` |
| Configuration | `settings.py` (prefix `MCP_`; auth has no defaults) |

## Conventions

- New behavior goes behind the feature's flag: `flags.enabled("<key>", user=...)`.
- Record what the feature's goal counts with `events.record("<event>")` (from `valxel`): categories only, never a person.
- Audit records (`valxel.audit`) carry ids only; never field values.
- No PHI, tokens or message content in logs, spans, events or error reports.
- Every call needs the workload's identity and a person's token for this server (`require_caller`).
- A new tool gets an `access.yaml` entry and refusal tests: no token, another audience, a missing scope, another tenant's records.

## Don't edit

- `src/mcp_server/flags.py` and `src/mcp_server/errors.py`: the platform keeps them exact. Change them in valxel-platform/agentic-sdlc.
- The `valxel` library (audit, events, cohorts, telemetry): a dependency, pinned to one version per
  product in `pyproject.toml`. Change it in valxel-platform/valxel-py.
- `.github/workflows/security.yml`, `.github/scripts/`, `contracts/audit/`, `contracts/events/`:
  managed by the platform.
