from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Lock

import pytest

from mcp_server.decisions import Refused
from mcp_server.proposals import Proposal, Proposals, Reviewer

NOW = datetime(2030, 1, 1, tzinfo=UTC)
ITEM = Proposal(
    "id",
    "tenant",
    "requester",
    "agent",
    "change",
    "loan",
    "v1",
    "p1",
    b"saved",
    NOW + timedelta(minutes=3),
    True,
)
PERSON = Reviewer("tenant", "reviewer", "app")


class Store:
    def __init__(self):
        self.lock = Lock()
        self.rows = {}
        self.executions = []
        self.allowed = True
        self.matches = True

    def save_once(self, item):
        if self.rows.setdefault((item.tenant, item.id), item) != item:
            raise Refused

    def read(self, tenant, key):
        return self.rows[tenant, key]

    def transition(self, tenant, key, change):
        with self.lock:
            updated = change(self.read(tenant, key))
            if updated.status == "approved":
                self.executions.append(updated.instruction)
            self.rows[tenant, key] = updated
            return updated

    def permitted(self, item, person, action):
        return self.allowed

    def current(self, item):
        return self.matches


def fixture():
    store = Store()
    commands = Proposals(store, frozenset({"app"}), lambda: NOW)
    assert commands.save(ITEM) == "id"
    return commands, store


def test_saved_terms_and_one_winner():
    commands, store = fixture()
    assert commands.show("id", PERSON) == ITEM
    assert "saved" not in repr(ITEM)
    with pytest.raises(Refused):
        commands.save(replace(ITEM, instruction=b"different"))

    def attempt(_):
        try:
            return commands.decide("id", PERSON, approve=True)
        except Refused:
            return "refused"

    with ThreadPoolExecutor(2) as workers:
        assert sorted(workers.map(attempt, range(2))) == ["approved", "refused"]
    assert store.executions == [b"saved"]
    assert commands.show("id", PERSON).reviewer == "reviewer"


def test_refusals_cannot_execute():
    commands, store = fixture()
    for bad in [replace(PERSON, subject=ITEM.requester), replace(PERSON, client=ITEM.agent)]:
        with pytest.raises(Refused):
            commands.decide("id", bad, approve=True)
    store.allowed = False
    with pytest.raises(Refused):
        commands.decide("id", PERSON, approve=True)
    store.allowed = True
    assert commands.decide("id", PERSON, approve=False) == "rejected"
    with pytest.raises(Refused):
        commands.decide("id", PERSON, approve=True)
    assert not store.executions


def test_expiry_and_version():
    commands, store = fixture()
    store.matches = False
    assert commands.decide("id", PERSON, approve=True) == "stale"
    commands, store = fixture()
    commands.now = lambda: ITEM.expires
    assert commands.decide("id", PERSON, approve=True) == "expired"
    assert not store.executions
    with pytest.raises(Refused):
        commands.save(ITEM)
    with pytest.raises(ValueError):
        replace(ITEM, version="")
