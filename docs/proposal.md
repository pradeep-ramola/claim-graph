# Project Proposal: ClaimGraph — News Claim Lineage Agent

## 1. Problem Statement

People often see the same news claim repeated across many websites and assume that the number of articles represents multiple independent confirmations. In reality, several outlets may simply repeat or paraphrase the same original report, press release, interview, anonymous source, or social media post.

This makes it difficult for readers to determine where a claim originated, whether it has been independently verified, how it changed over time, and whether later sources contradicted or clarified the original report.

Our project, **ClaimGraph**, will build an autonomous news-provenance agent that accepts a specific news claim and investigates its source lineage. The agent will search for relevant articles and primary sources, identify the earliest available evidence, trace citations and dependencies between reports, distinguish independent reporting from repeated reporting, detect contradictions or updates, and generate a source-lineage graph with an evidence-backed summary.

For example, if five articles report that a company plans to lay off 5,000 employees, ClaimGraph should determine whether those five reports represent five independent confirmations or whether four of them ultimately depend on the same original source.

### What the Agent Will Not Do

ClaimGraph will not:

- Declare a claim absolutely true or false based only on the number of articles reporting it.
- Treat repeated or syndicated reporting as independent confirmation.
- Invent a source when provenance cannot be established.
- Automatically trust social-media posts or unattributed statements.
- Bypass paywalls or restricted-access content.
- Present uncertain source relationships as confirmed facts.

When evidence is incomplete, the agent will explicitly report uncertainty.

---

## 2. Why an Agent?

Tracing the origin of a news claim cannot be handled reliably as a fixed sequence of steps because each investigation may require a different search strategy.

For one claim, the agent may discover that several articles cite a single wire service. For another, it may need to follow links through multiple publications, search for an earlier press release, inspect a government filing, compare timestamps, or investigate an apparently contradictory statement.

The agent must dynamically decide:

- Which search query to use next.
- Which article or source should be investigated.
- Whether two reports appear to share the same underlying evidence.
- Whether additional independent confirmation should be searched for.
- Whether a contradiction is genuine or simply reflects an update over time.
- When enough evidence has been collected.
- When the source lineage is too uncertain and should be reported as unresolved.

A typical reasoning loop is:

`Receive claim → search sources → inspect evidence → follow citations → compare reports → form lineage hypothesis → search for missing evidence → revise lineage → generate final graph`

Because the next action depends on evidence discovered during the investigation, an agent-based approach is appropriate.

---

## 3. PEAS

### Performance Measures

ClaimGraph will be evaluated using:

- Accuracy in identifying the earliest known source of a claim.
- Accuracy in distinguishing independent reporting from repeated reporting.
- Accuracy in identifying citation or dependency relationships between articles.
- Accuracy in detecting contradictory or updated information.
- Percentage of final factual statements supported by retrieved evidence.
- Number of incorrect or unsupported lineage relationships.

### Environment

The agent operates in an environment containing:

- News articles.
- Press releases.
- Company or organization statements.
- Government or regulatory publications.
- Publicly accessible web pages.
- Publication timestamps.
- Hyperlinks and citations.
- Search-engine results.
- Article metadata.

### Actuators

The agent can:

- Search for news and web sources.
- Retrieve an article or source.
- Follow hyperlinks and cited references.
- Search for earlier versions of a claim.
- Compare statements across sources.
- Extract timestamps, organizations, and named sources.
- Classify reports as independent, dependent, contradictory, or unclear.
- Construct a claim-lineage graph.
- Generate an evidence-backed final assessment.

### Sensors

The agent observes:

- Article text.
- Publication dates and timestamps.
- Hyperlinks.
- Named sources.
- Quotations.
- Publication names.
- Author information.
- Press releases and official statements.
- Search results.
- Source references contained inside articles.

---

## 4. Tool Inventory

