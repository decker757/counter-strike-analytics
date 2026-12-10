"""
Example: Full match and economy analysis.

Run from project root:
    python examples/full_analysis.py data/demos/your_demo.dem
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.analysis import EconomyAnalyzer, MatchSummary, analyze_match
from src.parsers import DemoParser

RULE = "-" * 60
DOUBLE_RULE = "=" * 60
TEAMS = [("team1", "Team1"), ("team2", "Team2")]


def main(demo_path: str):
    print(f"Analyzing: {demo_path}")
    print(DOUBLE_RULE)

    match = analyze_match(demo_path)
    print_result(match)
    print_team_performance(match)
    print_side_breakdown(match)
    print_top_players(match)
    print_key_moments(match)
    print_economy(demo_path)


def print_section(title: str) -> None:
    print("\n" + RULE)
    print(title)
    print(RULE)


def print_result(match: MatchSummary) -> None:
    print(f"\nMAP: {match.map_name}")
    print(f"SCORE: Team1 {match.team1_score} - {match.team2_score} Team2")
    print(f"ROUNDS: {match.total_rounds}")

    max_score = max(match.team1_score, match.team2_score)
    if max_score >= 13:
        winner = "Team1" if match.team1_score >= 13 else "Team2"
        print(f"RESULT: {winner} wins!")
    else:
        print(f"STATUS: INCOMPLETE (need 13 to win, highest is {max_score})")

    print("(Team1 = started CT, Team2 = started T)")


def print_team_performance(match: MatchSummary) -> None:
    print_section("TEAM PERFORMANCE")
    t1 = match.team1_stats
    t2 = match.team2_stats

    print(f"\n{'Overall':<25} {'Team1':>15} {'Team2':>15}")
    print("-" * 55)
    print(f"{'Total Rounds Won':<25} {t1.rounds_won:>15} {t2.rounds_won:>15}")
    print(f"{'Win Rate':<25} {t1.win_rate:>14.1f}% {t2.win_rate:>14.1f}%")

    t1_pistol = f"{t1.pistol_rounds_won}/{t1.pistol_rounds_played}"
    t2_pistol = f"{t2.pistol_rounds_won}/{t2.pistol_rounds_played}"
    print(f"{'Pistol Rounds Won':<25} {t1_pistol:>15} {t2_pistol:>15}")
    print(f"{'First Kill Rate':<25} {t1.first_kill_rate:>14.1f}% {t2.first_kill_rate:>14.1f}%")


def side_record(won: int, lost: int, win_rate: float, rounds: str) -> str:
    return f"{won}W - {lost}L ({win_rate:.0f}% win rate) [{rounds}]"


def print_side_breakdown(match: MatchSummary) -> None:
    print_section("SIDE-BY-SIDE PERFORMANCE")
    t1 = match.team1_stats
    t2 = match.team2_stats
    first_half = "Rounds 1-12"
    second_half = "Rounds 13+"

    t1_ct = side_record(t1.ct_rounds_won, t1.ct_rounds_lost, t1.ct_win_rate, first_half)
    t1_t = side_record(t1.t_rounds_won, t1.t_rounds_lost, t1.t_win_rate, second_half)
    t2_t = side_record(t2.t_rounds_won, t2.t_rounds_lost, t2.t_win_rate, first_half)
    t2_ct = side_record(t2.ct_rounds_won, t2.ct_rounds_lost, t2.ct_win_rate, second_half)

    print("\nTeam1 (started CT):")
    print(f"  CT Side: {t1_ct}")
    print(f"  T Side:  {t1_t}")

    print("\nTeam2 (started T):")
    print(f"  T Side:  {t2_t}")
    print(f"  CT Side: {t2_ct}")


def print_top_players(match: MatchSummary) -> None:
    print_section("TOP PLAYERS (by K-D)")
    by_kill_difference = sorted(
        match.player_stats.values(), key=lambda p: p.kills - p.deaths, reverse=True
    )

    print(f"\n{'Name':<20} {'Team':<8} {'K':<4} {'D':<4} {'A':<4} {'HS%':<6} {'FK':<4}")
    print("-" * 55)
    for p in by_kill_difference[:5]:
        team_label = "Team1" if p.team == "CT" else "Team2"
        counts = f"{p.kills:<4} {p.deaths:<4} {p.assists:<4}"
        print(
            f"{p.name[:19]:<20} {team_label:<8} {counts} "
            f"{p.headshot_percentage:<5.1f}% {p.first_kills:<4}"
        )


def print_key_moments(match: MatchSummary) -> None:
    if match.key_rounds:
        print_section("KEY ROUNDS")
        for kr in match.key_rounds[:8]:
            print(f"  Round {kr['round']:>2}: {kr['description']}")

    if match.momentum_swings:
        print_section("MOMENTUM SWINGS")
        for ms in match.momentum_swings:
            print(f"  Round {ms['round']:>2}: {ms['description']}")


def print_economy(demo_path: str) -> None:
    print("\n" + DOUBLE_RULE)
    print("ECONOMY ANALYSIS")
    print(DOUBLE_RULE)

    analyzer = EconomyAnalyzer(DemoParser(demo_path))
    econ = analyzer.analyze()
    print_buy_patterns(econ.team1_patterns, econ.team2_patterns)
    print_buy_tendencies(analyzer)
    print_economy_impact(analyzer)

    if econ.economic_swings:
        print_section("ECONOMIC SWINGS")
        for swing in econ.economic_swings[:6]:
            print(f"  Round {swing.round_num:>2}: {swing.description}")


def print_buy_patterns(t1, t2) -> None:
    print(f"\n{'Buy Type Distribution':<25} {'Team1':>15} {'Team2':>15}")
    print("-" * 55)
    print(f"{'Eco Rounds':<25} {t1.eco_rounds:>15} {t2.eco_rounds:>15}")
    print(f"{'Force Rounds':<25} {t1.force_rounds:>15} {t2.force_rounds:>15}")
    print(f"{'Full Buy Rounds':<25} {t1.full_buy_rounds:>15} {t2.full_buy_rounds:>15}")

    print(f"\n{'Win Rates by Buy Type':<25} {'Team1':>15} {'Team2':>15}")
    print("-" * 55)
    print(f"{'Eco Win Rate':<25} {t1.eco_win_rate:>14.1f}% {t2.eco_win_rate:>14.1f}%")
    print(f"{'Force Win Rate':<25} {t1.force_win_rate:>14.1f}% {t2.force_win_rate:>14.1f}%")
    print(
        f"{'Full Buy Win Rate':<25} {t1.full_buy_win_rate:>14.1f}% {t2.full_buy_win_rate:>14.1f}%"
    )


def print_buy_tendencies(analyzer: EconomyAnalyzer) -> None:
    print_section("BUY TENDENCIES")
    for team_key, team_label in TEAMS:
        tendencies = analyzer.get_buy_tendency_by_economy_state(team_key)
        print(f"\n{team_label}:")

        after_loss = tendencies["after_loss"]
        if after_loss["total"] > 0:
            eco_pct = after_loss["eco"] / after_loss["total"] * 100
            force_pct = after_loss["force"] / after_loss["total"] * 100
            full_pct = 100 - eco_pct - force_pct
            print(f"  After loss: {eco_pct:.0f}% eco, {force_pct:.0f}% force, {full_pct:.0f}% full")


def print_economy_impact(analyzer: EconomyAnalyzer) -> None:
    print_section("ECONOMY IMPACT ON WIN RATE")
    for team_key, team_label in TEAMS:
        impact = analyzer.get_economy_impact_on_wins(team_key)
        behind = impact["disadvantage_large"]["win_rate"]
        even = impact["even"]["win_rate"]
        ahead = impact["advantage_large"]["win_rate"]
        print(f"\n{team_label}:")
        print(f"  Large disadvantage (>$5k behind): {behind:.0f}% win rate")
        print(f"  Even economy: {even:.0f}% win rate")
        print(f"  Large advantage (>$5k ahead): {ahead:.0f}% win rate")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python examples/full_analysis.py <demo_path>")
        sys.exit(1)

    main(sys.argv[1])
