"""Rule-based round-phase tagger: labels what each team is doing, round by round.

Two tracks per round:

* T track: freezetime → default → contact → (fake X) → execute X → post-plant,
  with round_over once a side is eliminated.
* CT track: standard, push (a CT in T-side territory), stack X (3+ CTs on one
  site, at most 1 on the other) or rotate X (the same shape, but formed after
  Ts already pressured X). The CT track stops once Ts commit or plant, because
  after that CT movement is a response, not a setup.

Everything is derived from positions (``tick, steamid, team_name, X, Y,
is_alive`` from ``position_analysis.py``) plus optional bomb plants. Deaths
come from ``is_alive`` flipping to False. Positions are sampled every
``SAMPLE_STEP`` ticks; contact, plant and elimination use exact ticks.

Fakes are judged with hindsight: pressure on one site only counts as a fake
once the round's commit (the execute that led to a plant, or else the last
execute) turns out to be on the other site.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .zones import CONFIG_DIR, MacroMap

TICKRATE = 64
T_SIDE = "TERRORIST"
CT_SIDE = "CT"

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
        self.items = sorted(kept, key=lambda t: t[0])

    def segments(self, team: str) -> list[PhaseSegment]:
        out: list[PhaseSegment] = []
        for s, e, (phase, site, evidence) in self.items:
            prev = out[-1] if out else None
            if prev and prev.phase == phase and prev.site == site and prev.end_tick + 1 == s:
                prev.end_tick = e
            else:
                out.append(PhaseSegment(team, phase, site, s, e, evidence))
        return out


def _runs(mask: np.ndarray, min_len: int, max_gap: int) -> list[tuple[int, int]]:
    """Inclusive index ranges where mask holds, bridging gaps of up to max_gap samples."""
    idx = np.flatnonzero(mask)
    if len(idx) == 0:
        return []
    breaks = np.flatnonzero(np.diff(idx) > max_gap + 1)
    starts = np.r_[idx[0], idx[breaks + 1]]
    ends = np.r_[idx[breaks], idx[-1]]
    return [(int(s), int(e)) for s, e in zip(starts, ends) if e - s + 1 >= min_len]


def extract_deaths(df: pd.DataFrame) -> pd.DataFrame:
    """Ticks where a player's is_alive goes True → False. Columns: tick, steamid, team_name, X, Y."""
    d = df[["tick", "steamid", "team_name", "X", "Y", "is_alive"]].sort_values(["steamid", "tick"], kind="stable")
    alive = d["is_alive"].to_numpy(dtype=bool)
    sid = d["steamid"].to_numpy()
    same_player = np.r_[False, sid[1:] == sid[:-1]]
    was_alive = np.r_[False, alive[:-1]]
    died = same_player & was_alive & ~alive
    return d.loc[died, ["tick", "steamid", "team_name", "X", "Y"]].sort_values("tick").reset_index(drop=True)


