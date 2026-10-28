# Validation record

Originally executed locally on October 24, 2026 and revalidated on October 27, 2026 with Python 3.14.5 in the project virtual environment.

- `python -m pytest -q`: **16 passed** on October 27, 2026. One upstream Starlette/httpx TestClient deprecation warning and one local pytest-cache warning; no failed tests.
- `python -m claimgraph.evaluate`: completed on five synthetic source pairs with zero provider failures. Offline baseline accuracy 0.40, five-class macro-F1 0.28, false-independence rate 0.00, abstention 0.80. This reflects intentionally limited dependency/unclear baseline behavior, not live model quality.
- API TestClient exercises HTTP create/read/graph/list, invalid input, authentication, missing live configuration, missing reports, and persistence across application lifespans.
- Engine checks cover URL deduplication, source/search budgets, missing dates, fabricated quotations, conflicting independence and citation-driven replanning. Retrieval extraction is tested with synthetic mocked provider responses. Additional tests prove that classification uses only `https://gateway.bullsai.buffalo.edu/v1/chat/completions` and rejects public OpenAI, insecure HTTP, and credential-bearing base URLs.

Installed key versions: FastAPI 0.162.0, Pydantic 2.14.1, httpx 0.28.1, pytest 9.1.1, Uvicorn 0.54.0. CI is configured for Python 3.12 but has not run remotely.

A bounded live smoke test made real Tavily and Buffalo BullsAI calls on October 27, 2026. Tavily returned two full-text sources and BullsAI returned a structured relationship classification. Exact-quote validation correctly rejected evidence whose readable text did not match the retrieved raw Markdown byte-for-byte and preserved an `unclear` edge. No secrets were printed or committed. This smoke test verifies connectivity and safety behavior; it does not establish real-world accuracy. Actual costs/latency, metadata coverage, UI usability, and the human-reviewed benchmark remain unverified.
