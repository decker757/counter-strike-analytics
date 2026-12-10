"""Rounds the parser marks with winner "unknown" count for neither team, everywhere."""

from src.analysis.economy_analyzer import EconomyAnalyzer
from src.analysis.match_analyzer import MatchAnalyzer
from src.ml.datasets import _rows_from_demo
from src.ml.features import RoundFeatureExtractor
from src.models import BuyType, RoundEndReason
from src.parsers.economy import analyze_eco_round_performance, detect_economic_resets
from tests.builders import FakeParser, economy, finished_round

# Round 2's winner is unknown. Round 4 is an eco win for T (team2) against a full buy.
ROUNDS = [
    finished_round(1, "CT"),
    finished_round(2, "unknown"),
    finished_round(3, "T"),
    finished_round(4, "T"),
]
ECONOMIES = {
    1: economy(1),
    2: economy(2),
    3: economy(3, ct_total=4000, ct_buy=BuyType.ECO),
    4: economy(4, t_total=4000, t_buy=BuyType.ECO),
}


def economy_analyzer() -> EconomyAnalyzer:
    analyzer = EconomyAnalyzer(FakeParser(ROUNDS, ECONOMIES))
    analyzer.analyze()
    return analyzer


def match_analyzer(rounds, economies=None) -> MatchAnalyzer:
    analyzer = MatchAnalyzer(FakeParser(rounds, economies))
    analyzer._rounds = rounds
    analyzer._economy = economies or {r.round_num: economy(r.round_num) for r in rounds}
    analyzer._kills = []
    return analyzer


def test_team_stats_skip_unknown_rounds():
    team1, team2 = match_analyzer(ROUNDS, ECONOMIES)._compute_team_stats()
    assert (team1.rounds_won, team1.rounds_lost) == (1, 2)
    assert (team2.rounds_won, team2.rounds_lost) == (2, 1)
    assert team1.eco_rounds_played == 1  # round 3 counts, round 2 doesn't


def test_unknown_round_does_not_break_a_streak():
    rounds = [
        finished_round(1, "CT"),
        finished_round(2, "CT"),
        finished_round(3, "CT"),
        finished_round(4, "unknown"),
        finished_round(5, "T"),
    ]
    swings = match_analyzer(rounds)._analyze_momentum()
    assert [(s["round"], s["to_team"], s["broken_streak"]) for s in swings] == [(5, "team2", 3)]


def test_unknown_round_still_counts_as_a_bomb_key_round():
    rounds = [finished_round(1, "unknown", RoundEndReason.T_WIN_BOMB)]
    key_rounds = match_analyzer(rounds)._identify_key_rounds()
    assert [k["type"] for k in key_rounds] == ["bomb_explode"]


def test_economy_impact_skips_unknown_rounds():
    impact = economy_analyzer().get_economy_impact_on_wins("team1")
    assert sum(bucket["total"] for bucket in impact.values()) == 3


def test_buy_after_unknown_round_is_neither_after_win_nor_after_loss():
    tendencies = economy_analyzer().get_buy_tendency_by_economy_state("team1")
    # Round 2 follows a win, round 3 follows the unknown round, round 4 follows a loss
    assert tendencies["after_win"]["total"] == 1
    assert tendencies["after_loss"]["total"] == 1


def test_features_ignore_unknown_rounds():
    extractor = RoundFeatureExtractor(FakeParser(ROUNDS, ECONOMIES))
    round_3 = extractor.extract_round_features(3)
    assert (round_3["team1_score"], round_3["team2_score"]) == (1, 0)
    assert (round_3["team1_won_prev"], round_3["team2_won_prev"]) == (0, 0)


def test_dataset_has_no_rows_for_unknown_rounds(monkeypatch):
    monkeypatch.setattr("src.ml.datasets.DemoParser", lambda path: FakeParser(ROUNDS, ECONOMIES))
    rows = list(_rows_from_demo("demo.dem", include_incomplete=True))
    assert [(meta["round_num"], label) for _, label, meta in rows] == [(1, 1), (3, 0), (4, 0)]


def test_eco_performance_skips_unknown_rounds():
    eco_stats = analyze_eco_round_performance(ECONOMIES, ROUNDS, "CT")
    assert (eco_stats["eco_rounds"], eco_stats["eco_wins"]) == (1, 0)


def test_no_economic_reset_after_unknown_round():
    rounds = [finished_round(1, "unknown"), finished_round(2, "CT"), finished_round(3, "T")]
    economies = {
        1: economy(1),
        2: economy(2, ct_total=1000),  # broke, but round 1 had no known loser
        3: economy(3, t_total=1000),  # broke after losing round 2
    }
    assert detect_economic_resets(economies, rounds) == [3]
