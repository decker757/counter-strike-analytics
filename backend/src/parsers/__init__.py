"""Demo parsing and extraction layer."""

from .demo_parser import DemoParser
from .economy import (
    analyze_eco_round_performance,
    calculate_loss_bonus,
    classify_buy_type,
    detect_economic_resets,
    get_economy_timeline,
)
from .events import (
    calculate_adr,
    detect_trade_kills,
    filter_grenade_events,
    get_multikills,
    get_opening_duels,
)
from .player_state import (
    calculate_player_velocity,
    calculate_team_centroid,
    calculate_team_spread,
    detect_rotation,
    get_alive_players,
    get_player_positions_by_round,
)

__all__ = [
    # Main parser
    "DemoParser",
    "analyze_eco_round_performance",
    "calculate_adr",
    "calculate_loss_bonus",
    "calculate_player_velocity",
    "calculate_team_centroid",
    # Player state utilities
    "calculate_team_spread",
    # Economy utilities
    "classify_buy_type",
    "detect_economic_resets",
    "detect_rotation",
    # Event utilities
    "detect_trade_kills",
    "filter_grenade_events",
    "get_alive_players",
    "get_economy_timeline",
    "get_multikills",
    "get_opening_duels",
    "get_player_positions_by_round",
]
