# template-mcp-server

The Valxel template for an **MCP server**: it exposes a product's capabilities as tools that the
product's agents (and other MCP clients) can use, over Streamable HTTP at `/mcp`.

The example server is a care-team service: `find_patient`, `list_open_tasks`, `create_task`,
`complete_task`. Replace the store and the tools with your own and keep the conventions; the
Valxel agent template depends on them.

## Conventions every tool follows

| Convention | Why | Where |
| --- | --- | --- |
| **Annotated.** `readOnlyHint` on reads; `destructiveHint` and `idempotentHint` on writes | Agents run read-only tools at once and ask a person before anything else. An unannotated tool counts as a write. | `server.py` |
| **Permitted.** `access.yaml` names each tool's permission (`care.read`, `care.write`), held as this server's client role in the caller's token; a tool missing from it is refused | A reviewer can read; only people allowed to change data can write; a permission held for another API opens nothing here. | `access.py`, `security.py` |
| **Idempotent writes.** Writes take `idempotency_key`; the same key and input return the first result; the same key with different input is refused | Agents and networks retry. A retry must never create a second task. Keys are per caller. | `store.py` |
| **Typed, minimal results.** Pydantic output models (structured output) with ids and what the next step needs | PHI minimization: `find_patient` returns the id and a display name, never the MRN or phone. | `server.py` |
| **Validated input.** Lengths, patterns and enums in the signature | The model sees the constraints in the schema; bad input is refused before your code runs. | `server.py` |
| **Helpful errors.** Errors say what to do next and never echo PHI | The model can correct itself ("Use find_patient to get a patient id"). | `server.py` |
| **Audited.** One audit record per call (CloudEvents, `valxel.audit.v1`) on the product's Kafka audit topic: caller, client, tool, record ids from the arguments and the result, outcome, trace id. If the record can't be published the call returns no data | Who saw and changed which records, without argument values that may hold PHI. The platform's audit sink keeps the topic in an append-only, hash-chained table and archives it to object storage. | `security.py`, `valxel.audit` |
| **Traced.** OpenTelemetry: each request joins the caller's trace (`traceparent`); logs are JSON with `trace.id` | One request can be followed from the web app through agents to this server. | `valxel.telemetry` |
| **Usage.** Every tool call is counted by tool, OAuth client, calling app and outcome: a JSON log line (`mcp.calls`), span attributes, and `mcp_tool_calls_total` / `mcp_tool_call_duration_seconds` on `/metrics`. Clients connecting are logged with their name, version and protocol version (`mcp.clients`). No person, arguments or results | Which clients call this server, which tools they use, how fast and how often they fail, and which client versions are still connecting: for operations and product decisions, kept apart from the audit trail and its stricter access. | `usage.py` |
| **Rate-limited.** A token bucket per caller | One runaway agent can't starve the others. | `security.py` |
| **Measured.** When the HLD names this server as the one that records a feature's goal event, the tool calls `events.record("record_summarized")` (categories as keyword arguments; anything that names or identifies a person raises) | The SDLC tool counts the `valxel.events` line in staging to prove every event fires before G6, and compares users with a feature on against off from `"events"` on each side of `valxel.flag_cohorts`. The counter `valxel_events_total` is on `/metrics` too. | `valxel.events`, `valxel.cohorts` |
| **Flagged.** A feature's new behavior checks its flag with `flags.enabled("<key>")`; a new tool answers that it isn't available while the flag is off | The SDLC tool creates each feature's flag, off in production until release; on-call can turn it off. | `flags.py` |

## Auth

The server is an OAuth 2.0 resource server (MCP authorization spec):

- Tokens are JWTs from the product's IdP, checked for signature (JWKS), issuer, expiry and
  audience = this server's client in the realm (`MCP_AUDIENCE`, access.yaml's audience), or its URL
  (`MCP_RESOURCE_URL`, RFC 8707) when that isn't set. Tokens for another resource are refused.
- Calls without a token get 401 with a pointer to `/.well-known/oauth-protected-resource/mcp`,
  so MCP clients can discover the IdP.
- Each tool needs the permission `access.yaml` names for it, from the token's client roles for this
  server (`resource_access.<audience>.roles`), as the product's design approved it:

  ```yaml
  audience: emr-care
  endpoints:
    TOOL find_patient: care.read
    TOOL create_task: care.write
  calls: []
  ```

  A tool missing from the file is refused for everyone; a test fails when the file and the tools
  differ. The server won't start without the file, or with another audience than `MCP_AUDIENCE`.
- Agents exchange a person’s token per tool. People's apps use authorization code with PKCE.

## Ports

