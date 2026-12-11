"""API routes served by examples/intent_server.py, on a tiny synthetic tick table."""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import examples.intent_routes  # noqa: F401 — registers the /api/intent routes
import examples.position_analysis as pa

# Above 2**53, so a JSON number would round it in JavaScript.
STEAMID = 76561198178209109
TICK = 1000


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    ticks = pd.DataFrame(
        {
            "tick": [TICK, TICK + 1],
            "steamid": [STEAMID, STEAMID],
            "name": ["player", "player"],
            "team_name": ["CT", "CT"],
            "X": [0.0, 1.0],
            "Y": [0.0, 0.0],
            "Z": [0.0, 0.0],
            "is_alive": [True, True],
        }
    )
    monkeypatch.setattr(pa, "df", ticks)
    monkeypatch.setattr(pa, "map_name", "de_dust2")
    return TestClient(pa.app)


def test_state_serializes_steamid_as_exact_string(client: TestClient):
    players = client.get(f"/api/state/{TICK}").json()

    assert players[0]["steamid"] == str(STEAMID)


@pytest.mark.parametrize("path", ["/api/intent/zones", "/api/intent/model-info"])
def test_static_intent_routes_are_not_captured_by_tick_route(client: TestClient, path: str):
    response = client.get(path)

    assert response.status_code == 200


def test_intent_tick_route_still_answers(client: TestClient):
    response = client.get(f"/api/intent/{TICK}")

    assert response.status_code == 200
    assert "players" in response.json()
