export type Relation = "independent" | "dependent" | "update" | "contradiction" | "unclear";

export interface Article {
  url: string;
  title: string;
  text: string;
  published_at: string | null;
  author: string | null;
  links: string[];
  date_basis?: "provider" | "supplied" | "metadata" | "url" | "text" | null;
}
export interface Source extends Article {
  id: string;
  content_hash: string;
  source_kind: "primary" | "reporting" | "reference" | "other";
  relevance_score: number;
  matched_claim_terms: string[];
  claim_stance?: "addresses" | "related" | "unrelated" | null;
  claim_quote?: string | null;
  stance_basis?: "model" | "lexical" | null;
  /** For a source about the claim: does its own account report the claim, dispute it, or only mention it? */
  claim_position?: ClaimPosition | null;
  /** First Internet Archive capture of an undated page. Context only: the page may have changed since. */
  archived_by?: string | null;
}

export interface DiscardedSource {
  url: string;
  title: string;
  reason: string;
  /** Why it was left out; older reports have none. */
  category?: "off_topic" | "different_story" | "earlier_occasion" | "not_an_article" | "unreadable" | null;
  published_at?: string | null;
  /** The page as it was read, kept so a correction can be re-checked. */
  text?: string | null;
}

export interface Finding {
  status: "lineage_identified" | "conflicting_reporting" | "inconclusive" | "insufficient_evidence";
  headline: string;
  explanation: string;
  verified_relationships: number;
  unresolved_relationships: number;
  primary_sources: number;
  sensitive_claim: boolean;
}

export interface ClaimAnswer {
  status: "reported" | "disputed" | "inconclusive";
  headline: string;
  explanation: string;
  evidence: Evidence[];
}

export interface Evidence {
  source_id: string;
  quote: string;
}

export interface Edge {
  source: string;
  target: string;
  relation: Relation;
  rationale: string;
  evidence: Evidence[];
}

export interface Lineage {
  id: string;
  name: string;
  source_ids: string[];
  origin_source_id: string | null;
  description: string;
  verified_relationships: number;
  unresolved_relationships: number;
}

export type ConnectionKind = "cites_link" | "credits_outlet" | "shared_passage";

export interface Connection {
  source: string;
  target: string;
  kind: ConnectionKind;
  strength: number;
  directed: boolean;
  detail: string;
  shared_words: number | null;
  evidence: Evidence[];
}

export interface Upstream {
  id: string;
  name: string;
  domain: string | null;
  url: string | null;
  kind: "outlet" | "document" | "link";
  cited_by: string[];
}

export interface EvidenceTrail {
  id: string;
  name: string;
  source_ids: string[];
  upstream_ids: string[];
  anchor_id: string;
  connection_count: number;
}

export interface Figure {
  text: string;
  value: number;
  unit: string;
}

/** How one source states the claim: an exact sentence from its text. */
export interface ClaimStatement {
  source_id: string;
  quote: string;
  basis: "model" | "lexical";
  coverage: number;
  states_claim: boolean;
  figures: Figure[];
  differs_from_claim: string[];
  certainty?: "definite" | "hedged";
  hedge?: string | null;
  attributed_to?: string | null;
  anonymous?: boolean;
}

/** Two sources state the claim with different figures for the same quantity. */
export interface ClaimDifference {
  source: string;
  target: string;
  directed: boolean;
  units: string[];
  source_figures: string[];
  target_figures: string[];
  detail: string;
  evidence: Evidence[];
}

export interface BriefPoint {
  tone: "info" | "warn" | "alert" | "good" | "muted";
  text: string;
  source_ids: string[];
}

export interface ReportBrief {
  headline: string;
  lede: string;
  article_count: number;
  trail_count: number;
  connected_count: number;
  upstream_count: number;
  signal_count: number;
  off_claim_count?: number;
  claim_found?: boolean;
  points: BriefPoint[];
}

export interface TraceEvent {
  action: string;
  detail: string;
  sequence: number;
  timestamp: string;
  state: string;
  next_state: string;
  remaining_budgets: Record<string, number>;
}

export interface Report {
  id: string;
  claim: string;
  mode: string;
  sources: Source[];
  edges: Edge[];
  evidence_chains: string[][];
  lineages: Lineage[];
  earliest_available: string | null;
  unresolved_sources: string[];
  warnings: string[];
  trace: TraceEvent[];
  stop_reason: string;
  summary: string;
  answer: ClaimAnswer;
  finding: Finding;
  discarded_sources: DiscardedSource[];
  /** The claim as model steps read it, when that differs from the wording typed. */
  checked_claim?: string | null;
  connections: Connection[];
  upstreams: Upstream[];
  trails: EvidenceTrail[];
  brief: ReportBrief;
  statements?: ClaimStatement[];
  differences?: ClaimDifference[];
  analysis_version?: number;
  usage?: Record<string, number>;
}

export interface InvestigationInput {
  claim: string;
  context?: string;
  approximate_date?: string;
  seed_urls?: string[];
  mode: "live" | "offline";
  articles?: Array<Omit<Article, "date_basis" | "links" | "published_at" | "author"> & Partial<Article>>;
  max_sources: number;
  max_searches: number;
  max_extractions: number;
  max_steps: number;
  max_seconds: number;
}

export interface ReportListItem {
  id: string;
  claim: string;
  created_at: string;
}

export interface ProgressSource {
  id: string;
  title: string;
  url: string;
  published_at: string | null;
  source_kind: Source["source_kind"];
  claim_stance?: Source["claim_stance"];
}

export interface InvestigationJob {
  id: string;
  claim: string;
  status: "queued" | "running" | "complete" | "failed" | "cancelled";
  cancel_requested?: boolean;
  report_id?: string | null;
  created_at: string;
  updated_at: string;
  events: TraceEvent[];
  sources: ProgressSource[];
  edges: Edge[];
  report: Report | null;
  error: string | null;
  /** How many times the run started again because the server restarted. */
  resumed?: number;
}

export type ReviewVerdict = "correct" | "incorrect" | "unsure";

export interface Review {
  id: number;
  report_id: string;
  source: string;
  target: string;
  verdict: ReviewVerdict;
  label: Relation | "no_link" | null;
  note: string;
  reviewer: string;
  created_at: string;
}

export type ClaimPosition = "supports" | "disputes" | "neutral";
export type ClaimReviewAbout = "yes" | "no" | "unsure";

/** A person's correction of the claim check for one kept or left-out page. */
export interface ClaimReview {
  id: number;
  report_id: string;
  url: string;
  title: string;
  claim: string;
  about: ClaimReviewAbout;
  position: ClaimPosition | null;
  predicted_about: "yes" | "no";
  predicted_position: ClaimPosition | null;
  note: string;
  reviewer: string;
  created_at: string;
}

export interface ClaimPreview {
  terms: string[];
  date: string | null;
  past_event: boolean;
  /** The period whose coverage counts, such as "November 2026"; results about an earlier occasion are left out. */
  period?: string | null;
  figures: string[];
  warnings: string[];
  parts: string[];
  previous: Array<{ id: string; created_at: string }>;
}

export interface ApiSettings {
  baseUrl: string;
  token: string;
}
