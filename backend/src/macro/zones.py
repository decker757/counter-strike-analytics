"""Vectorised zone lookup and lane groupings for team-level macro analysis.

Zone rectangles and bombsite centres come from ``config/maps/<map>.yaml``.
Lane groupings (which zones count as "pressuring A", "CT forward", ...) come
from ``config/maps/<map>_macro.json``. A map without a macro file is
unsupported.

This deliberately does not import ``src.ml.intent``: that package's
``__init__`` pulls in torch. The yaml is the same source the intent zone graph
copied its rectangles from, and zones are matched in the same order (first
containing rectangle wins, otherwise nearest centre), so both modules put a
point in the same zone.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml

CONFIG_DIR = Path(__file__).resolve().parent.parent.parent / "config" / "maps"


def normalize_map_name(map_name: str) -> str:
    return f"de_{map_name.removeprefix('de_')}"


def has_macro_config(map_name: str, config_dir: Path = CONFIG_DIR) -> bool:
    name = normalize_map_name(map_name)
    return (config_dir / f"{name}_macro.json").exists() and (config_dir / f"{name}.yaml").exists()


@dataclass(frozen=True)
class SiteLanes:
    site_zones: frozenset[str]
    pressure_zones: frozenset[str]
    ct_side_zones: frozenset[str]


class MacroMap:
    """Zone rectangles plus the lane groupings the phase tagger reasons over."""

    def __init__(self, map_name: str, config_dir: Path = CONFIG_DIR):
        self.map_name = normalize_map_name(map_name)
        yaml_path = config_dir / f"{self.map_name}.yaml"
        macro_path = config_dir / f"{self.map_name}_macro.json"
        if not macro_path.exists():
            raise FileNotFoundError(f"No macro config for {self.map_name}: {macro_path}")

        with open(yaml_path) as f:
            map_cfg = yaml.safe_load(f)
        with open(macro_path) as f:
            macro_cfg = json.load(f)

        self.zone_ids: list[str] = []
        rects = []
        for zone_id, zone in map_cfg["zones"].items():
            b = zone["bounds"]
            self.zone_ids.append(zone_id)
            rects.append((b["min_x"], b["max_x"], b["min_y"], b["max_y"]))
        self._rects = np.array(rects, dtype=float)
        self._centers = np.column_stack(
            [
                (self._rects[:, 0] + self._rects[:, 1]) / 2,
                (self._rects[:, 2] + self._rects[:, 3]) / 2,
            ]
        )
        self._code = {z: i for i, z in enumerate(self.zone_ids)}

        self.bombsite_centers: dict[str, tuple[float, float]] = {
            site: (float(s["center"]["x"]), float(s["center"]["y"]))
            for site, s in map_cfg.get("bombsites", {}).items()
        }

        self.sites: dict[str, SiteLanes] = {}
        for site, lanes in macro_cfg["sites"].items():
            self.sites[site] = SiteLanes(
                site_zones=frozenset(self._checked(lanes["site_zones"])),
                pressure_zones=frozenset(self._checked(lanes["pressure_zones"])),
                ct_side_zones=frozenset(self._checked(lanes["ct_side_zones"])),
            )
        self.ct_forward_zones = frozenset(self._checked(macro_cfg["ct_forward_zones"]))

    def _checked(self, zones: list[str]) -> list[str]:
        unknown = [z for z in zones if z not in self._code]
        if unknown:
            raise ValueError(f"{self.map_name}_macro.json names unknown zones: {unknown}")
        return zones

    def codes(self, zones: frozenset[str] | set[str]) -> np.ndarray:
        return np.array([self._code[z] for z in zones], dtype=np.int16)

    def locate(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Zone code for each point: first containing rectangle, else nearest centre."""
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        out = np.full(len(x), -1, dtype=np.int16)
        for i, (x0, x1, y0, y1) in enumerate(self._rects):
            hit = (out == -1) & (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
            out[hit] = i
        miss = out == -1
        if miss.any():
            dx = x[miss, None] - self._centers[None, :, 0]
            dy = y[miss, None] - self._centers[None, :, 1]
            out[miss] = np.argmin(dx * dx + dy * dy, axis=1)
        return out

    def nearest_site(self, x: float, y: float) -> str | None:
        if not self.bombsite_centers:
            return None
        return min(
            self.bombsite_centers,
            key=lambda s: (
                (self.bombsite_centers[s][0] - x) ** 2 + (self.bombsite_centers[s][1] - y) ** 2
            ),
        )
