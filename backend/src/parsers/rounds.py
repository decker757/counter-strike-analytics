"""Build rounds from CS2 round events by tick order, and map ticks to rounds.

The `round` field on CS2 round events can't be trusted: `round_end` carries the
number of the round that comes next, and the warmup has its own `round_start` and
`round_end`. So rounds are built from the order of ticks instead:

1. The match starts at the last `round_announce_match_start`, so a restarted match
   counts from its real start.
2. Each `round_end` after the match start ends one real round, in order.
3. Round 1 starts at the match start. Each later round starts at the first
   `round_start` after the previous round's end.
4. A `round_start` after the last `round_end` is a round the demo cut off: it has no
   end tick and no result.

A round's `end_tick` is the tick it was decided. Its span runs on to the tick before
the next round starts, so the round-over period belongs to the round.
"""

import numpy as np
import pandas as pd

from src.models import RoundEndReason, RoundResult, RoundState
from src.utils.logging import get_logger

logger = get_logger(__name__)

# Checked in order: the first rule with a keyword in the CS2 reason string wins.
# Order matters: "t_win" is also a substring of "ct_win".
_REASON_KEYWORDS = [
    (("bomb_exploded", "target_bombed"), RoundEndReason.T_WIN_BOMB),
    (("bomb_defused", "defuse"), RoundEndReason.CT_WIN_DEFUSE),
    (("time", "round_draw"), RoundEndReason.CT_WIN_TIME),
    (("ct_killed", "ct_win"), RoundEndReason.CT_WIN_ELIMINATION),
    (("t_killed", "t_win"), RoundEndReason.T_WIN_ELIMINATION),
]
_ELIMINATION_BY_WINNER = {
    "CT": RoundEndReason.CT_WIN_ELIMINATION,
    "T": RoundEndReason.T_WIN_ELIMINATION,
}
_SIDES = ("CT", "T")


def parse_round_end_reason(reason: str, winner: str) -> RoundEndReason:
    """Convert a CS2 round_end reason string to a RoundEndReason."""
    reason = reason.lower()
    for keywords, end_reason in _REASON_KEYWORDS:
        if any(keyword in reason for keyword in keywords):
            return end_reason
    # No recognisable reason: assume an elimination by whoever won
    return _ELIMINATION_BY_WINNER.get(winner, RoundEndReason.UNKNOWN)


def build_rounds(
    match_starts: pd.DataFrame,
    round_starts: pd.DataFrame,
    round_ends: pd.DataFrame,
    freeze_ends: pd.DataFrame,
) -> list[RoundState]:
    """Build the match's rounds from round events (each frame needs a `tick` column).

    `round_ends` also needs `winner` and `reason`. An empty frame means the event
    never fired.
    """
    match_start = _match_start_tick(match_starts)
    real_ends = _real_round_ends(round_ends, match_start)
    start_ticks = _sorted_ticks(round_starts)
    freeze_ticks = _sorted_ticks(freeze_ends)

    rounds: list[RoundState] = []
    scores = dict.fromkeys(_SIDES, 0)
    previous_end: int | None = None
    for round_num, end in enumerate(real_ends.itertuples(index=False), start=1):
        end_tick = int(end.tick)
        if previous_end is None:
            start_tick = match_start
        else:
            start_tick = _round_start_tick(start_ticks, previous_end, end_tick)
        rounds.append(
            RoundState(
                round_num=round_num,
                start_tick=start_tick,
                end_tick=end_tick,
                freeze_end_tick=_first_tick_between(freeze_ticks, start_tick, end_tick),
                result=_round_result(round_num, str(end.winner), str(end.reason), scores),
            )
        )
        previous_end = end_tick

    cut_off = _cut_off_round(rounds, start_ticks, freeze_ticks)
    if cut_off is not None:
        rounds.append(cut_off)
    return rounds


def round_spans(rounds: list[RoundState], last_tick: int) -> list[tuple[int, int, int]]:
    """(round_num, start_tick, span_end_tick): each span ends just before the next round."""
    spans = []
    for i, round_state in enumerate(rounds):
        is_last = i + 1 == len(rounds)
        span_end = last_tick if is_last else rounds[i + 1].start_tick - 1
        spans.append((round_state.round_num, round_state.start_tick, span_end))
    return spans


def rounds_for_ticks(rounds: list[RoundState], ticks: pd.Series) -> pd.Series:
    """Round number for each tick; 0 for ticks before round 1 (warmup)."""
    if not rounds:
        return pd.Series(0, index=ticks.index, dtype=int)
    start_ticks = np.array([r.start_tick for r in rounds])
    round_nums = np.array([r.round_num for r in rounds])
    index = np.searchsorted(start_ticks, ticks.to_numpy(), side="right") - 1
    in_a_round = index >= 0
    numbers = np.where(in_a_round, round_nums[np.clip(index, 0, None)], 0)
    return pd.Series(numbers, index=ticks.index, dtype=int)


def _match_start_tick(match_starts: pd.DataFrame) -> int:
    if match_starts.empty:
        logger.warning("No round_announce_match_start event; counting rounds from tick 0")
        return 0
    return int(match_starts["tick"].max())


def _real_round_ends(round_ends: pd.DataFrame, match_start: int) -> pd.DataFrame:
    after_start = round_ends[round_ends["tick"] > match_start]
    return after_start.drop_duplicates(subset="tick").sort_values("tick")


def _sorted_ticks(events: pd.DataFrame) -> np.ndarray:
    return np.sort(events["tick"].to_numpy(dtype=int))


def _first_tick_after(sorted_ticks: np.ndarray, tick: int) -> int | None:
    index = np.searchsorted(sorted_ticks, tick, side="right")
    return int(sorted_ticks[index]) if index < len(sorted_ticks) else None


def _first_tick_between(sorted_ticks: np.ndarray, start: int, end: int | None) -> int | None:
    found = _first_tick_after(sorted_ticks, start - 1)
    if found is None or (end is not None and found > end):
        return None
    return found


def _round_start_tick(start_ticks: np.ndarray, previous_end: int, end_tick: int) -> int:
    """First round_start between the previous round's end and this round's end.

    Bounded by this round's end so a missing round_start can't borrow the next round's.
    """
    found = _first_tick_between(start_ticks, previous_end + 1, end_tick - 1)
    if found is None:
        logger.warning(
            f"No round_start between ticks {previous_end} and {end_tick}; "
            f"starting that round at {previous_end + 1}"
        )
        return previous_end + 1
    return found


def _round_result(round_num: int, winner: str, reason: str, scores: dict[str, int]) -> RoundResult:
    """Result of one round; updates the running `scores` in place."""
    winner = winner.upper()
    if winner not in _SIDES:
        winner = "unknown"
    else:
        scores[winner] += 1
    return RoundResult(
        round_num=round_num,
        winner=winner,
        end_reason=parse_round_end_reason(reason, winner),
        ct_score=scores["CT"],
        t_score=scores["T"],
    )


def _cut_off_round(
    rounds: list[RoundState], start_ticks: np.ndarray, freeze_ticks: np.ndarray
) -> RoundState | None:
    """The round in progress when the demo ended, if a round_start follows the last end."""
    if not rounds:
        return None
    start_tick = _first_tick_after(start_ticks, rounds[-1].end_tick)
    if start_tick is None:
        return None
    return RoundState(
        round_num=rounds[-1].round_num + 1,
        start_tick=start_tick,
        freeze_end_tick=_first_tick_between(freeze_ticks, start_tick, None),
    )
