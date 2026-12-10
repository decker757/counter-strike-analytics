import pytest

from src.models import EconomyState, RoundEndReason, RoundResult, RoundState, TeamEconomy
from src.utils.sides import (
    economy_for_side,
    economy_for_team,
    has_known_winner,
    is_first_half,
    side_of,
    team_on,
    winning_team,
)


def round_won_by(winner: str, round_num: int) -> RoundState:
    result = RoundResult(
        round_num=round_num,
        winner=winner,
        end_reason=RoundEndReason.UNKNOWN,
        ct_score=0,
        t_score=0,
    )
    return RoundState(round_num=round_num, start_tick=0, result=result)


def economy(round_num: int) -> EconomyState:
    def side(name: str, total: int) -> TeamEconomy:
        return TeamEconomy(
            team=name,
            round_num=round_num,
            player_money={},
            total_money=total,
            average_money=total / 5,
            equipment_value=0,
            buy_type="full",
        )

    return EconomyState(round_num=round_num, ct_economy=side("CT", 100), t_economy=side("T", 200))


def test_halftime_is_after_round_12():
    assert is_first_half(12)
    assert not is_first_half(13)


@pytest.mark.parametrize(
    ("team", "round_num", "side"),
    [("team1", 1, "CT"), ("team1", 13, "T"), ("team2", 12, "T"), ("team2", 24, "CT")],
)
def test_side_of(team, round_num, side):
    assert side_of(team, round_num) == side


@pytest.mark.parametrize(
    ("side", "round_num", "team"),
    [("CT", 1, "team1"), ("T", 1, "team2"), ("CT", 13, "team2"), ("T", 13, "team1")],
)
def test_team_on(side, round_num, team):
    assert team_on(side, round_num) == team


def test_team_on_treats_unknown_side_as_t():
    assert team_on("unknown", 1) == "team2"
    assert team_on("unknown", 13) == "team1"


def test_winning_team():
    assert winning_team(round_won_by("CT", 5)) == "team1"
    assert winning_team(round_won_by("CT", 20)) == "team2"
    assert winning_team(RoundState(round_num=3, start_tick=0)) is None


def test_unknown_winner_counts_for_nobody():
    assert not has_known_winner(round_won_by("unknown", 5))
    assert not has_known_winner(RoundState(round_num=3, start_tick=0))
    assert has_known_winner(round_won_by("T", 5))
    assert winning_team(round_won_by("unknown", 5)) is None
    assert winning_team(round_won_by("unknown", 20)) is None


def test_economy_lookup_follows_the_side_swap():
    assert economy_for_side(economy(1), "T").total_money == 200
    assert economy_for_team(economy(1), "team1", 1).total_money == 100
    assert economy_for_team(economy(13), "team1", 13).total_money == 200
