import hashlib
import re
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from .models import AgentAction, Edge, Event, Evidence, InvestigationRequest, Relation, Report, Source
from .providers import Provider, ProviderError
from .workflow import WorkflowState


def canonical(url) -> str:
    parts = urlsplit(str(url))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/") or "/", parts.query, ""))


def conservative_relation(earlier: Source, later: Source) -> Edge:
    """Offline baseline: only explicit URL attribution establishes dependence."""
    url = canonical(earlier.url)
    sentences = re.split(r"(?<=[.!?])\s+|\n+", later.text)
    for sentence in sentences:
        if url in sentence and re.search(r"\b(according to|reported by|citing|as reported|source:)\b", sentence, re.I):
            return Edge(source=earlier.id, target=later.id, relation=Relation.dependent,
                        rationale="Explicit attribution names the earlier source URL; review claim relevance.",
                        evidence=[Evidence(source_id=later.id, quote=sentence[:2000])])
    return Edge(source=earlier.id, target=later.id, relation=Relation.unclear,
                rationale="No verified claim-specific relationship; different outlets and similar text do not establish independence.")


def validate_edge(edge: Edge, earlier: Source, later: Source) -> Edge:
    sources = {earlier.id: earlier, later.id: later}
    if edge.source != earlier.id or edge.target != later.id:
        raise ProviderError("Classifier returned unexpected source IDs")
    invalid = [e for e in edge.evidence
               if e.source_id not in sources or e.quote not in sources[e.source_id].text]
    if edge.relation == Relation.unclear:
        edge.evidence = [e for e in edge.evidence if e not in invalid]
        return edge
    if invalid:
        raise ProviderError("Classifier evidence failed verbatim verification")
    if not edge.evidence:
        raise ProviderError("Non-unclear relationships require verified evidence")
    if edge.relation in (Relation.independent, Relation.update, Relation.contradiction):
        if set(e.source_id for e in edge.evidence) != set(sources):
            raise ProviderError("Comparison requires evidence from both sources")
    return edge


def dependency_components(sources: list[Source], edges: list[Edge]) -> list[list[str]]:
    """Collapse only provenance dependencies, never update/contradiction/unclear edges."""
    parent = {s.id: s.id for s in sources}

    def root(key):
        while parent[key] != key:
            key = parent[key]
        return key

    for edge in edges:
        if edge.relation == Relation.dependent:
            parent[root(edge.target)] = root(edge.source)
    groups = {}
    for source in sources:
        groups.setdefault(root(source.id), []).append(source.id)
    return list(groups.values())


