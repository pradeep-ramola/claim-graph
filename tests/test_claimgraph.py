import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claimgraph.api import app
from claimgraph.engine import assess_relevance, investigate, source_kind
from claimgraph.models import AgentAction, AnswerStatus, Article, Edge, Evidence, FindingStatus, InvestigationRequest, Relation, SourceKind
from claimgraph.providers import ProviderError
from claimgraph.workflow import WORKFLOW_GRAPH, WorkflowState, workflow_graph


def fixture_request(**overrides):
    data = json.loads((Path(__file__).parents[1] / "examples/offline.json").read_text())
    data.update(overrides)
    return InvestigationRequest.model_validate(data)


def test_repeated_report_does_not_inflate_independence():
    result = investigate(fixture_request())
    assert result.answer.status == AnswerStatus.reported
    assert result.answer.headline == "Retrieved reporting directly states the claim"
    assert result.answer.evidence[0].quote in result.sources[0].text
    assert ["s1", "s2"] in result.evidence_chains
    assert result.lineages[0].name == "Company X considers job cuts lineage"
    assert result.lineages[0].source_ids == ["s1", "s2"]
    assert result.lineages[0].origin_source_id == "s1"
    assert result.lineages[1].name == "Company X filing lineage"
    assert len({lineage.name for lineage in result.lineages}) == len(result.lineages)
    assert "s3" in result.unresolved_sources
    assert not any(edge.relation == Relation.independent for edge in result.edges)
    assert result.earliest_available == "s1"
    assert any(event.action == "compare" for event in result.trace)
    assert all(event.sequence == index for index, event in enumerate(result.trace, start=1))
    assert all(event.timestamp.tzinfo is not None for event in result.trace)


def test_evidence_answer_matches_win_and_won_without_hiding_date_ambiguity():
    request = InvestigationRequest(
        claim="Democrats won the House",
        mode="offline",
        articles=[Article(
            url="https://apnews.com/example",
            title="Democrats win US House and Senate",
            text="Democrats win the US House and Senate as voters deliver a strong rebuke.",
        )],
    )
    result = investigate(request)
    assert result.answer.status == AnswerStatus.reported
    assert result.answer.evidence[0].source_id == "s1"
    assert "Democrats win the US House" in result.answer.evidence[0].quote
    assert "claim has no year" in result.answer.explanation


def test_duplicate_origin_titles_receive_unique_deterministic_lineage_names():
    request = fixture_request()
    request.articles = [
        request.articles[0].model_copy(update={"title": "Shared headline"}),
        request.articles[2].model_copy(update={"title": "Shared headline"}),
    ]
    result = investigate(request)
    assert [lineage.name for lineage in result.lineages] == [
        "Shared headline lineage",
        "Shared headline lineage · 2",
    ]
    assert all(lineage.origin_source_id in lineage.source_ids for lineage in result.lineages)


def test_duplicate_urls_and_source_budget():
    req = fixture_request(max_sources=2)
    req.articles.insert(1, req.articles[0].model_copy())
    result = investigate(req)
    assert len(result.sources) == 2
    assert any(event.action == "deduplicate" for event in result.trace)
    assert result.stop_reason == "source_budget"


def test_missing_dates_do_not_invent_origin():
    req = fixture_request()
    for article in req.articles:
        article.published_at = None
    assert investigate(req).earliest_available is None


class BadClassifier:
    def search(self, query, limit):
        return []

    def classify(self, claim, earlier, later):
        return Edge(source=earlier.id, target=later.id, relation=Relation.independent,
                    rationale="Fabrication", evidence=[Evidence(source_id=later.id, quote="invented quotation")])


def test_fabricated_quotes_abstain():
    result = investigate(fixture_request(mode="live", max_searches=1), BadClassifier())
    assert all(edge.relation == Relation.unclear for edge in result.edges)
    assert any("verbatim" in warning for warning in result.warnings)
    assert any(event.action == "recover" for event in result.trace)


class FailingSearch(BadClassifier):
    def search(self, query, limit):
        raise ProviderError("search unavailable")


