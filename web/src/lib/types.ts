// The shapes the Python API sends. Numbers that must not lose a digit travel as strings (decimals); the screens
// format them for display only.

export type Role = "operator" | "reviewer" | "preparer" | "checker" | "approver" | "auditor";
export type RunStatusKind = "awaiting" | "running" | "stalled" | "failed" | "approved" | "starting";
export type Gate = "G0" | "G1" | "G2";
export type Severity = "critical" | "major" | "minor" | "info";
export type ComplianceStatus =
  | "compliant"
  | "conditional"
  | "breached"
  | "manual_review"
  | "monitoring"
  | "not_applicable"
  | "not_specified"
  | "blocked";
export type FactStatus =
  | "single"
  | "agreed"
  | "superseded"
  | "conflict"
  | "resolved"
  | "placeholder"
  | "not_applicable"
  | "missing";
export type BuildClass = "public" | "licensed" | "internal" | "restricted" | "governance" | "unknown";

export interface User {
  user_id: string;
  name: string;
  roles: Role[];
}

export interface SessionInfo {
  user: User;
  csrf: string;
}

export interface Persona {
  user_id: string;
  name: string;
  roles: Role[];
  needs_password: boolean;
}

export interface TimelineEntry {
  stage: string;
  at: string;
  text: string;
  actor: string;
  gate?: string;
}

export interface Job {
  kind: string;
  by: string;
  state: "running" | "done" | "failed";
  message: string | null;
  started_at: string;
  ended_at: string | null;
}

export interface RunStatus {
  run_id: string;
  label: string;
  profile: string;
  started_by: string;
  started_at: string;
  status: RunStatusKind;
  stage: string;
  gate: Gate | null;
  step: "submit" | "check" | "approve" | null;
  awaiting_roles: Role[];
  actions: string[];
  token: string | null;
  version: number;
  working_version: number | null;
  bundle_sha256: string | null;
  fingerprint: string | null;
  blocked: string | null;
  rejection: { reason?: string; message?: string; [k: string]: unknown } | null;
  error: string | null;
  signoff: Record<string, SignoffStep | undefined>;
  returns: ReturnRecord[];
  timeline: TimelineEntry[];
  job: Job | null;
}

export interface RunSummary {
  run_id: string;
  label: string;
  profile: string;
  started_by: string;
  started_at: string;
  status: RunStatusKind;
  stage: string;
  version: number;
  updated_at: string;
}

/** A signature at G2. The keys of `signoff` are "prepared", "checked" and "approved". */
export interface SignoffStep {
  by: string;
  at: string;
  comment?: string | null;
  bundle_sha256?: string;
  version?: number;
  [k: string]: unknown;
}

/** A G2 return: who sent which version back from which step, and why. */
export interface ReturnRecord {
  version?: number;
  by?: string;
  at?: string;
  step?: string;
  reason?: string;
  [k: string]: unknown;
}

// ------------------------------------------------------------------------------------------------ gate G0

export interface G0Document {
  doc_id: string;
  file_name: string;
  relative_path: string;
  doc_type: string;
  build_class: BuildClass;
  pack_label: string;
  basis: string[];
  version_or_date: string | null;
  scanned_pages: number;
  pii_hits: Record<string, number>;
  hidden_sheets_skipped: number;
  needs_confirmation: boolean;
  confirmed_by: string | null;
  reaches_a_model: boolean;
}

export interface G0View {
  gate: "G0";
  token: string;
  /** an answer is being worked; this is the screen as it was */
  busy?: boolean;
  policy: {
    name: string;
    synthetic: boolean;
    version: string | null;
    effective_date: string | null;
    source_sha256: string | null;
    rules_file_sha256: string;
    confirm_sha256: string;
    transcribed_by: string;
    transcribed_on: string;
    not_specified: string[];
    version_to_enter: boolean;
    effective_date_to_enter: boolean;
  };
  readings: {
    test_id: string;
    board: string;
    title: string;
    clause: string;
    options: { definition: string; label: string }[];
    proposed: string | null;
  }[];
  bank_params: {
    as_of: string;
    owner: string;
    source: string;
    synthetic: boolean;
    unit: string;
    age_days: number;
    max_age_days: number;
    stale: boolean;
    sha256: string;
  };
  documents: G0Document[];
  flagged: string[];
  allowed_types: { doc_type: string; build_class: BuildClass }[];
  model_use: { mode: string; classes_that_may_reach_a_model: string[] };
  rejection: { reason?: string; [k: string]: unknown } | null;
}

