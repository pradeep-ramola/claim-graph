"""Deterministic, evidence-backed connection signals between retrieved sources.

These signals complement the five verified relationship labels. They never
assert truth or independence; they record *observable* reuse that a reader can
check: a hyperlink in body text, a named outlet credit, a wire dateline, or a
verbatim passage that appears in two articles. Every signal carries quotations
that are exact substrings of the retrieved text, so the same validation rule
used for classifier evidence applies here.
"""
import re
from datetime import UTC, datetime
from typing import NamedTuple
from urllib.parse import urlsplit, urlunsplit

from .models import (
    BriefPoint, ClaimDifference, ClaimStatement, Connection, ConnectionKind, DiscardedSource, Edge, EvidenceTrail,
    Evidence, Relation, ReportBrief, Source, SourceKind, Upstream,
)
from .passages import OUTCOME_CUE, line_at, menu_line

# Bump when the deterministic analysis changes so saved reports are re-analysed on read.
ANALYSIS_VERSION = 7

# Display name, then aliases. Short upper-case aliases are matched case-sensitively.
OUTLETS: dict[str, tuple[str, set[str]]] = {
    "apnews.com": ("Associated Press", {"associated press", "AP", "ap news"}),
    "reuters.com": ("Reuters", {"reuters"}),
    "afp.com": ("AFP", {"agence france-presse", "AFP"}),
    "bloomberg.com": ("Bloomberg", {"bloomberg"}),
    "nytimes.com": ("The New York Times", {"new york times", "NYT"}),
    "washingtonpost.com": ("The Washington Post", {"washington post"}),
    "wsj.com": ("The Wall Street Journal", {"wall street journal", "WSJ"}),
    "ft.com": ("Financial Times", {"financial times", "FT"}),
    "bbc.com": ("BBC", {"BBC"}),
    "bbc.co.uk": ("BBC", {"BBC"}),
    "cnn.com": ("CNN", {"CNN"}),
    "cnbc.com": ("CNBC", {"CNBC"}),
    "npr.org": ("NPR", {"NPR"}),
    "theguardian.com": ("The Guardian", {"the guardian"}),
    "politico.com": ("Politico", {"politico"}),
    "axios.com": ("Axios", {"axios"}),
    "thehill.com": ("The Hill", {"the hill"}),
    "foxnews.com": ("Fox News", {"fox news"}),
    "nbcnews.com": ("NBC News", {"nbc news"}),
    "cbsnews.com": ("CBS News", {"cbs news"}),
    "abcnews.go.com": ("ABC News", {"abc news"}),
    "aljazeera.com": ("Al Jazeera", {"al jazeera"}),
    "theverge.com": ("The Verge", {"the verge"}),
    "techcrunch.com": ("TechCrunch", {"techcrunch"}),
    "arstechnica.com": ("Ars Technica", {"ars technica"}),
    "wired.com": ("Wired", {"wired"}),
}
WIRE_DATELINE = re.compile(r"\((AP|Reuters|AFP|Bloomberg)\)\s*[—–-]")
WIRE_DOMAINS = {"AP": "apnews.com", "Reuters": "reuters.com", "AFP": "afp.com", "Bloomberg": "bloomberg.com"}
ATTRIBUTION = re.compile(
    r"\b(according to|reported by|reports? from|first reported|as reported|citing|cited by|"
    r"told|said in a statement|in a statement|confirmed to|via|source:|reporting by|contributed)\b",
    re.I,
)
LOW_VALUE_HOSTS = {
    "bsky.app", "facebook.com", "instagram.com", "linkedin.com", "threads.net", "twitter.com",
    "x.com", "youtube.com", "youtu.be", "t.co", "reddit.com", "tiktok.com", "pinterest.com",
    "apple.com", "google.com", "play.google.com", "wa.me", "whatsapp.com", "flipboard.com", "discord.gg",
    "discord.com", "t.me",
}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
URL_DATE = re.compile(r"/((?:19|20)\d{2})[/-](0?[1-9]|1[0-2])[/-](0?[1-9]|[12]\d|3[01])(?=/|-|_|\.|$)")
TEXT_DATE = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+((?:19|20)\d{2})\b")
TEXT_DATE_DMY = re.compile(
    r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s+((?:19|20)\d{2})\b")
ISO_DATE = re.compile(r"\b((?:19|20)\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
URL_COMPACT_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)")
DATE_CUE = re.compile(r"\b(published|updated|posted|last modified|date|released on)\b", re.I)
# An unlabelled date counts as a dateline only when it opens its line ("Wednesday, 14 January 2026");
# "Against Ireland - 24 Apr 2023" is a row of a stats table, not a byline.
LINE_OPENING = re.compile(r"[\W_]*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*)?", re.I)
MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^\s)]+)\)")
# Images, icons, scripts and media are page furniture, never a citation.
ASSET_PATH = re.compile(r"\.(?:svg|png|jpe?g|gif|webp|avif|ico|bmp|css|js|woff2?|ttf|mp4|webm|mp3)$", re.I)
SHINGLE = 8
MIN_SHARED_WORDS = 14


def host_of(url) -> str:
    return (urlsplit(str(url)).hostname or "").lower().removeprefix("www.")


def canonical(url) -> str:
    parts = urlsplit(str(url))
    host = (parts.hostname or "").lower().removeprefix("www.")
    return urlunsplit(("https", host, parts.path.rstrip("/") or "/", "", ""))


def outlet_for(host: str) -> str | None:
    for domain in OUTLETS:
        if host == domain or host.endswith(f".{domain}"):
            return domain
    return None


def publisher_name(url) -> str:
    host = host_of(url)
    domain = outlet_for(host)
    return OUTLETS[domain][0] if domain else host


def _low_value(host: str) -> bool:
    return any(host == item or host.endswith(f".{item}") for item in LOW_VALUE_HOSTS)


def _safe_date(year: int, month: int, day: int) -> datetime | None:
    try:
        value = datetime(year, month, day, 12, tzinfo=UTC)
    except ValueError:
        return None
    return value if value <= datetime.now(UTC) else None


def infer_published_at(url, text: str) -> tuple[datetime | None, str | None]:
    """Recover a publication date that the article itself states.

    Only complete year-month-day values are accepted: from the URL path, from a
    line that labels a date as published/updated, or from a short dateline near
    the top. Nothing is guessed from partial dates; the basis is returned so the
    report can say where the date came from.
    """
    path = urlsplit(str(url)).path
    for pattern in (URL_DATE, URL_COMPACT_DATE, ISO_DATE):
        match = pattern.search(path)
        if match:
            value = _safe_date(int(match[1]), int(match[2]), int(match[3]))
            if value:
                return value, "url"
    head = text[:2500]
    for line in head.splitlines():
        stripped = line.strip(" #*_>|")
        if not stripped:
            continue
        cued = bool(DATE_CUE.search(stripped))
        # A short line near the top is a byline or dateline; long lines are prose
        # that may mention unrelated dates, so they count only with a cue word.
        if not cued and len(stripped) > 60:
            continue
        candidates = []
        if found := TEXT_DATE.search(stripped):
            candidates.append((found.start(), int(found[3]), MONTHS[found[1][:3].lower()], int(found[2])))
        if found := TEXT_DATE_DMY.search(stripped):
            candidates.append((found.start(), int(found[3]), MONTHS[found[2][:3].lower()], int(found[1])))
        if (found := ISO_DATE.search(stripped)) and (cued or len(stripped) <= 30):
            candidates.append((found.start(), int(found[1]), int(found[2]), int(found[3])))
        byline = bool(re.match(r"by\s", stripped, re.I))
        for position, year, month, day in sorted(candidates):
            if not cued and not byline and not LINE_OPENING.fullmatch(stripped[:position]):
                continue
            value = _safe_date(year, month, day)
            if value:
                return value, "text"
    return None, None