def investigate(request: InvestigationRequest, provider: Provider | None = None) -> Report:
    start = time.monotonic()
    report_id = str(uuid4())
    sources: list[Source] = []
    edges: list[Edge] = []
    trace: list[Event] = []
    warnings: list[str] = []
    visited = set()
    compared = set()
    searches = 0
    extractions = 0
    steps = 0
    provider_failures = 0
    pending = list(request.articles)
    stop = "evidence_exhausted"
    initial_query = " ".join(filter(None, [request.claim, request.context,
                                            str(request.approximate_date) if request.approximate_date else ""]))[:400]

    def event(action, detail, state="", next_state=""):
        """Append a safe, bounded decision event without provider secrets or bodies."""
        trace.append(Event(
            action=action,
            detail=detail,
            sequence=len(trace) + 1,
            state=state.value if isinstance(state, WorkflowState) else state,
            next_state=next_state.value if isinstance(next_state, WorkflowState) else next_state,
            remaining_budgets={
                "sources": max(0, request.max_sources - len(sources)),
                "searches": max(0, request.max_searches - searches),
                "extractions": max(0, request.max_extractions - extractions),
                "steps": max(0, request.max_steps - steps),
                "seconds": max(0, int(request.max_seconds - (time.monotonic() - start))),
            },
        ))

    def allowed_urls():
        candidates = [str(url) for url in request.seed_urls]
        candidates.extend(str(link) for source in sources for link in source.links)
        return list(dict.fromkeys(url for url in candidates if canonical(url) not in visited))[:20]

    def fallback_action(reason):
        urls = allowed_urls()
        if urls and extractions < request.max_extractions and hasattr(provider, "extract"):
            return AgentAction(action="extract", urls=urls[:5], reason=reason)
        if searches < request.max_searches:
            query = initial_query or request.claim
            if urls:
                query = f"{request.claim} {urls[0]}"[:400]
            elif sources and any(edge.relation == Relation.unclear for edge in edges):
                query = f"{request.claim} primary evidence original source {sources[-1].title}"[:400]
            return AgentAction(action="search", query=query, reason=reason)
        return AgentAction(action="stop", reason="No safe retrieval action remains within the configured budgets.")

    def plan_action():
        state = {
            "sources": [{"id": source.id, "title": source.title, "url": str(source.url),
                         "published_at": source.published_at.isoformat() if source.published_at else None}
                        for source in sources],
            "relationships": [{"source": edge.source, "target": edge.target,
                               "relation": edge.relation.value, "rationale": edge.rationale[:300]}
                              for edge in edges],
            "allowed_urls": allowed_urls(),
            "remaining_budgets": {
                "sources": request.max_sources - len(sources),
                "searches": request.max_searches - searches,
                "extractions": request.max_extractions - extractions,
                "steps": request.max_steps - steps,
            },
            "recent_trace": [item.model_dump(mode="json") for item in trace[-6:]],
            "context": request.context,
            "approximate_date": str(request.approximate_date) if request.approximate_date else None,
        }
        if not hasattr(provider, "plan"):
            return fallback_action("Provider has no planner; used the conservative retrieval policy.")
        try:
            action = provider.plan(request.claim, state)
        except ProviderError as error:
            warnings.append(str(error))
            event("recover", "Planner failed; used the conservative retrieval policy.",
                  WorkflowState.PLAN, WorkflowState.RECOVER)
            return fallback_action("Planner failed; continue with the safest useful retrieval action.")

        if action.action == "extract":
            permitted = {canonical(url): url for url in allowed_urls()}
            selected = [permitted[canonical(url)] for url in action.urls if canonical(url) in permitted]
            if not selected:
                warnings.append("Planner proposed unobserved extraction URLs; action was rejected.")
                event("recover", "Rejected planner URLs outside supplied or discovered evidence.",
                      WorkflowState.PLAN, WorkflowState.RECOVER)
                return fallback_action("Planner extraction targets were not permitted.")
            action.urls = selected[:5]
        return action

    event("plan", "Inspect supplied evidence, then let the bounded planner choose search, extraction, or stop actions.",
          WorkflowState.INITIALIZE,
          WorkflowState.PLAN if request.mode == "live" and not pending else WorkflowState.INSPECT)
    if request.mode == "live" and provider is None:
        raise ProviderError("Live provider is required")

    while True:
        if time.monotonic() - start >= request.max_seconds:
            stop = "time_budget"
            break
        if len(sources) >= request.max_sources:
            stop = "source_budget"
            break

        if not pending:
            if request.mode == "offline":
                break
            if steps >= request.max_steps:
                stop = "step_budget"
                break

            action = plan_action()
            steps += 1
            planned_state = {
                "search": WorkflowState.SEARCH,
                "extract": WorkflowState.EXTRACT,
                "stop": WorkflowState.FINALIZE,
            }[action.action]
            event("plan_action", f"Step {steps}: {action.action} — {action.reason}",
                  WorkflowState.PLAN, planned_state)

            if action.action == "stop":
                if len(sources) < 2 and searches < request.max_searches:
                    event("recover", "Planner attempted to stop before two sources; required one bounded search.",
                          WorkflowState.PLAN, WorkflowState.RECOVER)
                    action = fallback_action("Collect enough evidence for at least one source comparison.")
                else:
                    stop = "provider_error" if not sources and provider_failures else "agent_stop"
                    break

            if action.action == "search":
                if searches >= request.max_searches:
                    action = fallback_action("Search budget is exhausted.")
                    if action.action == "stop":
                        stop = "search_budget"
                        break
                if action.action == "search":
                    searches += 1
                    event("search", f"Search {searches}: {action.query}",
                          WorkflowState.PLAN, WorkflowState.SEARCH)
                    try:
                        pending = provider.search(action.query, request.max_sources - len(sources))
                    except ProviderError as error:
                        provider_failures += 1
                        warnings.append(str(error))
                        event("recover", "Search failed; returned control to the planner.",
                              WorkflowState.SEARCH, WorkflowState.RECOVER)
                        if searches >= request.max_searches and extractions >= request.max_extractions:
                            stop = "provider_error"
                            break
                        continue
                    if not pending:
                        event("observe", "Search returned no accessible full text; snippets were excluded.",
                              WorkflowState.SEARCH, WorkflowState.RECOVER)
                    continue

            if action.action == "extract":
                if extractions >= request.max_extractions or not hasattr(provider, "extract"):
                    event("recover", "Extraction was unavailable or its budget was exhausted.",
                          WorkflowState.PLAN, WorkflowState.RECOVER)
                    continue
                extractions += 1
                urls = [str(url) for url in action.urls]
                event("extract", f"Extraction {extractions}: {len(urls)} supplied or discovered URL(s).",
                      WorkflowState.PLAN, WorkflowState.EXTRACT)
                try:
                    pending = provider.extract(urls, request.claim)
                except ProviderError as error:
                    provider_failures += 1
                    warnings.append(str(error))
                    event("recover", "Extraction failed; returned control to the planner.",
                          WorkflowState.EXTRACT, WorkflowState.RECOVER)
                    continue
                if not pending:
                    event("observe", "No accessible full text was extracted from the selected URLs.",
                          WorkflowState.EXTRACT, WorkflowState.RECOVER)
                continue

        article = pending.pop(0)
        url = canonical(article.url)
        if url in visited:
            event("deduplicate", url, WorkflowState.INSPECT, WorkflowState.BUDGET_CHECK)
            continue
        visited.add(url)
        source = Source(**article.model_dump(), id=f"s{len(sources)+1}",
                        content_hash=hashlib.sha256(article.text.encode()).hexdigest())
        sources.append(source)
        event("inspect", f"{source.id}: {url}", WorkflowState.INSPECT, WorkflowState.COMPARE)

        for other in sources[:-1]:
            if time.monotonic() - start >= request.max_seconds:
                stop = "time_budget"
                break
            a, b = other, source
            if a.published_at and b.published_at and a.published_at > b.published_at:
                a, b = b, a
            pair = (a.id, b.id)
            if pair in compared:
                continue
            compared.add(pair)
            event("compare", f"Classify relationship {a.id} → {b.id}.",
                  WorkflowState.COMPARE, WorkflowState.VALIDATE_EDGE)
            try:
                edge = (provider.classify(request.claim, a, b) if request.mode == "live"
                        else conservative_relation(a, b))
                edges.append(validate_edge(edge, a, b))
                event("validate_edge", f"Accepted {a.id} → {b.id} as {edge.relation.value}.",
                      WorkflowState.VALIDATE_EDGE, WorkflowState.UPDATE_GRAPH)
            except ProviderError as error:
                warnings.append(str(error))
                edges.append(Edge(source=a.id, target=b.id, relation=Relation.unclear,
                                  rationale="Tool failure or unverifiable evidence; abstained."))
                event("recover", "Rejected invalid classification; preserved uncertainty.",
                      WorkflowState.VALIDATE_EDGE, WorkflowState.RECOVER)

        discovered = [str(link) for link in source.links if canonical(link) not in visited]
        if discovered:
            event("observe", f"Found {len(discovered)} unvisited citation URL(s) for planner consideration.",
                  WorkflowState.UPDATE_GRAPH, WorkflowState.BUDGET_CHECK)
        if len(sources) >= 2 and edges and all(edge.relation == Relation.dependent for edge in edges):
            if not pending and not allowed_urls():
                stop = "lineage_resolved_within_observed_sources"
                break

    groups = dependency_components(sources, edges)
    membership = {sid: index for index, group in enumerate(groups) for sid in group}
    for edge in edges:
        if edge.relation == Relation.independent and membership[edge.source] == membership[edge.target]:
            edge.relation = Relation.unclear
            edge.rationale = "Claimed independence conflicts with an observed dependency path; human review required."
            warnings.append("A claimed independent relation conflicted with dependency grouping and was downgraded.")
    known = [source for source in sources if source.published_at]
    earliest = min(known, key=lambda source: source.published_at).id if known else None
    unresolved = sorted({sid for edge in edges if edge.relation == Relation.unclear
                         for sid in (edge.source, edge.target)})
    if len(sources) < 2:
        unresolved = [source.id for source in sources]
    if len(known) < len(sources):
        warnings.append("Missing publication timestamps limit earliest-source ordering.")
    warnings.append("Earliest available means earliest dated source in this retrieval scope, not the original source globally.")
    if request.mode == "offline":
        warnings.append("Offline baseline detects explicit URL attribution only; semantic independence, updates and contradictions require live classification or human review.")
    event("stop", stop, WorkflowState.FINALIZE, WorkflowState.STORE)
    return Report(id=report_id, claim=request.claim, mode=request.mode, sources=sources, edges=edges,
                  evidence_chains=groups, earliest_available=earliest, unresolved_sources=unresolved,
                  warnings=list(dict.fromkeys(warnings)), trace=trace, stop_reason=stop,
                  summary=f"Inspected {len(sources)} sources; {len(groups)} provenance groups remain after verified dependency collapse. "
                          f"These groups are not a count of proven independent confirmations. {len(unresolved)} sources have unresolved relationships.")