def test_failed_search_is_bounded():
    result = investigate(fixture_request(mode="live", articles=[], max_searches=2), FailingSearch())
    assert result.stop_reason == "provider_error"
    assert len([event for event in result.trace if event.action == "search"]) == 2
    assert result.sources == []


def test_api_persists_and_protects_reports(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAIMGRAPH_DB", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("CLAIMGRAPH_TOKEN", "test-token")
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        payload = fixture_request().model_dump(mode="json")
        assert client.post("/v1/investigations", json=payload).status_code == 401
        response = client.post("/v1/investigations", json=payload, headers=headers)
        assert response.status_code == 201
        identifier = response.json()["id"]
        assert client.get(f"/v1/investigations/{identifier}", headers=headers).json() == response.json()
        graph = client.get(f"/v1/investigations/{identifier}/graph", headers=headers).json()
        assert len(graph["nodes"]) == 3
        assert graph["lineages"][0]["name"] == "Company X considers job cuts lineage"
        assert graph["nodes"][0]["lineage_name"] == graph["lineages"][0]["name"]
        listed = client.get("/v1/investigations", headers=headers).json()["items"][0]
        assert listed["id"] == identifier
        assert listed["claim"] == payload["claim"]
        assert client.get("/v1/investigations/00000000-0000-0000-0000-000000000000", headers=headers).status_code == 404
        assert client.post("/v1/investigations", json={"claim": "too short"}, headers=headers).status_code == 422
        preflight = client.options("/v1/investigations", headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,authorization",
        })
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"
        workflow = client.get("/v1/workflow").json()
        assert workflow["entry"] == "ENTRY"
        assert workflow["success_terminal"] == "SUCCESS_REPORT_SAVED"
    with TestClient(app) as client:
        assert client.get(f"/v1/investigations/{identifier}", headers=headers).status_code == 200


def test_workflow_graph_is_defined_in_code_with_bounded_loops():
    graph = workflow_graph()
    assert len(WORKFLOW_GRAPH) >= 20
    assert WorkflowState.ENTRY.value in graph["states"]
    assert WorkflowState.SUCCESS_REPORT_SAVED.value in graph["states"]
    assert graph["failure_terminals"]
    assert all(transition["repeat_limit"] for transition in graph["transitions"])
    assert any(
        transition["source"] == "PLAN" and transition["target"] == "SEARCH"
        for transition in graph["transitions"]
    )