def _sentences(text: str):
    """Yield (start, sentence) pairs so quotes stay exact substrings."""
    for match in re.finditer(r"[^\n.!?]+(?:[.!?]+|$)", text):
        sentence = match.group(0).strip()
        if len(sentence) >= 20:
            offset = match.start() + match.group(0).index(sentence)
            yield offset, sentence


def _prose_line(line: str) -> bool:
    words = MARKDOWN_LINK.sub(lambda m: m.group(1), line)
    words = re.sub(r"https?://\S+", "", words)
    return len(re.findall(r"[A-Za-z]{2,}", words)) >= 10


SKIP_SECTION = re.compile(
    r"^\W*(related( (stories|articles|coverage|content|reading|news|posts|links))?|read (more|next|also)|"
    r"more (from|stories|on this|news|to read|coverage)\b.*|recommended( (for you|stories|reading))?|"
    r"you (may|might) (also )?(like|enjoy)|most (read|popular|viewed|shared)|trending( now| stories)?|"
    r"see also|further reading|popular (stories|now|posts)|latest (news|stories|posts)|top stories|"
    r"editor'?s picks|what to read next|keep reading)\W*$", re.I)
FOOTER = re.compile(r"^\W*(©|copyright\b|all rights reserved|subscribe to (our|the)\b|sign up for (our|the)\b|"
                    r"share this (article|story|post)|follow us on)", re.I)
HEADING = re.compile(r"^\s*(#{1,6}\s+\S|\*\*[^*]{2,80}\*\*\s*$|__[^_]{2,80}__\s*$)")
GENERIC_HOST_LABELS = {"news", "www", "edition", "amp", "mobile", "beta", "blog", "blogs", "press", "media"}
PROFILE_HOSTS = {
    "github.com", "gitlab.com", "huggingface.co", "medium.com", "substack.com", "linktr.ee", "patreon.com",
    "vimeo.com", "soundcloud.com", "open.spotify.com", "apps.apple.com", "discord.gg", "discord.com",
}


def registrable_label(host: str) -> str:
    """The organisation part of a host: "halvern" for port.halvern.example, "bbc" for bbc.co.uk."""
    labels = [label for label in host.lower().split(".") if label]
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in {"co", "com", "org", "net", "gov", "ac", "edu"}:
        return labels[-3]
    return labels[-2] if len(labels) >= 2 else (labels[0] if labels else "")


def own_profile(citing_url, url: str) -> bool:
    """A link from an organisation to its own profile on a platform (github.com/openai from openai.com)."""
    label = registrable_label(host_of(citing_url))
    first = urlsplit(url).path.strip("/").split("/")[0].lstrip("@").lower()
    return bool(label) and label not in GENERIC_HOST_LABELS and host_of(url) in PROFILE_HOSTS and first == label


def article_lines(text: str):
    """Lines of the article body without "related stories" sections or the page footer."""
    skipping = False
    for line in text.splitlines():
        stripped = line.strip()
        bare = re.sub(r"[#*_]", "", stripped).strip()
        if FOOTER.match(bare):
            return
        is_heading = bool(HEADING.match(stripped)) or (0 < len(bare) <= 40 and bool(SKIP_SECTION.match(bare)))
        if is_heading:
            skipping = bool(SKIP_SECTION.match(bare))
            if skipping:
                continue
        elif skipping and "](" not in stripped and len(re.findall(r"[A-Za-z]{2,}", stripped)) >= 25:
            skipping = False  # a long prose paragraph means the article body resumed
        if not skipping:
            yield line