// ------------------------------------------------------------------------------------------------ gate G1

export interface ExceptionOption {
  ref: string;
  value: string;
  source: string;
  rank: number;
  proposed: boolean;
}

export interface Resolution {
  exception_id: string;
  fingerprint: string;
  kind: "selected_value" | "accepted" | "acknowledged";
  selected_value: string | null;
  rationale: string;
  source: string | null;
  resolved_by: string;
  resolved_at: string;
}

export interface ExceptionRecord {
  exception_id: string;
  category: string;
  code: string;
  severity: Severity;
  title: string;
  detail: string;
  subject: string;
  evidence: string[];
  options: ExceptionOption[];
  proposed: string | null;
  status: "open" | "resolved" | "acknowledged" | "reopened";
  resolution: Resolution | null;
  note: string | null;
  fingerprint: string;
}

export interface ExceptionSummary {
  total: number;
  open: number;
  by_category: Record<string, number>;
  by_severity: Record<string, number>;
  blocking: string[];
  can_approve: boolean;
  headline: string;
  fingerprint: string;
}

export interface FindingsReadout {
  fingerprint: string;
  summary: ExceptionSummary;
  exceptions: ExceptionRecord[];
}

export interface ComplianceHeadline {
  headline: string;
  outcome: string;
  provisional_outcome: string | null;
  counts: Record<string, number>;
  conditions: string[];
  deviations: string[];
  manual_reviews: string[];
  ceiling: string | null;
  strictest_condition: string | null;
  approval: string | null;
  blocked_reason: string | null;
}

export interface ReviewerInputs {
  application_amount: string | null;
  application_shares: string | null;
  bid_price: string | null;
  gmp: string | null;
  treps_rate_pct: string | null;
  fd_rate_pct: string | null;
  days_blocked: string | null;
  fd_placement_pct: string | null;
  template_net_worth: string | null;
  gmp_source: string | null;
  issuer_industry: string | null;
  issuer_group: string | null;
  template_net_worth_source: string | null;
  existing_issuer_shares: string;
  tech_led: boolean | null;
  anchor_origin: [string, string][];
  scenarios: string[];
}

interface ReadingSource {
  value: string;
  doc_id: string;
  page: number;
  quote: string;
}

export interface G1View {
  ai_cross_checks?: {
    field: string;
    label: string;
    status: "differs";
    ai: ReadingSource;
    code: ReadingSource;
  }[];
  gate: "G1";
  token: string;
  /** an answer is being worked; this is the screen as it was */
  busy?: boolean;
  version: number;
  blocked: string | null;
  rejection: { reason?: string; [k: string]: unknown } | null;
  returned: ReturnRecord | null;
  makers: string[];
  reviewer: ReviewerInputs | null;
  snapshots: Record<string, { source_url: string; retrieved_at: string }>;
  board_chosen: string | null;
  fingerprint: string;
  board: string;
  as_of: string;
  as_of_basis: string;
  compliance: ComplianceHeadline;
  summary: ExceptionSummary;
  exceptions: ExceptionRecord[];
  decisions_needed: { test_id: string; title: string; clause: string; reason: string | null }[];
  anchor_unclassified: { key: string; label: string; shares: number; share_pct: number }[];
  can_complete: boolean;
  needs_note: boolean;
  complete_blockers: string[];
}

// ------------------------------------------------------------------------------------------------ gate G2

export interface BundleFile {
  name: string;
  sha256: string;
  bytes: number;
}

export interface Bundle {
  version: number;
  sha256: string;
  files: BundleFile[];
  fingerprint: string;
  rendered_at: string;
  can_approve: boolean;
  open_critical: number;
  open_findings: number;
  headline: string;
  policy_outcome: string;
  board: string;
  trail?: { entries: number; head: string | null; intact: boolean; problem: string | null } | null;
}

export interface LedgerState {
  ok: boolean;
  entries: number;
  head: string | null;
  text: string;
  authenticated?: boolean;
}

