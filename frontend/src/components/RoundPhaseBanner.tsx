import { useEffect, useMemo, useState } from "react";
import type { CSSProperties } from "react";
import type { MacroPhasesResponse, PhaseSegment, RoundPhases } from "../types/Macro";

const PHASE_COLORS: Record<string, string> = {
  freezetime: "#5f6368",
  default: "#8d8d8d",
  contact: "#e0a030",
  fake: "#a066d3",
  execute: "#e0453a",
  post_plant: "#9c1f1f",
  round_over: "#3a3a3a",
  standard: "#5b7fa6",
  push: "#2fb7c9",
  stack: "#2f6fe0",
  rotate: "#29a36a",
};

const findSegment = (segs: PhaseSegment[], tick: number) =>
  segs.find((s) => s.start_tick <= tick && tick <= s.end_tick) ?? null;

function Track({ round, segs, tick }: { round: RoundPhases; segs: PhaseSegment[]; tick: number }) {
  const span = round.end_tick - round.start_tick + 1;
  const pct = (t: number) => ((t - round.start_tick) / span) * 100;
  return (
    <div
      style={{
        position: "relative",
        height: 8,
        background: "rgba(255,255,255,0.08)",
        borderRadius: 2,
      }}
    >
      {segs.map((s) => (
        <div
          key={`${s.start_tick}-${s.phase}`}
          title={`${s.label}${s.evidence ? ` (${s.evidence})` : ""}`}
          style={{
            position: "absolute",
            left: `${pct(s.start_tick)}%`,
            width: `${pct(s.end_tick + 1) - pct(s.start_tick)}%`,
            top: 0,
            bottom: 0,
            background: PHASE_COLORS[s.phase] ?? "#777",
          }}
        />
      ))}
      <div
        style={{
          position: "absolute",
          left: `${Math.min(100, Math.max(0, pct(tick)))}%`,
          top: -3,
          bottom: -3,
          width: 2,
          background: "#fff",
        }}
      />
    </div>
  );
}

function Chip({ side, seg }: { side: "T" | "CT"; seg: PhaseSegment | null }) {
  return (
    <div style={{ display: "flex", alignItems: "baseline", gap: 8, minHeight: 20 }}>
      <span style={{ width: 22, fontWeight: 700, color: side === "T" ? "#f0a040" : "#6fa8ff" }}>
        {side}
      </span>
      {seg ? (
        <>
          <span
            style={{
              background: PHASE_COLORS[seg.phase] ?? "#777",
              padding: "1px 8px",
              borderRadius: 4,
              fontWeight: 600,
            }}
          >
            {seg.label}
          </span>
          {seg.evidence && <span style={{ opacity: 0.75, fontSize: 12 }}>{seg.evidence}</span>}
        </>
      ) : (
        <span style={{ opacity: 0.5 }}>—</span>
      )}
    </div>
  );
}

interface RoundPhaseBannerProps {
  currentTick: number;
  visible: boolean;
}

export default function RoundPhaseBanner({ currentTick, visible }: RoundPhaseBannerProps) {
  const [data, setData] = useState<MacroPhasesResponse | null>(null);

  // Phases for the whole match come in one request; lookups per tick are local.
  useEffect(() => {
    if (!visible || data) return;
    fetch("http://localhost:8000/api/macro/phases")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((d: MacroPhasesResponse) => setData(d))
      .catch((e) => console.error("Error fetching round phases:", e));
  }, [visible, data]);

  const round = useMemo(
    () =>
      data?.rounds.find((r) => r.start_tick <= currentTick && currentTick <= r.end_tick) ?? null,
    [data, currentTick],
  );

  if (!visible || !data) return null;

  const box: CSSProperties = {
    position: "absolute",
    top: 10,
    left: "50%",
    transform: "translateX(-50%)",
    zIndex: 10,
    background: "rgba(0, 0, 0, 0.75)",
    padding: "8px 14px",
    borderRadius: 8,
    color: "#fff",
    fontSize: 13,
    fontFamily: "sans-serif",
    width: 460,
  };

  if (!data.supported) {
    return (
      <div style={{ ...box, opacity: 0.8 }}>
        Round phases: {data.reason ?? data.error ?? "unavailable"}
      </div>
    );
  }
  if (!round) {
    return (
      <div style={{ ...box, opacity: 0.8 }}>Round phases: no round at this tick (warmup?)</div>
    );
  }

  return (
    <div style={box}>
      <div style={{ fontSize: 11, opacity: 0.6, marginBottom: 4 }}>
        Round {round.round_num} · phases (rule-based)
      </div>
      <Chip side="T" seg={findSegment(round.t_phases, currentTick)} />
      <Chip side="CT" seg={findSegment(round.ct_phases, currentTick)} />
      <div style={{ display: "grid", gap: 3, marginTop: 6 }}>
        <Track round={round} segs={round.t_phases} tick={currentTick} />
        <Track round={round} segs={round.ct_phases} tick={currentTick} />
      </div>
    </div>
  );
}
