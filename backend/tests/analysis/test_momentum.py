"""Momentum streaks belong to teams and restart at halftime (after round 12)."""

from src.analysis.match_analyzer import MatchAnalyzer
from tests.builders import FakeParser, finished_round


def swings_for(winners_by_round: dict[int, str]) -> list[tuple[int, str, str, int]]:
    """(round, from_team, to_team, broken_streak) for rounds won by "CT"/"T"/"unknown"."""
    rounds = [finished_round(n, winner) for n, winner in winners_by_round.items()]
    analyzer = MatchAnalyzer(FakeParser(rounds))
    analyzer._rounds = rounds
    swings = analyzer._analyze_momentum()
    return [(s["round"], s["from_team"], s["to_team"], s["broken_streak"]) for s in swings]


def test_breaking_a_streak_is_a_swing():
    assert swings_for({1: "CT", 2: "CT", 3: "CT", 4: "T"}) == [(4, "team1", "team2", 3)]


def test_short_streak_is_not_a_swing():
    assert swings_for({1: "CT", 2: "CT", 3: "T"}) == []


def test_halftime_ends_a_streak_without_a_swing():
    # team1 wins 10-12 as CT; team2 wins round 13 as CT. The streak ended with the half
    assert swings_for({10: "CT", 11: "CT", 12: "CT", 13: "CT"}) == []


def test_winning_on_both_sides_of_halftime_is_not_a_swing():
    # team1 wins 10-12 as CT and 13 as T: the same team kept winning, after a reset
    assert swings_for({10: "CT", 11: "CT", 12: "CT", 13: "T"}) == []


def test_second_half_streak_follows_the_team_not_the_side():
    # team1 is T in the second half: wins 13-15, then team2 (now CT) breaks it
    assert swings_for({13: "T", 14: "T", 15: "T", 16: "CT"}) == [(16, "team1", "team2", 3)]


def test_description_names_teams():
    rounds = [finished_round(n, "T") for n in (1, 2, 3)] + [finished_round(4, "CT")]
    analyzer = MatchAnalyzer(FakeParser(rounds))
    analyzer._rounds = rounds
    [swing] = analyzer._analyze_momentum()
    assert swing["description"] == "Team1 broke Team2's 3-round streak"
