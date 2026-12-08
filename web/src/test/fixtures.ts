import type { OutcomeArm, UpliftRow } from "../types";

export function arm(over: Partial<OutcomeArm> = {}): OutcomeArm {
  return {
    harness: "claude",
    model: "m1",
    resolved_model: "m1",
    tier: "t",
    effort: "",
    condition: "off",
    isolation_mode: "clean",
    isolation_note: "",
    n_cases: 1,
    n_runs: 8,
    hidden_pass_rate: 0.5,
    hidden_pass_ci: [0, 1],
    all_pass_rate: 0.5,
    all_pass_ci: [0, 1],
    tdd_compliance: 0.25,
    tdd_compliance_ci: [0, 1],
    judge_rubric_mean: null,
    median_latency_s: 10,
    mean_cost_usd: 0.1,
    cost_label: "",
    median_total_tokens: 1000,
    median_turn1_tokens: null,
    permission_denials_total: 0,
    saturation_flag: "ok",
    ...over,
  };
}

export function uplift(over: Partial<UpliftRow> = {}): UpliftRow {
  return {
    harness: "claude",
    model: "m1",
    tier: "t",
    isolation_mode: "clean",
    treatment: "skill_on",
    off_hidden_rate: 0.5,
    on_hidden_rate: 0.6,
    hidden_delta: 0.1,
    hidden_delta_ci: [0, 0.2],
    no_clear_difference: false,
    off_tdd: 0.2,
    on_tdd: 0.7,
    tdd_delta: 0.5,
    tdd_delta_ci: [0.3, 0.7],
    tdd_no_clear_difference: false,
    latency_delta_s: 0,
    cost_delta_usd: null,
    cost_label: "",
    turn1_context_tax_tokens: null,
    judge_wins: 0,
    judge_losses: 0,
    judge_ties: 0,
    ...over,
  };
}
