import sys
from pathlib import Path

import pandas as pd
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Add src to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.models import RoundState
from src.parsers import DemoParser
from src.parsers.rounds import round_spans

PLAYER_FIELDS = ["tick", "steamid", "name", "team_name", "X", "Y", "Z", "is_alive"]

map_name = ""

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, replace with your frontend URL
    allow_methods=["*"],
    allow_headers=["*"],
)

df = pd.DataFrame()  # one row per player per tick, with a round_num column (0 = warmup)
parser: DemoParser | None = None
rounds: list[RoundState] = []


def current_round_spans() -> list[tuple[int, int, int]]:
    """(round_num, start_tick, span_end_tick) for the loaded demo; [] before loading."""
    if df.empty:
        return []
    return round_spans(rounds, int(df["tick"].max()))


@app.get("/api/state/{tick}")
async def get_tick_state(tick: int):
    global df
    if df.empty:
        return {"error": "No data loaded"}

    # Filter for just the players at this specific tick
    # round_num is for filtering; it isn't part of this response
    tick_data = df[df["tick"] == tick].drop(columns="round_num")
    # Steamids are 64-bit; as JSON numbers they lose precision in JavaScript.
    tick_data["steamid"] = tick_data["steamid"].astype(str)
    return tick_data.to_dict(orient="records")


@app.get("/api/map")
async def get_map():
    return {"map_name": map_name}


@app.get("/api/players")
async def get_players():
    global df
    if df.empty:
        return {"error": "No data loaded"}
    players = df[["steamid", "name", "team_name"]].drop_duplicates(subset="steamid").copy()
    # Convert steamid to string to avoid JavaScript precision loss (steamids are 64-bit ints)
    players["steamid"] = players["steamid"].astype(str)
    return players.to_dict(orient="records")


@app.get("/api/rounds")
async def get_rounds():
    """Return available rounds with their tick ranges."""
    if df.empty:
        return {"rounds": []}
    return {
        "rounds": [
            {"round_num": round_num, "start_tick": start, "end_tick": end}
            for round_num, start, end in current_round_spans()
        ]
    }


@app.get("/api/heatmap")
async def get_heatmap(steamid: str = "", team: str = "", sample_rate: int = 64, round_num: int = 0):
    """
    Returns sampled alive positions.
    - steamid: filter by player (empty = all players)
    - team: filter by team "CT" or "T" (empty = both teams)
    - sample_rate: sample every N rows
    - round_num: filter to specific round (0 = all rounds excluding warmup)
    """
    global df
    if df.empty:
        return {"error": "No data loaded"}

    # Start with alive players only
    player_data = df[df["is_alive"].eq(True)]

    # Filter by player if specified
    if steamid:
        player_data = player_data[player_data["steamid"].astype(str) == steamid]

    # Filter by team if specified
    if team:
        player_data = player_data[player_data["team_name"] == team]

    if player_data.empty:
        return {"positions": [], "steamid": steamid, "team": team, "round_num": round_num}

    # Filter by round if specified, otherwise exclude warmup (round 0)
    if round_num > 0:
        player_data = player_data[player_data["round_num"] == round_num]
    else:
        player_data = player_data[player_data["round_num"] > 0]

    if player_data.empty:
        return {"positions": [], "steamid": steamid, "team": team, "round_num": round_num}

    # Sample evenly across the match
    sampled = player_data.iloc[::sample_rate]

    return {
        "steamid": steamid or "all",
        "team": team or "all",
        "round_num": round_num,
        "positions": sampled[["X", "Y"]].to_dict(orient="records"),
    }


def load_and_start(demo_path: str):
    global df, map_name, parser, rounds
    print(f"Parsing demo: {demo_path}")

    parser = DemoParser(demo_path)
    print("Extracting ticks... this may take a moment.")
    df = parser.get_ticks(PLAYER_FIELDS)
    print(f"Ready! Loaded {len(df)} rows.")

    map_name = parser.map_name
    print(f"Map: {map_name}")

    rounds = parser.get_rounds()
    print(f"Rounds: {len(rounds)}")

    uvicorn.run(app, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python examples/position_analysis.py <demo_path>")
        print("Example: python examples/position_analysis.py data/demos/match.dem")
        sys.exit(1)

    load_and_start(sys.argv[1])
