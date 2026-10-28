# Architecture and design decisions

## Purpose and scope

News readers, journalists and researchers supply a specific claim and optional source texts. ClaimGraph traces observed provenance, distinguishes dependency from supported independence, and records updates, contradictions and unresolved evidence. Article counts never become confidence scores. Earliest available evidence is scoped to retrieved, dated material.

```mermaid
flowchart TD
    U[Claim and optional full-text sources] --> API[FastAPI validation and bearer authentication]
    API --> P[Buffalo BullsAI bounded action planner]
    P -->|search| S[Tavily search and accessible full text]
    P -->|extract observed URL| X[Tavily Extract]
    X --> I
    S --> I[Normalize URLs and retain source content hashes]
    I --> C[Pairwise classifier]
    C --> V[Validate IDs and verbatim quotes]
    V --> D{Enough observed lineage?}
    D -->|No: citation or unresolved relation| P
    D -->|Yes or budget exhausted| G[Dependency components and uncertainty report]
    G --> DB[(SQLite report and trace)]
    DB --> O[Report and graph API]
    O --> UI[Separate React lineage workbench]
```

## Agent state and decisions

State contains the claim, pending articles, visited canonical URLs, permitted seed/discovered URLs, source records, compared pairs, relation edges, trace, warnings, tool counters and monotonic time. Buffalo BullsAI receives a bounded summary of that state and chooses one structured action: `search`, `extract`, or `stop`. Python validates the action, rejects extraction targets that were not supplied or observed, executes Tavily, compares newly inspected sources, and returns the updated state to the planner. A conservative deterministic policy takes over if planning fails. This is a bounded single-agent tool loop, not an unrestricted or multi-agent system.

Limits: 2–20 sources, 1–5 searches, 0–10 extractions, 1–20 planned steps, and 5–180 seconds checked between tool calls. Defaults are 8 sources, 3 searches, 3 extractions, 8 steps and 90 seconds. Each network request has a 20-second timeout and at most two attempts, so the wall-clock limit is cooperative and can overrun during an in-flight call. Pairwise classification is O(n²), at most 190 calls for 20 sources; use small limits for live testing. No claim of a strict cost or token cap is made.

## Tool contracts

| Tool | Input | Output | Errors and response |
|---|---|---|---|
| Plan next action | Claim and bounded investigation-state summary | Structured search, extract or stop action with reason | Invalid action/URL: reject and use conservative fallback |
| Search/full-text retrieval | Claim or follow-up query, remaining source budget | Accessible full-text articles | Missing credentials: 503; transient failure: bounded retry, partial report |
| Extract observed URL | Up to five supplied or discovered URLs | Focused full-text source records | Unobserved URL: reject; provider failure: return control to planner |
| Normalize/deduplicate | Article URL, text | Canonical URL, SHA-256 content hash | Invalid URLs rejected; repeated canonical URLs skipped |
| Compare/classify | Claim and two full-text sources | Typed relation, rationale, source-specific quotes | Invalid JSON/IDs/quotes: abstain and trace recovery |
| Graph builder | Sources and verified edges | Dependency components and annotated pair graph | Unknown independence never inferred from isolated nodes |
| Report store | Validated report or UUID | Persisted JSON or missing record | Parameterized SQLite, context-managed transactions |

Full-text search and URL extraction are delegated to Tavily. Search snippets are excluded when raw content is unavailable. The planner may extract only URLs supplied by the user or discovered in already retrieved Markdown; ClaimGraph never directly fetches arbitrary URLs. Markdown hyperlinks are extracted from returned text, and provider publication timestamps are retained only when timezone-aware. Dates and links may still be missing; authors and named-source metadata are not extracted into separate fields. Dedicated HTML/PDF parsing, comprehensive metadata extraction, robots handling and paywall detection are future work.

## Relation schema

Edges are pairwise observations directed from the earlier dated source to the later dated source, or first observation to next observation when dates are missing. `dependent` means target relies on source; `update` means target explicitly revises earlier information; `contradiction` means incompatible claims about the same event and time; `independent` requires explicit distinct primary evidence; `unclear` means insufficient evidence. Independent/unclear edges are comparison annotations, not causal transmission arrows. Clients should render them differently from dependency edges. Corrections over time are updates rather than automatically contradictions.

All non-unclear classifications require verbatim quotes; independence, update and contradiction require quotes from both sources. This checks citation grounding, not semantic correctness. The live LLM can still misinterpret a valid quotation. Human evaluation is necessary. Offline attribution detection is a baseline, and its quotes still require a user to assess relevance to the specific claim.

Only dependent edges collapse groups. A claimed independent relation inside one dependency component is downgraded to unclear as inconsistent evidence. Update and contradiction describe content, and do not establish a shared evidence origin. Disconnected groups remain **candidate provenance groups**, not proven independent chains. Shared unnamed sources can remain undetectable. Earliest available selects only known timezone-aware publication dates; unknown timestamps generate warnings. Full graph cycles can occur in incomplete or contradictory provenance; no DAG guarantee is asserted.

## Trust and operational boundaries

External text is untrusted prompt data; the classifier system prompt explicitly denies it authority. Output is parsed and validated rather than executed. Fixed provider URLs receive credentials from process environment. Exception bodies and keys are excluded from reports. API records include source text, hashes and decision traces for reproducibility; retention/deletion and per-user access controls need design before private-data deployment. No email, publishing, account actions, truth scores or paywall bypass are implemented.

SQLite stores completed/partial reports atomically. A request interrupted before save is lost; durable resumable jobs are not implemented. Synchronous API operations run in FastAPI's worker pool. Long investigations should later move to a bounded job queue with cancellation, checkpoints and idempotency keys. Current shared-token access is suitable for a local team prototype only.

The separate React/Vite workbench calls only the documented HTTP API. Its API base URL can be configured at build time or changed locally at runtime, so the frontend can be deployed independently. It renders directional source relationships, evidence, warnings, report history and the agent trace; it does not infer or alter relationships. Provider credentials remain server-side. CORS is restricted to the comma-separated `CLAIMGRAPH_CORS_ORIGINS` allowlist, which defaults to the two local Vite origins.

## Alternatives

A graph database adds operational complexity without a benefit at 20 sources; typed JSON and SQLite suffice. A vector database is unnecessary for small per-investigation pair comparisons. An LLM-only graph risks fabricated edges, so validation and dependency collapse stay deterministic. Conservative abstention reduces apparent coverage to protect against false independence.
