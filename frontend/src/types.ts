export type Relation = "independent" | "dependent" | "update" | "contradiction" | "unclear";

export interface Article {
  url: string;
  title: string;
  text: string;
  published_at: string | null;
  author: string | null;
  links: string[];
}
export interface Source extends Article {
  id: string;
  content_hash: string;
  source_kind: "primary" | "reporting" | "reference" | "other";
  relevance_score: number;
  matched_claim_terms: string[];
}

export interface DiscardedSource {
  url: string;
  title: string;
  reason: string;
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
}

export interface InvestigationInput {
  claim: string;
  context?: string;
  approximate_date?: string;
  seed_urls?: string[];
  mode: "live";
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
}

export interface InvestigationJob {
  id: string;
  claim: string;
  status: "queued" | "running" | "complete" | "failed";
  created_at: string;
  updated_at: string;
  events: TraceEvent[];
  sources: ProgressSource[];
  edges: Edge[];
  report: Report | null;
  error: string | null;
}

export interface ApiSettings {
  baseUrl: string;
  token: string;
}
