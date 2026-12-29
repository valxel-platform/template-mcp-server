from typing import Any

import httpx
import pytest

from mcp_server.access import AccessFile
from mcp_server.decisions import Decisions, Refused, Unavailable, authorized_call

ACCESS = AccessFile("loan-mcp", {"lookup": "loan.read"}, ("loan-api",))
ISSUER = "https://id.example/realms/loan"


def decisions() -> Decisions:
    return Decisions(
        ACCESS,
        ISSUER,
        {"lookup": "loans"},
        {"lookup": {"audience": "loan-api", "permission": "loan.read"}},
        "fixture",
    )


def test_own_decision_then_bound_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def post(url: str, **kw: Any) -> httpx.Response:
        assert url == ISSUER + "/protocol/openid-connect/token"
        calls.append(kw)
        if "headers" in kw:
            return httpx.Response(200, json={"result": True})
        return httpx.Response(
            200,
            json={
                "access_token": "downstream",
                "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
                "token_type": "Bearer",
            },
        )

    monkeypatch.setattr(httpx, "post", post)
    d = decisions()
    d.require("lookup", "loan.read", "customer")
    assert calls[0]["data"]["permission"] == "loans#loan.read"
    assert calls[0]["data"]["response_mode"] == "decision"
    with authorized_call("lookup", "customer", "agent"):
        with pytest.raises(Refused):
            d.downstream_token("other")
        assert d.downstream_token("loan-api") == "downstream"
    with pytest.raises(Refused):
        d.downstream_token("loan-api")
    assert len(calls) == 2
    assert calls[1]["data"]["scope"] == "loan.read"
    assert calls[1]["data"]["subject_token"] == "customer"


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (200, {"result": "true"}, Refused),
        (200, {"result": False}, Refused),
        (403, {}, Refused),
        (500, {}, Unavailable),
        (200, [], Unavailable),
    ],
)
def test_fails_closed(
    monkeypatch: pytest.MonkeyPatch, status: int, body: Any, expected: type[Exception]
) -> None:
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: httpx.Response(status, json=body))
    with pytest.raises(expected):
        decisions().require("lookup", "loan.read", "customer")


def test_bad_bindings() -> None:
    with pytest.raises(ValueError):
        Decisions(ACCESS, ISSUER, {"unlisted": "r"}, {}, "")
    with pytest.raises(ValueError):
        Decisions(ACCESS, "http://example.org", {"lookup": "r"}, {}, "")
    with pytest.raises(ValueError):
        Decisions(ACCESS, ISSUER, {}, {"lookup": {"audience": "other", "permission": "loan.read"}}, "fixture")
    with pytest.raises(ValueError):
        Decisions(ACCESS, ISSUER, {}, {"lookup": {}}, "")
    Decisions(ACCESS, "", {}, {}, "").require("lookup", "loan.read", "customer")
