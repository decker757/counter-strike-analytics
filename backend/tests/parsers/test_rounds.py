"""Round builder on event frames shaped like a real CS2 demo (FUT vs NaVi, Dust2).

In that demo, round_start fires twice before the match (ticks 1 and 1024), the
warmup's round_end has round=1 (tick 576), the match starts at 2304, and each
round_end carries the number of the *next* round. The builder must ignore those
round numbers and work from tick order.
"""

import pandas as pd

from src.parsers.rounds import build_rounds, round_spans, rounds_for_ticks

WARMUP_END = (576, "CT", "ct_killed")
ROUND_1_END = (6028, "CT", "t_killed")
ROUND_2_END = (13410, "T", "ct_killed")


def ticks(*values: int) -> pd.DataFrame:
    return pd.DataFrame({"tick": list(values)})


def ends(*rows: tuple[int, str, str]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["tick", "winner", "reason"])


def dust2_events(**overrides: pd.DataFrame) -> dict[str, pd.DataFrame]:
    events = {
        "match_starts": ticks(2304),
        "round_starts": ticks(1, 1024, 6476),
        "round_ends": ends(WARMUP_END, ROUND_1_END, ROUND_2_END),
        "freeze_ends": ticks(2304, 7756, 15138),
    }
    events.update(overrides)
    return events


def summary(rounds) -> list[tuple[int, int, int | None]]:
    return [(r.round_num, r.start_tick, r.end_tick) for r in rounds]


def test_dust2_shaped_rounds():
    rounds = build_rounds(**dust2_events())

    assert summary(rounds) == [(1, 2304, 6028), (2, 6476, 13410)]
    assert [r.result.winner for r in rounds] == ["CT", "T"]
    assert (rounds[1].result.ct_score, rounds[1].result.t_score) == (1, 1)
    assert [r.freeze_end_tick for r in rounds] == [2304, 7756]


def test_no_warmup_no_match_start():
    rounds = build_rounds(
        **dust2_events(
            match_starts=ticks(),
            round_starts=ticks(0, 6476),
            round_ends=ends(ROUND_1_END, ROUND_2_END),
        )
    )

    assert summary(rounds) == [(1, 0, 6028), (2, 6476, 13410)]


def test_restarted_match_uses_last_start():
    rounds = build_rounds(**dust2_events(match_starts=ticks(2304, 6100)))

    assert summary(rounds) == [(1, 6100, 13410)]


def test_demo_cut_mid_round():
    rounds = build_rounds(**dust2_events(round_starts=ticks(1, 1024, 6476, 13858)))

    assert summary(rounds)[-1] == (3, 13858, None)
    assert rounds[-1].result is None


def test_duplicate_round_end_counted_once():
    rounds = build_rounds(
        **dust2_events(round_ends=ends(WARMUP_END, ROUND_1_END, ROUND_1_END, ROUND_2_END))
    )

    assert len(rounds) == 2


def test_round_spans():
    rounds = build_rounds(**dust2_events())

    assert round_spans(rounds, last_tick=20000) == [(1, 2304, 6475), (2, 6476, 20000)]


def test_rounds_for_ticks():
    rounds = build_rounds(**dust2_events())
    tick_series = pd.Series([0, 2303, 2304, 6100, 6475, 6476, 19999])

    # 6100 and 6475 fall after round 1 is decided but before round 2 starts
    assert rounds_for_ticks(rounds, tick_series).tolist() == [0, 0, 1, 1, 1, 2, 2]


def test_missing_round_start_does_not_borrow_the_next_rounds_start():
    # Round 3's round_start is missing; 310 belongs to the round after it
    rounds = build_rounds(
        match_starts=ticks(0),
        round_starts=ticks(110, 310),
        round_ends=ends((100, "CT", "t_killed"), (200, "T", "ct_killed"), (300, "CT", "t_killed")),
        freeze_ends=ticks(),
    )

    assert summary(rounds) == [(1, 0, 100), (2, 110, 200), (3, 201, 300), (4, 310, None)]
