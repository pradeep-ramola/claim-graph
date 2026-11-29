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
    # The explicitly attributed pair is decided from text; every pair the model judged abstains.
    classified = [edge for edge in result.edges if not edge.rationale.startswith("Decided from text evidence")]
    assert classified and all(edge.relation == Relation.unclear for edge in classified)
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
    # A changed figure keeps the attributed pair away from the fast track, so the model is asked.
    request.articles[1] = request.articles[1].model_copy(
        update={"text": "According to https://wire.example/report Company X plans to lay off 6000 employees."})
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
    assert provider.search_limits == [4]  # five slots, one kept for the follow-up extraction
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

    request = fixture_request(mode="live", max_sources=2)
    request.articles = [request.articles[0], request.articles[2]]  # no attribution, so the model decides
    result = investigate(request, UnclearClassifier())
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
    request = fixture_request(mode="live", max_sources=2)
    request.articles = [request.articles[0], request.articles[2]]  # no attribution, so the model decides
    result = investigate(request, provider)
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


def demo_request():
    data = json.loads((Path(__file__).parents[1] / "examples/demo-wire-story.json").read_text(encoding="utf-8"))
    return InvestigationRequest.model_validate(data)


def test_connection_signals_carry_exact_quotes_and_collapse_repeated_reporting():
    from claimgraph.models import ConnectionKind
    result = investigate(demo_request())
    texts = {source.id: source.text for source in result.sources}
    assert result.connections
    for connection in result.connections:
        assert connection.evidence
        assert all(item.quote in texts[item.source_id] for item in connection.evidence)
    kinds = {connection.kind for connection in result.connections}
    assert {ConnectionKind.cites_link, ConnectionKind.shared_passage} <= kinds
    assert result.brief.article_count == 6
    assert result.brief.trail_count == 2
    assert result.trails[0].anchor_id == "s1"
    assert result.trails[-1].source_ids == ["s5"]
    assert any("no visible credit" in point.text for point in result.brief.points)


def test_unretrieved_document_cited_twice_becomes_upstream_node():
    result = investigate(demo_request())
    assert len(result.upstreams) == 1
    upstream = result.upstreams[0]
    assert upstream.kind == "document"
    assert upstream.cited_by == ["s4", "s6"]
    assert upstream.id in result.trails[0].upstream_ids


def test_publication_dates_are_read_only_from_complete_stated_dates():
    from claimgraph.signals import infer_published_at
    assert infer_published_at("https://a.example/2026/01/14/story", "")[1] == "url"
    assert infer_published_at("https://a.example/2026/01/story", "")[0] is None
    assert infer_published_at("https://a.example/story", "Updated Jan. 15, 2026\n\nBody")[0].day == 15
    long_line = "In a speech on March 18, 2024 the chief executive described a long list of upcoming products."
    assert infer_published_at("https://a.example/story", long_line)[0] is None
    result = investigate(demo_request())
    assert {source.date_basis for source in result.sources} == {"url", "text"}


def test_wire_dateline_marks_syndicated_copy_as_dependent():
    request = InvestigationRequest(
        claim="City council approved the new transit budget on Tuesday.",
        mode="offline",
        articles=[
            Article(url="https://apnews.com/article/transit-budget", title="Council approves transit budget",
                    published_at="2026-03-03T10:00:00Z",
                    text="The city council approved the new transit budget on Tuesday after a long debate."),
            Article(url="https://local.example/2026/03/03/transit", title="Transit budget approved",
                    published_at="2026-03-03T12:00:00Z",
                    text="SPRINGFIELD (AP) — The city council approved the new transit budget on Tuesday."),
        ],
    )
    result = investigate(request)
    assert result.edges[0].relation == Relation.dependent
    assert "wire dateline" in result.edges[0].rationale
    assert result.edges[0].evidence[0].quote in result.sources[1].text


def test_index_pages_are_discarded_in_live_mode():
    from claimgraph.engine import is_index_page
    claim = "Democrats won control of the House in 2026."
    assert is_index_page(Article(url="https://mag.example/author/jane-doe/", title="Jane Doe", text="x"), claim)
    assert is_index_page(Article(url="https://mag.example/politics/", title="Politics – Mag", text="x"), claim)
    assert not is_index_page(Article(url="https://wire.example/report", title="Company X considers job cuts", text="x"), claim)