The API is on 8080, with `/healthz` and `/readyz` for Kubernetes' probes. `/metrics` is on the
management port, `MANAGEMENT_PORT` (8081), as Spring's actuator is in the Java templates. The
platform's metrics collector scrapes it there, and the product's mesh lets the collector reach that
port and no other. The API port serves no metrics.

## Run it

```
uv sync
uv run pytest                        # starts the server on a free port and calls it over HTTP
uv run ruff check . && uv run ruff format --check . && uv run mypy
MCP_OIDC_ISSUER=... MCP_OIDC_JWKS_URL=... MCP_RESOURCE_URL=http://localhost:8080/mcp uv run mcp-server
```

| Variable | Default | |
| --- | --- | --- |
| `MCP_NAME` | `care` | Server name; agents see tools as `<name>__<tool>` |
| `MCP_RESOURCE_URL` | `http://localhost:8080/mcp` | This server's public URL, the token audience |
| `MCP_OIDC_ISSUER`, `MCP_OIDC_JWKS_URL` | | Required |
| `MCP_AUDIENCE` | | This server's client in the product's realm, = access.yaml's audience (e.g. `emr-care`). Empty: `MCP_RESOURCE_URL` |
| `MCP_ACCESS_FILE` | `access.yaml` | Who may call each tool |
| `MCP_READ_SCOPE`, `MCP_WRITE_SCOPE` | `care:read`, `care:write` | What an assistant asks for when it connects; the tools' permissions are access.yaml's |
| `MCP_TENANT_CLAIM` | `organization` | The token claim naming the caller's tenants. Every tool sees only those tenants' records (another tenant's record reads as not found), and a token without the claim sees nothing. Empty for a single-tenant product. The deployed smoke check's identity needs an organization too |
| `MCP_RATE_PER_MINUTE`, `MCP_RATE_BURST` | `120`, `30` | Per caller: one bucket shared by every replica when `MCP_RATE_LIMIT_URL` is set, else per replica |
| `MCP_RATE_LIMIT_URL` | | The product's Valkey (`redis-crossplane` resource): `rediss://:<password>@<host>:<port>`, from a secret. Required to be `rediss://` outside `local` and `ci`. If it can't be reached, each replica limits on its own until it can |
| `MCP_ALLOWED_HOSTS` | `[]` | Host headers to accept (DNS rebinding protection); set in production |
| `MCP_FLAGS_URL` | | The product's Flipt, read through OpenFeature (OFREP); unset, every feature flag reads as off |
| `MCP_FLAGS_ENVIRONMENT`, `MCP_FLAGS_NAMESPACE` | | Flipt environment (e.g. `production`) and the product's namespace (e.g. `emr`) |
| `MCP_FLAGS_TOKEN` | | A Flipt client token, if the product's Flipt requires one |
| `MCP_FLAGS_TIMEOUT_S`, `MCP_FLAGS_CACHE_S` | `0.25`, `30` | A flag call waits at most this long; each answer (per flag, caller and attributes) is reused this long |
| `MCP_PRODUCT`, `MCP_ENVIRONMENT`, `MCP_DATA_CLASS` | | Stamped on every audit record (`data_class`: `general`, `phi` or `payments`) |
| `MCP_AUDIT_SINK` | `log` | `kafka` in deployed environments; `log` writes JSON lines locally |
| `MCP_AUDIT_KAFKA_BOOTSTRAP`, `MCP_AUDIT_TOPIC` | `audit.v1` | The product's Kafka and its audit topic |
| `MCP_AUDIT_KAFKA_CONFIG` | `{}` | JSON of extra client settings, e.g. `{"security.protocol": "SASL_SSL", "sasl.mechanism": "SCRAM-SHA-512", ...}`. PHI and payments products must use `SSL` or `SASL_SSL`, or the server refuses to start |
| `MCP_AUDIT_REQUIRED` | `true` | A call whose audit record isn't acknowledged by Kafka fails |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES` | | Standard OpenTelemetry settings; point the endpoint at the data plane's collector |

The server is stateless (`stateless_http`), so any replica can serve any request. Keep it that
way: put state in the store, not in sessions.

## Who calls this server

`usage.py` records every tool call with two names for the caller, neither of them a person:

| Name | From | Example |
| --- | --- | --- |
| `client` | The OAuth client the token was issued to (`azp` or `client_id`) | `care-desk`, `claude-ai` |
| `app` | The software, as it names itself: `_meta["io.modelcontextprotocol/clientInfo"]` on every request (protocol 2026-07-28 on), an older client's `initialize`, or else its User-Agent | `claude-code`, `cursor` |

Per call there is one log line, for example:

```json
{"message": "tools/call create_task", "mcp.tool": "create_task", "mcp.client.id": "care-desk",
 "mcp.client.app": "claude-code", "mcp.client.version": "2.1.4", "event.outcome": "success",
 "event.duration_ms": 41.7, "trace.id": "..."}
```

The span carries `gen_ai.tool.name`, `mcp.client.id` and `mcp.client.app`, and `/metrics` (scraped
inside the cluster; the gateway routes only `/mcp` outside) has:

```
mcp_tool_calls_total{tool, client, app, outcome}          # outcome: success, denied, failure
mcp_tool_call_duration_seconds{tool, client, app}         # histogram
```

so "which clients call which tools, and how often do they fail?" is one PromQL query:
`sum by (client, app, tool, outcome) (increase(mcp_tool_calls_total[1d]))`. Each
`server/discover` or `initialize` is logged on `mcp.clients` with the client's name, version and
protocol version, which shows who still connects with an old client. At most 100 OAuth clients and
50 apps are named in the metrics; later ones count as `other`. Who did what to which records stays
in the audit trail, which names the person (`sub`) and is read under stricter rules.

## Errors and traces

Every response carries a W3C `traceresponse` header with its trace id (`errors.py`), which the web
and mobile apps put on the errors they report, so the SDLC tool sees a failure people hit and an
error here as one incident. With `SENTRY_DSN` set, unhandled exceptions and `ERROR` logs go to
Sentry, grouped into issues, with the exception type, stack, endpoint path, a `trace_id` tag and a
`component` tag (`component.py`, which the SDLC tool sets to the component's name when it creates a
repo from this template, via `.valxel/identity`)
only: never exception messages, formatted messages, local variables, queries, headers, bodies,
users or breadcrumbs. Also `ENVIRONMENT` and `SENTRY_RELEASE`. Unset, Sentry is off; logs, traces
and metrics stay in OpenChoreo. For PHI products use a Sentry plan under a BAA, or self-hosted Sentry.

## Delivery

CI (`ci.yml`) runs `unit` (lint, format, types, tests with coverage), dependency review and an
image build; CodeQL comes from the repo's default setup. These are the required checks the
Valxel SDLC sets on repos with the `mcp-server` role. After each deployment the SDLC sends
`valxel-deployed`, which runs `post-deploy.yml` (`deployed/smoke.py`) against the new release.

[![M8ven Score](https://m8ven.ai/badge/mcp/valxel-platform-template-mcp-server-14a98a?v=3128e991519e9f83b743ab7fb727b7ef)](https://m8ven.ai/mcp/valxel-platform-template-mcp-server-14a98a?s=readme)

## Performance tests

When the Valxel SDLC labels a pull request `valxel:perf-smoke` (a tool, the store, security or the
runtime changes; or the reviewer saw a performance risk), `perf.yml` loads the tools in-process
with `perf/smoke.py` on main's code and the PR's, on one runner, and `perf/compare.py` posts
`perf-smoke / report`: failed when the PR is more than 20% slower than main at the 95th or 99th
percentile, its error rate rises, or it misses the budget (500 ms, 1 s, under 1% errors). Replace
`CALLS` in `perf/smoke.py` with your tools' most common calls. An MCP server has no staging load
test (it needs delegated tokens); production timings and the rollout's comparison watch it.

## Delegated decisions and downstream grants

The generated MCP_POLICY_RESOURCES maps protected tool names to Keycloak resource names.
For example, {"lookup":"loans"} asks for the decision on loans#loan.read when access.yaml
requires loan.read. Provision that exact resource and scope first. Tools without additional
policies still require their usual permission. Configure MCP_DOWNSTREAM with the exact G4
binding, e.g. {"lookup":{"audience":"loan-api","permission":"loan.read"}}, allow that
audience in calls, and mount MCP_EXCHANGE_SECRET from the service secret store. Never supply
these settings through model arguments. The generated adapter calls
decisions.downstream_token("loan-api") only within the guarded tool and sends it only to
the corresponding fixed API. The receiving service validates the grant and record-level
rules. The original client remains in the MCP audit record. Use the same trace across services.

## Proposal-only tools (S19)

Use Proposals.save only after checking the proposal grant. The server constructs the immutable
instruction, subject, tenant, agent, versions, expiry and second-person requirement. The app
reads the stored terms and submits only the decision to the owning service with its own verified
credential. Never register show/decide as agent tools. Owner.permitted must check current grants,
approver relationship, trusted application and fresh sign-in. Owner.transition must serialize
the decision with business state, execution and audit. Implement it in the product's durable
transaction or event owner. Do not deploy the in-memory test fixture. Until a product supplies
this adapter and authenticated app routes, there is no generic approval endpoint.
