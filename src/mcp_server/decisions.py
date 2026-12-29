"""G4 policy bindings. Only the enforcer contacts the configured Keycloak realm."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from .access import PUBLIC, AccessFile


class Refused(RuntimeError):
    """No permission for this action."""


class Unavailable(RuntimeError):
    """A required decision could not be obtained."""


@dataclass(frozen=True)
class Binding:
    audience: str
    permission: str


@dataclass(frozen=True)
class _Call:
    tool: str
    bearer: str
    actor: str


_active: ContextVar[_Call | None] = ContextVar("approved_mcp_call", default=None)


@contextmanager
def authorized_call(tool: str, bearer: str, actor: str) -> Iterator[None]:
    mark = _active.set(_Call(tool, bearer, actor))
    try:
        yield
    finally:
        _active.reset(mark)


class Decisions:
    def __init__(
        self,
        access: AccessFile,
        issuer: str,
        policies: dict[str, str],
        downstream: dict[str, dict[str, str]],
        secret: str,
    ) -> None:
        self.audience = access.audience
        self.secret = secret
        self.endpoint = issuer.rstrip("/") + "/protocol/openid-connect/token"
        self.resources = dict(policies)
        self.bindings: dict[str, Binding] = {}
        if policies or downstream:
            url = urlsplit(issuer)
            if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
                raise ValueError("Policy and exchange require an HTTPS issuer")
        for name in policies.keys() | downstream.keys():
            if access.permission_for(name) in (None, PUBLIC):
                raise ValueError("Protected tools must have an explicit access permission")
        for resource in policies.values():
            if not re.fullmatch(r"[A-Za-z0-9._:-]+", resource):
                raise ValueError("Invalid Keycloak resource")
        for tool, config in downstream.items():
            if set(config) != {"audience", "permission"} or not secret:
                raise ValueError("Downstream calls require a client secret and exact bindings")
            binding = Binding(**config)
            if (
                not binding.audience
                or binding.audience not in access.calls
                or not re.fullmatch(r"[a-z][a-z0-9-]{0,30}\.[a-z][a-z0-9-]{0,30}", binding.permission)
            ):
                raise ValueError("Unapproved downstream audience or invalid permission")
            self.bindings[tool] = binding

    def _post(self, **kwargs: Any) -> dict[str, Any]:
        try:
            response = httpx.post(self.endpoint, timeout=3, follow_redirects=False, trust_env=False, **kwargs)
            if response.status_code == 403:
                raise Refused
            if response.status_code != 200:
                raise Unavailable
            result = response.json()
        except (httpx.HTTPError, ValueError):
            raise Unavailable from None
        if not isinstance(result, dict):
            raise Unavailable
        return result

    def require(self, tool: str, permission: str, bearer: str) -> None:
        if tool not in self.resources:
            return
        result = self._post(
            headers={"Authorization": f"Bearer {bearer}"},
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:uma-ticket",
                "audience": self.audience,
                "permission": f"{self.resources[tool]}#{permission}",
                "response_mode": "decision",
            },
        )
        if result.get("result") is not True:
            raise Refused

    def downstream_token(self, audience: str) -> str:
        """For the active guarded tool only. Never accept a scope from tool arguments."""
        call = _active.get()
        if call is None or not call.actor:
            raise Refused
        binding = self.bindings.get(call.tool)
        if binding is None or binding.audience != audience:
            raise Refused
        access_type = "urn:ietf:params:oauth:token-type:access_token"
        result = self._post(
            auth=(self.audience, self.secret),
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token_type": access_type,
                "requested_token_type": access_type,
                "subject_token": call.bearer,
                "audience": binding.audience,
                "scope": binding.permission,
            },
        )
        value = result.get("access_token")
        if (
            not isinstance(value, str)
            or not value.strip()
            or value == call.bearer
            or result.get("issued_token_type") != access_type
            or str(result.get("token_type")).lower() != "bearer"
        ):
            raise Unavailable
        return value
