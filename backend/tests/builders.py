"""Small builders for rounds and economies, so tests don't need a demo file."""

from src.models import BuyType, EconomyState, RoundEndReason, RoundResult, RoundState, TeamEconomy


def finished_round(
    round_num: int,
    winner: str,
    end_reason: RoundEndReason = RoundEndReason.UNKNOWN,
) -> RoundState:
    """A round won by "CT", "T", or "unknown" (scores aren't filled in)."""
    result = RoundResult(
        round_num=round_num,
        winner=winner,
        end_reason=end_reason,
        ct_score=0,
        t_score=0,
    )
    return RoundState(round_num=round_num, start_tick=round_num * 1000, result=result)


def team_economy(side: str, round_num: int, total: int, buy_type: BuyType) -> TeamEconomy:
    return TeamEconomy(
        team=side,
        round_num=round_num,
        player_money={},
        total_money=total,
        average_money=total / 5,
        equipment_value=total,
        buy_type=buy_type,
    )


def economy(
    round_num: int,
    ct_total: int = 20000,
    t_total: int = 20000,
    ct_buy: BuyType = BuyType.FULL,
    t_buy: BuyType = BuyType.FULL,
) -> EconomyState:
    return EconomyState(
        round_num=round_num,
        ct_economy=team_economy("CT", round_num, ct_total, ct_buy),
        t_economy=team_economy("T", round_num, t_total, t_buy),
    )


class FakeParser:
    """Stands in for DemoParser where only rounds and economy are needed."""

    map_name = "de_dust2"

    def __init__(self, rounds: list[RoundState], economies: dict[int, EconomyState] | None = None):
        self._rounds = rounds
        self._economies = economies or {r.round_num: economy(r.round_num) for r in rounds}

    def get_rounds(self) -> list[RoundState]:
        return self._rounds

    def get_economy_by_round(self) -> dict[int, EconomyState]:
        return self._economies