export interface G2View {
  gate: "G2";
  token: string;
  /** an answer is being worked; this is the screen as it was */
  busy?: boolean;
  step: "submit" | "check" | "approve";
  version: number;
  bundle: Bundle;
  files_intact: boolean;
  files_problem: string | null;
  signoff: Record<string, SignoffStep | undefined>;
  makers: string[];
  barred_from_checking: string[];
  barred_from_approving: string[];
  returns: ReturnRecord[];
  rejection: { reason?: string; [k: string]: unknown } | null;
  ledger: LedgerState;
}

export type GateView = G0View | G1View | G2View;
export type ViewResponse = GateView | { gate: null; status: string };

// ------------------------------------------------------------------------------------------------ readouts

export interface SourceRef {
  doc_id: string;
  doc_type: string;
  value: unknown;
  unit: string | null;
  page: number | null;
  printed_page: string | null;
  quote: string | null;
  locator: string | null;
  method: string;
  confidence: number;
  placeholder: boolean;
  note: string | null;
}

export interface Fact {
  key: string;
  field_id: string;
  name: string;
  group: string;
  section: string | null;
  type: string | null;
  unit_kind: string | null;
  period: string | null;
  row: string | null;
  value: unknown;
  unit: string | null;
  status: FactStatus;
  usable: boolean;
  note: string | null;
  mandatory: boolean;
  critical: boolean;
  source: SourceRef | null;
  others: SourceRef[];
  disagreeing: string[];
}

export interface MetricInput {
  name: string;
  ref: string;
  value: unknown;
  unit: string | null;
  assumed: boolean;
}

export interface Metric {
  metric_id: string;
  name: string;
  basis: "template" | "standard" | "common";
  value: string | null;
  unit: string;
  period: string | null;
  formula: string;
  inputs: MetricInput[];
  status: "ok" | "not_meaningful" | "not_computed" | "invalid";
  note: string | null;
  excel: string | null;
  exception_ids: string[];
  parity_status: string;
}

export interface Check {
  check_id: string;
  description: string;
  expected: string | null;
  actual: string | null;
  difference: string | null;
  tolerance: string;
  passed: boolean | null;
  severity: Severity;
  refs: string[];
  note: string | null;
  unit: string | null;
}

export interface AnchorInvestor {
  rank: number;
  key: string;
  label: string;
  category: string;
  origin: "domestic" | "foreign" | "unclassified";
  basis: string;
  shares: string;
  complete: boolean;
  share_pct: string | null;
  decided_by_reviewer: boolean;
  lines: { serial: number; name: string; letter_category: string; shares: string | null; ref: string }[];
}

export interface Working {
  fingerprint: string;
  board: string;
  as_of: string;
  as_of_basis: string;
  company: string | null;
  facts: Fact[];
  metrics: Metric[];
  checks: Check[];
  anchor: { total_shares: string; investors: AnchorInvestor[]; by_origin: Record<string, string> } | null;
  notes: string[];
}

export interface Reading {
  definition: string;
  label: string;
  actual: string | null;
  value: string | null;
  status: ComplianceStatus;
  note: string | null;
  primary: boolean;
}

/** A person's conclusion on a rule the engine leaves to judgement (gate G1). */
export interface ReviewerDecision {
  test_id: string;
  status: ComplianceStatus;
  rationale: string;
  decided_by: string;
  decided_at: string;
  evidence: string[];
}

export interface ComplianceTest {
  test_id: string;
  title: string;
  kind: string;
  clause: string;
  section: string | null;
  page: number | null;
  threshold: string;
  actual: string | null;
  status: ComplianceStatus;
  computed: ComplianceStatus;
  readings: Reading[];
  sensitive: boolean;
  borderline: boolean;
  condition: string | null;
  required_subscription: string | null;
  evidence: string[];
  severity: "critical" | "major" | "minor";
  note: string | null;
  blocked_reason: string | null;
  decision: ReviewerDecision | null;
  reviewer_note: string | null;
}

export interface ComplianceSummary extends ComplianceHeadline {
  board: string;
  policy_name: string;
  policy_version: string | null;
  sensitive: string[];
  fingerprint: string;
}

export interface ComplianceReadout {
  fingerprint: string;
  board: string;
  as_of: string;
  summary: ComplianceSummary;
  tests: ComplianceTest[];
  metrics: Metric[];
  reviewer: Record<string, unknown>;
  /** the reviewer's own notes by test id, apart from decisions (a test's reviewer_note joins the two) */
  notes: Record<string, string>;
}

