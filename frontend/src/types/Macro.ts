export type TPhase =
  | "freezetime"
  | "default"
  | "contact"
  | "fake"
  | "execute"
  | "post_plant"
  | "round_over";

export type CTPhase = "standard" | "push" | "stack" | "rotate";

export interface PhaseSegment {
  team: "T" | "CT";
  phase: TPhase | CTPhase;
  site: "A" | "B" | null;
  label: string;
  start_tick: number;
  end_tick: number;
  evidence: string;
}

export interface RoundPhases {
  round_num: number;
  start_tick: number;
  end_tick: number;
  freeze_end_tick: number;
  first_contact_tick: number | null;
  plant: { tick: number; site: "A" | "B" } | null;
  commit: { site: "A" | "B"; start_tick: number } | null;
  t_phases: PhaseSegment[];
  ct_phases: PhaseSegment[];
}

export interface MacroPhasesResponse {
  map?: string;
  supported: boolean;
  reason?: string;
  tickrate?: number;
  rounds: RoundPhases[];
  error?: string;
}
