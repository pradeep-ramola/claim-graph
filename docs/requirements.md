# Requirements and marking evidence

Sources: the original checked-in Milestone 1 proposal and the shared project conversation. This is a traceability matrix for known requirements, not a certification against an unseen final marking rubric.

| Visible requirement | Evidence | Status |
|---|---|---|
| Specific users and task | Proposal problem statement | Draft complete |
| Why an agent | Buffalo BullsAI action planner, structured search/extract/stop tools, and evidence-driven trace | Implemented |
| PEAS | Proposal PEAS | Draft complete |
| Tool inventory with inputs/outputs/errors | Architecture tool contracts | Documented |
| At least 3 measurable criteria | Evaluation protocol | Targets defined; real performance unmeasured |
| At least 2 risks and mitigations | Proposal and architecture boundaries | Documented |
| Team names, NetIDs, GitHub roles | Original proposal and README team sections | Confirmed and documented |
| AI Use Statement | Proposal ending | Included; team must review |
| Source lineage graph and summary | Report and graph endpoints | Implemented |
| Earliest evidence | Known-date minimum and scope warnings | Implemented; live timestamp extraction limited |
| Five relation labels | Typed relation enum and live classifier | Implemented; offline baseline supports dependency/unclear only |
| Prevent false independence | Dependency-only components, abstention, quote validation | Implemented; human benchmark pending |
| Search, retrieve, extract, compare, classify, graph | Planner/provider/controller/graph modules | Search and observed-URL extraction implemented; metadata extraction partial |
| No truth verdict, fabricated links, paywall bypass | Scope and conservative outputs | Designed; provider compliance needs review |
| Human-reviewed evaluation | Evaluation runner and annotation protocol | Harness and synthetic fixtures complete; human dataset pending |
| Dedicated project repository | `pradeep-ramola/claim-graph` | Created; collaborator and instructor permissions still require team verification |
| 1–2 page proposal | Original `docs/proposal.md` | Preserved as the Milestone 1 baseline; rendered page length still needs verification |
| Same main SHA submitted by each teammate | README submission note | Team action pending |
| Full final-project marking scheme / CSE 510 topic bar | Original handout needed | Unverified |

Before claiming submission readiness: verify the final grading handout, build and double-label the real evaluation dataset, complete the graph UI, verify repository collaborator/instructor access, and confirm the shared submission SHA. Live provider connectivity has been smoke-tested, but synthetic fixture results must not be reported as real-world accuracy.
