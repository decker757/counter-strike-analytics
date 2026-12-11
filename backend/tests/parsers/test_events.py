import pytest

from src.models import Kill, RoundEndReason
from src.parsers import detect_trade_kills, get_multikills
from src.parsers.rounds import parse_round_end_reason


def kill(round_num, tick, attacker, victim, attacker_team="CT", victim_team="T"):
    return Kill(
        tick=tick,
        round_num=round_num,
        attacker_steamid=attacker,
        attacker_team=attacker_team,
        victim_steamid=victim,
        victim_name=victim,
        victim_team=victim_team,
        victim_x=0,
        victim_y=0,
        victim_z=0,
        weapon="ak47",
    )


def test_multikills_bucket_by_kills_per_round():
    kills = [
        *(kill(1, t, "a", f"v{t}") for t in range(2)),  # a: 2k
        *(kill(2, t, "a", f"v{t}") for t in range(6)),  # a: 6 kills counts as a 5k
        *(kill(3, t, "b", f"v{t}") for t in range(3)),  # b: 3k
        kill(4, 0, "c", "v"),  # c: single kill, not a multikill
        kill(4, 1, None, "v2"),  # world damage is ignored
    ]
    assert get_multikills(kills) == {
        "a": {2: 1, 3: 0, 4: 0, 5: 1},
        "b": {2: 0, 3: 1, 4: 0, 5: 0},
    }


def test_trade_kill_within_window():
    kills = [
        kill(1, 100, "t1", "ct1", attacker_team="T", victim_team="CT"),
        kill(1, 200, "ct2", "t1", attacker_team="CT", victim_team="T"),  # not a trade of ct1
        kill(1, 250, "ct1", "t2"),  # impossible in game, but ct1 was killed earlier
    ]
    traded = detect_trade_kills(kills, trade_window_ms=5000, tickrate=64)
    assert [k.is_trade for k in traded] == [False, False, True]
    assert traded[2].trade_window_ticks == 150


@pytest.mark.parametrize(
    ("reason", "winner", "expected"),
    [
        ("bomb_exploded", "T", RoundEndReason.T_WIN_BOMB),
        ("bomb_defused", "CT", RoundEndReason.CT_WIN_DEFUSE),
        ("round_draw", "CT", RoundEndReason.CT_WIN_TIME),
        ("ct_win", "CT", RoundEndReason.CT_WIN_ELIMINATION),  # contains "t_win": order matters
        ("t_killed", "CT", RoundEndReason.T_WIN_ELIMINATION),
        ("something_new", "T", RoundEndReason.T_WIN_ELIMINATION),
        ("something_new", "unknown", RoundEndReason.UNKNOWN),
    ],
)
def test_round_end_reason(reason, winner, expected):
    assert parse_round_end_reason(reason, winner) == expected
