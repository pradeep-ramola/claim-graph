import hashlib
import re
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from .models import Edge, Event, Evidence, InvestigationRequest, Relation, Report, Source
from .providers import Provider, ProviderError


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
    for evidence in edge.evidence:
        if evidence.source_id not in sources or evidence.quote not in sources[evidence.source_id].text:
            raise ProviderError("Classifier evidence failed verbatim verification")
    if edge.relation != Relation.unclear and not edge.evidence:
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
    sources: list[Source] = []
    edges: list[Edge] = []
    trace: list[Event] = []
    warnings: list[str] = []
    visited = set()
    compared = set()
    searches = 0
    pending = list(request.articles)
    stop = "evidence_exhausted"
    query = " ".join(filter(None, [request.claim, request.context,
                                  str(request.approximate_date) if request.approximate_date else "",
                                  *[str(url) for url in request.seed_urls]]))

    def event(action, detail):
        trace.append(Event(action=action, detail=detail))

    event("plan", "Inspect supplied evidence; search when provenance gaps remain; stop at explicit budgets.")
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
            if searches >= request.max_searches:
                stop = "search_budget"
                break
            searches += 1
            event("search", f"Search {searches}: {query}")
            try:
                pending = provider.search(query, request.max_sources - len(sources))
            except ProviderError as error:
                warnings.append(str(error))
                event("recover", "Search failed; retrying with the next bounded search opportunity.")
                if searches >= request.max_searches:
                    stop = "provider_error"
                    break
                continue
            if not pending:
                event("observe", "No accessible full text returned; snippets excluded.")
                query = request.claim + " original reporting primary source"
                continue
        article = pending.pop(0)
        url = canonical(article.url)
        if url in visited:
            event("deduplicate", url)
            continue
        visited.add(url)
        source = Source(**article.model_dump(), id=f"s{len(sources)+1}",
                        content_hash=hashlib.sha256(article.text.encode()).hexdigest())
        sources.append(source)
        event("inspect", f"{source.id}: {url}")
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
            try:
                edge = (provider.classify(request.claim, a, b) if request.mode == "live"
                        else conservative_relation(a, b))
                edges.append(validate_edge(edge, a, b))
            except ProviderError as error:
                warnings.append(str(error))
                edges.append(Edge(source=a.id, target=b.id, relation=Relation.unclear,
                                  rationale="Tool failure or unverifiable evidence; abstained."))
                event("recover", "Rejected invalid classification; preserved uncertainty.")
        # Adaptive follow-up: prioritize discovered references before a generic query.
        unvisited_links = [str(link) for link in source.links if canonical(link) not in visited]
        if unvisited_links:
            query = request.claim + " " + unvisited_links[0]
            event("replan", "An unvisited citation becomes the next search target.")
        elif any(e.relation == Relation.unclear and source.id in (e.source, e.target) for e in edges):
            query = request.claim + " primary evidence original source " + source.title[:100]
            event("replan", "Unresolved source relationships require primary-evidence search.")
        if len(sources) >= 2 and edges and all(e.relation == Relation.dependent for e in edges) and not pending and not unvisited_links:
            stop = "lineage_resolved_within_observed_sources"
            break
    groups = dependency_components(sources, edges)
    membership = {sid: index for index, group in enumerate(groups) for sid in group}
    for edge in edges:
        if edge.relation == Relation.independent and membership[edge.source] == membership[edge.target]:
            edge.relation = Relation.unclear
            edge.rationale = "Claimed independence conflicts with an observed dependency path; human review required."
            warnings.append("A claimed independent relation conflicted with dependency grouping and was downgraded.")
    known = [s for s in sources if s.published_at]
    earliest = min(known, key=lambda s: s.published_at).id if known else None
    unresolved = sorted({sid for e in edges if e.relation == Relation.unclear for sid in (e.source, e.target)})
    if len(sources) < 2:
        unresolved = [s.id for s in sources]
    if len(known) < len(sources):
        warnings.append("Missing publication timestamps limit earliest-source ordering.")
    warnings.append("Earliest available means earliest dated source in this retrieval scope, not the original source globally.")
    if request.mode == "offline":
        warnings.append("Offline baseline detects explicit URL attribution only; semantic independence, updates and contradictions require live classification or human review.")
    event("stop", stop)
    return Report(id=str(uuid4()), claim=request.claim, mode=request.mode, sources=sources, edges=edges,
                  evidence_chains=groups, earliest_available=earliest, unresolved_sources=unresolved,
                  warnings=list(dict.fromkeys(warnings)), trace=trace, stop_reason=stop,
                  summary=f"Inspected {len(sources)} sources; {len(groups)} provenance groups remain after verified dependency collapse. "
                          f"These groups are not a count of proven independent confirmations. {len(unresolved)} sources have unresolved relationships.")
