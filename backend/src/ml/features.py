"""Feature extraction for ML models."""

from typing import ClassVar

from src.models import BuyType, RoundState, TeamEconomy
from src.parsers import DemoParser
from src.utils.sides import economy_for_team, is_first_half, side_of


def team1_won(round_state: RoundState) -> bool:
    """True if team1 won. Unlike sides.winning_team, an "unknown" winner counts for team2."""
    return round_state.result.winner == side_of("team1", round_state.round_num)


class RoundFeatureExtractor:
    """Extract features for round-level prediction."""

    # Buy type encoding
    BUY_TYPE_MAP: ClassVar[dict] = {
        BuyType.PISTOL: 0,
        BuyType.ECO: 1,
        BuyType.FORCE: 2,
        BuyType.FULL: 3,
        BuyType.BONUS: 4,
    }

    def __init__(self, parser: DemoParser):
        self.parser = parser
        self._rounds = parser.get_rounds()
        self._economy = parser.get_economy_by_round()
        self._kills = None  # Lazy load

    def extract_round_features(self, round_num: int) -> dict | None:
        """
        Extract features for a single round.

        Returns dict of features or None if round data unavailable.
        """
        economy = self._economy.get(round_num)
        round_state = next((r for r in self._rounds if r.round_num == round_num), None)
        if not economy or not round_state:
            return None

        team1_econ = economy_for_team(economy, "team1", round_num)
        team2_econ = economy_for_team(economy, "team2", round_num)
        team1_score, team2_score = self._score_before(round_num)
        previous_winner = self._previous_round_winner(round_num)

        return {
            # Round context
            "round_num": round_num,
            "is_first_half": int(is_first_half(round_num)),
            "is_pistol": int(round_num in (1, 13)),
            "is_second_pistol": int(round_num == 13),
            "team1_side_is_ct": int(side_of("team1", round_num) == "CT"),
            # Team1 (started CT), then team2 (started T)
            **self._team_features("team1", team1_econ),
            **self._team_features("team2", team2_econ),
            # Relative features
            "money_diff": team1_econ.total_money - team2_econ.total_money,
            "equip_diff": team1_econ.equipment_value - team2_econ.equipment_value,
            "money_ratio": team1_econ.total_money / max(team2_econ.total_money, 1),
            # Score features
            "team1_score": team1_score,
            "team2_score": team2_score,
            "score_diff": team1_score - team2_score,
            # Momentum features
            "team1_won_prev": int(previous_winner == "team1"),
            "team2_won_prev": int(previous_winner == "team2"),
        }

    def _team_features(self, team: str, econ: TeamEconomy) -> dict:
        return {
            f"{team}_total_money": econ.total_money,
            f"{team}_avg_money": econ.average_money,
            f"{team}_equipment_value": econ.equipment_value,
            f"{team}_buy_type": self.BUY_TYPE_MAP.get(econ.buy_type, 0),
            f"{team}_is_eco": int(econ.buy_type == BuyType.ECO),
            f"{team}_is_force": int(econ.buy_type == BuyType.FORCE),
            f"{team}_is_full": int(econ.buy_type in (BuyType.FULL, BuyType.BONUS)),
        }

    def _score_before(self, round_num: int) -> tuple[int, int]:
        """(team1, team2) rounds won before this round. Assumes rounds are in order."""
        team1_score = 0
        team2_score = 0
        for r in self._rounds:
            if r.round_num >= round_num:
                break
            if not r.result:
                continue
            if team1_won(r):
                team1_score += 1
            else:
                team2_score += 1
        return team1_score, team2_score

    def _previous_round_winner(self, round_num: int) -> str | None:
        """ "team1" or "team2" for the round before, or None if it has no result."""
        previous = next(
            (r for r in self._rounds if r.round_num == round_num - 1 and r.result),
            None,
        )
        if previous is None:
            return None
        return "team1" if team1_won(previous) else "team2"

    def extract_all_rounds(self) -> list[dict]:
        """Extract features for all rounds."""
        features = []
        for r in self._rounds:
            if r.result:
                f = self.extract_round_features(r.round_num)
                if f:
                    features.append(f)
        return features
