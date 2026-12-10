"""Rule-based intent predictor — predicts player movement and actions without ML.

Uses pre-built position lookup cache for O(1) queries instead of
O(N) DataFrame scans on every request.
"""

import math
from typing import ClassVar

import pandas as pd

from .geometry import turn_angle


class RuleBasedIntentPredictor:
    """Predicts player intent using velocity extrapolation and zone graph.

    No ML, no training — predictions are computed live from parsed tick data.
    Builds a position cache on first use for fast lookups.
    """

    TEAM_CT = "CT"
    TEAM_T = "TERRORIST"

    ACTION_HOLDING = "holding"
    ACTION_PUSHING = "pushing"
    ACTION_ROTATING = "rotating"
    ACTION_FALLING_BACK = "falling_back"

    HOLDING_SPEED_THRESHOLD = 1.5
    PUSHING_DISPLACEMENT_MIN = 200
    ROTATING_DIR_CHANGE_MIN = math.radians(60)
    FALLING_BACK_DISPLACEMENT_MIN = 150

    HORIZONS: ClassVar[list[int]] = [64, 128, 192]

    def __init__(self, map_name: str):
        clean_name = map_name.replace("de_", "")
        self.map_name = f"de_{clean_name}"
        from .zone_graph import MapZoneGraph

        self.zone_graph = MapZoneGraph(self.map_name)

        # Position cache: (tick, steamid) -> (x, y, z, is_alive, team_name, name)
        self._cache: dict = {}
        self._cache_built = False

    def _build_cache(self, df: pd.DataFrame):
        """Build O(1) lookup cache from the full DataFrame.

        Called once on first prediction request. Converts 3M+ row
        DataFrame scans into hash-table lookups.
        """
        if self._cache_built:
            return

        for _, row in df.iterrows():
            key = (int(row["tick"]), str(row["steamid"]))
            self._cache[key] = (
                float(row["X"]),
                float(row["Y"]),
                float(row.get("Z", 0)),
                bool(row.get("is_alive", True)),
                str(row.get("team_name", "")),
                str(row.get("name", "Unknown")),
            )
        self._cache_built = True

    def _get_position(self, tick: int, steamid: str):
        """O(1) position lookup. Returns (x, y, z, is_alive, team, name) or None."""
        return self._cache.get((tick, str(steamid)))

    def predict(
        self,
        tick: int,
        df: pd.DataFrame,
        team_filter: str = "",
        steamid_filter: str = "",
    ) -> dict:
        """Predict intent for alive players at a given tick.

        Args:
            tick: Current game tick
            df: Full parsed DataFrame (used once to build cache)
            team_filter: 'CT' or 'TERRORIST' to filter, '' for all
            steamid_filter: specific steamid, '' for all
        """
        if not self._cache_built:
            self._build_cache(df)

        players, ct_alive, t_alive = self._alive_players_at(tick, team_filter, steamid_filter)
        predictions = [self._predict_player(p, tick, ct_alive, t_alive) for p in players]
        return {"tick": tick, "players": predictions}

    def _alive_players_at(
        self, tick: int, team_filter: str, steamid_filter: str
    ) -> tuple[list[dict], int, int]:
        """Alive players at a tick that pass the filters, plus alive counts per side.

        The counts only include players that pass the filters, as before.
        """
        players = []
        ct_alive = 0
        t_alive = 0
        for (cached_tick, steamid), (x, y, z, alive, team, name) in self._cache.items():
            if cached_tick != tick or not alive:
                continue
            if team_filter and team != team_filter:
                continue
            if steamid_filter and steamid != steamid_filter:
                continue

            is_ct = team == self.TEAM_CT
            players.append(
                {
                    "steamid": steamid,
                    "name": name,
                    "team": team,
                    "x": x,
                    "y": y,
                    "z": z,
                    "is_ct": is_ct,
                }
            )
            if is_ct:
                ct_alive += 1
            elif team == self.TEAM_T:
                t_alive += 1
        return players, ct_alive, t_alive

    def _predict_player(self, p: dict, tick: int, ct_alive: int, t_alive: int) -> dict:
        vel_x, vel_y = self._compute_velocity_fast(p["steamid"], tick)
        current_zone = self.zone_graph.get_zone(p["x"], p["y"])
        next_zone = self.zone_graph.predict_next_zone(
            current_zone, vel_x, vel_y, ct_alive, t_alive, p["is_ct"]
        )
        path = self._extrapolate_path(
            (p["x"], p["y"], p["z"]), (vel_x, vel_y), tick, current_zone, next_zone
        )
        action, _ = self._classify_action_fast(
            p["steamid"], tick, vel_x, vel_y, current_zone, p["is_ct"]
        )
        speed = math.sqrt(vel_x**2 + vel_y**2)

        action_probs = {"holding": 0.1, "pushing": 0.1, "rotating": 0.1, "falling_back": 0.1}
        action_probs[action] = 0.7

        return {
            "steamid": p["steamid"],
            "name": p["name"],
            "team": "CT" if p["is_ct"] else "T",
            "current_position": {"x": p["x"], "y": p["y"], "z": p["z"]},
            "predictions": path,
            "action": action,
            "action_probs": action_probs,
            "confidence": self._compute_confidence(speed, current_zone, next_zone, action),
            "current_zone": current_zone,
            "predicted_zone": next_zone,
        }

    def _compute_velocity_fast(self, steamid: str, tick: int) -> tuple[float, float]:
        """Fast velocity using cache lookups (no DataFrame scans)."""
        cur = self._get_position(tick, steamid)
        if cur is None:
            return (0.0, 0.0)
        cx, cy = cur[0], cur[1]

        vel_x_total = 0.0
        vel_y_total = 0.0
        weight_sum = 0.0

        lookbacks = [(4, 0.5), (8, 0.3), (16, 0.15), (32, 0.05)]
        for lookback, weight in lookbacks:
            prev = self._get_position(tick - lookback, steamid)
            if prev is not None:
                vel_x_total += weight * (cx - prev[0]) / lookback
                vel_y_total += weight * (cy - prev[1]) / lookback
                weight_sum += weight

        if weight_sum > 0:
            return (vel_x_total / weight_sum, vel_y_total / weight_sum)
        return (0.0, 0.0)

    def _classify_action_fast(
        self,
        steamid: str,
        tick: int,
        vel_x: float,
        vel_y: float,
        current_zone: str | None,
        is_ct: bool,
    ) -> tuple[str, float]:
        """Classify action using cache lookups."""
        speed = math.sqrt(vel_x**2 + vel_y**2)

        if speed < self.HOLDING_SPEED_THRESHOLD:
            return (self.ACTION_HOLDING, 0.7)

        cur = self._get_position(tick, steamid)
        fut = self._get_position(tick + 64, steamid)
        if cur is None or fut is None:
            return (self.ACTION_PUSHING, 0.5) if speed > 1.5 else (self.ACTION_HOLDING, 0.5)

        cx, cy = cur[0], cur[1]
        fx, fy = fut[0], fut[1]
        displacement = math.sqrt((fx - cx) ** 2 + (fy - cy) ** 2)

        enemy_spawn = self.zone_graph.get_spawn_zone(not is_ct)
        own_spawn = self.zone_graph.get_spawn_zone(is_ct)
        mid = self._get_position(tick + 32, steamid)
        direction_changed = (
            mid is not None
            and turn_angle((cx, cy), (mid[0], mid[1]), (fx, fy)) > self.ROTATING_DIR_CHANGE_MIN
        )
        return self._action_from_movement(
            displacement,
            toward_own=self._is_moving_toward(cx, cy, fx, fy, own_spawn),
            toward_enemy=self._is_moving_toward(cx, cy, fx, fy, enemy_spawn),
            direction_changed=direction_changed,
        )

    def _action_from_movement(
        self, displacement: float, toward_own: bool, toward_enemy: bool, direction_changed: bool
    ) -> tuple[str, float]:
        """(action, confidence) from where a player went over the next second."""
        if displacement < self.FALLING_BACK_DISPLACEMENT_MIN:
            return (self.ACTION_HOLDING, 0.7)
        if toward_own and displacement > self.FALLING_BACK_DISPLACEMENT_MIN:
            return (self.ACTION_FALLING_BACK, 0.65)
        if direction_changed and displacement > self.PUSHING_DISPLACEMENT_MIN:
            return (self.ACTION_ROTATING, 0.6)
        if toward_enemy and displacement > self.PUSHING_DISPLACEMENT_MIN:
            return (self.ACTION_PUSHING, 0.65)
        return (self.ACTION_PUSHING, 0.5)

    def _is_moving_toward(self, cx, cy, fx, fy, target_zone) -> bool:
        if target_zone is None:
            return False
        center = self.zone_graph._get_zone_center(target_zone)
        if center is None:
            return False
        start_dist = math.sqrt((center[0] - cx) ** 2 + (center[1] - cy) ** 2)
        end_dist = math.sqrt((center[0] - fx) ** 2 + (center[1] - fy) ** 2)
        return end_dist < start_dist

    def _extrapolate_path(
        self,
        position: tuple[float, float, float],
        velocity: tuple[float, float],
        tick: int,
        current_zone: str | None,
        next_zone: str | None,
    ) -> list[dict]:
        """Positions at +1/+2/+3 s: damped velocity, pulled toward the predicted next zone."""
        x, y, z = position
        vel_x, vel_y = velocity
        predictions = []
        labels = ["+1s", "+2s", "+3s"]
        for i, horizon in enumerate(self.HORIZONS):
            damping = 1.0 - (i * 0.25)
            adj_vel_x = vel_x * damping
            adj_vel_y = vel_y * damping

            if next_zone and next_zone != current_zone:
                center = self.zone_graph._get_zone_center(next_zone)
                if center:
                    pull = 0.15 * (1 + i)
                    dx = center[0] - x
                    dy = center[1] - y
                    dist = math.sqrt(dx**2 + dy**2)
                    if dist > 1:
                        adj_vel_x += pull * (dx / dist) * abs(vel_x)
                        adj_vel_y += pull * (dy / dist) * abs(vel_y)

            predictions.append(
                {
                    "horizon": labels[i],
                    "tick": tick + horizon,
                    "x": round(x + adj_vel_x * horizon, 1),
                    "y": round(y + adj_vel_y * horizon, 1),
                    "z": round(z, 1),
                }
            )
        return predictions

    def _compute_confidence(self, speed, current_zone, next_zone, action) -> float:
        conf = 0.5
        if speed > 2.0:
            conf += 0.15
        elif speed < 0.5:
            conf += 0.1
        if next_zone and next_zone != current_zone:
            conf += 0.1
        if action == self.ACTION_HOLDING:
            conf += 0.1
        elif action == self.ACTION_FALLING_BACK:
            conf -= 0.05
        return round(min(0.95, max(0.3, conf)), 2)
