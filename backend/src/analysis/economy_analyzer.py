"""Economy analysis module for buy patterns and economic tendencies."""

from collections.abc import Iterator
from dataclasses import dataclass

from src.models import BuyType, EconomyState, RoundState
from src.parsers import DemoParser
from src.utils.sides import (
    TEAMS,
    economy_for_side,
    economy_for_team,
    has_known_winner,
    other_side,
    side_of,
    winning_team,
)

ECO_AVERAGE = 2000  # average money per player below which a team is on eco
FULL_BUY_AVERAGE = 3500  # average money per player above which a team can full buy


@dataclass
class BuyPatternStats:
    """Statistics about a team's buy patterns."""

    team: str
    total_rounds: int = 0

    # Buy type distribution
    pistol_rounds: int = 0
    eco_rounds: int = 0
    force_rounds: int = 0
    full_buy_rounds: int = 0
    bonus_rounds: int = 0

    # Win rates by buy type
    eco_wins: int = 0
    force_wins: int = 0
    full_buy_wins: int = 0

    # Economic efficiency
    total_money_spent: int = 0
    rounds_with_awp: int = 0

    @property
    def eco_rate(self) -> float:
        """Percentage of rounds played on eco."""
        return (self.eco_rounds / self.total_rounds * 100) if self.total_rounds > 0 else 0.0

    @property
    def force_rate(self) -> float:
        """Percentage of rounds played on force buy."""
        return (self.force_rounds / self.total_rounds * 100) if self.total_rounds > 0 else 0.0

    @property
    def eco_win_rate(self) -> float:
        return (self.eco_wins / self.eco_rounds * 100) if self.eco_rounds > 0 else 0.0

    @property
    def force_win_rate(self) -> float:
        return (self.force_wins / self.force_rounds * 100) if self.force_rounds > 0 else 0.0

    @property
    def full_buy_win_rate(self) -> float:
        return (
            (self.full_buy_wins / self.full_buy_rounds * 100) if self.full_buy_rounds > 0 else 0.0
        )


@dataclass
class EconomicSwing:
    """Represents a significant economic shift."""

    round_num: int
    team: str
    swing_type: str  # "reset", "recovery", "bonus", "break"
    money_before: int
    money_after: int
    description: str


@dataclass
class EconomySummary:
    """Complete economy analysis summary."""

    team1_patterns: BuyPatternStats  # Team that started CT
    team2_patterns: BuyPatternStats  # Team that started T
    economic_swings: list[EconomicSwing]
    round_by_round: list[dict]
    money_differential: list[tuple[int, int]]  # (round_num, team1_money - team2_money)