def test_saved_reports_without_signals_are_enriched_on_read(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAIMGRAPH_DB", str(tmp_path / "db.sqlite3"))
    monkeypatch.delenv("CLAIMGRAPH_TOKEN", raising=False)
    with TestClient(app) as client:
        report = investigate(demo_request())
        legacy = report.model_copy(update={"connections": [], "upstreams": [], "trails": [], "brief": type(report.brief)()})
        client.app.state.store.save(legacy)
        loaded = client.get(f"/v1/investigations/{report.id}").json()
    assert loaded["brief"]["trail_count"] == 2
    assert loaded["connections"]


def test_page_metadata_dates_are_parsed_from_common_markup():
    from claimgraph.pagedates import parse_published_meta
    og = '<head><meta property="article:published_time" content="2024-03-18T01:15:34Z"></head>'
    assert parse_published_meta(og).isoformat().startswith("2024-03-18T01:15:34")
    ld = '<script type="application/ld+json">{"@graph":[{"@type":"NewsArticle","datePublished":"2026-11-03T22:19:02-05:00"}]}</script>'
    assert parse_published_meta(ld).year == 2026
    human = '<meta name="publisheddate" content="March 22, 2024, 1:30 PM EST">'
    assert parse_published_meta(human).day == 22
    timetag = '<time itemprop="datePublished" datetime="2025-08-07">Aug 7</time>'
    assert parse_published_meta(timetag).month == 8
    assert parse_published_meta('<meta property="article:published_time" content="2999-01-01">') is None
    assert parse_published_meta("<p>No dates here</p>") is None


def test_page_date_lookup_refuses_unsafe_targets():
    from claimgraph.pagedates import fetch_many, is_public_https
    for url in ("http://example.com/", "https://127.0.0.1/", "https://localhost/a",
                "https://10.0.0.5/", "https://169.254.169.254/latest", "https://user:pw@example.com/",
                "https://example.com:8443/"):
        assert not is_public_https(url), url
    assert fetch_many(["https://example.com/a"]) == {}  # disabled by CLAIMGRAPH_FETCH_DATES=0


def test_more_stated_date_formats_are_recognized():
    from claimgraph.signals import infer_published_at
    assert infer_published_at("https://a.example/a", "13 November 2026 · 6 min read\n\n# Title")[0].day == 13
    assert infer_published_at("https://a.example/v", "6,720 views\nPosted: 2024-03-19\nBody")[0].day == 19
    assert infer_published_at("https://a.example/news/20240318-launch", "")[1] == "url"
    assert infer_published_at("https://finance.example/news/story-125101053.html", "")[0] is None


def test_engine_prefers_page_metadata_date_over_search_index_date():
    from datetime import UTC, datetime
    crawl = datetime(2026, 10, 21, tzinfo=UTC)
    real = datetime(2024, 3, 18, 1, 15, tzinfo=UTC)

    class DatedSearch(BadClassifier):
        def search(self, query, limit):
            return [
                Article(url="https://one.example/nvidia-blackwell", title="Nvidia Blackwell B200 announced",
                        text="Nvidia announced the Blackwell B200 GPU at GTC.", published_at=crawl, date_basis="provider"),
                Article(url="https://two.example/nvidia-b200", title="Nvidia B200 Blackwell GPU",
                        text="The Blackwell B200 GPU was announced by Nvidia.", published_at=crawl, date_basis="provider"),
            ]

        def publication_dates(self, urls):
            return {"https://one.example/nvidia-blackwell": real}

    request = InvestigationRequest(claim="Nvidia announced the Blackwell B200 GPU.", mode="live",
                                   max_sources=2, max_searches=1, max_extractions=0, max_steps=2)
    result = investigate(request, DatedSearch())
    first = next(source for source in result.sources if "one.example" in str(source.url))
    second = next(source for source in result.sources if "two.example" in str(source.url))
    assert first.published_at == real and first.date_basis == "metadata"
    assert second.date_basis == "provider"
    assert result.earliest_available == first.id
    assert any("page metadata" in event.detail for event in result.trace)


def test_past_events_use_dated_general_search_and_current_ones_use_news():
    from datetime import date
    from claimgraph.engine import event_time_hint
    past = InvestigationRequest(claim="The bridge collapsed on March 26, 2024 after a ship strike.", mode="live")
    assert event_time_hint(past) == (date(2024, 3, 26), True)
    assert event_time_hint(InvestigationRequest(claim="Democrats won control of the House this week.", mode="live")) == (None, False)

    class WindowedSearch(BadClassifier):
        calls = []

        def search(self, query, limit, published_near=None, past_event=False):
            self.calls.append((published_near, past_event))
            return []

    provider = WindowedSearch()
    investigate(InvestigationRequest(claim=past.claim, mode="live", max_searches=1, max_extractions=0, max_steps=1), provider)
    assert provider.calls == [(date(2024, 3, 26), True)]


def test_topic_only_sources_do_not_produce_a_claim_summary():
    class TopicOnly(BadClassifier):
        def search(self, query, limit):
            return [
                Article(url="https://one.example/apple-netflix-stocks", title="Apple near a record, Netflix down",
                        text="Apple stock is near a record while Netflix shares are down by half this year."),
                Article(url="https://two.example/apple-netflix-stocks", title="Apple Netflix stock picks",
                        text="Apple stock is near a record while Netflix shares are down by half this year, analysts said."),
            ]

        def claim_stance(self, claim, source):
            return "related", None

    request = InvestigationRequest(claim="Apple is acquiring Netflix for $500 billion.", mode="live",
                                   max_sources=2, max_searches=1, max_extractions=0, max_steps=2)
    result = investigate(request, TopicOnly())
    assert result.sources == []  # off-topic pages are left out, not kept on the map
    assert [d.category for d in result.discarded_sources] == ["different_story", "different_story"]
    assert result.brief.claim_found is False
    assert result.brief.article_count == 0 and result.brief.off_claim_count == 2
    assert result.brief.headline == "None of the 2 results ClaimGraph read reports this claim"
    assert "2 covered the topic but another story" in result.brief.lede
    assert any(e.action == "discard_irrelevant" and "after reading" in e.detail for e in result.trace)


def test_claim_check_requires_a_real_sentence_and_counts_only_addressing_sources():
    from claimgraph.signals import assess_stances

    class Checker:
        def claim_stance(self, claim, source):
            if source.id == "s1":
                return "addresses", "Cargo bookings will be redirected to Terminals 1 and 4 during the works"
            if source.id == "s2":
                return "addresses", "Invented sentence that is not in the article."
            return "unrelated", None

    result = investigate(demo_request())
    counts = assess_stances(result.claim, result.sources, Checker())
    by_id = {s.id: s for s in result.sources}
    assert by_id["s1"].claim_stance == "addresses" and by_id["s1"].claim_quote in by_id["s1"].text
    assert by_id["s2"].claim_stance == "related"  # fabricated quote is downgraded
    assert counts == {"addresses": 1, "related": 1, "unrelated": 4}


def test_lexical_fallback_separates_reports_from_topic_mentions():
    from claimgraph.signals import lexical_stance
    claim = "Apple is acquiring Netflix for $500 billion."
    report = Article(url="https://a.example/x", title="t", text="Apple is acquiring Netflix for $500 billion, the companies said.")
    topic = Article(url="https://b.example/x", title="t", text="Apple shares rose. Netflix fell after earnings on Tuesday.")
    from claimgraph.models import Source

    def make(item, identifier):
        return Source(**item.model_dump(), id=identifier, content_hash="h")
    assert lexical_stance(claim, make(report, "s1"))[0] == "addresses"
    assert lexical_stance(claim, make(topic, "s2"))[0] != "addresses"


def test_claim_statements_quote_each_source_and_flag_a_changed_figure():
    result = investigate(demo_request())
    texts = {source.id: source.text for source in result.sources}
    statements = {statement.source_id: statement for statement in result.statements}
    assert set(statements) == {"s1", "s2", "s3", "s4", "s6"}  # the dockworkers story never states the claim
    assert all(statement.quote in texts[statement.source_id] for statement in result.statements)
    assert all(statements[i].states_claim for i in ("s1", "s2", "s3", "s4"))
    assert [figure.text for figure in statements["s1"].figures][0] == "six months"
    assert statements["s6"].differs_from_claim == ["eight months (the claim says six months)"]
    assert len(result.differences) == 1
    difference = result.differences[0]
    assert (difference.source, difference.target, difference.directed) == ("s1", "s6", True)
    assert (difference.source_figures, difference.target_figures) == (["six months"], ["eight months"])
    assert all(item.quote in texts[item.source_id] for item in difference.evidence)
    assert any("eight months" in point.text for point in result.brief.points)
    assert result.brief.trail_count == 2  # a figure difference never merges trails


def test_figures_skip_years_dates_labels_versions_and_times():
    from claimgraph.statements import figures
    found = figures("Terminal 3 will close for six months from March 2, 2026; GPT-5 and B200 shipped in 2024 "
                    "to 8.5 million users, a 12% rise worth $1.2 billion.")
    assert [(f.value, f.unit) for f in found] == [(6, "month"), (8.5e6, "user"), (12, "percent"), (1.2e9, "usd")]
    found = figures("Over 5,000 employees; Terminals 1 and 4 during the works; a six-month closure; 12 per cent; "
                    "at 7:30 p.m. on the 19th; Windows 11 users; 14 January 2026; 11 big announcements.")
    assert [(f.value, f.unit) for f in found] == [(5000, "employee"), (6, "month"), (12, "percent")]


def test_classified_links_are_not_called_unconnected():
    class OnePairIndependent(BadClassifier):
        def classify(self, claim, earlier, later):
            if (earlier.id, later.id) == ("s1", "s2"):
                return Edge(source="s1", target="s2", relation=Relation.independent,
                            rationale="Each cites different primary records.",
                            evidence=[Evidence(source_id=s.id, quote=s.text) for s in (earlier, later)])
            return Edge(source=earlier.id, target=later.id, relation=Relation.unclear, rationale="No link.")

    claim = "The Key Bridge collapsed after a ship strike."
    request = InvestigationRequest(claim=claim, mode="live", max_sources=3, max_searches=1, max_extractions=0,
                                   max_steps=1, articles=[
        Article(url="https://a.example/bridge", title="Key Bridge collapse",
                text="The Key Bridge collapsed after a ship strike, according to state police records."),
        Article(url="https://b.example/bridge", title="Key Bridge collapse",
                text="The Key Bridge collapsed after a ship strike, port officials said in an interview."),
        Article(url="https://c.example/bridge", title="Key Bridge collapse",
                text="The Key Bridge collapsed after a ship strike."),
    ])
    brief = investigate(request, OnePairIndependent()).brief
    assert brief.trail_count == 3
    assert "1 classified relationship connects what they report" in brief.lede
    assert any(point.text.startswith("1 pair of sources shows separate") for point in brief.points)
    unconnected = [point for point in brief.points if point.text.startswith("Not connected")]
    assert len(unconnected) == 1 and unconnected[0].source_ids == ["s3"]


def test_off_topic_sources_never_count_as_earliest():
    from datetime import UTC, datetime

    class Mixed(BadClassifier):
        def search(self, query, limit):
            return [
                Article(url="https://old.example/apple-netflix-stocks", title="Apple and Netflix stocks",
                        text="Apple and Netflix shares moved on Tuesday as markets fell.",
                        published_at=datetime(2025, 1, 1, tzinfo=UTC)),
                Article(url="https://new.example/apple-buys-netflix", title="Apple is acquiring Netflix",
                        text="Apple is acquiring Netflix for $500 billion, the companies said.",
                        published_at=datetime(2026, 1, 1, tzinfo=UTC)),
            ]

        def claim_stance(self, claim, source):
            if "new.example" in str(source.url):
                return "addresses", "Apple is acquiring Netflix for $500 billion, the companies said."
            return "related", None

    request = InvestigationRequest(claim="Apple is acquiring Netflix for $500 billion.", mode="live",
                                   max_sources=2, max_searches=1, max_extractions=0, max_steps=2)
    result = investigate(request, Mixed())
    on_claim = next(source for source in result.sources if "new.example" in str(source.url))
    assert result.earliest_available == on_claim.id
    statement = next(s for s in result.statements if s.source_id == on_claim.id)
    assert statement.basis == "model" and statement.states_claim


def test_reading_an_old_report_has_no_side_effects_and_migration_stores_it(tmp_path, monkeypatch):
    from claimgraph import migrate
    from claimgraph.signals import ANALYSIS_VERSION
    db = tmp_path / "db.sqlite3"
    monkeypatch.setenv("CLAIMGRAPH_DB", str(db))
    monkeypatch.delenv("CLAIMGRAPH_TOKEN", raising=False)
    with TestClient(app) as client:
        report = investigate(demo_request())
        old = report.model_copy(update={"statements": [], "differences": [], "analysis_version": 0})
        client.app.state.store.save(old)
        loaded = client.get(f"/v1/investigations/{report.id}").json()
        graph = client.get(f"/v1/investigations/{report.id}/graph").json()
        assert client.app.state.store.get(report.id).analysis_version == 0  # reading wrote nothing
    assert loaded["analysis_version"] == ANALYSIS_VERSION
    assert len(loaded["statements"]) == 5 and len(loaded["differences"]) == 1
    assert graph["differences"][0]["target"] == "s6"
    assert {"upstreams", "connections", "trails", "statements"} <= set(graph)
    assert migrate.main(["--db", str(db)]) == 0
    from claimgraph.storage import Store
    assert Store(str(db)).get(report.id).analysis_version == ANALYSIS_VERSION


def test_a_sentence_that_credits_another_outlet_is_not_attribution_to_a_named_one():
    from claimgraph.engine import conservative_relation
    from claimgraph.models import Source
    claim = "The Port of Halvern will close Terminal 3 for six months."
    port = Source(id="s1", content_hash="a", url="https://port.halvern.example/news/terminal-3", title="Terminal 3",
                  text="The Port of Halvern will close Terminal 3 for six months.")

    def later(text):
        return Source(id="s2", content_hash="b", url="https://ledger.example/story", title="Story", text=text)

    credits_other = later("The Port of Halvern will close Terminal 3 for six months, according to Northline Wire.")
    assert conservative_relation(port, credits_other, claim).relation == Relation.unclear
    credits_port = later("According to the Port of Halvern, Terminal 3 will close for six months.")
    assert conservative_relation(port, credits_port, claim).relation == Relation.dependent
