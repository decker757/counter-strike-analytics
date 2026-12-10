"""Rule-based round-phase tagger: labels what each team is doing, round by round.

Two tracks per round:

* T track: freezetime -> default -> contact -> (fake X) -> execute X -> post-plant,
  with round_over once a side is eliminated.
* CT track: standard, push (a CT in T-side territory), stack X (3+ CTs on one
  site, at most 1 on the other) or rotate X (the same shape, but formed after
  Ts already pressured X). The CT track stops once Ts commit or plant, because
  after that CT movement is a response, not a setup.

Input is the raw tick DataFrame from ``position_analysis.py`` (``tick, steamid,
team_name, X, Y, is_alive``) plus optional bomb plants. Deaths come from
``is_alive`` flipping to False. Positions are sampled every ``SAMPLE_STEP``
ticks; contact, plant and elimination use exact ticks.

Fakes are judged with hindsight: pressure on one site only counts as a fake
once the round's commit (the execute that led to a plant, or else the last
execute) turns out to be on the other site.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from .zones import CONFIG_DIR, MacroMap

TICKRATE = 64
T_SIDE = "TERRORIST"
CT_SIDE = "CT"
SHORT_SIDE_NAME = {T_SIDE: "T", CT_SIDE: "CT"}

PHASE_LABELS = {
    "freezetime": "Freezetime",
    "default": "Default",
    "contact": "Contact",
    "fake": "Fake",
    "execute": "Execute",
    "post_plant": "Post-plant",
    "round_over": "Round over",
    "standard": "Standard",
    "push": "Push",
    "stack": "Stack",
    "rotate": "Rotate",
}


# --------------------------------------------------------------------------- output types


@dataclass
class PhaseSegment:
    team: str  # "T" | "CT"
    phase: str
    site: str | None
    start_tick: int
    end_tick: int
    evidence: str = ""

    @property
    def label(self) -> str:
        base = PHASE_LABELS[self.phase]
        return f"{base} {self.site}" if self.site else base

    def to_dict(self) -> dict:
        return {**asdict(self), "label": self.label}


@dataclass
class RoundPhases:
    round_num: int
    start_tick: int
    end_tick: int
    freeze_end_tick: int
    first_contact_tick: int | None = None
    plant: dict | None = None
    commit: dict | None = None
    t_phases: list[PhaseSegment] = field(default_factory=list)
    ct_phases: list[PhaseSegment] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["t_phases"] = [s.to_dict() for s in self.t_phases]
        d["ct_phases"] = [s.to_dict() for s in self.ct_phases]
        return d


# --------------------------------------------------------------------------- internal types


class Run(NamedTuple):
    """Inclusive range of sample indexes where a condition held."""

    first: int
    last: int


@dataclass
class Commit:
    """The attack the T side actually committed to this round."""

    site: str
    start_tick: int
    # None when the bomb went down without a visible group execute (e.g. a lone lurker)
    end_tick: int | None
    evidence: str


@dataclass
class RoundEvents:
    freeze_end_tick: int
    first_death: pd.Series | None
    elimination_tick: int | None
    eliminated_side: str | None  # "T" | "CT"
    plant: dict | None  # {"tick": int, "site": "A" | "B"}


@dataclass
class _Samples:
    """Alive players every SAMPLE_STEP ticks (one row per player), plus per-tick team counts."""

    tick: np.ndarray
    side: np.ndarray
    steamid: np.ndarray
    xy: np.ndarray
    zone: np.ndarray
    sample_ticks: np.ndarray  # the distinct sampled ticks
    counts: pd.DataFrame  # indexed by sample tick; columns built in _count_columns


@dataclass
class _RoundWindow:
    """The sampled counts that fall inside one round."""

    start_tick: int
    end_tick: int
    ticks: np.ndarray
    counts: pd.DataFrame

    def index_at(self, tick: int) -> int:
        """Index of the first sample at or after tick."""
        return int(np.searchsorted(self.ticks, tick, side="left"))

    def last_tick_of(self, index: int) -> int:
        """Last tick covered by a sample (samples stand for SAMPLE_STEP ticks)."""
        return int(min(self.end_tick, self.ticks[index] + RoundPhaseTagger.SAMPLE_STEP - 1))

    def column(self, name: str) -> np.ndarray:
        return self.counts[name].to_numpy()


@dataclass
class _RoundContext:
    """Everything the per-round steps share, so each step can take one argument."""

    samples: _Samples
    window: _RoundWindow
    events: RoundEvents
    live: np.ndarray  # per sample: after freezetime, before plant/elimination
    execute_runs: dict[str, list[Run]]
    pressure_runs: dict[str, list[Run]]


class _Timeline:
    """Non-overlapping labelled tick intervals; a later paint overwrites earlier ones."""

    def __init__(self):
        self.items: list[tuple[int, int, tuple]] = []

    def paint(self, start: int, end: int, value: tuple) -> None:
        if end < start:
            return
        kept = []
        for s, e, v in self.items:
            if e < start or s > end:
                kept.append((s, e, v))
                continue
            if s < start:
                kept.append((s, start - 1, v))
            if e > end:
                kept.append((end + 1, e, v))
        kept.append((start, end, value))
        self.items = sorted(kept, key=lambda item: item[0])

    def segments(self, team: str) -> list[PhaseSegment]:
        out: list[PhaseSegment] = []
        for start, end, (phase, site, evidence) in self.items:
            previous = out[-1] if out else None
            continues_previous = (
                previous is not None
                and previous.phase == phase
                and previous.site == site
                and previous.end_tick + 1 == start
            )
            if continues_previous:
                previous.end_tick = end
            else:
                out.append(PhaseSegment(team, phase, site, start, end, evidence))
        return out


# --------------------------------------------------------------------------- helpers


def find_runs(mask: np.ndarray, min_length: int, max_gap: int) -> list[Run]:
    """Ranges where mask holds, bridging gaps of up to max_gap samples, at least min_length long."""
    indexes = np.flatnonzero(mask)
    if len(indexes) == 0:
        return []
    breaks = np.flatnonzero(np.diff(indexes) > max_gap + 1)
    firsts = np.r_[indexes[0], indexes[breaks + 1]]
    lasts = np.r_[indexes[breaks], indexes[-1]]
    return [
        Run(int(first), int(last))
        for first, last in zip(firsts, lasts, strict=True)
        if last - first + 1 >= min_length
    ]


def extract_deaths(df: pd.DataFrame) -> pd.DataFrame:
    """Ticks where a player's is_alive goes True -> False.

    Returns columns tick, steamid, team_name, X, Y, sorted by tick.
    """
    columns = ["tick", "steamid", "team_name", "X", "Y"]
    by_player = df[[*columns, "is_alive"]].sort_values(["steamid", "tick"], kind="stable")
    alive = by_player["is_alive"].to_numpy(dtype=bool)
    steamid = by_player["steamid"].to_numpy()
    same_player_as_previous_row = np.r_[False, steamid[1:] == steamid[:-1]]
    was_alive = np.r_[False, alive[:-1]]
    died = same_player_as_previous_row & was_alive & ~alive
    return by_player.loc[died, columns].sort_values("tick").reset_index(drop=True)


# --------------------------------------------------------------------------- tagger


class RoundPhaseTagger:
    SAMPLE_STEP = 16  # ticks between samples (0.25 s at 64 tick)
    FREEZE_BASELINE_TICKS = 32  # skip the respawn teleport at round start
    FREEZE_MOVE_UNITS = 32.0  # movement that counts as "freezetime is over"

    PRESSURE_MIN_T = 2  # Ts near a site that count as pressure...
    PRESSURE_NO_ENTRY_MIN_T = 3  # ...or this many if nobody has entered the site yet
    EXECUTE_MIN_S = 1.0
    PRESSURE_MIN_S = 2.0
    RUN_GAP_S = 2.0  # brief dips shorter than this don't end a run
    EXECUTE_BACKDATE_MAX_S = 10.0  # an execute may start back when its group gathered
    COMMIT_TO_PLANT_MAX_S = 10.0
    FAKE_LEAD_S = 25.0  # a fake must end at most this long before the commit
    FAKE_OVERLAP_S = 2.0

    STACK_MIN_CT = 3
    STACK_MAX_OTHER = 1
    STACK_MIN_S = 3.0
    PUSH_MIN_S = 1.0

    def __init__(self, map_name: str, config_dir: Path = CONFIG_DIR):
        self.macro = MacroMap(map_name, config_dir)

    def tag_match(
        self,
        df: pd.DataFrame,
        rounds: list[tuple[int, int, int]],
        plants: list[dict] | None = None,
    ) -> list[RoundPhases]:
        """Tag every round.

        Args:
            df: raw tick DataFrame (tick, steamid, team_name, X, Y, is_alive).
            rounds: (round_num, start_tick, end_tick) per round.
            plants: optional [{"tick": int, "site": "A" | "B"}].
        """
        df = df[df["team_name"].isin([T_SIDE, CT_SIDE])]
        if df.empty:
            return []

        deaths = extract_deaths(df)
        samples = self._sample(df)
        plants = sorted(plants or [], key=lambda plant: plant["tick"])
        return [self._tag_round(samples, deaths, plants, round_range) for round_range in rounds]

    # ----------------------------------------------------------------- sampling

    def _sample(self, df: pd.DataFrame) -> _Samples:
        all_ticks = np.unique(df["tick"].to_numpy())
        starts_new_bucket = np.r_[True, np.diff(all_ticks // self.SAMPLE_STEP) != 0]
        sample_ticks = all_ticks[starts_new_bucket]

        rows = df[df["tick"].isin(sample_ticks) & df["is_alive"].astype(bool)]
        rows = rows.sort_values("tick", kind="stable")
        xy = rows[["X", "Y"]].to_numpy(dtype=float)
        side = rows["team_name"].to_numpy()
        zone = self.macro.locate(xy[:, 0], xy[:, 1])

        counts = pd.DataFrame(self._count_columns(side, zone))
        counts["tick"] = rows["tick"].to_numpy()
        counts = counts.groupby("tick").sum().reindex(sample_ticks, fill_value=0)

        return _Samples(
            tick=rows["tick"].to_numpy(),
            side=side,
            steamid=rows["steamid"].astype(str).to_numpy(),
            xy=xy,
            zone=zone,
            sample_ticks=sample_ticks,
            counts=counts,
        )

    def _count_columns(self, side: np.ndarray, zone: np.ndarray) -> dict[str, np.ndarray]:
        """Per-row 0/1 flags; summed per tick they become head counts."""

        def in_zones(zones: frozenset[str]) -> np.ndarray:
            return np.isin(zone, self.macro.codes(zones))

        is_t = side == T_SIDE
        is_ct = side == CT_SIDE
        columns = {"alive_t": is_t, "alive_ct": is_ct}
        for site, lanes in self.macro.sites.items():
            columns[f"press_{site}"] = is_t & in_zones(lanes.pressure_zones)
            columns[f"site_{site}"] = is_t & in_zones(lanes.site_zones)
            columns[f"ctside_{site}"] = is_ct & in_zones(lanes.ct_side_zones)
        columns["ct_forward"] = is_ct & in_zones(self.macro.ct_forward_zones)
        return {name: flags.astype(np.int16) for name, flags in columns.items()}

    def _seconds_to_samples(self, seconds: float) -> int:
        return max(1, round(seconds * TICKRATE / self.SAMPLE_STEP))

    # ----------------------------------------------------------------- per round

    def _tag_round(
        self,
        samples: _Samples,
        deaths: pd.DataFrame,
        plants: list[dict],
        round_range: tuple[int, int, int],
    ) -> RoundPhases:
        round_num, start, end = round_range
        first = np.searchsorted(samples.sample_ticks, start, side="left")
        last = np.searchsorted(samples.sample_ticks, end, side="right")
        window = _RoundWindow(
            start_tick=start,
            end_tick=end,
            ticks=samples.sample_ticks[first:last],
            counts=samples.counts.iloc[first:last],
        )
        events = self._find_events(samples, window, deaths, plants)
        live = self._live_samples(window, events)
        execute_runs, pressure_runs = self._find_t_runs(window, live)
        ctx = _RoundContext(samples, window, events, live, execute_runs, pressure_runs)
        commit = self._find_commit(ctx)

        first_death = events.first_death
        return RoundPhases(
            round_num=int(round_num),
            start_tick=int(start),
            end_tick=int(end),
            freeze_end_tick=events.freeze_end_tick,
            first_contact_tick=int(first_death["tick"]) if first_death is not None else None,
            plant=dict(events.plant) if events.plant else None,
            commit={"site": commit.site, "start_tick": commit.start_tick} if commit else None,
            t_phases=self._t_track(ctx, commit),
            ct_phases=self._ct_track(ctx, commit),
        )

    def _find_events(
        self, samples: _Samples, window: _RoundWindow, deaths: pd.DataFrame, plants: list[dict]
    ) -> RoundEvents:
        freeze_end = self._freeze_end(samples, window)
        in_round = (deaths["tick"] >= freeze_end) & (deaths["tick"] <= window.end_tick)
        round_deaths = deaths[in_round]
        elimination_tick, eliminated_side = self._elimination(window, freeze_end, round_deaths)
        plant = next(
            (p for p in plants if window.start_tick <= p["tick"] <= window.end_tick),
            None,
        )
        return RoundEvents(
            freeze_end_tick=freeze_end,
            first_death=round_deaths.iloc[0] if len(round_deaths) else None,
            elimination_tick=elimination_tick,
            eliminated_side=eliminated_side,
            plant=plant,
        )

    def _freeze_end(self, samples: _Samples, window: _RoundWindow) -> int:
        """First sampled tick where any player has moved from their freezetime spot."""
        baseline_tick = window.start_tick + self.FREEZE_BASELINE_TICKS
        first = np.searchsorted(samples.tick, baseline_tick, side="left")
        last = np.searchsorted(samples.tick, window.end_tick, side="right")
        if last <= first:
            return window.start_tick

        steamids = samples.steamid[first:last]
        xy = samples.xy[first:last]
        _, first_row_per_player = np.unique(steamids, return_index=True)
        spawn_xy = dict(zip(steamids[first_row_per_player], xy[first_row_per_player], strict=True))
        offsets = xy - np.array([spawn_xy[steamid] for steamid in steamids])
        moved = np.hypot(offsets[:, 0], offsets[:, 1]) > self.FREEZE_MOVE_UNITS
        if not moved.any():
            return window.start_tick
        return int(samples.tick[first:last][moved].min())

    def _elimination(
        self, window: _RoundWindow, freeze_end: int, round_deaths: pd.DataFrame
    ) -> tuple[int | None, str | None]:
        """Exact tick at which one side ran out of players, from death events."""
        freeze_end_index = window.index_at(freeze_end)
        if freeze_end_index >= len(window.ticks):
            return None, None

        earliest: tuple[int | None, str | None] = (None, None)
        for side, alive_column in ((T_SIDE, "alive_t"), (CT_SIDE, "alive_ct")):
            players = int(window.counts[alive_column].iloc[freeze_end_index])
            death_ticks = round_deaths.loc[round_deaths["team_name"] == side, "tick"].to_numpy()
            if players == 0 or len(death_ticks) < players:
                continue
            wiped_at = int(death_ticks[players - 1])
            if earliest[0] is None or wiped_at < earliest[0]:
                earliest = (wiped_at, SHORT_SIDE_NAME[side])
        return earliest

    def _live_samples(self, window: _RoundWindow, events: RoundEvents) -> np.ndarray:
        """Samples where teams are still setting up or attacking: after freeze, before the end."""
        sample_index = np.arange(len(window.ticks))
        first_live = window.index_at(events.freeze_end_tick)
        end_live = len(window.ticks)
        if events.elimination_tick is not None:
            end_live = window.index_at(events.elimination_tick)
        if events.plant is not None:
            end_live = min(end_live, window.index_at(events.plant["tick"]) + 1)
        return (sample_index >= first_live) & (sample_index < end_live)

    def _find_t_runs(
        self, window: _RoundWindow, live: np.ndarray
    ) -> tuple[dict[str, list[Run]], dict[str, list[Run]]]:
        """Per site: when Ts were executing, and when they were pressuring (a looser test)."""
        # An execute needs 3 Ts, or everyone when only 2 or 3 are left
        execute_headcount = np.clip(window.column("alive_t"), 2, 3)
        gap = self._seconds_to_samples(self.RUN_GAP_S)

        execute_runs: dict[str, list[Run]] = {}
        pressure_runs: dict[str, list[Run]] = {}
        for site in self.macro.sites:
            near_site = window.column(f"press_{site}")
            in_site = window.column(f"site_{site}")

            executing = live & (near_site >= execute_headcount) & (in_site >= 1)
            entered_or_massed = (in_site >= 1) | (near_site >= self.PRESSURE_NO_ENTRY_MIN_T)
            pressuring = live & (near_site >= self.PRESSURE_MIN_T) & entered_or_massed

            execute_min = self._seconds_to_samples(self.EXECUTE_MIN_S)
            pressure_min = self._seconds_to_samples(self.PRESSURE_MIN_S)
            execute_runs[site] = find_runs(executing, execute_min, gap)
            pressure_runs[site] = find_runs(pressuring, pressure_min, gap)
        return execute_runs, pressure_runs

    # ----------------------------------------------------------------- commit

    def _find_commit(self, ctx: _RoundContext) -> Commit | None:
        if ctx.events.plant is not None:
            return self._commit_before_plant(ctx)
        return self._last_execute(ctx)

    def _commit_before_plant(self, ctx: _RoundContext) -> Commit:
        """The execute that ended at most COMMIT_TO_PLANT_MAX_S before the plant."""
        plant_tick = ctx.events.plant["tick"]
        site = ctx.events.plant["site"]
        plant_index = ctx.window.index_at(plant_tick)
        max_gap = self._seconds_to_samples(self.COMMIT_TO_PLANT_MAX_S)

        leading_to_plant = [
            run
            for run in ctx.execute_runs.get(site, [])
            if run.first <= plant_index and plant_index - run.last <= max_gap
        ]
        if not leading_to_plant:
            return Commit(site=site, start_tick=plant_tick, end_tick=None, evidence="")

        run = leading_to_plant[-1]
        start_index = self._gathering_start(run.first, ctx.pressure_runs[site])
        return Commit(
            site=site,
            start_tick=int(ctx.window.ticks[start_index]),
            end_tick=plant_tick - 1,
            evidence=self._t_evidence(ctx.samples, int(ctx.window.ticks[run.last]), site),
        )

    def _last_execute(self, ctx: _RoundContext) -> Commit | None:
        """Without a plant, the latest-starting execute is the one the round came down to."""
        candidates = [(run, site) for site, runs in ctx.execute_runs.items() for run in runs]
        if not candidates:
            return None

        run, site = max(candidates, key=lambda candidate: candidate[0].first)
        start_index = self._gathering_start(run.first, ctx.pressure_runs[site])
        return Commit(
            site=site,
            start_tick=int(ctx.window.ticks[start_index]),
            end_tick=ctx.window.last_tick_of(run.last),
            evidence=self._t_evidence(ctx.samples, int(ctx.window.ticks[run.last]), site),
        )

    def _gathering_start(self, execute_first: int, pressure_runs: list[Run]) -> int:
        """Start an execute when its group gathered near the site, if that was recent."""
        limit = self._seconds_to_samples(self.EXECUTE_BACKDATE_MAX_S)
        for run in pressure_runs:
            if run.first <= execute_first <= run.last:
                return max(run.first, execute_first - limit)
        return execute_first

    # ----------------------------------------------------------------- T track

    def _t_track(self, ctx: _RoundContext, commit: Commit | None) -> list[PhaseSegment]:
        events = ctx.events
        start, end = ctx.window.start_tick, ctx.window.end_tick
        timeline = _Timeline()

        # Paint from lowest to highest priority: later paints win
        timeline.paint(start, end, ("default", None, ""))
        if events.first_death is not None:
            contact_tick = int(events.first_death["tick"])
            evidence = self._contact_evidence(events.first_death)
            timeline.paint(contact_tick, end, ("contact", None, evidence))
        if commit is not None:
            self._paint_fakes(timeline, ctx, commit)
        if commit is not None and commit.end_tick is not None:
            execute = ("execute", commit.site, commit.evidence)
            timeline.paint(commit.start_tick, commit.end_tick, execute)
        if events.plant is not None:
            site = events.plant["site"]
            timeline.paint(events.plant["tick"], end, ("post_plant", site, f"bomb planted {site}"))
        timeline.paint(start, events.freeze_end_tick - 1, ("freezetime", None, ""))
        if events.elimination_tick is not None:
            evidence = f"all {events.eliminated_side} dead"
            timeline.paint(events.elimination_tick, end, ("round_over", None, evidence))
        return timeline.segments("T")

    def _paint_fakes(self, timeline: _Timeline, ctx: _RoundContext, commit: Commit) -> None:
        """Pressure on the other site that ended shortly before the commit."""
        earliest_end = commit.start_tick - self.FAKE_LEAD_S * TICKRATE
        latest_end = commit.start_tick + self.FAKE_OVERLAP_S * TICKRATE

        for site, runs in ctx.pressure_runs.items():
            if site == commit.site:
                continue
            for run in runs:
                fake_start = int(ctx.window.ticks[run.first])
                fake_end = ctx.window.last_tick_of(run.last)
                if not earliest_end <= fake_end <= latest_end:
                    continue
                seconds_before = max(0, round((commit.start_tick - fake_end) / TICKRATE))
                peak = self._peak_tick(ctx.window, run, f"press_{site}")
                where = self._t_evidence(ctx.samples, peak, site)
                evidence = f"{where}; hit {commit.site} {seconds_before}s later"
                fake_end = min(fake_end, commit.start_tick - 1)
                timeline.paint(fake_start, fake_end, ("fake", site, evidence))

    def _contact_evidence(self, death: pd.Series) -> str:
        zone_code = self.macro.locate([death["X"]], [death["Y"]])[0]
        zone = self.macro.zone_ids[zone_code]
        return f"first death: {SHORT_SIDE_NAME[death['team_name']]} in {zone}"

    # ----------------------------------------------------------------- CT track

    def _ct_track(self, ctx: _RoundContext, commit: Commit | None) -> list[PhaseSegment]:
        """CT setup from freeze end until Ts commit, plant or a side is wiped."""
        setup_end = self._ct_setup_end(ctx, commit)
        sample_index = np.arange(len(ctx.window.ticks))
        setting_up = ctx.live & (sample_index < ctx.window.index_at(setup_end + 1))

        timeline = _Timeline()
        timeline.paint(ctx.events.freeze_end_tick, setup_end, ("standard", None, ""))
        self._paint_stacks(timeline, ctx, setting_up, setup_end)
        self._paint_pushes(timeline, ctx, setting_up, setup_end)
        return timeline.segments("CT")

    def _ct_setup_end(self, ctx: _RoundContext, commit: Commit | None) -> int:
        end = ctx.window.end_tick
        if commit is not None:
            end = min(end, commit.start_tick - 1)
        if ctx.events.plant is not None:
            end = min(end, ctx.events.plant["tick"] - 1)
        if ctx.events.elimination_tick is not None:
            end = min(end, ctx.events.elimination_tick - 1)
        return end

    def _paint_stacks(
        self, timeline: _Timeline, ctx: _RoundContext, setting_up: np.ndarray, setup_end: int
    ) -> None:
        sites = list(self.macro.sites)
        min_length = self._seconds_to_samples(self.STACK_MIN_S)
        gap = self._seconds_to_samples(self.RUN_GAP_S)

        for site in sites:
            on_site = ctx.window.column(f"ctside_{site}")
            elsewhere = sum(
                ctx.window.column(f"ctside_{other}") for other in sites if other != site
            )
            stacked = (on_site >= self.STACK_MIN_CT) & (elsewhere <= self.STACK_MAX_OTHER)
            pressure_starts = [run.first for run in ctx.pressure_runs[site]]

            for run in find_runs(setting_up & stacked, min_length, gap):
                # Same shape as a stack, but in answer to T pressure there: a rotation
                answered_pressure = any(start <= run.first for start in pressure_starts)
                phase = "rotate" if answered_pressure else "stack"
                peak = self._peak_tick(ctx.window, run, f"ctside_{site}")
                evidence = self._ct_side_evidence(ctx.samples, peak, site)
                end = min(setup_end, ctx.window.last_tick_of(run.last))
                timeline.paint(int(ctx.window.ticks[run.first]), end, (phase, site, evidence))

    def _paint_pushes(
        self, timeline: _Timeline, ctx: _RoundContext, setting_up: np.ndarray, setup_end: int
    ) -> None:
        forward = ctx.window.column("ct_forward") >= 1
        min_length = self._seconds_to_samples(self.PUSH_MIN_S)
        gap = self._seconds_to_samples(self.RUN_GAP_S)

        for run in find_runs(setting_up & forward, min_length, gap):
            peak = self._peak_tick(ctx.window, run, "ct_forward")
            evidence = self._zone_evidence(ctx.samples, peak, CT_SIDE, self.macro.ct_forward_zones)
            end = min(setup_end, ctx.window.last_tick_of(run.last))
            timeline.paint(int(ctx.window.ticks[run.first]), end, ("push", None, evidence))

    # ----------------------------------------------------------------- evidence

    @staticmethod
    def _peak_tick(window: _RoundWindow, run: Run, column: str) -> int:
        """The sample in a run with the highest count, as the moment to describe."""
        values = window.column(column)[run.first : run.last + 1]
        return int(window.ticks[run.first + int(np.argmax(values))])

    def _zone_evidence(self, samples: _Samples, tick: int, side: str, zones: frozenset[str]) -> str:
        """E.g. '3/5 T in long_a (2), a_site (1)'."""
        first, last = np.searchsorted(samples.tick, [tick, tick + 1])
        side_zones = samples.zone[first:last][samples.side[first:last] == side]
        wanted = set(self.macro.codes(zones).tolist())
        names = [self.macro.zone_ids[code] for code in side_zones if code in wanted]
        if not names:
            return ""
        per_zone = pd.Series(names).value_counts()
        where = ", ".join(f"{zone} ({count})" for zone, count in per_zone.items())
        return f"{len(names)}/{len(side_zones)} {SHORT_SIDE_NAME[side]} in {where}"

    def _t_evidence(self, samples: _Samples, tick: int, site: str) -> str:
        zones = self.macro.sites[site].pressure_zones
        return self._zone_evidence(samples, tick, T_SIDE, zones)

    def _ct_side_evidence(self, samples: _Samples, tick: int, site: str) -> str:
        zones = self.macro.sites[site].ct_side_zones
        return self._zone_evidence(samples, tick, CT_SIDE, zones)


__all__ = [
    "PhaseSegment",
    "RoundPhaseTagger",
    "RoundPhases",
    "extract_deaths",
    "find_runs",
]
