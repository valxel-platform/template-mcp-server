"""access.yaml: who may call each tool of this server, as the product's design approved it (G4, the
HLD's Access section). The Valxel SDLC writes it with the code and fails the build when it uses a
permission the design didn't approve.

    audience: emr-care                 # this server's client in the product's realm (MCP_AUDIENCE)
    endpoints:
      TOOL find_patient: care.read     # a permission (<area>.<verb>), or public
      TOOL create_task: care.write
    calls: []                          # APIs it may exchange a person's token for

A tool missing from the file is refused, whatever the caller's token holds. The caller must hold
the permission for this server: the realm gives people their permissions as this server's client
roles (resource_access.<audience>.roles); a permission held for another API doesn't count.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PUBLIC = "public"
_PERMISSION = re.compile(r"^[a-z][a-z0-9-]{0,30}\.[a-z][a-z0-9-]{0,30}$")
_TOOL = re.compile(r"^TOOL ([A-Za-z_][A-Za-z0-9_]{0,63})$")
_KEYS = {"audience", "endpoints", "calls"}


@dataclass(frozen=True)
class AccessFile:
    audience: str
    tools: Mapping[str, str]
    calls: tuple[str, ...] = field(default=())

    def permission_for(self, tool: str) -> str | None:
        """The tool's permission, `public`, or None: not listed, so refused."""
        return self.tools.get(tool)

    @classmethod
    def parse(cls, text: str) -> AccessFile:
        raw = yaml.safe_load(text or "")
        if not isinstance(raw, dict):
            raise ValueError("access.yaml: expected audience, endpoints and calls")
        unknown = set(raw) - _KEYS
        if unknown:
            raise ValueError(f"access.yaml: unknown key {sorted(unknown)[0]}")
        audience = str(raw.get("audience") or "").strip()
        if not audience:
            raise ValueError("access.yaml: audience is missing")
        endpoints = raw.get("endpoints")
        if not isinstance(endpoints, dict) or not endpoints:
            raise ValueError("access.yaml lists no tools: every call would be refused")
        tools: dict[str, str] = {}
        for key, value in endpoints.items():
            m = _TOOL.match(str(key))
            perm = str(value).strip()
            if not m:
                raise ValueError(
                    f"access.yaml: '{key}' isn't 'TOOL <name>' (an MCP server's endpoints are its tools)"
                )
            if perm != PUBLIC and not _PERMISSION.match(perm):
                raise ValueError(
                    f"access.yaml: {key} needs '{perm}': name a permission <area>.<verb>, or public"
                )
            tools[m.group(1)] = perm
        calls = raw.get("calls") or []
        if not isinstance(calls, list):
            raise ValueError("access.yaml: calls is a list of audiences")
        return cls(audience=audience, tools=tools, calls=tuple(str(c).strip() for c in calls))

    @classmethod
    def read(cls, path: str | Path) -> AccessFile:
        p = Path(path)
        if not p.is_file():
            raise RuntimeError(
                f"No access.yaml at {p}: say who may call each tool (the HLD's Access section)"
            )
        return cls.parse(p.read_text(encoding="utf-8"))


def permissions(claims: Mapping[str, Any], audience: str) -> set[str]:
    """The caller's permissions for this server: its client roles in the realm, and no other API's."""
    clients = claims.get("resource_access")
    mine = clients.get(audience) if isinstance(clients, Mapping) and audience else None
    roles = mine.get("roles") if isinstance(mine, Mapping) else None
    return {str(r) for r in roles} if isinstance(roles, list) else set()
