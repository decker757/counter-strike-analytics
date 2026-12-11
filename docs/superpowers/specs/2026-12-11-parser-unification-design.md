# Parser unification: one parser, one definition of a round

Date: 2026-12-11 · Status: draft, awaiting approval

## Why

The project's `DemoParser` (`backend/src/parsers/demo_parser.py`) gets rounds wrong on
current CS2 demos. On `fut-vs-natus-vincere-m2-dust2.dem`:

- `get_rounds()` returns 25 rounds, and in 24 of them `end_tick < start_tick`. It pairs
  `round_start` and `round_end` by their `round` field, but `round_end` round N ends real
  round N-1, and the warmup's `round_end` (tick 576, `round=1`) is counted as a round.
- `_tick_to_round` then maps 161 of 174 kills to round 0, so every per-round number
  (stats, economy, momentum, PR #12's winner attribution) is wrong.

The web server (`examples/position_analysis.py`) has its own, correct round logic, so the
two paths disagree. There are four places that call `demoparser2` directly: the web
server, `examples/macro_routes.py` (bomb plants), `src/ml/intent/features.py` (intent
fields) and `DemoParser` itself.

The next roadmap items (stat cards, economy timeline, match dashboard) are all per-round,
so they need one correct definition of a round first. Speed is not the reason: parsing
this demo takes about 3 s.

## Goals

1. `DemoParser` is the only code that calls `demoparser2`.
2. One round builder, correct on current demos, used by everything: the API, macro, LLM
   routes, analysis and ML.
3. Tick data carries a `round_num` column, so nobody maps ticks to rounds by hand.

## Non-goals

- Parquet parse cache. It saves about 2 s per start; revisit when demo libraries make it matter.
- Renaming columns (`X` → `x`, `team_name` → `team`, `"TERRORIST"` → `"T"`). That touches
  the frontend, macro tagger and intent code and is a separate change.
- Pydantic objects per tick row, and speeding up `get_player_frames`.
- The 28 s first intent request (model training).
- A database of any kind, including a vector DB.

## Anti-goals (a failure even if it works)

- Any API response changing shape. `/api/rounds` for the Dust2 demo must return the same
  24 rounds and tick ranges as today.
- A new direct `demoparser2` call anywhere outside `DemoParser`.
- Server startup getting noticeably slower (more than about 1 s).

## Approaches considered

- **A. Fix `get_rounds` only.** Smallest. Leaves four raw parser calls, so the paths can
  drift apart again.
- **B. One parser, one round definition (chosen).** Everything goes through `DemoParser`;
  tick data stays a DataFrame with its current column names. Fixes the bug and removes the
  duplication without touching the frontend.
- **C. Full roadmap AD-1 at once.** Pydantic everywhere, lowercase columns, frontend changes.
  Touches every consumer in one change, and per-row Pydantic on 2.1M rows makes startup slow.

Picked: B.

## Design

### Round builder (new: `src/parsers/rounds.py`)

A pure function that builds `list[RoundState]` from event DataFrames, so it can be tested
without a demo file. It orders events by tick and ignores the unreliable `round` field:

1. **Match start** = tick of the last `round_announce_match_start` (the last one, so a
   restarted match uses its real start). If there is none, use tick 0 and log a warning.
2. **Real round ends** = `round_end` events after match start, sorted and de-duplicated
   by tick. Round *i* ends at the *i*-th one, and its winner and reason come from that row.
3. **Round starts:** round 1 starts at match start. Round *i* ≥ 2 starts at the first
   `round_start` after round *i*-1's end (fallback: the previous end + 1).
4. **Freeze end** = first `round_freeze_end` in [start, end] of the round.
5. Scores accumulate in order, as today. Winner normalisation and `_parse_round_end_reason`
   stay as they are.
6. A `round_start` after the last real end (demo cut mid-round) becomes a final round with
   `end_tick=None` and `result=None`.

`RoundState.end_tick` keeps meaning "the tick the round was decided" (the `round_end`
event). A round's **span** runs from its start to the tick before the next round starts
(or the last tick in the demo), so post-round time belongs to the round. Macro's
`round_over` phase depends on that.

### `DemoParser` changes

- `get_rounds()` calls the round builder.
- New `round_spans(last_tick) -> list[tuple[round_num, start_tick, end_tick]]`: the span
  ranges `/api/rounds` returns today.
- New `rounds_for_ticks(ticks: pd.Series) -> pd.Series`: vectorised (`np.searchsorted`
  over round start ticks); ticks before round 1 get 0. It replaces `_tick_to_round`,
  which loops and maps post-round ticks to 0.
- New `get_ticks(fields: list[str]) -> pd.DataFrame`: raw `parse_ticks` output with its
  current column names and dtypes, plus a `round_num` column.
- `get_kills`, `get_bomb_events`, `get_player_frames` use `rounds_for_ticks`.

### Consumers

| Where | Today | After |
|---|---|---|
| `examples/position_analysis.py` | raw `parse_ticks`, own round logic, `available_rounds` (unused) | `DemoParser.get_ticks(...)` and `get_rounds()`; keep a module-level `parser` for the other routes; delete the hand-built boundaries and `available_rounds` |
| `/api/rounds` | builds spans itself | `parser.round_spans(df["tick"].max())` |
| `/api/heatmap` | Python loop per row through `_get_round_for_tick` | filter on the `round_num` column |
| `examples/macro_routes.py` | own `_round_ranges()` copy; raw `parse_event("bomb_planted")` | `round_spans`; `get_bomb_events()` filtered to plants (site still taken from the planter's position in the tick df) |
| `examples/llm_routes.py` | third copy of the span logic | `round_spans` |
| `src/ml/intent/features.py` | raw `parse_ticks(INTENT_FIELDS)` | `DemoParser(path).get_ticks(INTENT_FIELDS)` |

`intent_server.py` startup order stays: routes register, then `load_and_start`.

### Tests

- `tests/parsers/test_rounds.py`, using synthetic event frames shaped like the Dust2 demo:
  pre-match `round_start` at ticks 1 and 1024, warmup `round_end` (`round=1`, tick 576),
  match start at 2304, and `round_end` round N+1 ending real round N. Cases:
  - the right round count, every `start_tick < end_tick`, winners on the right rounds, running scores
  - a demo with no warmup and no match-start event
  - a restarted match (two match-start events)
  - a demo cut mid-round
- `rounds_for_ticks`: ticks before match start → 0, post-round ticks → that round.
- Existing API tests still pass; add one asserting `/api/rounds` spans come from `round_spans`.
- A test against the real demo that is skipped when `data/demos/*.dem` is absent (demos
  are gitignored, so CI skips it). It checks 24 rounds, `/api/rounds` identical to today,
  and kills in round 0 at most a handful.

### Docs

Update `CLAUDE.md` ("Two separate parser paths" and "Round numbering") to describe the
single parser and the tick-ordered round rules.

## Known consequence

Fixing rounds changes `MatchAnalyzer` / `EconomyAnalyzer` output (winners, momentum
swings, buy types) for real demos. The new numbers are the correct ones; PR #12's tests
use synthetic rounds and are unaffected.

## Left to the builder

- How `position_analysis.py` holds the `DemoParser` instance (module global is fine; it
  matches the current pattern).
- Whether `get_ticks` memoises by field list (not needed: each field set is parsed once).
- Log wording and warning levels for degraded demos.
