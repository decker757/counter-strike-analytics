"""API routes served by examples/intent_server.py, on a tiny synthetic tick table.

One player: a warmup row (tick 900), two round-1 rows, one round-2 row.
"""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import examples.intent_routes  # noqa: F401 — registers the /api/intent routes
import examples.position_analysis as pa
from src.models import RoundState

# Above 2**53, so a JSON number would round it in JavaScript.
STEAMID = 76561198178209109
TICK = 1000
WARMUP_TICK = 900
ROUND_2_TICK = 3000
ROUNDS = [
    RoundState(round_num=1, start_tick=1000, end_tick=2500),
    RoundState(round_num=2, start_tick=ROUND_2_TICK),
]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    ticks = pd.DataFrame(
        {
            "tick": [WARMUP_TICK, TICK, TICK + 1, ROUND_2_TICK],
            "steamid": [STEAMID] * 4,
            "name": ["player"] * 4,
            "team_name": ["CT"] * 4,
            "X": [0.0, 0.0, 1.0, 2.0],
            "Y": [0.0] * 4,
            "Z": [0.0] * 4,
            "is_alive": [True] * 4,
            "round_num": [0, 1, 1, 2],
        }
    )
    monkeypatch.setattr(pa, "df", ticks)
    monkeypatch.setattr(pa, "map_name", "de_dust2")
    monkeypatch.setattr(pa, "rounds", ROUNDS)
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


def test_rounds_route_returns_spans(client: TestClient):
    rounds = client.get("/api/rounds").json()["rounds"]

    # Round 1's span runs past its end (2500) up to the tick before round 2 starts
    assert rounds == [
        {"round_num": 1, "start_tick": 1000, "end_tick": 2999},
        {"round_num": 2, "start_tick": 3000, "end_tick": 3000},
    ]


@pytest.mark.parametrize(("round_num", "expected_positions"), [(2, 1), (0, 3)])
def test_heatmap_round_filter_uses_round_num(
    client: TestClient, round_num: int, expected_positions: int
):
    response = client.get(f"/api/heatmap?round_num={round_num}&sample_rate=1")

    # round_num=0 means every real round, so the warmup row is left out
    assert len(response.json()["positions"]) == expected_positions


def test_state_has_no_round_num(client: TestClient):
    players = client.get(f"/api/state/{TICK}").json()

    assert "round_num" not in players[0]
