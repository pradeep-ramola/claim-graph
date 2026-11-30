"""Numbered sentences for model calls.

The classifier and the claim check read numbered sentences instead of whole
articles and cite sentence numbers as evidence. Every number maps back to an
exact substring of the retrieved text, so evidence can never be misquoted, and
a call carries a few thousand characters instead of two full articles.
"""
import re

from .models import Article, Evidence
from .statements import sentences

ATTRIBUTION_CUE = re.compile(
    r"\b(according to|reported|reports|said|says|told|citing|cited|statement|announced|confirmed|"
    r"first reported|via|source|spokes(?:man|woman|person))\b", re.I)
# Sentences that state how something turned out; a claim about an outcome is judged by them.
OUTCOME_CUE = re.compile(
    r"\b(won|wins|win|winning|beat|beats|beating|defeated|defeats|defeating|lost|loses|lose|losing|victory|"
    r"triumph|crowned|champions?|clinch(?:ed|es)?|sealed|elected|acquired|acquires|ruled|convicted|acquitted|"
    r"sentenced|resigned|collapsed)\b", re.I)
LINK_OR_IMAGE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
MAX_SENTENCE = 1200
# A markdown link or image with its text. The text may hold an image and the address one level of
# brackets ("Georgia_(U.S._state)") and a title ("Joe Biden").
MARKDOWN_LINK = re.compile(r'!?\[((?:[^\[\]]|\[[^\]]*\])*)\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+"[^"]*")?\)')
WORD = re.compile(r"[A-Za-z]{2,}")


def menu_line(line: str) -> bool:
    """A line made of links with next to no words of its own: a menu, a contents list, share buttons, a nav box."""
    texts = MARKDOWN_LINK.findall(line)
    if not texts:
        return False
    own = len(WORD.findall(MARKDOWN_LINK.sub(" ", line)))
    linked = sum(len(WORD.findall(text)) for text in texts)
    return own < 3 or (len(texts) >= 5 and own * 4 < linked)


def line_at(text: str, start: int) -> str:
    """The whole line a sentence starting at ``start`` sits on; a sentence split inside link text is judged by it."""
    end = text.find("\n", start)
    return text[text.rfind("\n", 0, start) + 1:end if end >= 0 else len(text)]


def readable(text: str, limit: int) -> str:
    """A page cut to ``limit`` characters. A longer page loses its menu lines first, so its prose survives the cut.

    Wikipedia's 2024 election page put 59,000 characters of menus, contents and nav boxes before its first
    sentence about the result, so the cut page never said who won. A page within the limit is left as it is.
    """
    if len(text) <= limit:
        return text
    return "\n".join(line for line in text.splitlines() if not menu_line(line))[:limit]


def _claim_terms(value: str) -> set[str]:
    from .engine import claim_terms
    return claim_terms(value)


def _text_terms(value: str) -> set[str]:
    from .engine import text_terms
    return text_terms(value)


def _stem(term: str) -> str:
    return term if term.isdigit() or len(term) < 6 else term[:5]


def numbered(claim: str, article: Article, prefix: str, limit: int = 24, lede: int = 3) -> list[tuple[str, str]]:
    """Up to ``limit`` sentences most useful for judging the claim, in reading order.

    Sentences that carry claim terms, an outcome ("won", "defeated"), attribution
    ("according to", "said"), links or figures rank first; the opening sentences
    are always favoured because they usually carry the dateline and the main claim.
    Only prose counts as the opening, so a page's menus and topic links never do.
    """
    anchors = {_stem(t) for t in _claim_terms(claim)}
    candidates = []
    prose_seen = 0
    text = article.text[:50000]
    for position, (start, sentence) in enumerate(sentences(text)):
        quote = sentence.strip()
        words = len(re.findall(r"[A-Za-z]{2,}", LINK_OR_IMAGE.sub(r"\1", quote)))
        if len(quote) < 12 or len(quote) > MAX_SENTENCE or words < 4 or menu_line(line_at(text, start)):
            continue  # a contents entry ("[11.2 Trump's victory](...)") names claim terms but states nothing
        prose = words >= 8 and not quote.startswith("![")
        opening = False
        if prose:
            prose_seen += 1
            opening = prose_seen <= lede
        coverage = len(anchors & {_stem(t) for t in _text_terms(quote)}) / len(anchors) if anchors else 0
        score = coverage * 3
        if OUTCOME_CUE.search(quote):
            score += 1.0
        if ATTRIBUTION_CUE.search(quote):
            score += 1.2
        if prose and ("](" in quote or "http" in quote):
            score += 0.6  # a link inside a sentence is often a citation; a menu of links never is
        if opening:
            score += 1.0
        if re.search(r"\d", quote):
            score += 0.3
        candidates.append((score, position, quote))
    chosen = sorted(candidates, key=lambda item: (-item[0], item[1]))[:limit]
    chosen.sort(key=lambda item: item[1])
    return [(f"{prefix}{index}", quote) for index, (_, _, quote) in enumerate(chosen, start=1)]


def _normalized(text: str) -> str:
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`#>]", "", text)
    return " ".join(text.split()).lower()


def match_quote(quote: str, text: str, preferred: list[str]) -> str | None:
    """The exact sentence that contains a model's loosely copied quote, if one does.

    Markdown, emphasis and whitespace are ignored for the comparison only; the
    returned value is always an exact substring of ``text``.
    """
    wanted = _normalized(quote or "")
    if len(wanted) < 12:
        return None
    pool = list(preferred) + [sentence for _, sentence in sentences(text[:50000])]
    for sentence in pool:
        if wanted in _normalized(sentence) and sentence in text:
            return sentence[:2000]
    return None


def sentence_key(reference: str) -> str:
    """Normalise a cited sentence ID: "a3", "A3." and "A 3" all become "A3"."""
    return re.sub(r"[^A-Z0-9]", "", reference.upper())


def resolve_evidence(items, index: dict[str, tuple[str, str]], texts: dict[str, str]) -> list[Evidence]:
    """Turn model evidence (sentence IDs, or legacy quote objects) into exact quotations.

    Unknown sentence IDs raise ``ValueError`` so the caller can request a repair.
    Quote objects that cannot be matched are kept as given; verbatim validation
    rejects them later, exactly as before.
    """
    evidence: list[Evidence] = []
    for item in items or []:
        reference = item if isinstance(item, str) else (
            (item.get("sentence") or item.get("id")) if isinstance(item, dict) else None)
        if isinstance(reference, str) and reference.strip():
            key = sentence_key(reference)
            if key not in index:
                raise ValueError(f"unknown sentence {key[:12]}")
            source_id, quote = index[key]
            evidence.append(Evidence(source_id=source_id, quote=quote))
            continue
        if isinstance(item, dict) and isinstance(item.get("quote"), str) and isinstance(item.get("source_id"), str):
            source_id, quote = item["source_id"], item["quote"]
            if source_id in texts and quote not in texts[source_id]:
                preferred = [text for sid, text in index.values() if sid == source_id]
                quote = match_quote(quote, texts[source_id], preferred) or quote
            if quote.strip():
                evidence.append(Evidence(source_id=source_id, quote=quote[:2000]))
    unique = []
    for item in evidence:
        if item not in unique:
            unique.append(item)
    return unique