export type NoteBlock =
  | { type: "title"; text: string }
  | { type: "heading"; text: string }
  | { type: "para"; text: string; bold: boolean; italic: boolean; muted: boolean }
  | {
      type: "table";
      header: string[] | null;
      rows: string[][];
      widths: number[];
      fills: [number, number, string][];
      tones?: [number, number, string][];
      bold_first: boolean;
    };

export interface NoteSource {
  number: number;
  key: string;
  where: string;
  source: SourceRef | null;
}

export interface NoteReadout {
  fingerprint: string;
  issued_version: number | null;
  blocks: NoteBlock[];
  sources: NoteSource[];
  tags: Record<string, string>;
  trail: { entries: number; head: string | null; intact: boolean; problem: string | null } | null;
}

export interface DocumentRecord {
  doc_id: string;
  file_name: string;
  relative_path: string;
  doc_type: string;
  pack_label: string;
  build_class: BuildClass;
  owner: string;
  version_or_date: string | null;
  sha256: string;
  size_bytes: number;
  ingested_at: string;
  page_count: number | null;
  text_chars: number | null;
  scanned_pages: number;
  pii_hits: Record<string, number>;
  hidden_sheets_skipped: number;
  classification_basis: string[];
  needs_confirmation: boolean;
  confirmed_by: string | null;
  supersedes: string | null;
  corroborates: string[];
  is_pdf: boolean;
}

export interface FoundBoxes {
  width: number;
  height: number;
  matched: "quote" | "line" | "opening" | "value" | null;
  boxes: { x: number; y: number; w: number; h: number }[];
}

export interface AuditEntry {
  v: number;
  seq: number;
  at: string;
  actor: string;
  role: string | null;
  action: string;
  subject: string;
  run: string | null;
  item: string | null;
  detail: Record<string, unknown>;
  prev_hash: string;
  hash: string;
  mac: string;
}

export interface VersionsResponse {
  current: number;
  versions: Bundle[];
}

// ------------------------------------------------------------------------------------------------ the policy

export interface PolicyRule {
  id: string;
  kind: string;
  title: string;
  clause: string;
  section: string | null;
  page: number | null;
  severity: "critical" | "major" | "minor";
  /** what the rule asks for, from its transcribed parameters */
  rule: string;
  readings: { definition: string; label: string }[];
  /** the wording admits more than one reading, so gate G0 adopts the bank's */
  reading_at_g0: boolean;
  limit_ids: string[];
}

export interface PolicyLimit {
  id: string;
  name: string;
  category: "internal" | "regulatory";
  base: string;
  pct: string;
  measure: string;
  applies_to: string[];
  binding: boolean;
  clause: string;
  section: string | null;
  page: number | null;
}

export interface ApprovalRoute {
  committee: string;
  members: string[];
  approver: string;
  in_absence: string | null;
  deviations: string;
  clause: string;
  section: string | null;
  page: number | null;
}

export interface PolicyReadout {
  profile: string;
  policy: {
    name: string;
    synthetic: boolean;
    version: string | null;
    effective_date: string | null;
    source_sha256: string | null;
    rules_file_sha256: string;
    transcribed_by: string;
    transcribed_on: string;
    not_specified: string[];
  };
  boards: Record<string, PolicyRule[]>;
  limits: PolicyLimit[];
  approval: Record<string, ApprovalRoute>;
  bank: {
    as_of: string;
    owner: string;
    source: string;
    synthetic: boolean;
    unit: string;
    age_days: number;
    max_age_days: number;
    stale: boolean;
    sha256: string;
    net_worth: string;
    paid_up_capital_and_reserves: string;
    capital_funds: string;
    bank_paid_up_capital: string | null;
    exposure: {
      as_of: string;
      mainboard_ipo_outstanding: string;
      sme_ipo_outstanding: string;
      direct_capital_market: string;
      capital_market_all_forms: string;
      holdings: number;
    };
    relationships: number;
  };
  model: {
    mode: string;
    standing_mode: string;
    provider: string;
    region: string;
    roles: Record<string, { model_id: string | null; allowed_classes: string[]; max_tokens: number; max_calls_per_run: number }>;
    budget: {
      max_calls_per_run: number;
      max_input_tokens_per_run: number;
      max_output_tokens_per_run: number;
      daily_usd_cap: string;
      hard_stop_usd: string;
    };
    classes_that_may_reach_a_model: string[];
  };
  files: Record<string, string>;
}
