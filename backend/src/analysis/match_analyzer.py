"""Match analysis module for overall match insights."""

from dataclasses import dataclass

from src.models import (
    BuyType,
    EconomyState,
    Kill,
    Match,
    RoundEndReason,
    RoundState,
)
from src.parsers import DemoParser, detect_trade_kills, get_multikills
from src.utils.sides import (
    TEAMS,
    economy_for_side,
    economy_for_team,
    has_known_winner,
    is_first_half,
    side_of,
    team_on,
    winning_team,
)

PISTOL_ROUNDS = (1, 13)
MIN_STREAK = 3  # rounds in a row before breaking it counts as a momentum swing
TEAM_LABELS = {"team1": "Team1", "team2": "Team2"}


@dataclass
class PlayerStats:
    """Individual player statistics."""

    steamid: str
    name: str
    team: str
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    headshots: int = 0
    first_kills: int = 0
    first_deaths: int = 0
    trade_kills: int = 0
    clutch_wins: int = 0
    multikills: dict = None  # {2: count, 3: count, 4: count, 5: count}

    def __post_init__(self):
        if self.multikills is None:
            self.multikills = {2: 0, 3: 0, 4: 0, 5: 0}

    @property
    def kd_ratio(self) -> float:
        return self.kills / self.deaths if self.deaths > 0 else self.kills

    @property
    def headshot_percentage(self) -> float:
        return (self.headshots / self.kills * 100) if self.kills > 0 else 0.0

    @property
    def kast(self) -> float:
        """Placeholder - needs round-by-round data."""
        return 0.0


@dataclass
class TeamStats:
    """Team-level statistics."""

    team: str
    rounds_won: int = 0
    rounds_lost: int = 0
    ct_rounds_won: int = 0
    ct_rounds_lost: int = 0
    t_rounds_won: int = 0
    t_rounds_lost: int = 0
    pistol_rounds_won: int = 0
    pistol_rounds_played: int = 0
    eco_rounds_won: int = 0
    eco_rounds_played: int = 0
    force_rounds_won: int = 0
    force_rounds_played: int = 0
    first_kills: int = 0
    first_deaths: int = 0

    @property
    def win_rate(self) -> float:
        total = self.rounds_won + self.rounds_lost
        return (self.rounds_won / total * 100) if total > 0 else 0.0

    @property
    def ct_win_rate(self) -> float:
        total = self.ct_rounds_won + self.ct_rounds_lost
        return (self.ct_rounds_won / total * 100) if total > 0 else 0.0

    @property
    def t_win_rate(self) -> float:
        total = self.t_rounds_won + self.t_rounds_lost
        return (self.t_rounds_won / total * 100) if total > 0 else 0.0

    @property
    def pistol_win_rate(self) -> float:
        return (
            (self.pistol_rounds_won / self.pistol_rounds_played * 100)
            if self.pistol_rounds_played > 0
            else 0.0
        )

    @property
    def first_kill_rate(self) -> float:
        total = self.first_kills + self.first_deaths
        return (self.first_kills / total * 100) if total > 0 else 50.0


@dataclass
class MatchSummary:
    """Complete match analysis summary."""

    map_name: str
    team1_score: int  # Team that started CT
    team2_score: int  # Team that started T
    total_rounds: int
    team1_stats: TeamStats  # Team that started CT
    team2_stats: TeamStats  # Team that started T
    player_stats: dict[str, PlayerStats]
    key_rounds: list[dict]
    momentum_swings: list[dict]


