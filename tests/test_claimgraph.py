import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claimgraph.api import app
from claimgraph.engine import investigate
from claimgraph.models import AgentAction, Edge, Evidence, InvestigationRequest, Relation
from claimgraph.providers import ProviderError
from claimgraph.workflow import WORKFLOW_GRAPH, WorkflowState, workflow_graph


def fixture_request(**overrides):
    data = json.loads((Path(__file__).parents[1] / "examples/offline.json").read_text())
    data.update(overrides)
    return InvestigationRequest.model_validate(data)


def test_repeated_report_does_not_inflate_independence():
    result = investigate(fixture_request())
    assert ["s1", "s2"] in result.evidence_chains
    assert "s3" in result.unresolved_sources
    assert not any(edge.relation == Relation.independent for edge in result.edges)
    assert result.earliest_available == "s1"
    assert any(event.action == "compare" for event in result.trace)
    assert all(event.sequence == index for index, event in enumerate(result.trace, start=1))
    assert all(event.timestamp.tzinfo is not None for event in result.trace)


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
        assert len(client.get(f"/v1/investigations/{identifier}/graph", headers=headers).json()["nodes"]) == 3
        assert client.get("/v1/investigations", headers=headers).json()["items"][0]["id"] == identifier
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
    monkeypatch.setattr(provider, "_post", lambda *a, **kw: {"results": [
        {"url": "https://a.example/report", "title": "Accessible article",
         "raw_content": "Claim cites [primary document](https://primary.example/document).",
         "published_date": "2026-01-12T09:00:00Z"},
        {"url": "https://b.example/snippet", "title": "Snippet only", "content": "Not full text"}]})
    sources = provider.search("test claim", 2)
    assert len(sources) == 1
    assert str(sources[0].links[0]) == "https://primary.example/document"
    assert sources[0].published_at is not None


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
