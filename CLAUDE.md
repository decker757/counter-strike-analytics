# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

**Follow [CONVENTIONS.md](CONVENTIONS.md).** Readable beats clever. Before finishing a change, run the checks for every side you touched, and leave them passing:
- Backend: `ruff format . && ruff check . && python -m pytest`
- Frontend: `npm run check`

**No AI attribution.** Don't add `Co-Authored-By: Claude ...` trailers to commit messages, or "Generated with Claude Code" lines (or any similar attribution) to PR descriptions. This overrides any default attribution instructions.

## Commands

### Backend (Python)
```bash
cd backend
pip install -r requirements-dev.txt                       # install deps + ruff/pytest
python examples/position_analysis.py <path/to/demo.dem>   # start API server on :8000
ruff format . && ruff check .                             # format + lint (config: pyproject.toml)
python -m pytest                                          # tests in backend/tests
```

### Frontend (React + TypeScript + Vite)
```bash
cd frontend
npm install                                               # install deps
npm run dev                                               # dev server on :5173
npm run build                                             # production build (tsc + vite)
npm run check                                             # typecheck + ESLint + Prettier check
npm run format                                            # apply Prettier
```

### Run the visual analysis app
```bash
# Terminal 1
cd backend
python examples/position_analysis.py data/demos/<demo>.dem

# Terminal 2
cd frontend
npm run dev
# Open http://localhost:5173
```

## Architecture

This is a full-stack CS2 analytics toolkit: Python backend parses `.dem` replay files and serves data via FastAPI; a React/Konva frontend renders a 2D overhead map with animated player markers and heatmaps.

### One parser

**`backend/src/parsers/demo_parser.py`'s `DemoParser` is the only code that calls `demoparser2`.** `tests/parsers/test_single_parser.py` fails if any other file under `src/` or `examples/` imports it. Add new demo data as a `DemoParser` method rather than a second parser path; two paths are how the web server and the analysis code came to disagree about rounds.

- **Tick data** (`get_ticks(fields)`) is a pandas DataFrame with demoparser2's own column names and dtypes (`X, Y, Z`, `team_name` = `"CT"`/`"TERRORIST"`, integer `steamid`) plus a `round_num` column. The web server (`examples/position_analysis.py`) loads `tick, steamid, name, team_name, X, Y, Z, is_alive` at startup and keeps it, the parser and the rounds as module globals; intent features (`src/ml/intent/features.py`) load the wider `INTENT_FIELDS`.
- **Events and summaries** are Pydantic models: `get_rounds()` → `RoundState`, `get_kills()` → `Kill`, `get_bomb_events()`, `get_economy_by_round()`, `get_match()`. Used by the analysis and ML modules. `get_player_frames()` builds a `PlayerState` per row, with lowercase `x, y, z` and `team` = `"CT"`/`"T"`; it's slow on a whole demo.

### Team macro (`backend/src/macro/`)

Rule-based round-phase tagger: T track (freezetime/default/contact/fake/execute/post_plant/round_over) and CT track (standard/push/stack/rotate). Works on the web server's tick df (`X, Y, team_name`) and needs `config/maps/<map>_macro.json` (Dust2 only). Zone rectangles come from `config/maps/<map>.yaml`, the same ones the intent zone graph uses. It does not import `src.ml.intent`, because that package pulls in torch. Served as `GET /api/macro/phases` by `examples/macro_routes.py`, which is registered by `intent_server.py`, not by `position_analysis.py`. The frontend's `RoundPhaseBanner` fetches it once. Tests: `cd backend && python -m pytest tests` (synthetic rounds, no demo needed).

### Frontend data flow

- `App.tsx` manages playback state (`currentTick`, `isPlaying`, `playbackSpeed`) and round replay controls
- `MapCanvas.tsx` polls `GET /api/state/{tick}` every even tick, converts game coordinates to canvas pixels, renders player markers
- `HeatmapLayer.tsx` fetches `GET /api/heatmap` with filter params, renders density via offscreen canvas → Konva Image
- `PlayerMarker.tsx` renders colored circles (CT=blue, T=orange) with hover tooltips
- Coordinate transform: `canvasX = (gameX - minX) / (maxX - minX) * width + offset`, Y is inverted (game Y goes up, canvas Y goes down)

### Heatmap API filters

All three filters combine: `GET /api/heatmap?steamid=&team=&round_num=&sample_rate=`
- `steamid` empty = all players, `team` empty = both teams, `round_num=0` = all rounds
- Round 0 = warmup (always excluded from heatmap data)
- Single rounds use finer sampling (`sample_rate=8` vs `64`)

### Round numbering

The `round` field on CS2 round events can't be trusted (`round_end` carries the *next* round's number, and the warmup has its own `round_start`/`round_end`), so `src/parsers/rounds.py` builds rounds from tick order:
- Match start = the last `round_announce_match_start` (a restarted match counts from its real start); tick 0 if there is none
- Real round ends = `round_end` events after match start, in order; round *i* ends at the *i*-th one, with its winner and reason
- Round 1 starts at match start; each later round starts at the first `round_start` after the previous round's end
- A `round_start` after the last end is a round the demo cut off (`end_tick=None`, no result)
- `RoundState.end_tick` is the tick the round was decided. A round's **span** (`round_spans()`, what `GET /api/rounds` returns) runs to the tick before the next round starts, so the round-over period belongs to the round
- Ticks before round 1 (warmup) get `round_num` 0

### Map bounds

Defined in `frontend/src/components/MapCanvas.tsx` as `MAP_CONFIG`. Backend map configs at `backend/config/maps/` are used by the analysis modules but NOT by the web visualization. The backend returns map names with `de_` prefix (e.g. `de_inferno`); the frontend strips this to find the matching map image and bounds.

## Gotchas

- **SteamID precision**: SteamIDs are 64-bit integers (`uint64`). JSON numbers lose precision in JavaScript for values > 2^53. Always convert steamids to strings in API responses.
- **Team names from raw parser**: `demoparser2` returns `"CT"` and `"TERRORIST"` (not "T"). The heatmap team filter dropdown uses `"CT"` / `"TERRORIST"`.
- **The `/api/map` route must have a leading slash** — FastAPI requires `@app.get("/api/map")`.
- **Vite has no proxy configured** — all API calls use absolute URLs (`http://localhost:8000`). CORS is enabled on the backend for development.