class MatchAnalyzer:
    """Analyzer for complete match insights."""

    def __init__(self, parser: DemoParser):
        self.parser = parser
        self._match: Match | None = None
        self._kills: list[Kill] | None = None
        self._rounds: list[RoundState] | None = None
        self._economy: dict[int, EconomyState] | None = None

    def analyze(self) -> MatchSummary:
        """Run full match analysis."""
        self._match = self.parser.get_match()
        self._kills = detect_trade_kills(self.parser.get_kills(), tickrate=self.parser.tickrate)
        self._rounds = self.parser.get_rounds()
        self._economy = self.parser.get_economy_by_round()

        player_stats = self._compute_player_stats()
        team1_stats, team2_stats = self._compute_team_stats()
        key_rounds = self._identify_key_rounds()
        momentum = self._analyze_momentum()

        return MatchSummary(
            map_name=self._match.map_name,
            team1_score=team1_stats.rounds_won,
            team2_score=team2_stats.rounds_won,
            total_rounds=self._match.total_rounds,
            team1_stats=team1_stats,
            team2_stats=team2_stats,
            player_stats=player_stats,
            key_rounds=key_rounds,
            momentum_swings=momentum,
        )

    def _compute_player_stats(self) -> dict[str, PlayerStats]:
        """Compute per-player statistics."""
        stats: dict[str, PlayerStats] = {}
        for steamid, name in self._match.team_ct.players.items():
            stats[steamid] = PlayerStats(steamid=steamid, name=name, team="CT")
        for steamid, name in self._match.team_t.players.items():
            stats[steamid] = PlayerStats(steamid=steamid, name=name, team="T")

        for kill in self._kills:
            _count_kill(stats, kill)

        for first_kill in _first_kill_per_round(self._kills).values():
            if first_kill.attacker_steamid in stats:
                stats[first_kill.attacker_steamid].first_kills += 1
            if first_kill.victim_steamid in stats:
                stats[first_kill.victim_steamid].first_deaths += 1

        for steamid, counts in get_multikills(self._kills).items():
            if steamid in stats:
                stats[steamid].multikills = counts

        return stats

    def _compute_team_stats(self) -> tuple[TeamStats, TeamStats]:
        """Compute team-level statistics.

        Note: team1_stats = team that started as CT (CT first half, T second half)
              team2_stats = team that started as T (T first half, CT second half)
        """
        stats = {
            "team1": TeamStats(team="Team1 (started CT)"),
            "team2": TeamStats(team="Team2 (started T)"),
        }

        for r in self._rounds:
            winner = winning_team(r)
            if winner is None:
                continue
            loser = "team2" if winner == "team1" else "team1"
            _count_round_result(stats[winner], stats[loser], side_of(winner, r.round_num))

            if r.round_num in PISTOL_ROUNDS:
                stats["team1"].pistol_rounds_played += 1
                stats["team2"].pistol_rounds_played += 1
                stats[winner].pistol_rounds_won += 1

            for team in TEAMS:
                buy_type = self._buy_type(team, r.round_num)
                _count_eco_or_force(stats[team], buy_type, won=team == winner)

        first_kills = _first_kill_per_round(self._kills)
        for r in self._rounds:
            first_kill = first_kills.get(r.round_num)
            if first_kill is None or not first_kill.attacker_team:
                continue
            killer_team = team_on(first_kill.attacker_team, r.round_num)
            victim_team = "team2" if killer_team == "team1" else "team1"
            stats[killer_team].first_kills += 1
            stats[victim_team].first_deaths += 1

        return stats["team1"], stats["team2"]

    def _buy_type(self, team: str, round_num: int) -> BuyType:
        """A team's buy this round; rounds without economy data count as full buys."""
        economy = self._economy.get(round_num)
        if not economy:
            return BuyType.FULL
        return economy_for_team(economy, team, round_num).buy_type

    def _identify_key_rounds(self) -> list[dict]:
        """Identify key rounds (eco wins, clutches, close rounds)."""
        key_rounds = []

        for r in self._rounds:
            if not r.result:
                continue

            economy = self._economy.get(r.round_num)
            if not economy:
                continue

            winner = r.result.winner
            loser = "T" if winner == "CT" else "CT"

            # With an unknown winner there's no buy matchup, but the end reason still counts
            winner_buy = loser_buy = None
            if has_known_winner(r):
                winner_buy = economy_for_side(economy, winner).buy_type
                loser_buy = economy_for_side(economy, loser).buy_type

            # Eco win (winner on eco beat full buy)
            if winner_buy == BuyType.ECO and loser_buy == BuyType.FULL:
                key_rounds.append(
                    {
                        "round": r.round_num,
                        "type": "eco_win",
                        "winner": winner,
                        "description": f"{winner} won eco round vs full buy",
                    }
                )

            # Force buy win
            if winner_buy == BuyType.FORCE and loser_buy == BuyType.FULL:
                key_rounds.append(
                    {
                        "round": r.round_num,
                        "type": "force_win",
                        "winner": winner,
                        "description": f"{winner} won force buy vs full buy",
                    }
                )

            # Bomb-related clutch situations
            if r.result.end_reason == RoundEndReason.CT_WIN_DEFUSE:
                key_rounds.append(
                    {
                        "round": r.round_num,
                        "type": "defuse",
                        "winner": "CT",
                        "description": "CT won by defusing bomb",
                    }
                )
            elif r.result.end_reason == RoundEndReason.T_WIN_BOMB:
                key_rounds.append(
                    {
                        "round": r.round_num,
                        "type": "bomb_explode",
                        "winner": "T",
                        "description": "T won by bomb explosion",
                    }
                )

        return key_rounds

    def _analyze_momentum(self) -> list[dict]:
        """Momentum swings: a team breaking the other team's streak of 3+ rounds.

        Streaks belong to teams, not sides, and restart at halftime: a streak still
        running when the half ends isn't broken by anyone, so it isn't a swing.
        """
        swings = []
        streak_team = None
        streak_count = 0
        half = None

        for r in self._rounds:
            # Rounds with an unknown winner neither extend nor break a streak
            winner = winning_team(r)
            if winner is None:
                continue

            if is_first_half(r.round_num) != half:
                half = is_first_half(r.round_num)
                streak_team, streak_count = None, 0

            if winner == streak_team:
                streak_count += 1
                continue

            if streak_count >= MIN_STREAK:
                swings.append(_momentum_swing(r.round_num, streak_team, winner, streak_count))
            streak_team, streak_count = winner, 1

        return swings


