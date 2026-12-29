"""Owner-side proposal commands. Do not expose decide or show as agent tools.

The product binds a durable owner transaction (or event stream) to this interface.
Its atomic update must lock the proposal and business state and commit the outcome,
mutation and audit together. No generic execution token or in-memory production store.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol

from .decisions import Refused

Status = Literal["pending", "approved", "rejected", "expired", "stale"]


@dataclass(frozen=True)
class Proposal:
    id: str
    tenant: str
    requester: str
    agent: str
    operation: str
    resource: str
    version: str
    policy_revision: str
    instruction: bytes = field(repr=False)
    expires: datetime
    second_person: bool
    status: Status = "pending"
    reviewer: str = ""

    def __post_init__(self) -> None:
        keys = (
            self.id,
            self.tenant,
            self.requester,
            self.agent,
            self.operation,
            self.resource,
            self.version,
            self.policy_revision,
        )
        if (
            not all(k.strip() for k in keys)
            or not self.instruction
            or self.expires.utcoffset() is None
            or not isinstance(self.instruction, bytes)
        ):
            raise ValueError("Incomplete proposal")


@dataclass(frozen=True)
class Reviewer:
    """Supplied by the trusted application after verifying identity and fresh confirmation."""

    tenant: str
    subject: str
    client: str


class Owner(Protocol):
    def save_once(self, item: Proposal) -> None:
        """Store immutably by tenant and ID. Reject conflicting reuse. Audit the origin."""

    def read(self, tenant: str, proposal_id: str) -> Proposal: ...

    def transition(self, tenant: str, proposal_id: str, change: Callable[[Proposal], Proposal]) -> Proposal:
        """Under lock apply change to the stored proposal. Only the approved transition may
        run the saved instruction. Commit with the decision audit or roll back everything.
        Use a durable idempotency key for external work and reconcile uncertain outcomes.
        """

    def permitted(self, item: Proposal, person: Reviewer, action: str) -> bool:
        """Recheck permission, record relationship and confirmation at this action."""

    def current(self, item: Proposal) -> bool:
        """Compare policy and record versions and re-evaluate business constraints under lock."""


class Proposals:
    def __init__(self, owner: Owner, human_clients: frozenset[str], clock: Callable[[], datetime]):
        self.owner = owner
        self.clients = human_clients
        self.now = clock

    def save(self, item: Proposal) -> str:
        """Call from the guarded propose tool with server-built identity, ID, terms and expiry."""
        if (
            item.status != "pending"
            or item.reviewer
            or item.agent in self.clients
            or item.expires <= self.now()
        ):
            raise Refused
        self.owner.save_once(item)
        return item.id

    def _check(self, item: Proposal, person: Reviewer, key: str, action: str) -> None:
        if (
            not person.subject.strip()
            or not person.client.strip()
            or person.client not in self.clients
            or item.agent == person.client
            or item.tenant != person.tenant
            or item.id != key
            or not self.owner.permitted(item, person, action)
        ):
            raise Refused

    def show(self, key: str, person: Reviewer) -> Proposal:
        item = self.owner.read(person.tenant, key)
        self._check(item, person, key, "read")
        return item

    def decide(self, key: str, person: Reviewer, *, approve: bool) -> Status:
        """Only the immutable proposal ID and decision come from the UI. No replacement terms."""
        if type(approve) is not bool:
            raise Refused

        def change(item: Proposal) -> Proposal:
            self._check(item, person, key, "approve" if approve else "reject")
            if item.status != "pending":
                raise Refused
            if item.expires <= self.now():
                return replace(item, status="expired")
            if not approve:
                return replace(item, status="rejected", reviewer=person.subject)
            if item.second_person and person.subject == item.requester:
                raise Refused
            if not self.owner.current(item):
                return replace(item, status="stale")
            return replace(item, status="approved", reviewer=person.subject)

        return self.owner.transition(person.tenant, key, change).status
