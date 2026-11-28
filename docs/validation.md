# Validation record

Originally executed locally on October 24, 2026 and revalidated on October 27, 2026 with Python 3.14.5 in the project virtual environment.

- `python -m pytest -q`: **20 passed** on November 9, 2026. The only code-related warning is an upstream Starlette/httpx TestClient deprecation; no failed tests. The added workflow test verifies that the entry, success/failure terminals, bounded transitions, and planner-to-search edge are defined in code.
- `python -m claimgraph.evaluate`: completed on five synthetic source pairs with zero provider failures. Offline baseline accuracy 0.40, five-class macro-F1 0.28, false-independence rate 0.00, abstention 0.80. This reflects intentionally limited dependency/unclear baseline behavior, not live model quality.
- API TestClient exercises HTTP create/read/graph/list, invalid input, authentication, missing live configuration, missing reports, and persistence across application lifespans.
- Engine checks cover URL deduplication, source/search budgets, missing dates, fabricated quotations, conflicting independence and citation-driven replanning. Retrieval extraction is tested with synthetic mocked provider responses. Additional tests prove that classification uses only `https://gateway.bullsai.buffalo.edu/v1/chat/completions` and rejects public OpenAI, insecure HTTP, and credential-bearing base URLs.
- The API test suite also verifies the configured browser CORS preflight. The separate React/Vite frontend passes TypeScript checking and its production build (`npm run build`). Browser QA covered the empty state, live-provider health, saved-report loading, directional lineage graph, evidence view, agent trace navigation and responsive layout.

Revalidated on November 28, 2026 after adding claim statements, figure differences, the routed evidence map and the Claims view:

- `python -m pytest -q`: **54 passed**. New tests cover exact-quote claim statements, the sample story's "six months" to "eight months" difference, figure parsing that skips years, dates, labels, versions and times, classified links no longer reported as unconnected, off-topic sources never counting as earliest, re-analysis of older saved reports, and an attribution regression where a sentence crediting one outlet had counted as crediting another.
- `python -m claimgraph.evaluate`: unchanged (accuracy 0.40, macro-F1 0.28, false independence 0.00, abstention 0.80).
- `npm run build`: TypeScript check and production build pass.
- Browser QA with Playwright against an isolated API and database copy: sample story, saved live reports, link-label selection, hover dimming, unresolved-comparison toggle, Claims chips and arcs, Timeline, Evidence, copied summary, an 820-pixel window and dark mode, with no console errors.
- One bounded live run (`OpenAI announced GPT-5 on August 7, 2025.`, four sources) returned HTTP 201 in about 38 seconds with planner, search, extract, comparison, repair, claim-check and model-verified statements in the trace.

Installed key versions: FastAPI 0.162.0, Pydantic 2.14.1, httpx 0.28.1, pytest 9.1.1, Uvicorn 0.54.0, React 19 and Vite 6. CI validates the Python backend/evaluation and the frontend production build.

Bounded live smoke tests made real Tavily and Buffalo BullsAI calls on October 28, 2026. In the first run, BullsAI selected and explained a focused search action, and Tavily returned two full-text sources. In the second, BullsAI selected Tavily Extract for a supplied OpenAI URL, inspected it, then selected a follow-up search for independent evidence. Both traces recorded planner reasons, actions, inspections and bounded stopping. Exact-quote validation continued to reject unsupported non-unclear relationships. No secrets were printed or committed. These smoke tests verify connectivity and agent-tool routing; they do not establish real-world accuracy. Actual costs/latency, metadata coverage and the human-reviewed benchmark remain unverified.

Revalidated on November 9, 2026 with `examples/checkpoint-live.json`: the FastAPI request returned HTTP 201 without a workaround, inspected three sources, produced three pair edges, and stopped at the configured source budget. Its saved 17-event trace showed BullsAI planning, Tavily Search, Tavily Extract of the discovered primary OpenAI page, three BullsAI pair comparisons, evidence-validation recovery, and bounded finalization. The report remained conservative (`unclear`) when exact-quote validation rejected model evidence. This is the reproducible check-off input documented in the README.
