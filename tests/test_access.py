"""access.yaml (access.py, fix 13): read strictly, it lists exactly the server's tools, a tool missing
from it is refused for everyone, and permissions are this server's client roles only."""

from __future__ import annotations

import anyio
import pytest

from mcp_server.access import AccessFile, permissions
from mcp_server.server import build_server
from mcp_server.settings import Settings

from .conftest import AUDIENCE, FakeVerifier


def test_the_file_lists_exactly_the_servers_tools() -> None:
    server = build_server(Settings(oidc_issuer="https://id.example"), verifier=FakeVerifier())
    tools = {t.name for t in anyio.run(server.list_tools)}
    listed = set(AccessFile.read("access.yaml").tools)
    assert tools - listed == set(), "tools missing from access.yaml: refused for everyone"
    assert listed - tools == set(), "access.yaml names tools this server doesn't have"


def test_permissions_are_this_servers_client_roles_only() -> None:
    claims = {
        "resource_access": {AUDIENCE: {"roles": ["care.read"]}, "emr-intake": {"roles": ["care.write"]}}
    }
    assert permissions(claims, AUDIENCE) == {"care.read"}
    assert permissions(claims, "") == set()
    assert permissions({"scope": "care:write"}, AUDIENCE) == set()


def _as(claims: dict, fn):
    """Run fn as a caller holding these claims (what the MCP SDK's auth middleware sets)."""
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken

    token = AccessToken(
        token="t", client_id="app", scopes=["care:read", "care:write"], subject="nurse-1", claims=claims
    )
    reset = auth_context_var.set(AuthenticatedUser(token))
    try:
        return fn()
    finally:
        auth_context_var.reset(reset)


def test_a_tool_missing_from_the_file_is_refused_whatever_the_token_holds() -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from mcp_server.audit import Auditor, MemorySink
    from mcp_server.security import RateLimiter, guarded

    access = AccessFile.parse("audience: template-mcp-server\nendpoints:\n  TOOL listed: care.read\n")
    guard = guarded(
        access, RateLimiter(60, 10), Auditor(MemorySink(), service="t", product="p", environment="e")
    )
    everything = {"resource_access": {AUDIENCE: {"roles": ["care.read", "care.write"]}}}

    @guard
    def listed() -> str:
        return "ok"

    @guard
    def unlisted() -> str:
        return "ran"

    assert _as(everything, listed) == "ok"
    with pytest.raises(ToolError, match="doesn't list it"):
        _as(everything, unlisted)
    with pytest.raises(ToolError, match=r"care\.read"):
        _as({"resource_access": {"emr-intake": {"roles": ["care.read"]}}}, listed)


def test_another_audience_stops_the_server(tmp_path) -> None:
    f = tmp_path / "access.yaml"
    f.write_text("audience: template-mcp-server\nendpoints:\n  TOOL find_patient: care.read\n")
    with pytest.raises(RuntimeError, match="wrong API"):
        build_server(
            Settings(oidc_issuer="https://id.example", access_file=str(f), audience="emr-care"),
            verifier=FakeVerifier(),
        )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("endpoints: {TOOL a: x.read}", "audience"),
        ("audience: a\nendpoints: {}", "no tools"),
        ("audience: a\nendpoints: {TOOL a: Admin}", r"<area>\.<verb>"),
        ("audience: a\nendpoints: {GET /a: x.read}", "TOOL <name>"),
        ("audience: a\nendpoints: {TOOL a: x.read}\nroles: [x]", "unknown key"),
        ("audience: a\nendpoints: {TOOL a: x.read}\ncalls: b", "list"),
        ("- a", "expected"),
    ],
)
def test_refuses_a_file_that_could_open_something_by_mistake(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        AccessFile.parse(text)


def test_no_file_stops_the_server(tmp_path) -> None:
    with pytest.raises(RuntimeError, match=r"No access\.yaml"):
        AccessFile.read(tmp_path / "missing.yaml")
