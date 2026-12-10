"""Which team plays which side (CT or T) in a given round.

Teams are named by the side they started on: "team1" started CT, "team2" started T.
They swap sides after round HALF_LENGTH (MR12). Overtime is not modelled: every
round after the first half counts as second half.
"""

from src.models import EconomyState, RoundState, TeamEconomy

HALF_LENGTH = 12
TEAMS = ("team1", "team2")


def is_first_half(round_num: int) -> bool:
    return round_num <= HALF_LENGTH


def other_side(side: str) -> str:
    return "T" if side == "CT" else "CT"


def side_of(team: str, round_num: int) -> str:
    """The side ("CT" or "T") that a team plays in this round."""
    starting_side = "CT" if team == "team1" else "T"
    if is_first_half(round_num):
        return starting_side
    return other_side(starting_side)


def team_on(side: str, round_num: int) -> str:
    """The team playing a side in this round.

    Anything other than "CT" is treated as T, so an "unknown" side maps to the T team.
    """
    ct_team = "team1" if is_first_half(round_num) else "team2"
    t_team = "team2" if ct_team == "team1" else "team1"
    return ct_team if side == "CT" else t_team


def has_known_winner(round_state: RoundState) -> bool:
    """True if the round finished and the demo says which side won.

    The parser records "unknown" when the winner field isn't CT or T. Those rounds
    count for neither team.
    """
    return round_state.result is not None and round_state.result.winner in ("CT", "T")


def winning_team(round_state: RoundState) -> str | None:
    """The team that won a round, or None if it has no result or an unknown winner."""
    if not has_known_winner(round_state):
        return None
    return team_on(round_state.result.winner, round_state.round_num)


def economy_for_side(economy: EconomyState, side: str) -> TeamEconomy:
    return economy.ct_economy if side == "CT" else economy.t_economy


def economy_for_team(economy: EconomyState, team: str, round_num: int) -> TeamEconomy:
    return economy_for_side(economy, side_of(team, round_num))
