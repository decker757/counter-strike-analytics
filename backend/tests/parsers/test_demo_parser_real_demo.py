"""DemoParser against a real demo. Demos are gitignored, so CI skips this module.

Expected values come from the web server's /api/rounds before parser unification,
and from the demo's own events: 24 rounds won 15-9 by side, 2 kills in warmup.
"""

from pathlib import Path

import pytest

from src.parsers import DemoParser

DEMO = Path(__file__).parents[2] / "data/demos/fut-vs-natus-vincere-m2-dust2.dem"
LAST_TICK = 213254

pytestmark = pytest.mark.skipif(not DEMO.exists(), reason="demo not present")


@pytest.fixture(scope="module")
def parser() -> DemoParser:
    return DemoParser(DEMO)


def test_rounds_are_ordered(parser: DemoParser):
    rounds = parser.get_rounds()

    assert len(rounds) == 24
    assert all(r.start_tick < r.end_tick for r in rounds)
    assert (rounds[-1].result.ct_score, rounds[-1].result.t_score) == (15, 9)


def test_spans_match_previous_api(parser: DemoParser):
    spans = parser.round_spans(LAST_TICK)

    assert len(spans) == 24
    assert spans[0] == (1, 2304, 6475)
    assert spans[1] == (2, 6476, 13857)
    assert spans[-1] == (24, 207324, 213254)


def test_kills_land_in_rounds(parser: DemoParser):
    warmup_kills = sum(k.round_num == 0 for k in parser.get_kills())

    assert warmup_kills == 2


def test_get_ticks_adds_round_num(parser: DemoParser):
    ticks = parser.get_ticks(["tick", "X"])

    # demoparser2 always adds steamid and name to what was asked for
    assert {"tick", "X", "round_num"} <= set(ticks.columns)
    # 6100 is after round 1 was decided (6028) but before round 2 starts (6476)
    rounds_at_6100 = ticks.loc[ticks["tick"] == 6100, "round_num"]
    assert not rounds_at_6100.empty
    assert (rounds_at_6100 == 1).all()


def test_bomb_plants_are_returned(parser: DemoParser):
    plants = [e for e in parser.get_bomb_events() if e.event_type == "plant"]

    # The demo has 10 bomb_planted events (one per planted round)
    assert len(plants) == 10