class RoundPhaseTagger:
    SAMPLE_STEP = 16  # ticks between samples (0.25 s at 64 tick)
    FREEZE_BASELINE_TICKS = 32  # skip the respawn teleport at round start
    FREEZE_MOVE_UNITS = 32.0

    EXECUTE_MIN_S = 1.0
    PRESSURE_MIN_S = 2.0
    RUN_GAP_S = 2.0
    EXECUTE_BACKDATE_MAX_S = 10.0  # how far an execute may extend back to when the group gathered
    COMMIT_TO_PLANT_MAX_S = 10.0
    FAKE_LEAD_S = 25.0  # a fake must end at most this long before the commit
    FAKE_OVERLAP_S = 2.0

    STACK_MIN_CT = 3
    STACK_MAX_OTHER = 1
    STACK_MIN_S = 3.0
    PUSH_MIN_S = 1.0

    def __init__(self, map_name: str, config_dir: Path = CONFIG_DIR):
        self.macro = MacroMap(map_name, config_dir)

    def _samples(self, seconds: float) -> int:
        return max(1, round(seconds * TICKRATE / self.SAMPLE_STEP))

    # ------------------------------------------------------------------ setup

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
            plants: optional [{"tick": int, "site": "A"|"B"}].
        """
        df = df[df["team_name"].isin([T_SIDE, CT_SIDE])]
        if df.empty:
            return []

        deaths = extract_deaths(df)

        ticks = np.unique(df["tick"].to_numpy())
        keep = ticks[np.r_[True, np.diff(ticks // self.SAMPLE_STEP) != 0]]
        s = df[df["tick"].isin(keep) & df["is_alive"].astype(bool)]
        s = s.sort_values("tick", kind="stable")

        self._s_tick = s["tick"].to_numpy()
        self._s_side = s["team_name"].to_numpy()
        self._s_sid = s["steamid"].astype(str).to_numpy()
        self._s_xy = s[["X", "Y"]].to_numpy(dtype=float)
        self._s_zone = self.macro.locate(self._s_xy[:, 0], self._s_xy[:, 1])

        is_t = self._s_side == T_SIDE
        is_ct = self._s_side == CT_SIDE
        cols = {"alive_t": is_t, "alive_ct": is_ct}
        for site, lanes in self.macro.sites.items():
            cols[f"press_{site}"] = is_t & np.isin(self._s_zone, self.macro.codes(lanes.pressure_zones))
            cols[f"site_{site}"] = is_t & np.isin(self._s_zone, self.macro.codes(lanes.site_zones))
            cols[f"ctside_{site}"] = is_ct & np.isin(self._s_zone, self.macro.codes(lanes.ct_side_zones))
        cols["ct_fwd"] = is_ct & np.isin(self._s_zone, self.macro.codes(self.macro.ct_forward_zones))
        counts = pd.DataFrame({k: v.astype(np.int16) for k, v in cols.items()})
        counts["tick"] = self._s_tick
        self._counts = counts.groupby("tick").sum().reindex(keep, fill_value=0)
        self._sample_ticks = keep

        plants = sorted(plants or [], key=lambda p: p["tick"])
        return [
            self._tag_round(rn, start, end, deaths, plants)
            for rn, start, end in rounds
        ]

    # -------------------------------------------------------------- per round

    def _tag_round(self, round_num, start, end, deaths, plants) -> RoundPhases:
        lo = np.searchsorted(self._sample_ticks, start, side="left")
        hi = np.searchsorted(self._sample_ticks, end, side="right")
        rt = self._sample_ticks[lo:hi]
        c = self._counts.iloc[lo:hi]
        n = len(rt)
        idx = np.arange(n)

        freeze_end = self._freeze_end(start, end)
        rdeaths = deaths[(deaths["tick"] >= freeze_end) & (deaths["tick"] <= end)]
        contact_tick = int(rdeaths["tick"].iloc[0]) if len(rdeaths) else None
        elim_tick, elim_side = self._elimination(rt, c, freeze_end, rdeaths)
        plant = next((p for p in plants if start <= p["tick"] <= end), None)

        def sample_at(tick: int) -> int:
            return int(np.searchsorted(rt, tick, side="left"))

        def tick_end(i: int) -> int:
            return int(min(end, rt[i] + self.SAMPLE_STEP - 1))

        fi = sample_at(freeze_end)
        last_active = sample_at(elim_tick) if elim_tick is not None else n
        if plant is not None:
            last_active = min(last_active, sample_at(plant["tick"]) + 1)
        active = (idx >= fi) & (idx < last_active)

        alive_t = c["alive_t"].to_numpy()
        thr = np.maximum(2, np.maximum(np.minimum(3, alive_t), np.ceil(0.6 * alive_t)))
        gap = self._samples(self.RUN_GAP_S)
        exec_runs: dict[str, list] = {}
        press_runs: dict[str, list] = {}
        for site in self.macro.sites:
            press = c[f"press_{site}"].to_numpy()
            in_site = c[f"site_{site}"].to_numpy()
            exec_runs[site] = _runs(active & (press >= thr) & (in_site >= 1), self._samples(self.EXECUTE_MIN_S), gap)
            press_runs[site] = _runs(
                active & (press >= 2) & ((in_site >= 1) | (press >= 3)), self._samples(self.PRESSURE_MIN_S), gap
            )

        # ---- the round's commit: the execute behind the plant, else the last execute
        commit = None  # (site, start_tick, end_tick, evidence)
        if plant is not None:
            p_idx = sample_at(plant["tick"])
            max_gap = self._samples(self.COMMIT_TO_PLANT_MAX_S)
            cands = [r for r in exec_runs.get(plant["site"], []) if r[0] <= p_idx and p_idx - r[1] <= max_gap]
            if cands:
                es, ee = cands[-1]
                cs = self._backdate(es, press_runs[plant["site"]])
                commit = (plant["site"], int(rt[cs]), plant["tick"] - 1, self._t_evidence(rt[ee], plant["site"]))
            else:
                commit = (plant["site"], plant["tick"], plant["tick"] - 1, "")
        else:
            all_exec = [(r, site) for site, rs in exec_runs.items() for r in rs]
            if all_exec:
                (es, ee), site = max(all_exec, key=lambda x: x[0][0])
                cs = self._backdate(es, press_runs[site])
                commit = (site, int(rt[cs]), tick_end(ee), self._t_evidence(rt[ee], site))

        # ---- T track
        t = _Timeline()
        t.paint(start, end, ("default", None, ""))
        if contact_tick is not None:
            victim = rdeaths.iloc[0]
            vzone = self.macro.zone_ids[self.macro.locate([victim["X"]], [victim["Y"]])[0]]
            vside = "T" if victim["team_name"] == T_SIDE else "CT"
            t.paint(contact_tick, end, ("contact", None, f"first death: {vside} in {vzone}"))

        if commit is not None:
            c_site, c_start, c_end, c_ev = commit
            lead = self.FAKE_LEAD_S * TICKRATE
            overlap = self.FAKE_OVERLAP_S * TICKRATE
            for site, runs in press_runs.items():
                if site == c_site:
                    continue
                for ps, pe in runs:
                    f_start, f_end = int(rt[ps]), tick_end(pe)
                    if c_start - lead <= f_end <= c_start + overlap:
                        secs = max(0, round((c_start - f_end) / TICKRATE))
                        ev = f"{self._t_evidence(self._peak_tick(rt, c, ps, pe, f'press_{site}'), site)}; hit {c_site} {secs}s later"
                        t.paint(f_start, min(f_end, c_start - 1), ("fake", site, ev))
            if c_end >= c_start:
                t.paint(c_start, c_end, ("execute", c_site, c_ev))
        if plant is not None:
            t.paint(plant["tick"], end, ("post_plant", plant["site"], f"bomb planted {plant['site']}"))
        t.paint(start, freeze_end - 1, ("freezetime", None, ""))
        if elim_tick is not None:
            t.paint(elim_tick, end, ("round_over", None, f"all {elim_side} dead"))

        # ---- CT track (setup only: stops at commit / plant / elimination)
        ct = _Timeline()
        cutoff = end
        for tick in (commit[1] if commit else None, plant["tick"] if plant else None, elim_tick):
            if tick is not None:
                cutoff = min(cutoff, tick - 1)
        cut_i = sample_at(cutoff + 1)
        ct_active = active & (idx < cut_i)
        ct.paint(freeze_end, cutoff, ("standard", None, ""))

        sites = list(self.macro.sites)
        for site in sites:
            mine = c[f"ctside_{site}"].to_numpy()
            others = sum(c[f"ctside_{o}"].to_numpy() for o in sites if o != site)
            mask = ct_active & (mine >= self.STACK_MIN_CT) & (others <= self.STACK_MAX_OTHER)
            pressure_starts = [ps for ps, _ in press_runs[site]]
            for rs, re in _runs(mask, self._samples(self.STACK_MIN_S), gap):
                phase = "rotate" if any(p <= rs for p in pressure_starts) else "stack"
                ev = self._ct_side_evidence(self._peak_tick(rt, c, rs, re, f"ctside_{site}"), site)
                ct.paint(int(rt[rs]), min(cutoff, tick_end(re)), (phase, site, ev))

        fwd = c["ct_fwd"].to_numpy()
        for rs, re in _runs(ct_active & (fwd >= 1), self._samples(self.PUSH_MIN_S), gap):
            ev = self._zone_evidence(self._peak_tick(rt, c, rs, re, "ct_fwd"), CT_SIDE, self.macro.ct_forward_zones)
            ct.paint(int(rt[rs]), min(cutoff, tick_end(re)), ("push", None, ev))

        return RoundPhases(
            round_num=int(round_num),
            start_tick=int(start),
            end_tick=int(end),
            freeze_end_tick=int(freeze_end),
            first_contact_tick=contact_tick,
            plant=dict(plant) if plant else None,
            commit={"site": commit[0], "start_tick": commit[1]} if commit else None,
            t_phases=t.segments("T"),
            ct_phases=ct.segments("CT"),
        )

    # --------------------------------------------------------------- helpers

    def _freeze_end(self, start: int, end: int) -> int:
        """First sampled tick where any player has moved from their freezetime spot."""
        lo = np.searchsorted(self._s_tick, start + self.FREEZE_BASELINE_TICKS, side="left")
        hi = np.searchsorted(self._s_tick, end, side="right")
        if hi <= lo:
            return start
        sids = self._s_sid[lo:hi]
        xy = self._s_xy[lo:hi]
        ticks = self._s_tick[lo:hi]
        _, first = np.unique(sids, return_index=True)
        base = dict(zip(sids[first], xy[first]))
        base_xy = np.array([base[sid] for sid in sids])
        moved = np.hypot(*(xy - base_xy).T) > self.FREEZE_MOVE_UNITS
        return int(ticks[moved].min()) if moved.any() else start

    def _elimination(self, rt, c, freeze_end, rdeaths) -> tuple[int | None, str | None]:
        """Exact tick at which one side ran out of players, from death events."""
        i = int(np.searchsorted(rt, freeze_end, side="left"))
        if i >= len(rt):
            return None, None
        best = (None, None)
        for side, col, name in ((T_SIDE, "alive_t", "T"), (CT_SIDE, "alive_ct", "CT")):
            size = int(c[col].iloc[i])
            side_deaths = rdeaths[rdeaths["team_name"] == side]["tick"].to_numpy()
            if size > 0 and len(side_deaths) >= size:
                tick = int(side_deaths[size - 1])
                if best[0] is None or tick < best[0]:
                    best = (tick, name)
        return best

    def _backdate(self, exec_start: int, press_runs: list[tuple[int, int]]) -> int:
        """Start an execute when its group gathered, if the gathering was recent."""
        limit = self._samples(self.EXECUTE_BACKDATE_MAX_S)
        for ps, pe in press_runs:
            if ps <= exec_start <= pe:
                return max(ps, exec_start - limit)
        return exec_start

    @staticmethod
    def _peak_tick(rt, c, rs, re, col) -> int:
        window = c[col].to_numpy()[rs:re + 1]
        return int(rt[rs + int(np.argmax(window))])

    def _rows_at(self, tick: int, side: str) -> np.ndarray:
        lo, hi = np.searchsorted(self._s_tick, [tick, tick + 1])
        return self._s_zone[lo:hi][self._s_side[lo:hi] == side]

    def _zone_evidence(self, tick: int, side: str, zones: frozenset[str]) -> str:
        codes = self._rows_at(tick, side)
        wanted = set(self.macro.codes(zones).tolist())
        names = [self.macro.zone_ids[z] for z in codes if z in wanted]
        tally = pd.Series(names).value_counts() if names else pd.Series(dtype=int)
        where = ", ".join(f"{z}×{k}" if k > 1 else z for z, k in tally.items())
        who = "T" if side == T_SIDE else "CT"
        return f"{len(names)}/{len(codes)} {who} in {where}" if names else ""

    def _t_evidence(self, tick: int, site: str) -> str:
        return self._zone_evidence(tick, T_SIDE, self.macro.sites[site].pressure_zones)

    def _ct_side_evidence(self, tick: int, site: str) -> str:
        return self._zone_evidence(tick, CT_SIDE, self.macro.sites[site].ct_side_zones)