class EconomyAnalyzer:
    """Analyzer for economic patterns and tendencies."""

    def __init__(self, parser: DemoParser):
        self.parser = parser
        self._rounds: list[RoundState] | None = None
        self._economy: dict[int, EconomyState] | None = None

    def analyze(self) -> EconomySummary:
        """Run full economy analysis."""
        self._rounds = self.parser.get_rounds()
        self._economy = self.parser.get_economy_by_round()

        team1_patterns = self._analyze_buy_patterns("team1")
        team2_patterns = self._analyze_buy_patterns("team2")
        swings = self._detect_economic_swings()
        round_by_round = self._build_round_timeline()
        money_diff = self._calculate_money_differential()

        return EconomySummary(
            team1_patterns=team1_patterns,
            team2_patterns=team2_patterns,
            economic_swings=swings,
            round_by_round=round_by_round,
            money_differential=money_diff,
        )

    def _rounds_with_result_and_economy(self) -> Iterator[tuple[RoundState, EconomyState]]:
        """Rounds that both finished and have an economy snapshot."""
        for r in self._rounds:
            if not r.result:
                continue
            economy = self._economy.get(r.round_num)
            if economy:
                yield r, economy

    def _decided_rounds_with_economy(self) -> Iterator[tuple[RoundState, EconomyState]]:
        """Rounds with a known winner and an economy snapshot."""
        for r, economy in self._rounds_with_result_and_economy():
            if has_known_winner(r):
                yield r, economy

    def _rounds_with_economy(self) -> Iterator[tuple[RoundState, EconomyState]]:
        """Rounds with an economy snapshot, finished or not."""
        for r in self._rounds:
            economy = self._economy.get(r.round_num)
            if economy:
                yield r, economy

    def _analyze_buy_patterns(self, team: str) -> BuyPatternStats:
        """Analyze buy patterns for a specific team.

        Args:
            team: "team1" (started CT) or "team2" (started T)
        """
        stats = BuyPatternStats(team=team)
        for r, economy in self._decided_rounds_with_economy():
            team_economy = economy_for_team(economy, team, r.round_num)
            stats.total_rounds += 1
            stats.total_money_spent += team_economy.equipment_value
            _count_buy(stats, team_economy.buy_type, won=winning_team(r) == team)
        return stats

    def _detect_economic_swings(self) -> list[EconomicSwing]:
        """Detect significant economic shifts (tracks by starting team, not side)."""
        swings = []
        previous_average: dict[str, float] = {"team1": 0, "team2": 0}

        for r, economy in self._rounds_with_economy():
            for team in TEAMS:
                current_average = economy_for_team(economy, team, r.round_num).average_money
                swing = _swing_between(previous_average[team], current_average)
                if swing is not None:
                    swing_type, description = swing
                    team_label = "Team1" if team == "team1" else "Team2"
                    swings.append(
                        EconomicSwing(
                            round_num=r.round_num,
                            team=team,
                            swing_type=swing_type,
                            money_before=int(previous_average[team]),
                            money_after=int(current_average),
                            description=f"{team_label} {description}",
                        )
                    )
                previous_average[team] = current_average

        return swings

    def _build_round_timeline(self) -> list[dict]:
        """Build detailed round-by-round economic timeline."""
        timeline = []
        for r, economy in self._rounds_with_economy():
            team1_side = side_of("team1", r.round_num)
            team2_side = side_of("team2", r.round_num)
            team1_econ = economy_for_side(economy, team1_side)
            team2_econ = economy_for_side(economy, team2_side)
            timeline.append(
                {
                    "round": r.round_num,
                    "team1_money": team1_econ.total_money,
                    "team1_avg": team1_econ.average_money,
                    "team1_buy": team1_econ.buy_type.value,
                    "team1_side": team1_side,
                    "team2_money": team2_econ.total_money,
                    "team2_avg": team2_econ.average_money,
                    "team2_buy": team2_econ.buy_type.value,
                    "team2_side": team2_side,
                    "winner": winning_team(r),
                    "end_reason": r.result.end_reason.value if r.result else None,
                }
            )
        return timeline

    def _calculate_money_differential(self) -> list[tuple[int, int]]:
        """Calculate money differential (team1 - team2) per round."""
        diffs = []
        for r, economy in self._rounds_with_economy():
            team1_money = economy_for_team(economy, "team1", r.round_num).total_money
            team2_money = economy_for_team(economy, "team2", r.round_num).total_money
            diffs.append((r.round_num, team1_money - team2_money))
        return diffs

    def get_buy_tendency_by_economy_state(self, team: str) -> dict:
        """
        Analyze buy tendencies based on economic state.

        Args:
            team: "team1" (started CT) or "team2" (started T)

        Returns what the team typically does in different economic situations.
        """
        tendencies = {
            situation: {"eco": 0, "force": 0, "full": 0, "total": 0}
            for situation in ("after_loss", "after_win", "low_money", "medium_money", "high_money")
        }
        won_previous: bool | None = None  # None: no previous round, or its winner is unknown

        for r, economy in self._rounds_with_result_and_economy():
            team_econ = economy_for_team(economy, team, r.round_num)
            buy_type = team_econ.buy_type.value
            winner = winning_team(r)
            won = None if winner is None else winner == team

            # Pistol rounds say nothing about tendencies, but still set "previous round"
            if buy_type == "pistol":
                won_previous = won
                continue

            category = buy_type if buy_type in ("eco", "force") else "full"
            if won_previous is not None:
                _tally(tendencies["after_win" if won_previous else "after_loss"], category)
            _tally(tendencies[_money_bracket(team_econ.average_money)], category)
            won_previous = won

        return tendencies

    def get_economy_impact_on_wins(self, team: str) -> dict:
        """Analyze how economy affects win probability.

        Args:
            team: "team1" (started CT) or "team2" (started T)
        """
        buckets = {
            bucket: {"wins": 0, "total": 0}
            for bucket in (
                "disadvantage_large",  # >$5000 behind
                "disadvantage_small",  # $1000-$5000 behind
                "even",  # within $1000
                "advantage_small",  # $1000-$5000 ahead
                "advantage_large",  # >$5000 ahead
            )
        }

        for r, economy in self._decided_rounds_with_economy():
            side = side_of(team, r.round_num)
            team_money = economy_for_side(economy, side).total_money
            opponent_money = economy_for_side(economy, other_side(side)).total_money
            bucket = buckets[_money_difference_bucket(team_money - opponent_money)]
            bucket["total"] += 1
            if winning_team(r) == team:
                bucket["wins"] += 1

        for bucket in buckets.values():
            bucket["win_rate"] = (
                (bucket["wins"] / bucket["total"] * 100) if bucket["total"] > 0 else 0
            )
        return buckets


def _count_buy(stats: BuyPatternStats, buy_type: BuyType, won: bool) -> None:
    """Add one round to the buy-type counters."""
    if buy_type == BuyType.PISTOL:
        stats.pistol_rounds += 1
    elif buy_type == BuyType.ECO:
        stats.eco_rounds += 1
        if won:
            stats.eco_wins += 1
    elif buy_type == BuyType.FORCE:
        stats.force_rounds += 1
        if won:
            stats.force_wins += 1
    elif buy_type == BuyType.FULL:
        stats.full_buy_rounds += 1
        if won:
            stats.full_buy_wins += 1
    elif buy_type == BuyType.BONUS:
        stats.bonus_rounds += 1


def _swing_between(previous_average: float, current_average: float) -> tuple[str, str] | None:
    """(swing_type, description) when average money crosses between eco and full-buy levels."""
    if previous_average > FULL_BUY_AVERAGE and current_average < ECO_AVERAGE:
        return "reset", "was economically reset"
    if previous_average < ECO_AVERAGE and current_average > FULL_BUY_AVERAGE:
        return "recovery", "recovered economy to full buy"
    return None


def _tally(counts: dict[str, int], category: str) -> None:
    counts[category] += 1
    counts["total"] += 1


def _money_bracket(average_money: float) -> str:
    if average_money < 2500:
        return "low_money"
    if average_money < 4000:
        return "medium_money"
    return "high_money"


def _money_difference_bucket(difference: int) -> str:
    """Bucket a team's money lead (negative = behind)."""
    if difference < -5000:
        return "disadvantage_large"
    if difference < -1000:
        return "disadvantage_small"
    if difference <= 1000:
        return "even"
    if difference <= 5000:
        return "advantage_small"
    return "advantage_large"


def analyze_economy(demo_path: str) -> EconomySummary:
    """Convenience function to analyze economy from a demo file."""
    parser = DemoParser(demo_path)
    analyzer = EconomyAnalyzer(parser)
    return analyzer.analyze()