def _first_kill_per_round(kills: list[Kill]) -> dict[int, Kill]:
    """The earliest kill of each round (the first one listed wins a tie)."""
    first: dict[int, Kill] = {}
    for kill in kills:
        current = first.get(kill.round_num)
        if current is None or kill.tick < current.tick:
            first[kill.round_num] = kill
    return first


def _count_kill(stats: dict[str, PlayerStats], kill: Kill) -> None:
    """Credit one kill to its attacker, victim and assister."""
    attacker = stats.get(kill.attacker_steamid) if kill.attacker_steamid else None
    if attacker is not None:
        attacker.kills += 1
        if kill.headshot:
            attacker.headshots += 1
        if kill.is_trade:
            attacker.trade_kills += 1

    if kill.victim_steamid in stats:
        stats[kill.victim_steamid].deaths += 1

    if kill.assister_steamid and kill.assister_steamid in stats:
        stats[kill.assister_steamid].assists += 1


def _count_round_result(winner: TeamStats, loser: TeamStats, winner_side: str) -> None:
    winner.rounds_won += 1
    loser.rounds_lost += 1
    if winner_side == "CT":
        winner.ct_rounds_won += 1
        loser.t_rounds_lost += 1
    else:
        winner.t_rounds_won += 1
        loser.ct_rounds_lost += 1


def _count_eco_or_force(stats: TeamStats, buy_type: BuyType, won: bool) -> None:
    if buy_type == BuyType.ECO:
        stats.eco_rounds_played += 1
        if won:
            stats.eco_rounds_won += 1
    elif buy_type == BuyType.FORCE:
        stats.force_rounds_played += 1
        if won:
            stats.force_rounds_won += 1


def analyze_match(demo_path: str) -> MatchSummary:
    """Convenience function to analyze a demo file."""
    parser = DemoParser(demo_path)
    analyzer = MatchAnalyzer(parser)
    return analyzer.analyze()


def _momentum_swing(round_num: int, from_team: str, to_team: str, streak: int) -> dict:
    return {
        "round": round_num,
        "type": "momentum_shift",
        "from_team": from_team,
        "to_team": to_team,
        "broken_streak": streak,
        "description": (
            f"{TEAM_LABELS[to_team]} broke {TEAM_LABELS[from_team]}'s {streak}-round streak"
        ),
    }
