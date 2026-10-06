# ClaimGraph — News Claim Lineage Agent

ClaimGraph is an Agentic AI system designed to trace the provenance of news claims.

When the same claim appears across multiple news outlets, it can be difficult to determine whether those reports represent independent confirmation or whether they all originate from the same initial source. ClaimGraph investigates this source lineage by searching relevant articles and primary sources, following citations and attribution, identifying original evidence, detecting repeated reporting, and tracking contradictions or updates over time.

## Core Goals

ClaimGraph aims to:

- Identify the earliest available source of a news claim.
- Distinguish independent reporting from repeated or syndicated reporting.
- Trace citation and source dependencies between articles.
- Detect contradictions, corrections, and meaningful updates.
- Represent source relationships through a claim-lineage graph.
- Produce an evidence-backed summary while explicitly reporting uncertainty when provenance cannot be established.

## Agent Workflow

```text
User Claim
    ↓
Search News & Web Sources
    ↓
Retrieve Relevant Articles
    ↓
Extract Claims, Citations & Metadata
    ↓
Compare Sources
    ↓
Trace Source Dependencies
    ↓
Search for Missing / Independent Evidence
    ↓
Detect Updates or Contradictions
    ↓
Build Claim Lineage Graph
    ↓
Generate Evidence-Backed Report
```

The agent dynamically decides which sources to investigate and which searches to perform next based on the evidence discovered during the investigation.

## Project Scope

The initial version will focus on publicly accessible news articles, press releases, official statements, and other web sources.

ClaimGraph will not:

- Determine truth solely from the number of articles reporting a claim.
- Treat repeated reporting as independent confirmation.
- Invent missing source relationships.
- Bypass paywalls or restricted content.
- Present uncertain relationships as confirmed facts.

## Project Proposal

The complete Milestone 1 project proposal is available at:

[`docs/proposal.md`](docs/proposal.md)

It includes the problem statement, agent justification, PEAS model, tool inventory, measurable success criteria, risks and mitigations, and team responsibilities.

## Team

### Pradeep Singh Ramola
- **UB NetID:** pramola
- **GitHub:** `pradeep-ramola`
- **Focus:** Agent architecture and orchestration, search and source retrieval, provenance reasoning, and system integration.

### Swati Bhatt
- **UB NetID:** swatisan
- **GitHub:** `swatibhatt-ub`
- **Focus:** News-source processing, claim and citation extraction, dataset creation, and source-relation validation.

### Shreyas Jaiswal
- **UB NetID:** jaiswal8
- **GitHub:** `shreyas671`
- **Focus:** Lineage graph construction and visualization, contradiction/update detection, testing, and evaluation.

## Status

🚧 **In Development**

This repository contains the ongoing implementation of ClaimGraph as part of the final Agentic AI team project.
