"""Round-phase tagger on scripted Dust2 rounds.

Each player follows keyframes (seconds since round start → point), linearly
interpolated every tick, so the input looks like position_analysis.py's df.
"""

from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from src.macro import MacroMap, RoundPhaseTagger, has_macro_config
from src.macro.phase_tagger import TICKRATE, _Timeline, find_runs

START = 1000
LENGTH_S = 115
END = START + LENGTH_S * TICKRATE

# Points inside each Dust2 zone rectangle (checked in test_points_are_in_their_zones)
P = {
    "t_spawn": (-200, -500),
    "long_doors": (1350, 300),
    "long_a": (1400, 1100),
    "a_site": (1250, 2400),
    "catwalk": (550, 2100),
    "mid": (-200, 1600),
    "upper_tunnels": (-750, 800),
    "lower_tunnels": (-1450, 1200),
    "b_site": (-1400, 2600),
    "ct_spawn": (0, 2900),
}


def tick(s: float) -> int:
    return START + int(s * TICKRATE)


def player(side, keyframes, death_s=None):
    return {"side": side, "keys": keyframes, "death": death_s}


def build_df(players: dict) -> pd.DataFrame:
    ticks = np.arange(START, END + 1)
    frames = []
    for i, (name, p) in enumerate(players.items()):
        ks = [tick(s) for s, _ in p["keys"]]
        # small per-player offset so teammates don't overlap exactly
        xs = [P[z][0] + 10 * i for _, z in p["keys"]]
        ys = [P[z][1] for _, z in p["keys"]]
        alive = ticks < tick(p["death"]) if p["death"] is not None else np.ones(len(ticks), bool)
        frames.append(
            pd.DataFrame(
                {
                    "tick": ticks,
                    "steamid": 76561198000000000 + i,
                    "name": name,
                    "team_name": p["side"],
                    "X": np.interp(ticks, ks, xs),
                    "Y": np.interp(ticks, ks, ys),
                    "Z": 0.0,
                    "is_alive": alive,
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def tag(players, plants=None):
    tagger = RoundPhaseTagger("de_dust2")
    (r,) = tagger.tag_match(build_df(players), [(1, START, END)], plants)
    return r


def phases(segs):
    return [(s.phase, s.site) for s in segs]


def standard_cts(**overrides):
    cts = {
        "ct1": player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (22, "a_site")]),
        "ct2": player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (22, "a_site")]),
        "ct3": player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (22, "mid")]),
        "ct4": player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (24, "b_site")]),
        "ct5": player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (24, "b_site")]),
    }
    cts.update(overrides)
    return cts


def test_points_are_in_their_zones():
    m = MacroMap("de_dust2")
    xs, ys = zip(*P.values(), strict=True)
    assert [m.zone_ids[c] for c in m.locate(np.array(xs), np.array(ys))] == list(P)


def test_only_dust2_supported():
    assert has_macro_config("de_dust2")
    assert has_macro_config("dust2")
    assert not has_macro_config("de_inferno")
    with pytest.raises(FileNotFoundError):
        RoundPhaseTagger("de_inferno")


def test_default_contact_execute_b_then_plant():
    ts = {
        f"t{i}": player(
            "TERRORIST",
            [
                (0, "t_spawn"),
                (15, "t_spawn"),
                (25, "upper_tunnels" if i <= 3 else "mid"),
                (50, "upper_tunnels" if i <= 3 else "mid"),
                (55, "lower_tunnels"),
                (60, "lower_tunnels"),
                (64, "b_site"),
            ],
        )
        for i in range(1, 6)
    }
    cts = standard_cts(
        ct3=player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (22, "mid")], death_s=40)
    )
    r = tag({**ts, **cts}, plants=[{"tick": tick(70), "site": "B"}])

    assert phases(r.t_phases) == [
        ("freezetime", None),
        ("default", None),
        ("contact", None),
        ("execute", "B"),
        ("post_plant", "B"),
    ]
    assert r.freeze_end_tick == pytest.approx(tick(15), abs=32)
    assert r.first_contact_tick == tick(40)
    execute = r.t_phases[3]
    # backdated to when the group gathered in lower tunnels, before anyone entered the site
    assert tick(52) <= execute.start_tick <= tick(60)
    assert execute.end_tick == tick(70) - 1
    assert "lower_tunnels" in execute.evidence or "b_site" in execute.evidence
    assert r.t_phases[-1].end_tick == END
    # CTs never stacked or pushed; their track stops at the commit
    assert phases(r.ct_phases) == [("standard", None)]
    assert r.ct_phases[0].end_tick == execute.start_tick - 1


