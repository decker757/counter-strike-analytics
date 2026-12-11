"""Main demo parser wrapper around demoparser2."""

from pathlib import Path
from typing import ClassVar

import pandas as pd
from demoparser2 import DemoParser as DemoParser2

from src.models import (
    BombEvent,
    BuyType,
    EconomyState,
    Kill,
    Match,
    PlayerFrame,
    PlayerState,
    RoundState,
    Team,
    TeamEconomy,
)
from src.parsers import rounds as round_builder
from src.utils.config import get_economy_config
from src.utils.logging import get_logger

logger = get_logger(__name__)

# What an empty event frame looks like, so round building can treat "never fired" uniformly
_NO_EVENTS_COLUMNS = ["tick"]


class DemoParser:
    """High-level interface for parsing CS2 demo files."""

    # Fields to extract for player state
    PLAYER_FIELDS: ClassVar[list[str]] = [
        "tick",
        "steamid",
        "name",
        "team_name",
        "X",
        "Y",
        "Z",
        "health",
        "armor_value",
        "has_helmet",
        "has_defuser",
        "current_equip_value",
        "cash_spent_this_round",
        "start_balance",
        "active_weapon",
        "is_alive",
    ]

    def __init__(self, demo_path: str | Path):
        self.demo_path = Path(demo_path)
        if not self.demo_path.exists():
            raise FileNotFoundError(f"Demo file not found: {self.demo_path}")

        self._parser = DemoParser2(str(self.demo_path))
        self._header = self._parser.parse_header()

        # Cached data
        self._rounds: list[RoundState] | None = None
        self._kills: list[Kill] | None = None
        self._economy: dict[int, EconomyState] | None = None

    @property
    def map_name(self) -> str:
        """Get the map name from demo header."""
        return self._header.get("map_name", "unknown")

    @property
    def tickrate(self) -> int:
        """Get the demo tickrate."""
        return self._header.get("tickrate", 64)

    def get_rounds(self) -> list[RoundState]:
        """Rounds in play order, built from round events by tick (see src.parsers.rounds)."""
        if self._rounds is None:
            self._rounds = round_builder.build_rounds(
                match_starts=self._parse_event_or_empty("round_announce_match_start"),
                round_starts=self._parse_event_or_empty("round_start"),
                round_ends=self._parse_event_or_empty("round_end"),
                freeze_ends=self._parse_event_or_empty("round_freeze_end"),
            )
        return self._rounds

    def round_spans(self, last_tick: int) -> list[tuple[int, int, int]]:
        """(round_num, start_tick, span_end_tick) per round; spans include the round-over time."""
        return round_builder.round_spans(self.get_rounds(), last_tick)

    def rounds_for_ticks(self, ticks: pd.Series) -> pd.Series:
        """Round number for each tick; 0 before round 1 (warmup)."""
        return round_builder.rounds_for_ticks(self.get_rounds(), ticks)

    def get_ticks(self, fields: list[str]) -> pd.DataFrame:
        """Per-tick player data with demoparser2's own column names, plus `round_num`."""
        ticks = pd.DataFrame(self._parser.parse_ticks(fields))
        ticks["round_num"] = self.rounds_for_ticks(ticks["tick"])
        return ticks

    def _events_with_rounds(self, event_name: str) -> pd.DataFrame:
        """The event's rows (possibly none) with a `round_num` column."""
        events = self._parse_event_or_empty(event_name)
        events["round_num"] = self.rounds_for_ticks(events["tick"])
        return events

    def _parse_event_or_empty(self, event_name: str) -> pd.DataFrame:
        """The event's rows, or an empty frame when the demo never fired it."""
        try:
            events = self._parser.parse_event(event_name)
        except Exception as e:
            logger.warning(f"Could not parse {event_name} events; treating them as absent: {e}")
            return pd.DataFrame(columns=_NO_EVENTS_COLUMNS)
        if not isinstance(events, pd.DataFrame) or events.empty:
            return pd.DataFrame(columns=_NO_EVENTS_COLUMNS)
        return events

    def get_kills(self) -> list[Kill]:
        """Parse and return all kills."""
        if self._kills is not None:
            return self._kills

        kills_df = self._events_with_rounds("player_death")

        kills = []
        for _, row in kills_df.iterrows():
            kill = Kill(
                tick=int(row["tick"]),
                round_num=int(row["round_num"]),
                attacker_steamid=str(row.get("attacker_steamid"))
                if pd.notna(row.get("attacker_steamid"))
                else None,
                attacker_name=row.get("attacker_name"),
                attacker_team=self._normalize_team(row.get("attacker_team_name")),
                victim_steamid=str(row["user_steamid"]),
                victim_name=row["user_name"],
                victim_team=self._normalize_team(row.get("user_team_name")),
                victim_x=float(row.get("user_X", 0)),
                victim_y=float(row.get("user_Y", 0)),
                victim_z=float(row.get("user_Z", 0)),
                weapon=row.get("weapon", "unknown"),
                headshot=bool(row.get("headshot", False)),
                penetrated=bool(row.get("penetrated", False)),
                noscope=bool(row.get("noscope", False)),
                thrusmoke=bool(row.get("thrusmoke", False)),
                attackerblind=bool(row.get("attackerblind", False)),
                assister_steamid=str(row.get("assister_steamid"))
                if pd.notna(row.get("assister_steamid"))
                else None,
                assister_name=row.get("assister_name"),
                flash_assist=bool(row.get("assistedflash", False)),
            )
            kills.append(kill)

        self._kills = kills
        return kills

    def get_bomb_events(self) -> list[BombEvent]:
        """Parse bomb-related events."""
        events = []

        # Bomb planted
        try:
            planted = self._events_with_rounds("bomb_planted")
            for _, row in planted.iterrows():
                tick = int(row["tick"])
                events.append(
                    BombEvent(
                        tick=tick,
                        round_num=int(row["round_num"]),
                        event_type="plant",
                        player_steamid=str(row.get("user_steamid")),
                        player_name=row.get("user_name"),
                        x=float(row.get("user_X", 0)),
                        y=float(row.get("user_Y", 0)),
                        z=float(row.get("user_Z", 0)),
                        # demoparser2's "site" is an entity index (e.g. 435), not "A"/"B",
                        # so it's left unset; callers find the site from the position.
                    )
                )
        except Exception as e:
            logger.warning(f"Could not read bomb_planted events: {e}")

        # Bomb defused
        try:
            defused = self._events_with_rounds("bomb_defused")
            for _, row in defused.iterrows():
                tick = int(row["tick"])
                events.append(
                    BombEvent(
                        tick=tick,
                        round_num=int(row["round_num"]),
                        event_type="defuse",
                        player_steamid=str(row.get("user_steamid")),
                        player_name=row.get("user_name"),
                    )
                )
        except Exception as e:
            logger.warning(f"Could not read bomb_defused events: {e}")

        # Bomb exploded
        try:
            exploded = self._events_with_rounds("bomb_exploded")
            for _, row in exploded.iterrows():
                tick = int(row["tick"])
                events.append(
                    BombEvent(
                        tick=tick,
                        round_num=int(row["round_num"]),
                        event_type="explode",
                    )
                )
        except Exception as e:
            logger.warning(f"Could not read bomb_exploded events: {e}")

        return sorted(events, key=lambda e: e.tick)

    def get_player_frames(
        self,
        tick_interval: int = 1,
        rounds: list[int] | None = None,
    ) -> list[PlayerFrame]:
        """
        Get player state frames.

        Args:
            tick_interval: Sample every N ticks (1 = every tick)
            rounds: Only return frames for these rounds (None = all)

        Returns:
            List of PlayerFrame objects with all player states per tick
        """
        df = self.get_ticks(self.PLAYER_FIELDS)

        # Filter by rounds if specified
        if rounds:
            df = df[df["round_num"].isin(rounds)]

        # Sample ticks
        if tick_interval > 1:
            unique_ticks = df["tick"].unique()[::tick_interval]
            df = df[df["tick"].isin(unique_ticks)]

        # Group by tick and build frames
        frames = []
        for tick, group in df.groupby("tick"):
            players = []
            for _, row in group.iterrows():
                # Handle active_weapon - might be int (weapon ID) or string
                active_weapon = row.get("active_weapon")
                if active_weapon is not None and not isinstance(active_weapon, str):
                    active_weapon = str(active_weapon)

                players.append(
                    PlayerState(
                        tick=int(tick),
                        steamid=str(row["steamid"]),
                        name=row["name"],
                        team=self._normalize_team(row["team_name"]),
                        x=float(row["X"]),
                        y=float(row["Y"]),
                        z=float(row["Z"]),
                        health=int(row.get("health", 100)),
                        armor=int(row.get("armor_value", 0)),
                        has_helmet=bool(row.get("has_helmet", False)),
                        has_defuser=bool(row.get("has_defuser", False)),
                        is_alive=bool(row.get("is_alive", True)),
                        money=int(row.get("start_balance", 0)),
                        equipment_value=int(row.get("current_equip_value", 0)),
                        active_weapon=active_weapon,
                        round_num=int(row["round_num"]) if pd.notna(row["round_num"]) else None,
                    )
                )

            round_num = players[0].round_num if players else None
            frames.append(PlayerFrame(tick=int(tick), round_num=round_num, players=players))

        return frames

    def get_economy_by_round(self) -> dict[int, EconomyState]:
        """Get economy state at the start of each round."""
        if self._economy is not None:
            return self._economy

        rounds = self.get_rounds()
        economy_config = get_economy_config()
        eco_max = economy_config["buy_thresholds"]["eco_max"]
        force_max = economy_config["buy_thresholds"]["force_max"]

        economy = {}
        for round_state in rounds:
            # Get player data at freeze time end (buy phase complete)
            tick = round_state.freeze_end_tick or round_state.start_tick

            try:
                df = self._parser.parse_ticks(
                    ["steamid", "team_name", "start_balance", "current_equip_value"],
                    ticks=[tick],
                )
            except Exception:
                continue

            if df.empty:
                continue

            ct_data = df[df["team_name"].str.upper().str.contains("CT", na=False)]
            t_data = df[~df["team_name"].str.upper().str.contains("CT", na=False)]

            ct_money = {
                str(row["steamid"]): int(row["start_balance"]) for _, row in ct_data.iterrows()
            }
            t_money = {
                str(row["steamid"]): int(row["start_balance"]) for _, row in t_data.iterrows()
            }

            ct_equip = int(ct_data["current_equip_value"].sum()) if len(ct_data) > 0 else 0
            t_equip = int(t_data["current_equip_value"].sum()) if len(t_data) > 0 else 0

            ct_total = sum(ct_money.values())
            t_total = sum(t_money.values())
            ct_avg = ct_total / len(ct_money) if ct_money else 0
            t_avg = t_total / len(t_money) if t_money else 0

            # Classify buy type
            def classify_buy(avg: float, round_num: int) -> BuyType:
                if round_num in (1, 13):  # Pistol rounds
                    return BuyType.PISTOL
                if avg < eco_max:
                    return BuyType.ECO
                if avg < force_max:
                    return BuyType.FORCE
                return BuyType.FULL

            economy[round_state.round_num] = EconomyState(
                round_num=round_state.round_num,
                ct_economy=TeamEconomy(
                    team="CT",
                    round_num=round_state.round_num,
                    player_money=ct_money,
                    total_money=ct_total,
                    average_money=ct_avg,
                    equipment_value=ct_equip,
                    buy_type=classify_buy(ct_avg, round_state.round_num),
                ),
                t_economy=TeamEconomy(
                    team="T",
                    round_num=round_state.round_num,
                    player_money=t_money,
                    total_money=t_total,
                    average_money=t_avg,
                    equipment_value=t_equip,
                    buy_type=classify_buy(t_avg, round_state.round_num),
                ),
            )

        self._economy = economy
        return economy

    def get_match(self) -> Match:
        """Build complete Match object."""
        rounds = self.get_rounds()

        # Get players from first frame
        frames = self.get_player_frames(tick_interval=1000)
        first_frame = frames[0] if frames else None

        ct_players = {}
        t_players = {}
        if first_frame:
            for p in first_frame.players:
                if p.team == "CT":
                    ct_players[p.steamid] = p.name
                else:
                    t_players[p.steamid] = p.name

        # Final score
        ct_score = sum(1 for r in rounds if r.result and r.result.winner == "CT")
        t_score = sum(1 for r in rounds if r.result and r.result.winner == "T")

        return Match(
            demo_path=str(self.demo_path),
            map_name=self.map_name,
            team_ct=Team(players=ct_players),
            team_t=Team(players=t_players),
            rounds=rounds,
            ct_score=ct_score,
            t_score=t_score,
        )

    def _normalize_team(self, team_name: str | None) -> str:
        """Normalize team name to CT or T."""
        if not team_name:
            return "unknown"
        upper = team_name.upper()
        if "CT" in upper or "COUNTER" in upper:
            return "CT"
        if "T" in upper or "TERRORIST" in upper:
            return "T"
        return team_name
