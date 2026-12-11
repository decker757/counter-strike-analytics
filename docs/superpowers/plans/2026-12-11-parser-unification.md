# Parser Unification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `DemoParser` the only caller of `demoparser2`, with one tick-ordered round builder that every consumer shares.

**Architecture:** A new pure module `src/parsers/rounds.py` builds rounds from event DataFrames and maps ticks to rounds. `DemoParser` wraps it and gains `get_ticks()`. The web server, macro routes, LLM routes and intent features stop calling `demoparser2` and stop computing round ranges themselves.

**Tech Stack:** Python 3.11+, pandas, numpy, demoparser2 ≥ 0.42.2, FastAPI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-parser-unification-design.md`

## Global Constraints

- No direct `demoparser2` import outside `backend/src/parsers/demo_parser.py`.
- Tick DataFrame keeps its current columns and dtypes (`X`, `Y`, `Z`, `team_name` with `"CT"`/`"TERRORIST"`, integer `steamid`); `round_num` is the only added column.
- API responses keep their shape. `/api/state/{tick}` must not gain a `round_num` key.
- `/api/rounds` on the Dust2 demo returns the same 24 rounds and tick ranges as before.
- `RoundState.end_tick` = tick of the deciding `round_end` event. A round's span runs to the tick before the next round starts, or to the demo's last tick.
- Follow `CONVENTIONS.md`: named constants, docstrings, type hints, no `iterrows()` on tick-sized data.
- Checks before every commit: `cd backend && ruff format . && ruff check . && python -m pytest`.

## Review Focus

1. **Demo recorded without a warmup** (first `round_end` is a real round, no pre-match `round_start`): every round must still have `start_tick < end_tick`. Tested in Task 1 (`test_no_warmup_no_match_start`).
2. **Match restarted** (two `round_announce_match_start` events, `round_end`s between them): rounds count from the last restart only. Tested in Task 1 (`test_restarted_match_uses_last_start`).
3. **Demo cut mid-round:** the final round appears with `end_tick=None` and `result=None`, and `/api/rounds` still gives it a span to the last tick. Tested in Task 1 (`test_demo_cut_mid_round`) and Task 3 (`test_rounds_route_returns_spans`).
4. **Ticks after a round is decided but before the next starts** (the round-over period) belong to that round, not round 0. Otherwise macro's `round_over` phase and the heatmap lose them. Tested in Task 1 (`test_rounds_for_ticks`).
5. **Duplicate `round_end` events at the same tick** (seen in CS2 demos): counted once. Tested in Task 1 (`test_duplicate_round_end_counted_once`).

---

### Task 0: Capture baselines from the current code

**Files:** none committed. Baselines go in the session scratchpad, at path `$BASE` below.

- [ ] **Step 1:** Start the server on the unchanged branch: `cd backend && python examples/intent_server.py data/demos/fut-vs-natus-vincere-m2-dust2.dem`. Record the seconds from launch until `/api/map` answers.
- [ ] **Step 2:** Save `/api/rounds`, `/api/macro/phases` and `/api/heatmap?round_num=5&sample_rate=8` to `$BASE/rounds.json`, `$BASE/macro.json` and `$BASE/heatmap5.json` with `curl -s`. Record the heatmap's `time_total`.
- [ ] **Step 3:** Stop the server.

### Task 1: Round builder module

**Files:**
- Create: `backend/src/parsers/rounds.py`
- Modify: `backend/tests/parsers/test_events.py` (import `parse_round_end_reason` from `src.parsers.rounds` instead of `DemoParser._parse_round_end_reason`)
- Test: `backend/tests/parsers/test_rounds.py`

**Interfaces:**
- Produces:
  - `build_rounds(match_starts: pd.DataFrame, round_starts: pd.DataFrame, round_ends: pd.DataFrame, freeze_ends: pd.DataFrame) -> list[RoundState]`. Every frame has a `tick` column; `round_ends` also has `winner` and `reason`. An empty frame means the event is absent.
  - `parse_round_end_reason(reason: str, winner: str) -> RoundEndReason`, moved from `DemoParser` together with `_REASON_KEYWORDS` and `_ELIMINATION_BY_WINNER`.
  - `round_spans(rounds: list[RoundState], last_tick: int) -> list[tuple[int, int, int]]`, giving `(round_num, start_tick, span_end_tick)`.
  - `rounds_for_ticks(rounds: list[RoundState], ticks: pd.Series) -> pd.Series`, an int round number per tick with 0 before round 1.

- [ ] **Step 1: Write the failing tests** in `test_rounds.py`. Use a helper that builds the Dust2-shaped event frames:
  - `round_starts` ticks `[1, 1024, 6476]`
  - `round_ends` rows `(576, "CT", "ct_killed")`, `(6028, "CT", "t_killed")`, `(13410, "T", "ct_killed")`
  - `match_starts` tick `[2304]`
  - `freeze_ends` ticks `[2304, 7756, 15138]`

  Tests:
  - `test_dust2_shaped_rounds`: 2 rounds; `(round_num, start_tick, end_tick)` == `(1, 2304, 6028)`, `(2, 6476, 13410)`; winners `CT`, `T`; round 2 scores `ct_score == 1`, `t_score == 1`; `freeze_end_tick` == `2304`, `7756`.
  - `test_no_warmup_no_match_start`: empty `match_starts`, no tick-576 end, `round_starts` `[0, 6476]`. Rounds `(1, 0, 6028)`, `(2, 6476, 13410)`.
  - `test_restarted_match_uses_last_start`: `match_starts` `[2304, 6100]`, with the 6028 end treated as pre-restart. Exactly 1 round, starting at 6100 and ending at 13410.
  - `test_demo_cut_mid_round`: add `round_start` 13858 with no later end. The last round is `(3, 13858, None)` with `result is None`.
  - `test_duplicate_round_end_counted_once`: the 6028 row appears twice. Still 2 rounds.
  - `test_round_spans`: for the Dust2 rounds with `last_tick=20000`, the result is `[(1, 2304, 6475), (2, 6476, 20000)]`.
  - `test_rounds_for_ticks`: ticks `[0, 2303, 2304, 6100, 6475, 6476, 19999]` → `[0, 0, 1, 1, 1, 2, 2]`. Ticks 6100 and 6475 are in round 1's round-over period.

- [ ] **Step 2: Run and see them fail.** Run `cd backend && python -m pytest tests/parsers/test_rounds.py -v`. Expected: ImportError on `src.parsers.rounds`.
- [ ] **Step 3: Implement `rounds.py`.** Follow the spec's "Round builder" rules 1–6.
  - Match start is the max tick of `match_starts`. If that frame is empty, use 0 and log a warning with `loguru`.
  - Real ends are `round_ends` with `tick > match_start`, de-duplicated on `tick` and sorted.
  - The round-*i* start for *i* ≥ 2 is the first `round_starts` tick strictly greater than the previous end; if there is none, use the previous end + 1.
  - `rounds_for_ticks` uses `np.searchsorted(start_ticks, ticks, side="right") - 1`, with negative indexes mapping to 0.
  - Winner normalisation is the same as today: upper-case, and anything other than `CT`/`T` becomes `"unknown"`.
- [ ] **Step 4: Point `test_events.py` at `parse_round_end_reason`.** Change its import and assertion.
- [ ] **Step 5: Run.** Run `python -m pytest tests/parsers -v`. Expected: all pass.
- [ ] **Step 6: Commit.** Message: `Add tick-ordered round builder`.

### Task 2: `DemoParser` on the round builder

**Files:**
- Modify: `backend/src/parsers/demo_parser.py`
  - `get_rounds` (lines 86–171): replace.
  - `_parse_round_end_reason` (174–181) and `_tick_to_round` (463–468): delete.
  - `get_kills`, `get_bomb_events`, `get_player_frames`: use the new mapping.
- Test: `backend/tests/parsers/test_demo_parser_real_demo.py`

**Interfaces:**
- Consumes: `build_rounds`, `round_spans`, `rounds_for_ticks` from Task 1.
- Produces:
  - `DemoParser.get_rounds() -> list[RoundState]`, still memoised in `self._rounds`.
  - `DemoParser.get_ticks(fields: list[str]) -> pd.DataFrame`: raw `parse_ticks(fields)` output plus `round_num`.
  - `DemoParser.round_spans(last_tick: int) -> list[tuple[int, int, int]]`
  - `DemoParser.rounds_for_ticks(ticks: pd.Series) -> pd.Series`

- [ ] **Step 1: Write the failing test.** The module starts with `pytestmark = pytest.mark.skipif(not DEMO.exists(), reason="demo not present")`, where `DEMO = Path(__file__).parents[2] / "data/demos/fut-vs-natus-vincere-m2-dust2.dem"`. It uses a module-scoped `parser` fixture.
  - `test_rounds_are_ordered`: `len(rounds) == 24`; for every round, `start_tick < end_tick`; `rounds[-1].result.ct_score == 15` and `t_score == 9`.
  - `test_spans_match_previous_api`: `parser.round_spans(213254)` has 24 entries; `[0] == (1, 2304, 6475)`, `[1] == (2, 6476, 13857)`, `[-1] == (24, 207324, 213254)`.
  - `test_kills_land_in_rounds`: `sum(k.round_num == 0 for k in parser.get_kills()) == 2`. These are the two warmup kills.
  - `test_get_ticks_adds_round_num`: `get_ticks(["tick", "X"])` has columns `{"tick", "X", "round_num"}`, and the row at tick 6100 has `round_num == 1`.
- [ ] **Step 2: Run and see it fail.** Run `python -m pytest tests/parsers/test_demo_parser_real_demo.py -v`. Expected: `test_rounds_are_ordered` fails with 25 rounds.
- [ ] **Step 3: Implement.**
  - `get_rounds` parses `round_announce_match_start`, `round_start`, `round_end` and `round_freeze_end`. Use an empty `pd.DataFrame(columns=["tick"])` for any event that raises or is missing.
  - `get_kills` and `get_bomb_events` compute `round_num` with `rounds_for_ticks` over the event ticks.
  - In `get_bomb_events`, compute `rounds` once at the top. This fixes the defuse and explode blocks, which reference `rounds` from the plant block.
  - `get_player_frames` uses `get_ticks(self.PLAYER_FIELDS)` instead of its own `apply`.
- [ ] **Step 4: Run.** Run `python -m pytest -v`. Expected: all pass, and the real-demo tests pass locally.
- [ ] **Step 5: Commit.** Message: `Route DemoParser rounds through the round builder`.

### Task 3: Web server, macro and LLM routes on `DemoParser`

**Files:**
- Modify: `backend/examples/position_analysis.py`
- Modify: `backend/examples/macro_routes.py`
  - delete `set_demo_path`, `_demo_path` and `_round_ranges`
  - `_load_plants` uses the parser
- Modify: `backend/examples/llm_routes.py` (lines 131–150: round info from spans)
- Modify: `backend/examples/intent_server.py` (drop the `macro_routes.set_demo_path` call)
- Test: `backend/tests/examples/test_api_routes.py`

**Interfaces:**
- Consumes: `DemoParser.get_ticks`, `get_rounds`, `get_bomb_events` from Task 2, and `round_spans` from Task 1.
- Produces, as `position_analysis` module globals:
  - `parser: DemoParser | None`
  - `rounds: list[RoundState]`
  - `current_round_spans() -> list[tuple[int, int, int]]`, which returns `round_spans(rounds, int(df["tick"].max()))`, or `[]` when `df` is empty.

  Removed: `tick_boundaries`, `round_numbers`, `available_rounds`, `_get_round_for_tick`.

- [ ] **Step 1: Update the fixture and write the failing tests.**
  - The fixture's df gains `round_num` and a few more rows:
    - ticks 900 (round 0), 1000 and 1001 (round 1), 3000 (round 2)
    - `monkeypatch.setattr(pa, "rounds", [...])` with two `RoundState`s: `(1, start 1000, end 2500)` and `(2, start 3000, end None)`
  - `test_rounds_route_returns_spans`: `/api/rounds` returns `[{"round_num": 1, "start_tick": 1000, "end_tick": 2999}, {"round_num": 2, "start_tick": 3000, "end_tick": 3000}]`.
  - `test_heatmap_round_filter_uses_round_num`: `/api/heatmap?round_num=2&sample_rate=1` returns exactly 1 position; `round_num=0` returns 3, excluding the tick-900 warmup row.
  - `test_state_has_no_round_num`: `"round_num" not in client.get("/api/state/1000").json()[0]`.
- [ ] **Step 2: Run and see it fail.** Run `python -m pytest tests/examples -v`. Expected: failures on `pa.rounds` / `/api/rounds`.
- [ ] **Step 3: Implement.**
  - `load_and_start` creates `parser = DemoParser(demo_path)`, sets `df = parser.get_ticks(PLAYER_FIELDS)`, `rounds = parser.get_rounds()`, and `map_name = parser.map_name`.
  - `/api/rounds` maps `current_round_spans()` to the existing dicts.
  - The heatmap filters `player_data["round_num"] == round_num` (or `> 0`).
  - `/api/state` drops `round_num` before `to_dict`.
  - `_load_plants` iterates `pa.parser.get_bomb_events()` where `event_type == "plant"` and matches the planter by `player_steamid` against the tick df, as today. It returns `[]` when `pa.parser is None`.
  - `llm_routes` looks up `round_num` in `pa.current_round_spans()`.
- [ ] **Step 4: Run.** Run `python -m pytest -v`. Expected: all pass.
- [ ] **Step 5: Verify live against Task 0's baselines.** Start the server on the demo, then:
  - `diff <(curl -s localhost:8000/api/rounds) $BASE/rounds.json` prints nothing.
  - The same holds for `/api/macro/phases` and for `/api/heatmap?round_num=5&sample_rate=8`.
  - The heatmap's `time_total` is below the Task 0 value.
  - `/api/state/50000` has no `round_num` key.
  - Startup-to-ready time is within about 1 s of the Task 0 value.
- [ ] **Step 6: Commit.** Message: `Serve rounds and ticks from DemoParser`.

### Task 4: Intent features on `DemoParser`, and a guard against new raw parsers

**Files:**
- Modify: `backend/src/ml/intent/features.py`
  - remove the `RawDemoParser` import (line 12)
  - rewrite `parse()` (lines 155–170) and the class docstring (lines 142–145)
- Test: `backend/tests/parsers/test_single_parser.py`

**Interfaces:**
- Consumes: `DemoParser.get_ticks` from Task 2.

- [ ] **Step 1: Write the failing test** `test_only_demo_parser_imports_demoparser2`. It reads every `*.py` file under `backend/src` and `backend/examples` and asserts the set of files containing the text `demoparser2` is `{Path("src/parsers/demo_parser.py")}`. Paths are relative to `BACKEND = Path(__file__).parents[2]`.
- [ ] **Step 2: Run and see it fail.** Run `python -m pytest tests/parsers/test_single_parser.py -v`. Expected: FAIL listing `src/ml/intent/features.py`, plus any comment mentions.
- [ ] **Step 3: Implement.**
  - `parse()` returns `DemoParser(self.demo_path).get_ticks(INTENT_FIELDS)` and keeps its log line.
  - Reword the comments in `features.py` that mention `demoparser2` to say "the demo parser".
- [ ] **Step 4: Run.** Run `python -m pytest -v`. Expected: all pass.
- [ ] **Step 5: Verify live.** Start the server on the demo and call `curl /api/intent/50000`. Expected: HTTP 200 with 10 players.
- [ ] **Step 6: Commit.** Message: `Parse intent features through DemoParser`.

### Task 5: Docs and final checks

**Files:**
- Modify: `CLAUDE.md` (sections "Two separate parser paths", "Team macro", "Round numbering")

- [ ] **Step 1: Rewrite the `CLAUDE.md` sections.**
  - **"Two separate parser paths"** becomes "One parser". Say that `DemoParser` is the only `demoparser2` caller and that tick data is a DataFrame with the raw column names plus `round_num`. Name the guard test.
  - **"Round numbering"** states the tick-ordered rules:
    - match start = the last `round_announce_match_start`
    - real ends = `round_end` events after it
    - each round starts at the first `round_start` after the previous end
    - spans run to the next start; `end_tick` is the deciding event
  - **"Team macro"**: drop its mention of a raw-parser df, and keep the column names.
- [ ] **Step 2: Run all checks.**
  - Run `cd backend && ruff format . && ruff check . && python -m pytest`, then `cd ../frontend && npm run check`.
  - Expected: all pass, and the frontend is unchanged.
- [ ] **Step 3: Check the bug journal.** Compare the diff against the Prevention lines in `~/.claude/bug-journal/counter-strike-analytics.md` and `general.md`. In particular, `/api/intent/{tick}` must still be registered after the static intent routes.
- [ ] **Step 4: Commit.** Message: `Document the single parser and round rules`.