def test_fake_a_then_execute_b():
    def t_fake(_i):
        return player(
            "TERRORIST",
            [
                (0, "t_spawn"),
                (15, "t_spawn"),
                (25, "long_a"),
                (38, "long_a"),
                (42, "long_doors"),
                (50, "lower_tunnels"),
                (58, "lower_tunnels"),
                (62, "b_site"),
            ],
        )

    def t_mid(_i):
        return player(
            "TERRORIST",
            [
                (0, "t_spawn"),
                (15, "t_spawn"),
                (25, "upper_tunnels"),
                (50, "lower_tunnels"),
                (58, "lower_tunnels"),
                (62, "b_site"),
            ],
        )

    ts = {"t1": t_fake(1), "t2": t_fake(2), "t3": t_fake(3), "t4": t_mid(4), "t5": t_mid(5)}
    r = tag({**ts, **standard_cts()})

    got = phases(r.t_phases)
    assert ("fake", "A") in got
    assert got.index(("fake", "A")) < got.index(("execute", "B"))
    assert r.commit["site"] == "B"
    fake = next(s for s in r.t_phases if s.phase == "fake")
    assert "hit B" in fake.evidence


def test_a_pressure_without_a_later_commit_is_not_a_fake():
    ts = {
        f"t{i}": player(
            "TERRORIST",
            [(0, "t_spawn"), (15, "t_spawn"), (25, "long_a"), (38, "long_a"), (45, "t_spawn")],
        )
        for i in range(1, 4)
    }
    ts.update({f"t{i}": player("TERRORIST", [(0, "t_spawn")]) for i in (4, 5)})
    r = tag({**ts, **standard_cts()})
    assert all(s.phase != "fake" for s in r.t_phases)
    assert r.commit is None


def test_ct_stack_b_and_long_push():
    ts = {f"t{i}": player("TERRORIST", [(0, "t_spawn")]) for i in range(1, 6)}
    cts = standard_cts(
        ct1=player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (24, "b_site")]),
        ct3=player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (24, "b_site")]),
        ct2=player(
            "CT",
            [
                (0, "ct_spawn"),
                (15, "ct_spawn"),
                (22, "a_site"),
                (40, "a_site"),
                (46, "long_doors"),
                (52, "long_doors"),
                (58, "a_site"),
            ],
        ),
    )
    r = tag({**ts, **cts})
    got = phases(r.ct_phases)
    assert ("stack", "B") in got
    assert ("push", None) in got
    push = next(s for s in r.ct_phases if s.phase == "push")
    assert "long_doors" in push.evidence
    assert tick(40) < push.start_tick < tick(48)


def test_ct_shift_after_t_pressure_is_a_rotate_not_a_stack():
    ts = {
        f"t{i}": player("TERRORIST", [(0, "t_spawn"), (15, "t_spawn"), (28, "lower_tunnels")])
        for i in range(1, 4)
    }
    ts.update({f"t{i}": player("TERRORIST", [(0, "t_spawn")]) for i in (4, 5)})
    cts = standard_cts(
        ct1=player(
            "CT",
            [(0, "ct_spawn"), (15, "ct_spawn"), (22, "a_site"), (35, "a_site"), (42, "b_site")],
        ),
    )
    r = tag({**ts, **cts})
    got = phases(r.ct_phases)
    assert ("rotate", "B") in got
    assert ("stack", "B") not in got


def test_elimination_ends_the_round():
    ts = {
        f"t{i}": player("TERRORIST", [(0, "t_spawn"), (15, "t_spawn"), (30, "mid")])
        for i in range(1, 6)
    }
    cts = {
        f"ct{i}": player("CT", [(0, "ct_spawn"), (15, "ct_spawn"), (25, "mid")], death_s=40 + i)
        for i in range(1, 6)
    }
    r = tag({**ts, **cts})
    assert r.t_phases[-1].phase == "round_over"
    assert r.t_phases[-1].start_tick == tick(45)
    assert r.t_phases[-1].evidence == "all CT dead"
    assert max(s.end_tick for s in r.ct_phases) < tick(45)


def test_segments_cover_round_without_gaps():
    ts = {
        f"t{i}": player("TERRORIST", [(0, "t_spawn"), (15, "t_spawn"), (30, "mid")])
        for i in range(1, 6)
    }
    r = tag({**ts, **standard_cts()})
    segs = r.t_phases
    assert segs[0].start_tick == START and segs[-1].end_tick == END
    for a, b in pairwise(segs):
        assert b.start_tick == a.end_tick + 1
    d = r.to_dict()
    assert d["t_phases"][0]["label"] == "Freezetime"


def test_runs_bridge_small_gaps_and_drop_short_runs():
    mask = np.array([1, 1, 0, 1, 1, 0, 0, 0, 1, 0, 1, 1, 1, 1], bool)
    assert find_runs(mask, min_length=3, max_gap=1) == [(0, 4), (8, 13)]
    assert find_runs(mask, min_length=3, max_gap=0) == [(10, 13)]
    assert find_runs(np.zeros(5, bool), 1, 1) == []


def test_timeline_paint_overwrites_and_merges():
    t = _Timeline()
    t.paint(0, 100, ("default", None, ""))
    t.paint(40, 60, ("contact", None, "x"))
    t.paint(50, 200, ("default", None, ""))
    segs = t.segments("T")
    assert [(s.phase, s.start_tick, s.end_tick) for s in segs] == [
        ("default", 0, 39),
        ("contact", 40, 49),
        ("default", 50, 200),
    ]
