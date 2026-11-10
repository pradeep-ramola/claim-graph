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
  earliest_available: string | null;
  unresolved_sources: string[];
  warnings: string[];
  trace: TraceEvent[];
  stop_reason: string;
  summary: string;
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
  created_at: string;
}

export interface ApiSettings {
  baseUrl: string;
  token: string;
}