def test_progress_job_exposes_sources_events_and_completed_report(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAIMGRAPH_DB", str(tmp_path / "jobs.sqlite3"))
    monkeypatch.delenv("CLAIMGRAPH_TOKEN", raising=False)
    with TestClient(app) as client:
        response = client.post("/v1/investigation-jobs", json=fixture_request().model_dump(mode="json"))
        assert response.status_code == 202
        identifier = response.json()["id"]
        job = response.json()
        for _ in range(100):
            job = client.get(f"/v1/investigation-jobs/{identifier}").json()
            if job["status"] in ("complete", "failed"):
                break
            time.sleep(0.02)
        assert job["status"] == "complete"
        assert len(job["sources"]) == 3
        assert job["edges"]
        assert any(event["action"] == "inspect" for event in job["events"])
        assert job["report"]["finding"]["headline"] == "Source lineage identified"
        assert job["report"]["lineages"][0]["name"] == "Company X considers job cuts lineage"
        assert client.get("/v1/investigation-jobs/00000000-0000-0000-0000-000000000000").status_code == 404


def test_live_without_configuration_returns_clear_error(tmp_path, monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "TAVILY_API_KEY", "CLAIMGRAPH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAIMGRAPH_DB", str(tmp_path / "test.sqlite3"))
    with TestClient(app) as client:
        response = client.post("/v1/investigations", json={"claim": "A sufficiently specific claim", "mode": "live"})
        assert response.status_code == 503


def test_naive_timestamp_rejected():
    data = fixture_request().model_dump(mode="json")
    data["articles"][0]["published_at"] = "2026-01-12T09:00:00"
    with pytest.raises(ValueError):
        InvestigationRequest.model_validate(data)


def test_conflicting_independence_downgrades_to_unclear():
    class ConflictingClassifier(BadClassifier):
        def classify(self, claim, earlier, later):
            relation = Relation.independent if (earlier.id, later.id) == ("s1", "s3") else Relation.dependent
            return Edge(source=earlier.id, target=later.id, relation=relation, rationale="Synthetic pair label",
                        evidence=[Evidence(source_id=s.id, quote=s.text) for s in (earlier, later)])

    result = investigate(fixture_request(mode="live", max_searches=1), ConflictingClassifier())
    assert len(result.evidence_chains) == 1
    assert not any(e.relation == Relation.independent for e in result.edges)
    assert any("conflicted" in warning for warning in result.warnings)


def test_discovered_citation_changes_search_query():
    class RecordingSearch(BadClassifier):
        def __init__(self):
            self.queries = []

        def search(self, query, limit):
            self.queries.append(query)
            return []

    provider = RecordingSearch()
    req = fixture_request(mode="live", max_searches=1)
    req.articles = [req.articles[1]]
    investigate(req, provider)
    assert "https://wire.example/report" in provider.queries[0]


def test_live_retrieval_extracts_links_and_rejects_snippets(monkeypatch):
    from claimgraph.providers import LiveProvider

    for name in ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY"):
        monkeypatch.setenv(name, "dummy-test-value")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.bullsai.buffalo.edu/v1")
    provider = LiveProvider()
    requests = []

    def fake_post(url, payload, headers=None):
        requests.append((url, payload))
        return {"results": [
        {"url": "https://a.example/report", "title": "Accessible article",
         "raw_content": "Claim cites [primary document](https://primary.example/document).",
         "published_date": "Mon, 12 Jan 2026 09:00:00 GMT"},
        {"url": "https://b.example/snippet", "title": "Snippet only", "content": "Not full text"}]}

    monkeypatch.setattr(provider, "_post", fake_post)
    sources = provider.search("test claim", 2)
    assert len(sources) == 1
    assert str(sources[0].links[0]) == "https://primary.example/document"
    assert sources[0].published_at.isoformat() == "2026-01-12T09:00:00+00:00"
    assert requests[0][1]["topic"] == "news"
    assert requests[0][1]["include_raw_content"] == "markdown"


def test_live_classification_uses_only_buffalo_bullsai_gateway(monkeypatch):
    from claimgraph.providers import LiveProvider

    monkeypatch.setenv("OPENAI_API_KEY", "dummy-test-value")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.bullsai.buffalo.edu/v1")
    monkeypatch.setenv("OPENAI_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("TAVILY_API_KEY", "dummy-test-value")
    provider = LiveProvider()
    requested_urls = []

    def fake_post(url, payload, headers=None):
        requested_urls.append(url)
        return {"choices": [{"message": {"content": json.dumps({
            "source": "s1", "target": "s2", "relation": "unclear",
            "rationale": "Insufficient evidence", "evidence": []
        })}}]}

    provider._post = fake_post
    articles = fixture_request().articles
    earlier = articles[0].model_copy(update={"id": "s1", "content_hash": "a"})
    later = articles[1].model_copy(update={"id": "s2", "content_hash": "b"})
    provider.classify("A sufficiently specific claim", earlier, later)
    assert requested_urls == ["https://gateway.bullsai.buffalo.edu/v1/chat/completions"]


@pytest.mark.parametrize("base_url", [
    "https://api.openai.com/v1",
    "http://gateway.bullsai.buffalo.edu/v1",
    "https://user:secret@gateway.bullsai.buffalo.edu/v1",
])
def test_live_provider_rejects_non_buffalo_or_unsafe_base_urls(monkeypatch, base_url):
    from claimgraph.providers import LiveProvider

    monkeypatch.setenv("OPENAI_API_KEY", "dummy-test-value")
    monkeypatch.setenv("OPENAI_BASE_URL", base_url)
    monkeypatch.setenv("OPENAI_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("TAVILY_API_KEY", "dummy-test-value")
    with pytest.raises(ProviderError, match="Buffalo BullsAI"):
        LiveProvider()


@pytest.mark.parametrize(("url", "status", "message", "attempts"), [
    ("https://gateway.bullsai.buffalo.edu/v1/chat/completions", 401,
     "BullsAI authentication failed", 1),
    ("https://api.tavily.com/search", 429, "Tavily rate limit or quota", 2),
])
def test_provider_errors_name_service_without_exposing_response(monkeypatch, url, status, message, attempts):
    from claimgraph.providers import LiveProvider

    for name in ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY"):
        monkeypatch.setenv(name, "dummy-test-value")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.bullsai.buffalo.edu/v1")
    provider = LiveProvider()
    calls = []

    def failed_post(request_url, **kwargs):
        calls.append(request_url)
        return __import__("httpx").Response(status, request=__import__("httpx").Request("POST", request_url))

    monkeypatch.setattr("claimgraph.providers.httpx.post", failed_post)
    with pytest.raises(ProviderError, match=message) as error:
        provider._post(url, {})
    assert len(calls) == attempts
    assert "dummy-test-value" not in str(error.value)


def test_bullsai_auth_failure_opens_request_circuit(monkeypatch):
    from claimgraph.providers import LiveProvider

    for name in ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY"):
        monkeypatch.setenv(name, "dummy-test-value")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.bullsai.buffalo.edu/v1")
    provider = LiveProvider()
    calls = []

    def unauthorized(request_url, **kwargs):
        calls.append(request_url)
        return __import__("httpx").Response(
            401, request=__import__("httpx").Request("POST", request_url)
        )

    monkeypatch.setattr("claimgraph.providers.httpx.post", unauthorized)
    with pytest.raises(ProviderError) as first:
        provider._bullsai("Return JSON.", {})
    with pytest.raises(ProviderError) as second:
        provider._bullsai("Return JSON.", {})
    assert first.value.repairable is False
    assert second.value.repairable is False
    assert len(calls) == 1
    assert provider.classification_available is False


def test_unavailable_classifier_uses_explicit_attribution_fallback():
    class UnavailableClassifier(BadClassifier):
        def classify(self, claim, earlier, later):
            raise ProviderError("BullsAI authentication failed (HTTP 401).", repairable=False)

    request = fixture_request(mode="live", max_sources=2, max_searches=1)
    result = investigate(request, UnavailableClassifier())
    assert result.edges[0].relation == Relation.dependent
    assert "deterministic check" in result.edges[0].rationale
    assert any("explicit-attribution fallback" in warning for warning in result.warnings)


def test_unavailable_classifier_accepts_explicit_publisher_attribution():
    class UnavailableClassifier(BadClassifier):
        def classify(self, claim, earlier, later):
            raise ProviderError("BullsAI authentication failed (HTTP 401).", repairable=False)

    request = InvestigationRequest(
        claim="Company X plans to lay off 5000 employees.",
        mode="live",
        max_sources=2,
        max_searches=1,
        articles=[
            Article(url="https://apnews.com/article/company-x", title="Company X considers job cuts",
                    text="Company X plans to lay off 5000 employees."),
            Article(url="https://daily.example/story", title="Company X plans layoffs",
                    text="According to the Associated Press, Company X plans to lay off 5000 employees."),
        ],
    )
    result = investigate(request, UnavailableClassifier())
    assert result.edges[0].relation == Relation.dependent
    assert "publisher name" in result.edges[0].rationale
    assert result.edges[0].evidence[0].quote.startswith("According to the Associated Press")


def test_search_reserves_source_capacity_and_prioritizes_claim_domain_links():
    class DiscoveryProvider(BadClassifier):
        def __init__(self):
            self.search_limits = []
            self.extracted = []

        def search(self, query, limit):
            self.search_limits.append(limit)
            articles = fixture_request().articles
            return [
                Article.model_validate({**articles[0].model_dump(),
                    "links": [
                        "https://twitter.com/example/status/1",
                        "https://company-x.example/news/original-announcement",
                    ],
                }),
                articles[1],
                articles[2],
            ]

        def extract(self, urls, query):
            self.extracted.extend(str(url) for url in urls)
            return [Article(
                url="https://company-x.example/news/original-announcement",
                title="Company X original announcement",
                text="Company X announced its plan affecting 5000 employees.",
            )]

    provider = DiscoveryProvider()
    request = fixture_request(mode="live", articles=[], max_sources=5, max_searches=1,
                              max_extractions=1, max_steps=2)
    result = investigate(request, provider)
    assert provider.search_limits == [3]
    assert provider.extracted[0] == "https://company-x.example/news/original-announcement"
    assert any(str(source.url).startswith("https://company-x.example/news/") for source in result.sources)


def test_agent_planner_chooses_search_query():
    class PlannedSearch(BadClassifier):
        def __init__(self):
            self.queries = []

        def plan(self, claim, state):
            # The real BullsAI boundary JSON-serializes this complete state.
            json.dumps(state)
            return AgentAction(action="search", query='"Company X" original layoff announcement',
                               reason="Find the earliest primary statement.")

        def search(self, query, limit):
            self.queries.append(query)
            return fixture_request().articles[:2]

    provider = PlannedSearch()
    result = investigate(fixture_request(mode="live", articles=[], max_sources=2), provider)
    assert provider.queries == ['"Company X" original layoff announcement']
    assert any(event.action == "plan_action" and "search" in event.detail for event in result.trace)


def test_agent_extracts_only_supplied_or_discovered_urls():
    class PlannedExtract(BadClassifier):
        def __init__(self):
            self.extracted = []

        def plan(self, claim, state):
            return AgentAction(action="extract", urls=["https://invented.example/not-observed"],
                               reason="Inspect a claimed source.")

        def extract(self, urls, query):
            self.extracted.extend(urls)
            return fixture_request().articles[:2]

    provider = PlannedExtract()
    req = fixture_request(mode="live", articles=[], seed_urls=["https://wire.example/report"],
                          max_sources=2, max_extractions=1)
    result = investigate(req, provider)
    assert provider.extracted == ["https://wire.example/report"]
    assert any("unobserved extraction URLs" in warning for warning in result.warnings)
    assert any(event.action == "extract" for event in result.trace)


def test_unclear_classification_keeps_rationale_and_drops_unverified_optional_quote():
    class UnclearClassifier(BadClassifier):
        def classify(self, claim, earlier, later):
            return Edge(source=earlier.id, target=later.id, relation=Relation.unclear,
                        rationale="The available sources do not expose their underlying evidence.",
                        evidence=[Evidence(source_id=earlier.id, quote="normalized but not verbatim")])

    result = investigate(fixture_request(mode="live", max_sources=2), UnclearClassifier())
    assert result.edges[0].relation == Relation.unclear
    assert result.edges[0].rationale.startswith("The available sources")
    assert result.edges[0].evidence == []


def test_evaluation_does_not_treat_no_dependent_cases_as_perfect():
    from claimgraph.evaluate import score

    assert score([("unclear", "unclear")])["false_independence_rate"] is None


def test_relevance_screen_rejects_search_drift_and_keeps_claim_evidence():
    claim = "Nvidia CEO Jensen Huang had an affair."
    irrelevant = Article(
        url="https://example.com/politics",
        title="WATCH: President discusses an FBI investigation",
        text="The president discussed an unrelated federal investigation and upcoming election.",
    )
    relevant = Article(
        url="https://news.example/nvidia-report",
        title="Report makes allegation about Nvidia CEO Jensen Huang",
        text="The report discusses an allegation involving Jensen Huang and Nvidia. It provides no primary evidence.",
    )
    assert assess_relevance(claim, irrelevant)[0] is False
    accepted, score, terms = assess_relevance(claim, relevant)
    assert accepted is True
    assert score > 0
    assert {"nvidia", "jensen", "huang"}.issubset(terms)
    assert source_kind(Article(url="https://nvidia.com/news/example", title="Statement", text="Nvidia statement"), claim) == SourceKind.primary


def test_live_investigation_discards_irrelevant_results_and_explains_inconclusive_result():
    class MixedSearch(BadClassifier):
        def search(self, query, limit):
            return [
                Article(url="https://example.com/trump", title="WATCH: Trump says FBI is looking into case",
                        text="A political story about an unrelated investigation."),
                Article(url="https://one.example/nvidia", title="Nvidia CEO Jensen Huang allegation reported",
                        text="A website repeats an allegation about Nvidia CEO Jensen Huang without primary evidence."),
                Article(url="https://two.example/nvidia", title="Another Nvidia Jensen Huang report",
                        text="This report discusses Jensen Huang, Nvidia, and the same personal allegation without attribution."),
            ]

    request = InvestigationRequest(
        claim="Nvidia CEO Jensen Huang had an affair.", mode="live", max_sources=2,
        max_searches=1, max_extractions=0, max_steps=2,
    )
    result = investigate(request, MixedSearch())
    assert len(result.sources) == 2
    assert len(result.discarded_sources) == 1
    assert result.discarded_sources[0].title.startswith("WATCH: Trump")
    assert result.finding.status == FindingStatus.inconclusive
    assert result.finding.sensitive_claim is True
    assert result.finding.primary_sources == 0
    assert "do not establish that the allegation is true" in result.finding.explanation
    assert any(event.action == "discard_irrelevant" for event in result.trace)


def test_invalid_classifier_evidence_gets_one_bounded_repair():
    class RepairingClassifier(BadClassifier):
        repairs = 0

        def repair(self, claim, earlier, later, error):
            self.repairs += 1
            return Edge(
                source=earlier.id,
                target=later.id,
                relation=Relation.dependent,
                rationale="The later source explicitly attributes the earlier report.",
                evidence=[Evidence(source_id=later.id, quote=later.text)],
            )

    provider = RepairingClassifier()
    result = investigate(fixture_request(mode="live", max_sources=2), provider)
    assert provider.repairs == 1
    assert result.edges[0].relation == Relation.dependent
    assert any(event.action == "repair_edge" for event in result.trace)
    assert result.finding.status == FindingStatus.lineage_identified


def test_pair_comparisons_are_capped_and_prioritized():
    request = fixture_request(max_sources=6)
    for index in range(4, 7):
        request.articles.append(Article(
            url=f"https://source{index}.example/company-x",
            title=f"Company X layoff report {index}",
            text=f"Company X layoff report {index} discusses the plan affecting 5000 employees.",
        ))
    result = investigate(request)
    assert len(result.sources) == 6
    assert len(result.edges) == 12
    assert any(event.action == "limit_pairs" for event in result.trace)


def test_sensitive_claim_without_primary_source_stays_unverified_even_with_independent_edge():
    class IndependentClassifier(BadClassifier):
        def classify(self, claim, earlier, later):
            return Edge(
                source=earlier.id,
                target=later.id,
                relation=Relation.independent,
                rationale="The two reports describe different unnamed sourcing.",
                evidence=[
                    Evidence(source_id=earlier.id, quote=earlier.text),
                    Evidence(source_id=later.id, quote=later.text),
                ],
            )

    articles = [
        Article(url="https://one.example/report", title="Nvidia CEO affair allegation report one",
                text="Report one describes an Nvidia CEO affair allegation from an unnamed source."),
        Article(url="https://two.example/report", title="Nvidia CEO affair allegation report two",
                text="Report two describes an Nvidia CEO affair allegation from a different unnamed source."),
    ]
    request = InvestigationRequest(
        claim="Nvidia CEO had an affair.", mode="live", articles=articles,
        max_sources=2, max_searches=1, max_extractions=0, max_steps=1,
    )
    result = investigate(request, IndependentClassifier())
    assert result.edges[0].relation == Relation.independent
    assert result.finding.status == FindingStatus.inconclusive
    assert result.finding.headline == "Sensitive allegation remains unverified"
    assert result.finding.primary_sources == 0
