"""Team-level macro API routes (round-phase tagger).

Registers on the FastAPI app from position_analysis.py, like intent_routes.py.
Phases are computed once, on the first request, from the loaded tick data and
cached for the rest of the session.

    GET /api/macro/phases?round_num=0   all rounds (0) or one round
"""

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import examples.position_analysis as pa
from src.macro import MacroMap, RoundPhaseTagger, has_macro_config
from src.macro.phase_tagger import TICKRATE

_lock = threading.Lock()
_cache: dict = {"map": None, "rounds": None}


def _load_plants(macro: MacroMap) -> list[dict]:
    """Bomb plants, with the site taken from the planter's position."""
    if pa.parser is None:
        print("[macro] No demo loaded; tagging without bomb plants")
        return []

    df = pa.df
    plants = []
    for event in pa.parser.get_bomb_events():
        if event.event_type != "plant":
            continue
        at_tick = df[df["tick"] == event.tick]
        planter = at_tick[at_tick["steamid"].astype(str) == str(event.player_steamid)]
        if planter.empty:
            continue
        site = macro.nearest_site(float(planter["X"].iloc[0]), float(planter["Y"].iloc[0]))
        if site:
            plants.append({"tick": event.tick, "site": site})
    return plants


def _get_rounds() -> list[dict] | None:
    map_name = pa.map_name
    with _lock:
        if _cache["map"] == map_name and _cache["rounds"] is not None:
            return _cache["rounds"]
        if not has_macro_config(map_name):
            return None
        tagger = RoundPhaseTagger(map_name)
        plants = _load_plants(tagger.macro)
        spans = pa.current_round_spans()
        round_count = len(spans)
        print(f"[macro] Tagging {round_count} rounds on {map_name} ({len(plants)} plants)...")
        rounds = [r.to_dict() for r in tagger.tag_match(pa.df, spans, plants)]
        _cache.update(map=map_name, rounds=rounds)
        print("[macro] Done")
        return rounds


@pa.app.get("/api/macro/phases")
def get_macro_phases(round_num: int = 0):
    """Round phases for both sides. Sync def: FastAPI runs it in a worker thread."""
    if pa.df.empty:
        return {"error": "No data loaded", "supported": False, "rounds": []}
    rounds = _get_rounds()
    if rounds is None:
        return {
            "map": pa.map_name,
            "supported": False,
            "reason": f"No macro config for {pa.map_name} (only de_dust2 so far)",
            "rounds": [],
        }
    if round_num > 0:
        rounds = [r for r in rounds if r["round_num"] == round_num]
    return {"map": pa.map_name, "supported": True, "tickrate": TICKRATE, "rounds": rounds}
