// Words and tones for the engine's codes. One place, so a status reads the same on every screen.

import type { BuildClass, ComplianceStatus, FactStatus, Role, RunStatusKind, Severity } from "./types";

export type Tone = "neutral" | "navy" | "teal" | "green" | "amber" | "orange" | "red" | "violet" | "muted";

export const DOC_TYPE: Record<string, string> = {
  rhp: "Red herring prospectus",
  drhp: "Draft red herring prospectus",
  prospectus: "Prospectus",
  nse_issue_information: "NSE issue information",
  nse_post_anchor_parameters: "NSE security parameters",
  anchor_allocation_letter: "Anchor allocation letter",
  price_band_advertisement: "Price band advertisement",
  rating_rationale: "Credit rating rationale",
  market_data_links: "Market data links",
  investment_policy: "Investment policy",
  capital_market_exposure: "Capital market exposure report",
  reference_working: "Bank's own IPO working",
  reference_ic_note: "Bank's own IC note",
  governance: "Requirements document",
  unknown: "Not identified",
};

export const DOC_SHORT: Record<string, string> = {
  rhp: "RHP",
  drhp: "DRHP",
  prospectus: "Prospectus",
  nse_issue_information: "NSE issue info",
  nse_post_anchor_parameters: "NSE parameters",
  anchor_allocation_letter: "Anchor letter",
  price_band_advertisement: "Price band ad",
  rating_rationale: "Rating rationale",
  market_data_links: "Market links",
  investment_policy: "Policy",
  capital_market_exposure: "Exposure report",
  reference_working: "Bank working",
  reference_ic_note: "Bank IC note",
  governance: "Requirements",
  unknown: "Unidentified",
};

// The prefix of a document id (RHP-2328bdff) says what kind of document it is.
export const DOC_ID_PREFIX: Record<string, string> = {
  RHP: "RHP",
  DRHP: "DRHP",
  PROS: "Prospectus",
  NSEINFO: "NSE issue info",
  NSEPARAM: "NSE parameters",
  ANCHOR: "Anchor letter",
  AD: "Price band ad",
  LINKS: "Market links",
  RATING: "Rating rationale",
  POLICY: "Policy",
  EXPOSURE: "Exposure report",
  REFWORK: "Bank working",
  REFNOTE: "Bank IC note",
  GOV: "Requirements",
  DOC: "Document",
};

export function docLabel(docId: string): string {
  return DOC_ID_PREFIX[docId.split("-")[0]] ?? docId;
}

export const BUILD_CLASS: Record<BuildClass, { label: string; tone: Tone; help: string }> = {
  public: { label: "Public", tone: "teal", help: "Published document. The only class an approved model may ever see." },
  licensed: { label: "Licensed", tone: "violet", help: "Third-party licensed content. Read by code on this machine only." },
  internal: { label: "Internal", tone: "amber", help: "Bank internal. Read by code on this machine only." },
  restricted: { label: "Restricted", tone: "red", help: "Reference outputs. Code on this machine only, never in public artefacts." },
  governance: { label: "Governance", tone: "muted", help: "Requirements document. Not used for figures." },
  unknown: { label: "Unknown", tone: "red", help: "Treated as restricted until a reviewer confirms it at gate G0." },
};

export const COMPLIANCE: Record<ComplianceStatus, { label: string; tone: Tone }> = {
  compliant: { label: "Compliant", tone: "green" },
  conditional: { label: "Conditional", tone: "amber" },
  breached: { label: "Breached", tone: "red" },
  manual_review: { label: "Needs judgement", tone: "orange" },
  monitoring: { label: "After listing", tone: "navy" },
  not_applicable: { label: "Not applicable", tone: "muted" },
  not_specified: { label: "Not in policy", tone: "muted" },
  blocked: { label: "Blocked", tone: "red" },
};

export const OUTCOME: Record<string, { label: string; tone: Tone }> = {
  eligible: { label: "Eligible", tone: "green" },
  eligible_subject_to_conditions: { label: "Eligible, subject to conditions", tone: "amber" },
  manual_review_required: { label: "Manual review required", tone: "orange" },
  not_eligible_as_proposed: { label: "Not eligible as proposed", tone: "red" },
  blocked: { label: "Blocked until G0", tone: "red" },
};

