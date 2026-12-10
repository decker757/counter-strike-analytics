# Code conventions

**Readable beats clever.** Write code that a teammate who has never seen it can
follow on the first read. When the clever version and the plain version do the same
thing, write the plain one.

Linters and formatters enforce the mechanical rules below, so a review can spend its
time on design. Run the checks before you push (see [Commands](#commands)).

## Principles (both sides)

1. **Name things for what they mean in the game.** Use `alive_t_count` rather than
   `n`, `freeze_end_tick` rather than `fe`, and `gameToCanvas` rather than `xf`.
   Short names are fine only for tiny scopes: `i` in a loop, `x`/`y` for coordinates,
   `df` for the one DataFrame in a function.
2. **Small functions, flat control flow.** A function should do one thing you can
   describe in a sentence. Prefer early returns to nested `if`s. The linters stop you
   at about 10 branches or 3 levels of nesting. Split the function before you hit
   that, not after.
3. **No magic numbers in logic.** Thresholds like "3 players", "2 seconds" or
   "32 units" go into named constants (`STACK_MIN_CT = 3`) or config files, with a
   comment saying why that value.
4. **Explicit over implicit.** Avoid dense one-liners, nested ternaries, and
   comprehensions with more than one `for` or a complex condition. Write the loop
   instead.
5. **Comments say why, not what.** The code shows what it does. Comment the reason:
   a CS2 quirk, a non-obvious threshold, a workaround. Delete commented-out code;
   git remembers it.
6. **Don't duplicate logic.** If two components need the same transform, it goes in
   one shared helper (for example `frontend/src/utils/mapCoordinates.ts`).
7. **Fail loudly on programmer errors, gracefully on data.** A missing config file is a
   bug, so raise. A demo with a missing round is data, so handle it and log it.
8. **Leave it cleaner.** When you touch a function on the legacy list (below), split it
   and remove the file from the list.

## Backend (Python)

| Tool | What it does | Config |
|---|---|---|
| `ruff format` | Formatting (Black style, 100 columns) | `backend/pyproject.toml` |
| `ruff check` | Lint: bugs, imports, naming, complexity | `backend/pyproject.toml` |
| `pytest` | Tests in `backend/tests/` | `backend/pyproject.toml` |

Rules:

- **Python 3.11+ syntax.** Use `str | None` rather than `Optional[str]`, `list[int]`
  rather than `List[int]`.
- **Type hints on every public function** (arguments and return). Use `@dataclass` or
  Pydantic models for structured data, not loose dicts passed between modules.
- **Docstrings** on modules, public classes and public functions: one line of what,
  then any why.
- **Limits** (enforced): cyclomatic complexity 10, 12 branches, 50 statements,
  6 returns, 6 arguments. With more than 6 arguments, group them into a dataclass.
- **Imports**: absolute (`from src.macro import ...`), sorted by ruff. No
  `from x import *`.
- **pandas**:
  - Prefer vectorised operations to `iterrows()` on anything tick-sized; a demo is
    millions of rows.
  - Compare boolean columns with `.eq(True)` or use them directly as masks, never
    `== True`.
- **Class-level constants** that are lists or dicts are annotated `ClassVar[...]`.
- **Tests**: every new module gets tests. If a test needs demo data, build a small
  synthetic DataFrame (see `tests/macro/`) rather than depending on a `.dem` file.
- **`print` vs logging**: `examples/` scripts may `print`. Library code under `src/`
  uses `from loguru import logger`.

Allowed exceptions: `X`/`X_train`-style names in ML code (N803/N806), and if/else
blocks where a ternary would fit (SIM108 is off on purpose).

## Frontend (React + TypeScript)

| Tool | What it does | Config |
|---|---|---|
| Prettier | Formatting (100 columns, double quotes, trailing commas) | `frontend/.prettierrc.json` |
| ESLint | Lint: React hooks rules, TS, readability limits | `frontend/eslint.config.js` |
| `tsc` | Strict type checking | `frontend/tsconfig.app.json` |

Rules:

- **`strict` TypeScript; no `any`.** Put API response shapes in `src/types/`, one
  file per backend area (`Intent.ts`, `Macro.ts`, ...).
- **One component per file**, named like the file (`RoundPhaseBanner.tsx`). Put
  helpers that aren't components in `src/utils/`.
- **Limits** (enforced): complexity 12, nesting depth 3, 4 parameters (pass an object
  beyond that), no nested ternaries, `===` only.
- **Hooks**: follow the `react-hooks` rules; they are errors, not warnings.
  - Don't read refs during render.
  - Don't call `setState` synchronously inside an effect. Derive the value during
    render instead, or update state in an event handler.
- **Data fetching**: fetch once and look up locally where you can (the round-phases
  banner fetches the whole match once), rather than polling per tick.
- **No `console.log`** in committed code. `console.warn`/`console.error` are fine for
  real problems.
- **Styling**: inline style objects are fine for now. Hoist repeated ones into a
  constant, and map lookups into a `Record` (see `PHASE_COLORS`).

## Commands

```bash
# Backend
cd backend
pip install -r requirements-dev.txt
ruff format . && ruff check .        # format, then lint (ruff check --fix for safe autofixes)
python -m pytest

# Frontend
cd frontend
npm install
npm run format                       # Prettier write
npm run check                        # typecheck + lint + format check
```

CI (`.github/workflows/checks.yml`) runs the same checks on every push and pull
request. A red check blocks merging.

## Known debt

These files are on the legacy list in `backend/pyproject.toml` (`per-file-ignores`).
Their long functions predate these conventions. **Don't add new entries.** When you
change one of these files, split its functions and shrink or remove its entry.

- `src/analysis/economy_analyzer.py`, `src/analysis/match_analyzer.py`
- `src/ml/datasets.py`, `src/ml/features.py`
- `src/ml/intent/labels.py`, `model.py`, `rule_predictor.py`, `trainer.py`, `zone_graph.py`
- `src/parsers/demo_parser.py`, `src/parsers/events.py`
- `examples/basic_analysis.py`, `examples/full_analysis.py` (long lines only)
