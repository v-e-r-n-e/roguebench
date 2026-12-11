import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from roguebench import server
from roguebench.config import RunConfig
from roguebench.runner import LiveRunHandle, RunManager
from roguebench.storage import Storage


@pytest.fixture
def active(tmp_path, monkeypatch):
    storage = Storage(tmp_path)
    manager = RunManager(storage)
    storage.create_run(dict(id="live", game="adom", game_version="3.3.3", model_preset="venice",
                            provider="venice", model_name="example", status="running", steps=21,
                            max_steps=22, config_json='{"max_steps":22,"vision":true}'))
    handle = LiveRunHandle("live", RunConfig(game="adom", max_steps=22))
    manager._handles["live"] = handle
    manager.broadcast = Mock()
    monkeypatch.setattr(server, "manager", manager)
    monkeypatch.setattr(server, "storage", storage)
    monkeypatch.setenv("ROGUEBENCH_ADMIN_PASSWORD", "test-password")
    client = TestClient(server.app)
    return client, handle, manager


AUTH = {"Authorization": "Bearer test-password"}
URL = "/api/runs/live/budget"


def test_change_budget_in_flight(active):
    client, handle, manager = active
    assert handle.reserve_step(21)
    assert client.post(URL, json={"max_steps": 30}).status_code == 401
    assert client.post(URL, headers=AUTH, json={"max_steps": 30}).json() == {"max_steps": 30}
    row = manager.storage.get_run("live")
    assert row["max_steps"] == 30
    assert json.loads(row["config_json"]) == {"max_steps": 30, "vision": True}
    manager.broadcast.assert_called_once_with({"type": "run_budget", "run_id": "live", "max_steps": 30})
    assert handle.reserve_step(22)
    manager.pause_run("live", True)
    assert client.post(URL, headers=AUTH, json={"max_steps": 23}).status_code == 200
    assert handle.pause_event.is_set()
    assert not handle.reserve_step(23)
    assert client.post(URL, headers=AUTH, json={"max_steps": 24}).status_code == 409


def test_budget_guards(active):
    client, handle, manager = active
    for value in (0, 3.5, 5001, True):
        assert client.post(URL, headers=AUTH, json={"max_steps": value}).status_code == 422
    for fields in ({}, {"locked": 1}, {"locked": 0, "status": "completed"}):
        if fields:
            manager.storage.update_run("live", **fields)
        assert client.post(URL, headers=AUTH, json={"max_steps": 30 if fields else 21}).status_code == 409
    assert handle.config.max_steps == manager.storage.get_run("live")["max_steps"] == 22


def test_reporting_isolated_from_admin(active):
    client, handle, manager = active
    q = manager.subscribe()
    assert "spectator_connections" not in client.get("/api/runs").json()
    assert client.get("/api/runs", headers=AUTH).json()["spectator_connections"] == 1
    manager.unsubscribe(q)
    assert client.get("/api/runs", headers=AUTH).json()["spectator_connections"] == 0
    assert "googletagmanager.com" not in client.get("/admin").text
    assert client.get("/run/live").text.count("GTM-PR4VLPTW") == 1