LIST_LINK = re.compile(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s+(?:\*\*|__|\*|_)?\[")


def link_list_lines(lines: list[str]) -> set[int]:
    """Indexes of lines in runs of three or more list items that each open with a link.

    Such runs are usually lists of other stories ("8 outages you should know about"),
    not citations; blank lines between the items do not break a run.
    """
    listed: set[int] = set()
    run: list[int] = []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        if LIST_LINK.match(line):
            run.append(index)
            continue
        if len(run) >= 3:
            listed.update(run)
        run = []
    if len(run) >= 3:
        listed.update(run)
    return listed


def body_links(text: str, keep=None) -> list[tuple[str, str]]:
    """Return (url, line) for hyperlinks embedded in prose, not navigation menus or related-story lists.

    Lines inside a link list count only when ``keep(line)`` says so, which the
    caller uses to keep a list of sources that are about the claim.
    """
    found = []
    lines = list(article_lines(text))
    listed = link_list_lines(lines)
    for index, line in enumerate(lines):
        if index in listed and not (keep and keep(line)):
            continue
        if "](" not in line or not _prose_line(line):
            continue
        for match in MARKDOWN_LINK.finditer(line):
            embedded = match.start() > 0 and line[match.start() - 1] == "!"
            if embedded or match.group(1).startswith("!") or ASSET_PATH.search(urlsplit(match.group(2)).path):
                continue
            found.append((match.group(2), line.strip()[:2000]))
    return found


def _alias_pattern(alias: str) -> re.Pattern:
    if alias.isupper():
        return re.compile(rf"(?<![A-Za-z]){re.escape(alias)}(?![A-Za-z])")
    return re.compile(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", re.I)


ALIAS_PATTERNS = {domain: (name, [_alias_pattern(a) for a in aliases]) for domain, (name, aliases) in OUTLETS.items()}


def outlet_credits(source: Source) -> list[tuple[str, str]]:
    """Return (outlet domain, exact quote) for outlets credited in the source text."""
    own = outlet_for(host_of(source.url))
    credits: dict[str, str] = {}
    for match in WIRE_DATELINE.finditer(source.text[:4000]):
        domain = WIRE_DOMAINS[match[1]]
        if domain != own and domain not in credits:
            line_start = source.text.rfind("\n", 0, match.start()) + 1
            line_end = source.text.find("\n", match.end())
            line = source.text[line_start: line_end if line_end != -1 else None].strip()
            credits[domain] = line[:400] or match.group(0)
    for _, sentence in _sentences(source.text):
        if not ATTRIBUTION.search(sentence):
            continue
        for domain, (_, patterns) in ALIAS_PATTERNS.items():
            if domain == own or domain in credits:
                continue
            if any(pattern.search(sentence) for pattern in patterns):
                credits[domain] = sentence[:2000]
    return list(credits.items())


def _tokens(text: str):
    """Tokenize prose lines into (normalized, start, end, line_no) tuples."""
    tokens = []
    offset = 0
    for line_no, line in enumerate(text[:30000].split("\n")):
        if _prose_line(line) and "](" not in line and not line.lstrip().startswith(("!", "|")):
            for match in re.finditer(r"\S+", line):
                norm = re.sub(r"[^\w]", "", match.group(0).lower())
                if norm:
                    tokens.append((norm, offset + match.start(), offset + match.end(), line_no))
        offset += len(line) + 1
    return tokens


def shared_passage(earlier: Source, later: Source) -> tuple[int, str, str] | None:
    """Longest verbatim run of words present in both articles' prose."""
    left, right = _tokens(earlier.text), _tokens(later.text)
    if len(left) < SHINGLE or len(right) < SHINGLE:
        return None
    index: dict[tuple, list[int]] = {}
    for i in range(len(left) - SHINGLE + 1):
        index.setdefault(tuple(t[0] for t in left[i:i + SHINGLE]), []).append(i)
    best = (0, 0, 0)
    j = 0
    while j <= len(right) - SHINGLE:
        hits = index.get(tuple(t[0] for t in right[j:j + SHINGLE]))
        if not hits:
            j += 1
            continue
        longest = (0, 0)
        for i in hits[:20]:
            k = SHINGLE
            while (i + k < len(left) and j + k < len(right) and left[i + k][0] == right[j + k][0]
                   and left[i + k][3] == left[i][3] and right[j + k][3] == right[j][3]):
                k += 1
            if left[i + k - 1][3] != left[i][3] or right[j + k - 1][3] != right[j][3]:
                continue
            if k > longest[0]:
                longest = (k, i)
        if longest[0] > best[0]:
            best = (longest[0], longest[1], j)
        j += max(1, longest[0])
    length, i, j = best
    if length < MIN_SHARED_WORDS:
        return None
    span = min(length, 60)
    quote_left = earlier.text[left[i][1]:left[i + span - 1][2]]
    quote_right = later.text[right[j][1]:right[j + span - 1][2]]
    return length, quote_left[:2000], quote_right[:2000]


def _ordered(a: Source, b: Source) -> tuple[Source, Source, bool]:
    if a.published_at and b.published_at:
        return (a, b, True) if a.published_at <= b.published_at else (b, a, True)
    return a, b, False


def _claim_terms(value: str) -> set[str]:
    from .engine import claim_terms
    return claim_terms(value)


def detect_connections(claim: str, sources: list[Source]) -> tuple[list[Connection], list[Upstream]]:
    by_url = {canonical(s.url): s for s in sources}
    by_outlet: dict[str, Source] = {}
    for s in sorted(sources, key=lambda s: (s.published_at is None, s.published_at or datetime.max.replace(tzinfo=UTC))):
        domain = outlet_for(host_of(s.url))
        if domain:
            by_outlet.setdefault(domain, s)
    anchors = _claim_terms(claim)
    connections: list[Connection] = []
    upstream_refs: dict[str, dict] = {}
    seen: set[tuple[str, str, str]] = set()

    def add(conn: Connection):
        key = (conn.source, conn.target, conn.kind.value)
        if key not in seen and conn.source != conn.target:
            seen.add(key)
            connections.append(conn)

    def upstream(key: str, name: str, domain: str | None, url: str | None, kind: str):
        ref = upstream_refs.setdefault(key, {"name": name, "domain": domain, "url": url, "kind": kind, "cites": {}})
        if url and not ref["url"]:
            ref["url"] = url
        return ref

    for citing in sources:
        own_host = host_of(citing.url)
        for domain, quote in outlet_credits(citing):
            credited = by_outlet.get(domain)
            if credited and credited.id != citing.id:
                add(Connection(source=credited.id, target=citing.id, kind=ConnectionKind.credits_outlet,
                               strength=0.8, detail=f"Credits {OUTLETS[domain][0]} as a source.",
                               evidence=[Evidence(source_id=citing.id, quote=quote)]))
            elif not credited:
                ref = upstream(f"outlet:{domain}", OUTLETS[domain][0], domain, None, "outlet")
                ref["cites"].setdefault(citing.id, (quote, ConnectionKind.credits_outlet))
        def about_claim(line: str) -> bool:
            return bool(ATTRIBUTION.search(line)) or len(anchors & _claim_terms(line)) >= min(2, len(anchors) or 2)

        for url, line in body_links(citing.text, keep=about_claim):
            host = host_of(url)
            if not host or host == own_host or _low_value(host) or own_profile(citing.url, url):
                continue
            target = by_url.get(canonical(url))
            if target and target.id != citing.id:
                add(Connection(source=target.id, target=citing.id, kind=ConnectionKind.cites_link,
                               strength=0.9, detail=f"Links to {publisher_name(target.url)} in its body text.",
                               evidence=[Evidence(source_id=citing.id, quote=line)]))
                continue
            relevant = bool(ATTRIBUTION.search(line)) or len(anchors & _claim_terms(line)) >= min(2, len(anchors) or 2)
            domain = outlet_for(host)
            key = f"outlet:{domain}" if domain else f"url:{canonical(url)}"
            if domain:
                ref = upstream(key, OUTLETS[domain][0], domain, url, "outlet")
            else:
                kind = "document" if host.endswith(".gov") or (_claim_terms(host) & anchors) else "link"
                path = urlsplit(url).path.rstrip("/")
                label = host + (f"/…/{path.rsplit('/', 1)[-1][:28]}" if path.count("/") > 1 else path[:30])
                ref = upstream(key, label, host, url, kind)
            ref.setdefault("relevant", set())
            ref.setdefault("pages", {}).setdefault(citing.id, canonical(url))
            if relevant:
                ref["relevant"].add(citing.id)
            ref["cites"].setdefault(citing.id, (line, ConnectionKind.cites_link))

    # Keep upstreams credited by name or linked by two or more retrieved sources.
    # Related-story links are common in article bodies, so a single link counts
    # only when it points at a primary document from a claim-relevant line.
    # Links to two different pages of one outlet ("related story" links) count only
    # when both linking lines are about the claim.
    kept = []
    for key, ref in upstream_refs.items():
        cites = ref["cites"]
        credited = any(kind == ConnectionKind.credits_outlet for _, kind in cites.values())
        shared = len(cites) >= 2
        if shared and key.startswith("outlet:") and not credited:
            pages = set(ref.get("pages", {}).values())
            shared = len(pages) == 1 or len(ref.get("relevant", set())) >= 2
        if shared or credited or (ref["kind"] == "document" and ref.get("relevant")):
            kept.append((key, ref))
    kept.sort(key=lambda item: (-len(item[1]["cites"]), item[1]["kind"] != "document", item[1]["name"]))
    upstreams: list[Upstream] = []
    for index, (_key, ref) in enumerate(kept[:6], start=1):
        uid = f"u{index}"
        upstreams.append(Upstream(id=uid, name=ref["name"][:100], domain=ref["domain"], url=ref["url"],
                                  kind=ref["kind"], cited_by=sorted(ref["cites"])))
        for citing_id, (quote, kind) in ref["cites"].items():
            verb = "Credits" if kind == ConnectionKind.credits_outlet else "Links to"
            add(Connection(source=uid, target=citing_id, kind=kind,
                           strength=0.8 if kind == ConnectionKind.credits_outlet else 0.6,
                           detail=f"{verb} {ref['name']}, which was not retrieved.",
                           evidence=[Evidence(source_id=citing_id, quote=quote)]))

    for a_index, a in enumerate(sources):
        for b in sources[a_index + 1:]:
            if host_of(a.url) == host_of(b.url):
                continue  # same-site pages share navigation and boilerplate
            found = shared_passage(*_ordered(a, b)[:2])
            if not found:
                continue
            earlier, later, directed = _ordered(a, b)
            words, quote_e, quote_l = found
            add(Connection(source=earlier.id, target=later.id, kind=ConnectionKind.shared_passage,
                           strength=round(min(1.0, words / 40), 2), directed=directed, shared_words=words,
                           detail=f"Both contain the same {words}-word passage verbatim.",
                           evidence=[Evidence(source_id=earlier.id, quote=quote_e),
                                     Evidence(source_id=later.id, quote=quote_l)]))
    return connections, upstreams


def _stem(term: str) -> str:
    """Crude prefix stem so acquiring/acquisition and announced/announcement meet."""
    return term if term.isdigit() or len(term) < 6 else term[:5]


def lexical_stance(claim: str, source: Source) -> tuple[str, str | None]:
    """Word-overlap fallback: the best two-sentence window's share of claim terms."""
    anchors = {_stem(t) for t in _claim_terms(claim)}
    if not anchors:
        return "addresses", None
    sentences = [s for _, s in _sentences(source.text[:30000])]
    best, quote = 0.0, None
    for i, sentence in enumerate(sentences):
        window = " ".join(sentences[i:i + 2])
        cover = len(anchors & {_stem(t) for t in _claim_terms(window)}) / len(anchors)
        if cover > best:
            best, quote = cover, sentence
    if best >= 0.75:
        return "addresses", (quote or "")[:2000] or None
    return ("related" if best >= 0.4 else "unrelated"), None


def _normalized(text: str) -> str:
    return " ".join(text.replace("*", "").replace("_", "").split()).lower()


def settle_stance(stance: str, quote: str | None, text: str) -> tuple[str, str | None]:
    """Keep "addresses" only when it comes with a sentence that is really in the article."""
    if stance != "addresses":
        return stance, None
    quote = (quote or "").strip()
    if quote and quote in text:
        return "addresses", quote[:2000]
    if quote and _normalized(quote) in _normalized(text):
        return "addresses", None  # the text is there, but not byte-for-byte
    return "related", None


CLAIM_POSITIONS = ("supports", "disputes", "neutral")
MARKDOWN_IMAGE_OR_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")


def stance_parts(result) -> tuple[str | None, str | None, str | None]:
    """(stance, quote, position) from a claim check; providers without positions return (stance, quote)."""
    if not result:
        return None, None, None
    stance, quote, *rest = result
    position = rest[0] if rest and rest[0] in CLAIM_POSITIONS and stance == "addresses" else None
    if position == "disputes" and _sentence_words(quote) < 6:
        position = "neutral"  # a dispute is stated in a sentence, never in a score line or a caption
    return stance, quote, position


def reread_position(provider, claim: str, title: str, quote: str, period: str | None = None,
                    published_at=None) -> str | None:
    """One quoted sentence judged on its own; None when the check fails or gives no position."""
    import inspect
    try:
        dated = "published_at" in inspect.signature(provider.sentence_position).parameters
    except (TypeError, ValueError):
        dated = False
    try:
        position = (provider.sentence_position(claim, title, quote, period, published_at=published_at) if dated
                    else provider.sentence_position(claim, title, quote, period))
    except Exception:  # a failed check keeps the claim check's reading
        return None
    if position == "disputes" and (_sentence_words(quote) < 6 or vague_dispute(claim, quote)):
        position = "neutral"
    return position if position in CLAIM_POSITIONS else None


def vague_dispute(claim: str, sentence: str | None) -> bool:
    """A dispute that states no outcome and names fewer than three of the claim's terms could be about anything.

    "There is no Apple-Netflix deal" (about the Apple TV app) names only the two companies, so it does not
    dispute a claimed purchase; "Apple said it has not agreed to buy Netflix" names the purchase, and a
    different winner ("the tournament was won by Spain") states an outcome. A model reading the sentence alone
    took the first as a dispute however the rule was worded, so the rule is applied here.
    """
    from .engine import claim_terms, text_terms
    if not sentence or OUTCOME_CUE.search(sentence):
        return False
    terms = {_stem(term) for term in claim_terms(claim)}
    named = {_stem(term) for term in text_terms(sentence) | text_terms(sentence.replace("-", " "))}
    return len(terms & named) < min(3, len(terms))


def needs_reread(position: str | None, quote: str | None) -> bool:
    """A reading that reports or disputes the claim from a sentence that states no outcome is read again."""
    return position in ("supports", "disputes") and bool(quote) and not OUTCOME_CUE.search(quote)


# Words that name the kind of event, its date or its outcome rather than who took part. A result line for
# another match ("Match tied (Sri Lanka A won the Super Over)") shares these with a claim, not its names.
GENERIC_CLAIM_TERMS = frozenset(
    "match matches game games cricket football soccer tennis final finals semi semifinal quarterfinal round series "
    "tournament season team side jan feb mar apr may jun jul aug sep sept oct nov dec january february march april "
    "june july august september october november december".split())


def outcome_sentence(claim: str, text: str, anchors_needed: int, distinct_needed: int | None = None) -> str | None:
    """The page's sentence that states an outcome naming the most claim terms, if one names enough.

    With ``distinct_needed``, a sentence also qualifies by naming that many distinctive claim terms
    (names rather than dates, event words or outcome words), such as both teams of a match.
    """
    from .engine import claim_terms, text_terms
    from .statements import sentences
    terms = claim_terms(claim)
    anchors = {_stem(term) for term in terms}
    distinctive = {_stem(term) for term in terms if not term.isdigit() and term not in GENERIC_CLAIM_TERMS
                   and not OUTCOME_CUE.fullmatch(term)}
    best, best_score = None, (0, 0)
    text = text[:50000]
    for start, sentence in sentences(text):
        quote = sentence.strip()
        if (len(quote) > 400 or not OUTCOME_CUE.search(quote) or quote.rstrip('"”').endswith("…")
                or menu_line(line_at(text, start))):
            continue  # a title echo cut off mid-sentence ("…to Sri Lanka A in t…") or a contents entry never is
        stems = {_stem(term) for term in text_terms(quote)}
        count, names = len(anchors & stems), len(distinctive & stems)
        enough = count >= min(anchors_needed, len(anchors)) or (
            distinct_needed is not None and names >= min(distinct_needed, len(distinctive) or distinct_needed))
        if enough and (names, count) > best_score:
            best, best_score = quote, (names, count)
    return best


def _accepts_period(provider) -> bool:
    import inspect
    try:
        return "period" in inspect.signature(provider.claim_stance).parameters
    except (TypeError, ValueError):
        return False


def check_claim(provider, claim: str, article, period: str | None = None) -> tuple[str | None, str | None, str | None]:
    """The claim check for one page, settled: (stance, quote, position).

    The model reads the page, and its reading is settled where it is most often wrong. An
    "addresses" answer needs a sentence really in the page. A report or dispute drawn from a
    sentence that states no outcome is read again on its own. For a claim about an outcome
    ("lost", "won", "beat"), a page that never states an outcome naming the claim's terms is
    about the topic, not the claim (a preview, a live score); and a page read as off the claim
    whose outcome sentence names the claim's participants gets a second look, kept when that
    sentence, read on its own with the page's title and date, reports or disputes the claimed
    event. Runs, the migration and the evaluation all judge pages here, so what is measured is
    what runs do.
    """
    options = {"period": period} if period and _accepts_period(provider) else {}
    stance, quote, position = stance_parts(provider.claim_stance(claim, article, **options))
    stance, quote = settle_stance(stance, quote, article.text)
    position = position if stance == "addresses" else None
    rereads = hasattr(provider, "sentence_position")
    # A dispute turns the answer into "disputes the claim", so it is always confirmed: a sentence about another
    # match or occasion ("New Zealand beat India") must not dispute a claim about India and Sri Lanka.
    if rereads and (needs_reread(position, quote) or position == "disputes"):
        position = reread_position(provider, claim, article.title, quote, period, article.published_at) or position
    if position == "disputes" and vague_dispute(claim, quote):
        position = "neutral"  # also when the re-read could not be made
    if not OUTCOME_CUE.search(claim):
        return stance, quote, position
    if stance == "addresses" and position in (None, "neutral") and not outcome_sentence(claim, article.text, 2):
        return "related", None, None
    if stance in ("related", "unrelated") and rereads:
        # The sentence must name two of the claim's distinctive terms (both teams of a match) or three terms in
        # all: a result line for another match ("Match tied (Sri Lanka A won the Super Over)") names fewer. It is
        # then read on its own with the page's title and date, which tell an earlier round or another match apart.
        candidate = outcome_sentence(claim, article.text, 3, distinct_needed=2)
        read = (reread_position(provider, claim, article.title, candidate, period, article.published_at)
                if candidate else None)
        if read in ("supports", "disputes"):
            return "addresses", candidate, read
    return stance, quote, position


def verify_positions(claim: str, sources: list[Source], provider=None,
                     period: str | None = None) -> tuple[list[str], list[str]]:
    """When some sources report the claim and others dispute it, read each quoted sentence again on its own.

    A conflict changes the answer, so each side must rest on a sentence that really states it.
    (A reading drawn from a sentence that states no outcome is already read again in check_claim.)
    The page's date is not kept on a source's quote, so the re-read here judges by title.
    Returns the ids of the sources read again and of those whose position changed.
    """
    from concurrent.futures import ThreadPoolExecutor
    todo = [s for s in sources if s.claim_position in ("supports", "disputes") and s.claim_quote]
    if (provider is None or not hasattr(provider, "sentence_position")
            or {s.claim_position for s in todo} != {"supports", "disputes"}):
        return [], []
    with ThreadPoolExecutor(max_workers=min(4, len(todo))) as pool:
        results = list(pool.map(
            lambda source: (source, reread_position(provider, claim, source.title, source.claim_quote, period)), todo))
    changed = []
    for source, position in results:
        if position and position != source.claim_position:
            source.claim_position = position
            changed.append(source.id)
    return [source.id for source in todo], changed


def _sentence_words(text: str | None) -> int:
    """Words of two or more letters, reading links and images as their text."""
    return len(re.findall(r"[A-Za-z]{2,}", MARKDOWN_IMAGE_OR_LINK.sub(r"\1", text or "")))


def assess_stances(claim: str, sources: list[Source], provider=None, skip_assessed: bool = False,
                   period: str | None = None) -> dict[str, int]:
    """Mark each source as addressing the claim, only its topic, or neither.

    The model reads each article (in parallel); an "addresses" answer must come
    with a sentence found in the article, otherwise it is downgraded to
    "related". Without a model, the lexical fallback is used. With
    ``skip_assessed``, sources the model already read keep their result.
    """
    from concurrent.futures import ThreadPoolExecutor
    # A source the model already read is read again only to learn whether it reports or disputes the claim.
    positions = getattr(provider, "reports_position", False)
    todo = [s for s in sources if not (skip_assessed and s.stance_basis == "model" and not (
        positions and s.claim_stance == "addresses" and s.claim_position is None))]
    for source in todo:
        if source.stance_basis != "model":
            source.claim_stance, source.claim_quote = lexical_stance(claim, source)
            source.stance_basis, source.claim_position = "lexical", None
    if todo and provider is not None and hasattr(provider, "claim_stance") \
            and getattr(provider, "classification_available", True):
        def check(source):
            try:
                return source, check_claim(provider, claim, source, period)
            except Exception:  # one failed check must not sink the report
                return source, None

        with ThreadPoolExecutor(max_workers=min(4, len(todo))) as pool:
            results = list(pool.map(check, todo))
        for source, result in results:
            if result is None:
                continue
            stance, quote, position = result
            source.claim_stance, source.claim_quote, source.stance_basis = stance, quote, "model"
            source.claim_position = position if stance == "addresses" else None
    counts = {"addresses": 0, "related": 0, "unrelated": 0}
    for source in sources:
        counts[source.claim_stance or "addresses"] += 1
    return counts


def build_trails(sources: list[Source], edges: list[Edge], connections: list[Connection],
                 upstreams: list[Upstream]) -> list[EvidenceTrail]:
    """Group sources that observably share an account.

    Dependency edges and connection signals join sources (including two sources
    that credit the same unretrieved upstream). Independence, contradiction,
    update, and unclear edges never join anything.
    """
    ids = [s.id for s in sources] + [u.id for u in upstreams]
    parent = {i: i for i in ids}

    def root(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def join(a, b):
        if a in parent and b in parent:
            parent[root(b)] = root(a)

    for edge in edges:
        if edge.relation == Relation.dependent:
            join(edge.source, edge.target)
    for conn in connections:
        join(conn.source, conn.target)

    groups: dict[str, list[str]] = {}
    for i in ids:
        groups.setdefault(root(i), []).append(i)
    by_id = {s.id: s for s in sources}
    upstream_by_id = {u.id: u for u in upstreams}
    order = {s.id: n for n, s in enumerate(sources)}

    def date_key(sid):
        s = by_id[sid]
        return (s.published_at is None, s.published_at.timestamp() if s.published_at else 0,
                s.source_kind != SourceKind.primary, order[sid])

    trails = []
    for members in groups.values():
        source_ids = sorted((m for m in members if m in by_id), key=date_key)
        upstream_ids = [m for m in members if m in upstream_by_id]
        if not source_ids:
            continue
        member_set = set(members)
        count = sum(c.source in member_set and c.target in member_set for c in connections)
        count += sum(e.relation == Relation.dependent and e.source in member_set for e in edges)
        # The anchor is a root of the trail: nothing inside the trail points into it.
        # Prefer a retrieved primary source, then whatever the most members reuse,
        # then the earliest dated member.
        def self_reference(connection: Connection) -> bool:
            upstream_node, citing = upstream_by_id.get(connection.source), by_id.get(connection.target)
            if not upstream_node or not citing:
                return False
            label = registrable_label(host_of(citing.url))
            first = urlsplit(upstream_node.url or "").path.strip("/").split("/")[0].lstrip("@").lower()
            return bool(label) and label not in GENERIC_HOST_LABELS and (
                registrable_label(upstream_node.domain or host_of(upstream_node.url)) == label or first == label)

        directed = [(c.source, c.target) for c in connections
                    if c.directed and c.source in member_set and not self_reference(c)]
        directed += [(e.source, e.target) for e in edges
                     if e.relation == Relation.dependent and e.source in member_set]
        incoming = {target for _, target in directed}
        outgoing = {m: sum(src == m for src, _ in directed) for m in members}
        roots = [m for m in members if m not in incoming] or members
        rank = {sid: n for n, sid in enumerate(source_ids)}

        def anchor_key(m, outgoing=outgoing, rank=rank):
            source = by_id.get(m)
            return (source is not None and source.source_kind == SourceKind.primary,
                    outgoing[m], source is not None, -rank.get(m, len(rank)))

        anchor = max(roots, key=anchor_key)
        name = publisher_name(by_id[anchor].url) if anchor in by_id else upstream_by_id[anchor].name
        trails.append(EvidenceTrail(id="", name=name, source_ids=source_ids, upstream_ids=upstream_ids,
                                    anchor_id=anchor, connection_count=count))
    trails.sort(key=lambda t: (-len(t.source_ids), date_key(t.source_ids[0])))
    for n, trail in enumerate(trails, start=1):
        trail.id = f"trail-{n}"
    return trails


def _date(value: datetime) -> str:
    return f"{value:%b} {value.day}, {value.year}"


def _dated(source: Source) -> str:
    return f" ({_date(source.published_at)})" if source.published_at else ""


def _pair_names(a: Source, b: Source) -> tuple[str, str]:
    """Publisher names for two sources, told apart by date or title when they share a publisher."""
    name_a, name_b = publisher_name(a.url), publisher_name(b.url)
    if name_a != name_b:
        return name_a, name_b
    if a.published_at and b.published_at and _date(a.published_at) != _date(b.published_at):
        return name_a + _dated(a), name_b + _dated(b)

    def titled(source: Source, name: str) -> str:
        words = source.title.split()
        return f"{name} (“{' '.join(words[:6])}{'…' if len(words) > 6 else ''}”)"
    return titled(a, name_a), titled(b, name_b)


def earliest_on_claim(sources: list[Source]) -> str | None:
    """Earliest dated source among those about the claim; off-topic articles never count.

    Internet Archive captures never decide this. A capture shows that a URL existed,
    not that it carried the claim then: pages such as encyclopaedia entries and live
    blogs are edited after they are first captured.
    """
    dated = [s for s in sources if s.published_at and s.claim_stance not in ("related", "unrelated")]
    return min(dated, key=lambda s: s.published_at).id if dated else None


def pair_observations(earlier: Source, later: Source) -> list[str]:
    """Facts found by code about one pair, offered to the classifier as hints."""
    notes = []
    if canonical(earlier.url) in {canonical(link) for link in later.links} | {canonical(u) for u, _ in body_links(later.text)}:
        notes.append("The later article links to the earlier article's URL.")
    if canonical(later.url) in {canonical(link) for link in earlier.links}:
        notes.append("The earlier article links to the later article's URL.")
    own = outlet_for(host_of(earlier.url))
    if own and own in {domain for domain, _ in outlet_credits(later)}:
        notes.append(f"The later article credits {OUTLETS[own][0]} by name.")
    found = shared_passage(*_ordered(earlier, later)[:2])
    if found:
        notes.append(f"Both articles contain the same {found[0]}-word passage.")
    return notes


# Why results were left out, as (one, several).
LEFT_OUT_WORDS = {
    "earlier_occasion": ("described an earlier occasion", "described an earlier occasion"),
    "different_story": ("covered the topic but another story", "covered the topic but another story"),
    "off_topic": ("was not about the claim", "were not about the claim"),
    "not_an_article": ("was a listing, profile or stats page", "were listing, profile or stats pages"),
    "unreadable": ("could not be read", "could not be read"),
}


def _left_out_summary(discarded: list[DiscardedSource], period: str | None) -> str:
    counts: dict[str, int] = {}
    for item in discarded:
        key = item.category or "off_topic"
        counts[key] = counts.get(key, 0) + 1
    parts = []
    for key, (one, several) in LEFT_OUT_WORDS.items():
        if counts.get(key):
            text = f"{counts[key]} {one if counts[key] == 1 else several}"
            if key == "earlier_occasion" and period:
                text += f" than {period}"
            parts.append(text)
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else ""


def _position_point(sources: list[Source]) -> BriefPoint | None:
    """How many sources about the claim report it, dispute it, or only mention it, as the model read them."""
    supporting = [s for s in sources if s.claim_position == "supports"]
    disputing = [s for s in sources if s.claim_position == "disputes"]
    mentioning = [s for s in sources if s.claim_position == "neutral"]

    def count(group: list[Source], one: str, several: str) -> str:
        return f"{len(group)} source{'' if len(group) == 1 else 's'} {one if len(group) == 1 else several}"

    if supporting and disputing:
        text = (f"{count(supporting, 'reports', 'report')} the claim and {count(disputing, 'disputes', 'dispute')} "
                "it. Read both sides before relying on it.")
        tone, ids = "alert", [s.id for s in disputing + supporting]
    elif disputing:
        text = f"{count(disputing, 'disputes', 'dispute')} the claim, and none reports it as stated."
        tone, ids = "alert", [s.id for s in disputing]
    elif supporting:
        text = f"{count(supporting, 'reports', 'report')} the claim; none disputes it."
        tone, ids = "info", [s.id for s in supporting]
    elif mentioning:
        text, tone, ids = "", "info", [s.id for s in mentioning]
    else:
        return None
    if mentioning:
        text = (text + " " if text else "") + f"{count(mentioning, 'mentions', 'mention')} it without confirming it."
    return BriefPoint(tone=tone, source_ids=ids, text=text)


def build_brief(claim: str, sources: list[Source], edges: list[Edge], connections: list[Connection],
                upstreams: list[Upstream], trails: list[EvidenceTrail], warnings: list[str],
                differences: list[ClaimDifference] | None = None,
                statements: list[ClaimStatement] | None = None,
                discarded: list[DiscardedSource] | None = None, period: str | None = None) -> ReportBrief:
    """Write a short, grounded summary of what the graph shows. No truth verdict.

    Only sources that address the claim itself count. Articles that merely share
    names or topic words stay on the map (greyed) but never form the headline.
    """
    points: list[BriefPoint] = []
    discarded = discarded or []
    if not sources:
        if discarded:
            summary = _left_out_summary(discarded, period)
            return ReportBrief(
                headline=f"None of the {len(discarded)} results ClaimGraph read reports this claim",
                lede=(f"Of the results left out, {summary}. Nothing here supports the claim; it may be false, too new, "
                      "or worded differently from how it was reported."),
                article_count=0, trail_count=0, off_claim_count=len(discarded), claim_found=False,
                points=[BriefPoint(tone="info", source_ids=[],
                                   text="If you expected coverage, add the outlet that reported it, a link to it as a "
                                        "seed URL, or a more exact date.")])
        failure = next((warning for warning in warnings if warning.startswith(("Tavily", "BullsAI"))), None)
        if failure:
            # The claim's wording is not the problem when a provider refused the run.
            return ReportBrief(headline="A provider failed, so nothing could be read",
                               lede=f"{failure} Run the claim again when the provider is available.",
                               article_count=0, trail_count=0)
        return ReportBrief(headline="No relevant sources were retained",
                           lede="Try naming the actor, event and date, or add an official URL as a seed.",
                           article_count=0, trail_count=0)
    off = [s for s in sources if s.claim_stance in ("related", "unrelated")]
    if len(off) == len(sources):
        total = len(sources)
        examples = "; ".join(f"“{s.title[:70]}”" for s in off[:2])
        points.append(BriefPoint(tone="muted", source_ids=[s.id for s in off],
            text=f"They share words with the claim but cover other stories, for example {examples}."))
        if connections:
            points.append(BriefPoint(tone="info", source_ids=[],
                text="Lines on the map connect these articles to each other. They are not evidence for the claim."))
        points.append(BriefPoint(tone="info", source_ids=[],
            text="If you expected coverage, add the date, the outlet that reported it, or a link to it as a seed URL."))
        if any(w.startswith("BullsAI ") for w in warnings):
            points.append(BriefPoint(tone="alert", source_ids=[],
                text="The language model was unavailable, so this was judged by word overlap only."))
        return ReportBrief(
            headline=f"None of the {total} articles found reports this claim",
            lede=("ClaimGraph read every retrieved article and none states, confirms or disputes it. "
                  "Nothing here supports the claim; it may be false, too new, or worded differently from how it was reported."),
            article_count=0, trail_count=0, off_claim_count=total, claim_found=False,
            upstream_count=len(upstreams), signal_count=len(connections), points=points)

    # From here on, only sources about the claim shape the summary.
    on_ids = {s.id for s in sources if s not in off}
    sources = [s for s in sources if s.id in on_ids]
    edges = [e for e in edges if e.source in on_ids and e.target in on_ids]
    connections = [c for c in connections if c.target in on_ids and (c.source in on_ids or c.source.startswith("u"))]
    upstreams = [u.model_copy(update={"cited_by": [i for i in u.cited_by if i in on_ids]}) for u in upstreams]
    upstreams = [u for u in upstreams if u.cited_by]
    kept_upstreams = {u.id for u in upstreams}
    trails = [t.model_copy(update={"source_ids": [i for i in t.source_ids if i in on_ids],
                                   "upstream_ids": [u for u in t.upstream_ids if u in kept_upstreams]})
              for t in trails]
    trails = [t for t in trails if t.source_ids]
    n = len(sources)
    by_id = {s.id: s for s in sources}
    connected = [t for t in trails if len(t.source_ids) > 1 or t.upstream_ids]
    connected_ids = {sid for t in connected for sid in t.source_ids}
    differences = [d for d in (differences or []) if d.source in on_ids and d.target in on_ids]
    verified = [e for e in edges if e.relation != Relation.unclear]
    # A classified relationship or a figure difference links two accounts even when
    # neither reuses the other, so those sources are not "unconnected".
    linked_ids = {i for e in verified for i in (e.source, e.target)}
    linked_ids |= {i for d in differences for i in (d.source, d.target)}
    isolated = [s for s in sources if s.id not in connected_ids and s.id not in linked_ids]
    trail_count = len(trails)

    if n == 1:
        headline = "Only one article addresses this claim" if off else "Only one relevant source was retained"
    elif trail_count < n:
        headline = f"{n} articles trace back to {trail_count} evidence trail{'s' if trail_count != 1 else ''}"
    else:
        headline = f"{n} articles, no shared evidence trail observed"

    if trail_count < n:
        biggest = trails[0]
        lede = (f"{len(biggest.source_ids)} of {n} sources sit on one trail anchored by {biggest.name}. "
                "Repeated reporting along one trail is one account told several times, not separate confirmation.")
    elif n > 1 and (verified or differences):
        parts = []
        if verified:
            parts.append(f"{len(verified)} classified relationship{'s' if len(verified) != 1 else ''}")
        if differences:
            parts.append(f"{len(differences)} difference{'s' if len(differences) != 1 else ''} in stated figures")
        lede = ("None of the retrieved articles cite, credit or copy each other in the text we could read, "
                f"but {' and '.join(parts)} {'connects' if len(verified) + len(differences) == 1 else 'connect'} what they report. "
                "Those links compare the accounts; they do not show a shared origin.")
    elif n > 1:
        lede = ("None of the retrieved articles cite, credit or copy each other in the text we could read. "
                "That does not make them independent; it means the trail is not visible in this evidence.")
    else:
        lede = "At least two sources are needed to say anything about how a claim spread."

    position_point = _position_point(sources)
    if position_point:
        points.append(position_point)

    anchors = {t.anchor_id for t in trails}
    for upstream in sorted(upstreams, key=lambda u: -len(u.cited_by))[:2]:
        k = len(upstream.cited_by)
        if k >= 2 and upstream.id in anchors:
            points.append(BriefPoint(tone="warn", source_ids=upstream.cited_by,
                text=f"{k} sources credit or link {upstream.name}, which was not itself retrieved. "
                     "It is the likeliest shared origin in this evidence."))
        elif k >= 2:
            points.append(BriefPoint(tone="info", source_ids=upstream.cited_by,
                text=f"{k} sources point to the same {'document' if upstream.kind == 'document' else 'outlet'}, "
                     f"{upstream.name}, which was not retrieved."))
        elif upstream.kind == "document":
            points.append(BriefPoint(tone="good", source_ids=upstream.cited_by,
                text=f"{publisher_name(by_id[upstream.cited_by[0]].url)} points to a primary document at {upstream.name}."))
    passages = sorted((c for c in connections if c.kind == ConnectionKind.shared_passage),
                      key=lambda c: -(c.shared_words or 0))
    if passages:
        top = passages[0]
        points.append(BriefPoint(tone="warn", source_ids=[top.source, top.target],
            text=f"{publisher_name(by_id[top.source].url)} and {publisher_name(by_id[top.target].url)} share a "
                 f"{top.shared_words}-word passage word for word"
                 + (f"; {len(passages) - 1} more pair{'s' if len(passages) > 2 else ''} also overlap." if len(passages) > 1 else ".")))
    credited_pairs = {(c.source, c.target) for c in connections if c.kind != ConnectionKind.shared_passage}
    credited_pairs |= {(e.source, e.target) for e in edges if e.relation == Relation.dependent}
    uncredited = [c for c in passages if c.directed and (c.source, c.target) not in credited_pairs]
    if uncredited:
        c = uncredited[0]
        points.append(BriefPoint(tone="alert", source_ids=[c.source, c.target],
            text=f"{publisher_name(by_id[c.target].url)} repeats {c.shared_words} words from "
                 f"{publisher_name(by_id[c.source].url)} with no visible credit or link to it."))
    direct = [c for c in connections if c.kind in (ConnectionKind.cites_link, ConnectionKind.credits_outlet)
              and c.source in by_id]
    if direct:
        c = direct[0]
        points.append(BriefPoint(tone="info", source_ids=[c.source, c.target],
            text=f"{publisher_name(by_id[c.target].url)} explicitly cites {publisher_name(by_id[c.source].url)}"
                 + (f", plus {len(direct) - 1} other direct citation{'s' if len(direct) > 2 else ''} between retrieved sources." if len(direct) > 1 else ".")))

    dated = [s for s in sources if s.published_at]
    if dated:
        first = min(dated, key=lambda s: s.published_at)
        last = max(dated, key=lambda s: s.published_at)
        basis = {"url": " (date read from its URL)", "text": " (date read from its byline)",
                 "metadata": " (from the page's publish-date tag)"}.get(first.date_basis or "", "")
        span = (last.published_at - first.published_at).days
        text = f"Earliest dated source: {publisher_name(first.url)}, {_date(first.published_at)}{basis}."
        if len(dated) > 1 and span > 0:
            text += f" Coverage spans {span} day{'s' if span != 1 else ''}."
        if len(dated) < n:
            text += f" {n - len(dated)} source{'s have' if n - len(dated) != 1 else ' has'} no date."
        points.append(BriefPoint(tone="info", source_ids=[first.id], text=text))
    else:
        points.append(BriefPoint(tone="muted", source_ids=[],
            text="No retrieved source states a publication date, so the order of reporting is unknown."))

    contradictions = [e for e in verified if e.relation == Relation.contradiction]
    if contradictions:
        e = contradictions[0]
        first_name, second_name = _pair_names(by_id[e.source], by_id[e.target])
        points.append(BriefPoint(tone="alert", source_ids=[e.source, e.target],
            text=f"{first_name} and {second_name} make incompatible statements. Read both before relying on the claim."))
    if differences:
        d = differences[0]
        base_name, other_name = _pair_names(by_id[d.source], by_id[d.target])
        changes = "; ".join(f"{b} where {base_name} gives {a}" for a, b in zip(d.source_figures, d.target_figures, strict=False))
        more = len(differences) - 1
        points.append(BriefPoint(tone="warn", source_ids=sorted({i for x in differences for i in (x.source, x.target)}),
            text=f"{other_name} states {changes}"
                 + (f"; {more} more pair{'s' if more != 1 else ''} also differ" if more else "")
                 + ". A changed figure can be an update or an error, so check which is current."))
    updates = [e for e in verified if e.relation == Relation.update]
    if updates:
        e = updates[0]
        more = len(updates) - 1
        earlier_name, later_name = _pair_names(by_id[e.source], by_id[e.target])
        points.append(BriefPoint(tone="info", source_ids=sorted({i for x in updates for i in (x.source, x.target)}),
            text=f"{later_name} updates the account from {earlier_name}"
                 + (f", and {more} other update{'s revise' if more != 1 else ' revises'} earlier reports" if more else "")
                 + "."))
    stated = sorted((st for st in (statements or []) if st.source_id in by_id and st.states_claim
                     and by_id[st.source_id].published_at),
                    key=lambda st: by_id[st.source_id].published_at)
    if len(stated) >= 2 and stated[0].certainty == "hedged":
        firm = [st for st in stated[1:] if st.certainty == "definite"]
        if firm:
            first_name, firm_name = _pair_names(by_id[stated[0].source_id], by_id[firm[0].source_id])
            points.append(BriefPoint(tone="warn", source_ids=[stated[0].source_id] + [st.source_id for st in firm],
                text=f"The claim hardened as it spread: {first_name} first reported it with “{stated[0].hedge}”, "
                     f"but {firm_name} states it as fact."))
    if stated and stated[0].anonymous and stated[0].attributed_to:
        points.append(BriefPoint(tone="info", source_ids=[stated[0].source_id],
            text=f"The earliest dated account, from {publisher_name(by_id[stated[0].source_id].url)}, credits "
                 f"“{stated[0].attributed_to}”, an unnamed source."))
    independent = [e for e in verified if e.relation == Relation.independent]
    if independent:
        points.append(BriefPoint(tone="good", source_ids=sorted({i for e in independent for i in (e.source, e.target)}),
            text=f"{len(independent)} pair{'s' if len(independent) != 1 else ''} of sources {'shows' if len(independent) == 1 else 'show'} separate primary evidence."))
    if isolated and n > 1 and (trail_count < n or verified or differences):
        names = ", ".join(publisher_name(s.url) for s in isolated[:3])
        points.append(BriefPoint(tone="muted", source_ids=[s.id for s in isolated],
            text=f"Not connected to anything observed: {names}{' and others' if len(isolated) > 3 else ''}. "
                 "These may be independent, but nothing here proves it."))
    tail = []
    left_out = [item for item in discarded if item.category in ("earlier_occasion", "different_story")]
    if left_out:
        noun = f"{len(left_out)} result{'s' if len(left_out) != 1 else ''}"
        kinds = {item.category for item in left_out}
        if len(kinds) == 1:
            kind = kinds.pop()
            words = LEFT_OUT_WORDS[kind][len(left_out) > 1] + (f" than {period}" if kind == "earlier_occasion" and period else "")
            text = f"Left out {noun} that {words}."
        else:
            text = f"Left out {noun} that did not report this claim: {_left_out_summary(left_out, period)}."
        tail.append(BriefPoint(tone="muted", source_ids=[], text=text))
    if any(w.startswith("BullsAI ") for w in warnings):
        tail.append(BriefPoint(tone="alert", source_ids=[],
            text="The language-model classifier was unavailable, so only text-level signals were checked. "
                 "Fix the BullsAI key to classify updates, contradictions and independence."))
    points = points[:7 - len(tail)] + tail
    if off:
        points.append(BriefPoint(tone="muted", source_ids=[s.id for s in off],
            text=(f"{len(off)} other articles mention the topic but not this claim; they are greyed out on the map "
                  "and left out of these counts." if len(off) != 1 else
                  "1 other article mentions the topic but not this claim; it is greyed out on the map and left out "
                  "of these counts.")))
    return ReportBrief(headline=headline, lede=lede, article_count=n, trail_count=trail_count,
                       connected_count=len(connected_ids), upstream_count=len(upstreams),
                       signal_count=len(connections), off_claim_count=len(off), claim_found=True,
                       points=points)


class Analysis(NamedTuple):
    connections: list[Connection]
    upstreams: list[Upstream]
    trails: list[EvidenceTrail]
    brief: ReportBrief
    statements: list[ClaimStatement]
    differences: list[ClaimDifference]


def analyze(claim: str, sources: list[Source], edges: list[Edge], warnings: list[str],
            discarded: list[DiscardedSource] | None = None, period: str | None = None) -> Analysis:
    """Every deterministic layer of the report: signals, trails, statements, differences, brief."""
    from .statements import build_statements, compare_statements
    connections, upstreams = detect_connections(claim, sources)
    trails = build_trails(sources, edges, connections, upstreams)
    statements = build_statements(claim, sources)
    differences = compare_statements(claim, sources, statements)
    brief = build_brief(claim, sources, edges, connections, upstreams, trails, warnings, differences, statements,
                        discarded, period)
    return Analysis(connections, upstreams, trails, brief, statements, differences)
