"""One incident through the real API, with the real shop behind it."""

import shutil
import time

import pytest
from fastapi.testclient import TestClient

from relapse.investigators import ScriptedInvestigator
from relapse.memory import LocalMemory
from relapse.server import create_app

pytestmark = pytest.mark.shop


@pytest.fixture(scope="module")
def client(tmp_path_factory, template):
    root = tmp_path_factory.mktemp("server")
    shutil.copyfile(template, root / template.name)
    with TestClient(create_app(root, ScriptedInvestigator(), LocalMemory())) as c:
        yield c


def wait_for(client, *statuses, seconds=40):
    deadline = time.time() + seconds
    while time.time() < deadline:
        current = client.get("/api/state").json()["current"]
        if current and current["status"] in statuses:
            return current
        time.sleep(0.1)
    raise AssertionError(f"never reached {statuses}")


def solve(client, fault):
    client.post("/api/incidents", json={"fault": fault}).raise_for_status()
    incident = wait_for(client, "awaiting_approval")
    client.post(f"/api/incidents/{incident['id']}/decision", json={"approved": True}).raise_for_status()
    return wait_for(client, "resolved")


def test_an_incident_from_break_to_recovery_and_faster_the_second_time(client):
    client.post("/api/incidents", json={"fault": "slow-bank"}).raise_for_status()
    waiting = wait_for(client, "awaiting_approval")
    assert "truth" not in waiting and "fault" not in waiting  # no peeking until it is over
    assert client.post("/api/incidents", json={}).status_code == 409
    assert client.post("/api/incidents/other/decision", json={"approved": True}).status_code == 404

    url = f"/api/incidents/{waiting['id']}/decision"
    assert client.post(url, json={"approved": True}).status_code == 202
    assert client.post(url, json={"approved": True}).status_code == 409  # a double click decides once
    first = wait_for(client, "resolved")
    assert first["truth"]["cause"] == "bank_degraded" and not first["used_memory"]

    second = solve(client, "slow-bank")  # the shop is on the backup bank now, so this also proves it starts clean
    assert second["used_memory"] and second["checks"] < first["checks"]

    client.delete("/api/memory").raise_for_status()
    assert client.get("/api/state").json()["memory"]["incidents"] == []


def test_reset_returns_to_a_healthy_shop(client):
    client.post("/api/reset").raise_for_status()
    state = client.get("/api/state").json()
    assert state["current"] is None and not state["resetting"]


def test_unknown_failure_is_a_404(client):
    assert client.post("/api/incidents", json={"fault": "nope"}).status_code == 404