export const SEVERITY: Record<Severity, { label: string; tone: Tone }> = {
  critical: { label: "Critical", tone: "red" },
  major: { label: "Major", tone: "orange" },
  minor: { label: "Minor", tone: "amber" },
  info: { label: "Info", tone: "muted" },
};

export const FACT_STATUS: Record<FactStatus, { label: string; tone: Tone; help: string }> = {
  single: { label: "1 source", tone: "neutral", help: "Read from one document." },
  agreed: { label: "Agreed", tone: "green", help: "Two or more documents state the same value." },
  superseded: { label: "Superseded", tone: "muted", help: "A later filing of the same rank replaced an earlier value." },
  conflict: { label: "Conflict", tone: "red", help: "Documents disagree; a reviewer must choose at G1." },
  resolved: { label: "Resolved", tone: "teal", help: "Documents disagreed and a reviewer chose one at G1." },
  placeholder: { label: "Placeholder", tone: "amber", help: "The document prints [●]: the value is not yet fixed." },
  not_applicable: { label: "Nil / NA", tone: "muted", help: "The document prints NA, nil or a dash." },
  missing: { label: "Missing", tone: "red", help: "Not found in any document." },
};

export const RUN_STATUS: Record<RunStatusKind, { label: string; tone: Tone }> = {
  awaiting: { label: "Waiting for a person", tone: "amber" },
  running: { label: "Working", tone: "navy" },
  starting: { label: "Starting", tone: "navy" },
  stalled: { label: "Stalled", tone: "orange" },
  failed: { label: "Failed", tone: "red" },
  approved: { label: "Approved", tone: "green" },
};

export const ROLE: Record<Role, { label: string; does: string }> = {
  operator: { label: "Operations", does: "Starts runs and loads the document pack" },
  reviewer: { label: "Reviewer", does: "Confirms documents and policy (G0) and resolves findings (G1)" },
  preparer: { label: "Preparer (maker)", does: "Completes the review and submits the note (G1, G2)" },
  checker: { label: "Checker", does: "Checks the submitted note and working (G2)" },
  approver: { label: "Approver", does: "Approves the note for the committee or returns it (G2)" },
  auditor: { label: "Auditor", does: "Reads everything, changes nothing" },
};

export const CATEGORY: Record<string, string> = {
  missing_field: "Missing input",
  conflicting_values: "Conflicting sources",
  stale_data: "Stale data",
  unsupported_calculation: "Unsupported figure",
  policy: "Policy rule",
  reconciliation: "Reconciliation",
  document_integrity: "Document integrity",
};

export const ANCHOR_CATEGORY: Record<string, string> = {
  mutual_fund: "Mutual fund",
  insurance: "Life insurer",
  aif: "Alternative investment fund",
  fpi: "Foreign portfolio investor",
  other: "Other",
};

export const ORIGIN: Record<string, { label: string; tone: Tone }> = {
  domestic: { label: "Domestic", tone: "teal" },
  foreign: { label: "Foreign", tone: "navy" },
  unclassified: { label: "Not classified", tone: "amber" },
};

// The run's path, in the order the graph walks it. The keys are the engine's stage names.
export const STAGES: { key: string; label: string; gate?: "G0" | "G1" | "G2"; who: string }[] = [
  { key: "ingest", label: "Register documents", who: "Code" },
  { key: "g0", label: "Confirm documents & policy", gate: "G0", who: "Reviewer" },
  { key: "extract", label: "Read every field", who: "Code" },
  { key: "assemble", label: "Calculate & test policy", who: "Code" },
  { key: "g1", label: "Resolve findings", gate: "G1", who: "Reviewer / preparer" },
  { key: "render", label: "Write note & working", who: "Code" },
  { key: "g2", label: "Maker · checker · approver", gate: "G2", who: "Three people" },
  { key: "done", label: "Approved for committee", who: "" },
];

export function stageIndex(stage: string | null | undefined): number {
  if (!stage) return 0;
  const s = stage.toLowerCase();
  const map: Record<string, number> = {
    start: 0,
    ingest: 0,
    g0: 1,
    extract: 2,
    fill: 2,
    assemble: 3,
    g1: 4,
    narrate: 5,
    render: 5,
    g2: 6,
    done: 7,
    approved: 7,
  };
  return map[s] ?? 0;
}