| Tool | Input | Output | Possible Errors |
|---|---|---|---|
| `search_news` | Claim or search query | Relevant news results | No results, irrelevant results, rate limit |
| `search_web` | Query | Public web sources | Search failure, noisy results |
| `fetch_source` | URL | Article/page content and metadata | Paywall, deleted page, timeout |
| `extract_claims` | Source content | Claims and statements found in source | Incorrect extraction, ambiguous wording |
| `extract_citations` | Source content | Linked or mentioned sources | Missing citation, vague attribution |
| `extract_metadata` | Source | Publication, author, date, timestamp | Missing or inconsistent metadata |
| `compare_claims` | Two statements | Similarity, contradiction, or update relationship | Ambiguous language, temporal mismatch |
| `classify_source_relation` | Two sources | Independent, dependent, unclear | Hidden sourcing, incomplete attribution |
| `build_lineage_graph` | Sources and relationships | Directed provenance graph | Missing edges, uncertain relationship |
| `generate_report` | Graph and evidence | Final source-lineage explanation | Unsupported summary, incomplete evidence |

---

## 5. Measurable Success Criteria

We will evaluate ClaimGraph using a manually labeled dataset of news claims and associated source relationships.

The project will be considered successful if:

1. The agent correctly identifies the earliest known available source for at least **80% of evaluation claims**.

2. The agent correctly classifies whether a report is independent or dependent on another source with at least **80% accuracy**.

3. At least **95% of factual statements in the final report must be supported by a retrieved source**.

4. The agent correctly identifies major contradictions or meaningful updates in at least **80% of labeled cases**.

5. When source provenance cannot be established, the agent must return an explicit **uncertain/unresolved** classification rather than fabricate a source relationship.

We will additionally measure the number of sources examined, number of tool calls, investigation time, and false lineage relationships.

---

## 6. Risks and Mitigations

### Risk 1: Repeated reporting is mistaken for independent confirmation

Multiple articles may repeat the same original report while using slightly different wording.

**Mitigation:** ClaimGraph will examine citations, hyperlinks, attribution language, timestamps, and named sources before classifying reports as independent.

### Risk 2: The agent invents a provenance relationship

An article may use vague attribution such as “according to reports” without identifying the original source.

**Mitigation:** If the dependency cannot be verified, the relationship will be labeled as uncertain rather than inferred as fact.

### Risk 3: News changes over time

An early report may appear to contradict a later report even though the later report reflects updated information.

**Mitigation:** ClaimGraph will include timestamps and represent source relationships as a timeline so that updates, corrections, and later confirmations are separated from direct contradictions.

### Risk 4: Sources may be inaccessible

Some pages may be deleted, behind paywalls, or unavailable.

**Mitigation:** The system will use only accessible sources and clearly indicate when a source could not be retrieved.

### Risk 5: Source credibility varies

A social-media post, anonymous blog, official filing, and major news organization should not automatically be treated as equally reliable.

**Mitigation:** The system will preserve source type and attribution in the final report and avoid using article count alone as evidence of credibility.

---

## 7. Team Roles

### Pradeep Singh Ramola
- **UBIT:** pramola
- **Person Number:** 50674837
- **GitHub:** `pradeep-ramola`
- **Role:** Agent architecture and orchestration, search and source-retrieval tools, provenance reasoning, lineage graph construction, and evaluation.

### Swati Bhatt
- **UBIT:** swatisan
- **Person Number:** 50682443
- **GitHub:** swatibhatt-ub
- **Role:** News-source processing, claim and citation extraction, evaluation dataset creation, and source-relation validation.

### Shreyas Jaiswal
- **UBIT:** jaiswal8
- **Person Number:** 50681678
- **GitHub:** shreyas671
- **Role:** Lineage graph construction and visualization, contradiction/update detection, testing, and evaluation metrics.



Team members may share responsibilities for implementation, testing, dataset creation, documentation, and final evaluation.

---

## AI Use Statement

We used ChatGPT to brainstorm the project idea, refine the scope and agent architecture, identify potential tools and risks, and assist with drafting the initial project proposal. The team will review and revise all AI-assisted content and will be responsible for the implementation, testing, dataset creation, evaluation, documentation, and final project deliverables.