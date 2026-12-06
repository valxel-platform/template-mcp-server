"""T-173: a tool call joins its caller's trace. The MCP server is called with a W3C `traceparent`
(an agent's tool call); its span is in that trace, and the response names it (`traceresponse`), so
the agent's trace and this server's are one. Fails if create_app loses the tracing middleware."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from mcp_server import telemetry

from .conftest import Live

TRACE, PARENT = "4bf92f3577b34da6a3ce929d0e0e4736", "00f067aa0ba902b7"
CALLER = f"00-{TRACE}-{PARENT}-01"
SPANS = InMemorySpanExporter()
telemetry.setup("trace-test", exporter=SPANS)
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def post(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str]]:
    """A caller in another process. urllib, because this process's httpx is instrumented and would
    send a trace of its own in place of the caller's."""
    assert url.startswith("http://127.0.0.1:")
    sent = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers}
    req = urllib.request.Request(url, data=json.dumps(LIST).encode(), method="POST", headers=sent)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
            return r.status, {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}


def test_a_tool_call_is_a_span_in_the_callers_trace(live: Live) -> None:
    SPANS.clear()
    status, headers = post(live.url, {"Authorization": "Bearer reader", "traceparent": CALLER})
    assert status == 200
    _, trace_id, span_id, _ = headers["traceresponse"].split("-")
    assert trace_id == TRACE and span_id != PARENT
    joined = [
        s
        for s in SPANS.get_finished_spans()
        if s.kind.name == "SERVER" and s.parent is not None and f"{s.parent.span_id:016x}" == PARENT
    ]
    assert joined and all(f"{s.context.trace_id:032x}" == TRACE for s in joined)


def test_a_refused_call_is_in_the_callers_trace_too(live: Live) -> None:
    status, headers = post(live.url, {"traceparent": CALLER})
    assert status == 401 and headers["traceresponse"].split("-")[1] == TRACE


def test_without_a_traceparent_the_call_starts_a_trace_of_its_own(live: Live) -> None:
    _, headers = post(live.url, {"Authorization": "Bearer reader"})
    assert headers["traceresponse"].split("-")[1] not in (TRACE, "0" * 32)
