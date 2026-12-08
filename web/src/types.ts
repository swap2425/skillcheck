export type TabId = "overview" | "benchmark" | "explore" | "label";
export type ExploreSection = "triggers" | "evidence";

export interface KappaInfo {
  n: number;
  kappa: number | null;
  raw_agreement: number | null;
  status: string;
}

export interface TrustSummary {
  total_runs: number;
  leak_count: number;
  denial_runs: number;
  kappa: KappaInfo;
  blinding: {
    n: number;
    correct: number;
    accuracy: number | null;
    status: string;
  };
  self_judge_bias: {
    n: number;
    label: string;
    agreement: KappaInfo | null;
    self_favors_on_rate: number | null;
    cross_favors_on_rate: number | null;
  };
  privacy_mode: string;
  isolation_audit_by_harness?: Record<string, string>;
  power_note: string;
}

export interface OutcomeArm {
  harness: string;
  model: string;
  resolved_model: string;
  tier: string;
  effort: string;
  condition: "off" | "skill_on" | "rule_on";
  isolation_mode: "clean" | "real_user_setup";
  isolation_note: string;
  n_cases: number;
  n_runs: number;
  skill_trigger_hits?: number;
  skill_trigger_rate?: number;
  hidden_pass_rate: number;
  hidden_pass_ci: [number, number];
  all_pass_rate: number;
  all_pass_ci: [number, number];
  tdd_compliance: number;
  tdd_compliance_ci: [number, number];
  judge_rubric_mean: number | null;
  judge_rubric_min?: number | null;
  judge_rubric_max?: number | null;
  judge_rubric_q1?: number | null;
  judge_rubric_q3?: number | null;
  median_latency_s: number;
  mean_cost_usd: number | null;
  cost_label: string;
  median_total_tokens: number;
  median_turn1_tokens: number | null;
  permission_denials_total: number;
  saturation_flag: "ok" | "ceiling" | "floor";
}

export interface UpliftRow {
  harness: string;
  model: string;
  resolved_model?: string;
  effort?: string;
  tier: string;
  isolation_mode: "clean" | "real_user_setup";
  treatment: "skill_on" | "rule_on";
  off_hidden_rate: number;
  on_hidden_rate: number;
  hidden_delta: number;
  hidden_delta_ci: [number, number];
  no_clear_difference: boolean;
  off_tdd: number;
  on_tdd: number;
  off_skill_hits?: number;
  on_skill_hits?: number;
  on_runs?: number;
  tdd_delta: number;
  tdd_delta_ci: [number, number];
  tdd_no_clear_difference: boolean;
  off_judge_mean?: number | null;
  on_judge_mean?: number | null;
  off_judge_min?: number | null;
  off_judge_max?: number | null;
  on_judge_min?: number | null;
  on_judge_max?: number | null;
  judge_delta?: number | null;
  judge_delta_ci?: [number, number] | null;
  judge_no_clear_difference?: boolean;
  latency_delta_s: number;
  cost_delta_usd: number | null;
  cost_label: string;
  turn1_context_tax_tokens: number | null;
  judge_wins: number;
  judge_losses: number;
  judge_ties: number;
}

export interface MissedTriggerExample {
  repeat: number;
  trigger_class: string;
  fired_skill: string | null;
  what_it_did: string;
}

export interface TriggerQueryDetail {
  case_id: string;
  expect_trigger: boolean;
  prompt: string;
  repeats: number;
  ours_hits: number;
  builtin_hits: number;
  other_hits: number;
  fired_names: string[];
  missed_examples?: MissedTriggerExample[];
}

export type PrimaryMetric = "trace" | "judge" | "hidden_pass";

export interface TriggerRow {
  skill: string;
  skill_description?: string;
  harness: string;
  model: string;
  resolved_model?: string;
  effort?: string;
  isolation_mode: "clean" | "real_user_setup";
  isolation_note: string;
  n_pos_queries: number;
  n_neg_queries: number;
  total_runs: number;
  recall: number;
  recall_ci: [number, number];
  recall_wilson_maj?: [number, number];
  fpr: number;
  fpr_ci: [number, number];
  fpr_wilson_maj?: [number, number];
  precision: number | null;
  class_counts?: { ours: number; builtin: number; other: number; none: number };
  pos_class_counts: { ours: number; builtin: number; other: number; none: number };
  median_latency_s: number;
  mean_cost_usd: number | null;
  cost_label: string;
  queries: TriggerQueryDetail[];
}

export interface LintRow {
  name: string;
  kind: string;
  valid: boolean;
  dmi: boolean;
  frontmatter_tokens: number;
  body_tokens: number;
  warnings: string[];
}

export interface TimelineStep {
  seq: number;
  type: string;
  label: string;
  status: string;
}