export const TAG: Record<string, { label: string; tone: Tone; long: string }> = {
  F: { label: "F", tone: "navy", long: "Fact read from a document" },
  C: { label: "C", tone: "teal", long: "Calculated by the engine" },
  R: { label: "R", tone: "amber", long: "Entered by a reviewer" },
  AI: { label: "AI", tone: "violet", long: "Drafted by a language model" },
};

// How a value was read off its page.
export const METHOD: Record<string, string> = {
  table: "Table reader",
  text: "Text layer",
  agent: "Model-assisted",
  vision: "Page image (model)",
  anchor: "Anchor letter reader",
  manual: "Entered by a person",
  reference: "Bank reference",
};

// Which definition a calculation follows; both are kept so a difference can be explained.
export const BASIS: Record<string, { label: string; help: string }> = {
  template: { label: "Bank's working", help: "The bank's own working formula, reproduced exactly." },
  standard: { label: "Standard", help: "The standard definition in the data document." },
  common: { label: "Both", help: "The bank's working and the standard definition agree on the formula." },
};

// Calculations, grouped by the start of their id.
export const METRIC_GROUP: [string, string][] = [
  ["issue.", "Issue size & structure"],
  ["valuation.", "Valuation"],
  ["fin.", "Financials"],
  ["holding.", "Shareholding"],
  ["market.", "Market & listing"],
  ["allotment.", "Application & allotment"],
  ["limits.", "Bank limits"],
  ["economics.", "Cost of money"],
  ["anchor.", "Anchor book"],
];

export function metricGroup(id: string): string {
  return METRIC_GROUP.find(([p]) => id.startsWith(p))?.[1] ?? "Other";
}

// What each audit-trail entry records, in words. The keys are the engine's action names.
export const AUDIT_ACTION: Record<string, { label: string; tone: Tone }> = {
  run_created: { label: "Run started", tone: "neutral" },
  document_ingested: { label: "Document registered", tone: "neutral" },
  document_classified: { label: "Document classified", tone: "navy" },
  policy_confirmed: { label: "Policy confirmed", tone: "navy" },
  reading_adopted: { label: "Policy reading adopted", tone: "navy" },
  decision_recorded: { label: "Judgement recorded", tone: "amber" },
  exception_resolved: { label: "Finding settled", tone: "amber" },
  note_added: { label: "Note added", tone: "neutral" },
  input_entered: { label: "Input entered", tone: "amber" },
  gate_completed: { label: "Gate closed", tone: "teal" },
  version_rendered: { label: "Version written", tone: "navy" },
  output_exported: { label: "File written", tone: "muted" },
  signoff_prepared: { label: "Submitted", tone: "teal" },
  signoff_checked: { label: "Checked", tone: "teal" },
  signoff_approved: { label: "Approved", tone: "green" },
  signoff_rejected: { label: "Returned", tone: "red" },
  run_failed: { label: "Run stopped", tone: "red" },
  run_resumed: { label: "Run resumed", tone: "navy" },
  signed_in: { label: "Signed in", tone: "muted" },
  sign_in_refused: { label: "Sign-in refused", tone: "red" },
  signed_out: { label: "Signed out", tone: "muted" },
  file_downloaded: { label: "File downloaded", tone: "muted" },
  model_call: { label: "Model call", tone: "violet" },
  ledger_exported: { label: "Trail exported", tone: "muted" },
};

export function auditAction(action: string) {
  return AUDIT_ACTION[action] ?? { label: action.replace(/_/g, " "), tone: "neutral" as Tone };
}

// The three signatures of gate G2, in order: the step the engine names, the key its signature is kept under, the role.
export const SIGN_STEPS = [
  { step: "submit", signed: "prepared", role: "preparer", title: "Prepared", who: "Preparer · maker" },
  { step: "check", signed: "checked", role: "checker", title: "Checked", who: "Checker" },
  { step: "approve", signed: "approved", role: "approver", title: "Approved", who: "Approver" },
] as const;

export const STEP_WORD: Record<string, string> = { submit: "submission", check: "check", approve: "approval" };