export interface EvidenceCondition {
  cache_key?: string;
  repeat: number;
  hidden_pass_rate: number | null;
  hidden_passed: number;
  hidden_total: number;
  agent_tests_pass: boolean;
  new_test_functions: number;
  tdd_compliance: number;
  test_before_impl: boolean;
  red_before_green: boolean;
  vertical_cycles: number;
  trigger_class: string;
  triggered_skill: string | null;
  latency_s: number;
  cost_usd: number | null;
  cost_label: string;
  tokens_total: number;
  thinking_tokens: number;
  permission_denials: number;
  timeline: TimelineStep[];
  diff: string;
}

export interface JudgeNote {
  comparison: string;
  judge: string;
  is_self: boolean;
  input_mode: string;
  winner: string;
  order_ab?: string;
  order_ba?: string;
  mean_a?: number;
  mean_b?: number;
  rationale: string;
}

export interface EvidenceItem {
  id: string;
  harness: string;
  model: string;
  resolved_model?: string;
  effort?: string;
  tier: string;
  isolation_mode: string;
  isolation_note: string;
  case_id: string;
  conditions: Record<string, EvidenceCondition>;
  judge_notes: JudgeNote[];
}

export interface MissedOutcomeItem {
  skill: string;
  harness: string;
  model: string;
  case_id: string;
  skill_description: string;
  prompt: string;
  trigger_class: string;
  fired_skill: string | null;
  what_it_did: string;
  missed_count: number;
  total_count: number;
}

export interface FixLoopQueryDelta {
  case_id: string;
  expect_trigger: boolean;
  prompt: string;
  before_hits: number;
  before_repeats: number;
  after_hits: number;
  after_repeats: number;
}

export interface FixLoopComparison {
  skill: string;
  harness: string;
  model: string;
  before_description: string;
  after_description: string;
  before_recall_hits: number;
  before_recall_total: number;
  after_recall_hits: number;
  after_recall_total: number;
  before_fpr_hits: number;
  before_fpr_total: number;
  after_fpr_hits: number;
  after_fpr_total: number;
  false_triggers: { case_id: string; prompt: string; hits: number; repeats: number }[];
  before_recall: number;
  after_recall: number;
  before_fpr: number;
  after_fpr: number;
  before_pos_runs: number;
  after_pos_runs: number;
  before_neg_runs: number;
  after_neg_runs: number;
  query_deltas: FixLoopQueryDelta[];
}

export interface ArtifactInfo {
  name: string;
  kind: "skill" | "rule";
  when_to_use: string;
  what_it_does: string;
  sections: string[];
  files: string[];
  size_tokens: number;
  frontmatter_tokens: number | null;
  source: string;
  derived_from: string | null;
  tested_in: ("triggers" | "outcomes")[];
}

export interface ReportPayload {
  artifacts?: ArtifactInfo[];
  generated_at_utc: string;
  harnesses: string[];
  models: string[];
  versions: Record<string, string>;
  trust: TrustSummary;
  lint: LintRow[];
  triggers: TriggerRow[];
  outcome_artifacts?: string[];
  trace_metric_label?: string | null;
  trace_scoring_note?: string | null;
  missed_outcomes?: MissedOutcomeItem[];
  fix_loop?: FixLoopComparison | null;
  outcomes: {
    primary_metric?: PrimaryMetric;
    arms: OutcomeArm[];
    uplifts: UpliftRow[];
  };
  evidence: EvidenceItem[];
}

export interface FullRunDetail {
  cache_key: string;
  run_id: string;
  harness: string;
  model: string;
  resolved_model: string;
  condition: string;
  case_id: string;
  repeat: number;
  tests_first_diff: string;
  full_diff: string;
  agent_test_code: string;
  redacted_thread: string;
  timeline: TimelineStep[];
  latency_s: number;
  headline_cost_usd: number | null;
  cost_label: string;
  tokens_in: number;
  tokens_out: number;
  thinking_tokens: number;
  permission_denials: number;
  deterministic?: Record<string, unknown> | null;
  trace?: Record<string, unknown> | null;
}

export interface BlindOptionPayload {
  tests_first_diff: string;
  redacted_thread: string;
  timeline: Pick<TimelineStep, "label" | "status">[];
}

export type LabelChoice = "1" | "2" | "tie";

export interface ExistingLabel {
  chosen_option: LabelChoice;
  notes: string;
}

/** Light queue entry: the heavy diffs come from /api/label-queue/{pair_id}. */
export interface LabelQueueItem {
  pair_id: string;
  case_id: string;
  existing_label: ExistingLabel | null;
}

export interface LabelPairDetail {
  pair_id: string;
  case_id: string;
  prompt: string;
  option_1: BlindOptionPayload;
  option_2: BlindOptionPayload;
  existing_label: ExistingLabel | null;
}

export interface LabelSummary {
  labeled_count: number;
  target_sample: number;
  kappa_unlocked: boolean;
  kappa: KappaInfo;
}

export interface LabelQueueResponse extends LabelSummary {
  total_judged_pairs: number;
  items: LabelQueueItem[];
}

export type LabelSaveResponse = LabelSummary & { saved: boolean; pair_id: string };
export type LabelDeleteResponse = LabelSummary & { deleted: boolean };
