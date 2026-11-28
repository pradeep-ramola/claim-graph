"""How each retrieved source states the claim, and where those statements differ.

This is the proposal's ``extract_claims`` and ``compare_claims`` step, done
deterministically so it works with or without the language model:

* every statement is an exact sentence from the retrieved text (or the
  model's verified quotation), so a reader can find it in the article;
* a difference is recorded only when two statements give different figures for
  the same quantity, for example "six months" and "eight months".

A difference is an observation, not a verdict. It may be an update, a
correction, or an error; deciding which still needs the classifier or a human.
"""
import re
from datetime import UTC, datetime

from .models import ClaimDifference, ClaimStatement, Evidence, Figure, Source

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "dozen": 12,
}
SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}
CURRENCY_SIGNS = {"$": "usd", "£": "gbp", "€": "eur"}
CURRENCY_WORDS = {"dollar": "usd", "dollars": "usd", "euro": "eur", "euros": "eur"}
MONTH_NAMES = {
    "jan", "january", "feb", "february", "mar", "march", "apr", "april", "may", "jun", "june", "jul", "july",
    "aug", "august", "sep", "sept", "september", "oct", "october", "nov", "november", "dec", "december",
}
# Words that cannot be the unit of a figure ("Terminals 1 and 4", "3 for").
NOT_UNITS = {
    "a", "about", "after", "against", "ago", "all", "also", "am", "an", "and", "any", "are", "around", "as",
    "at", "be", "because", "been", "before", "between", "but", "by", "can", "could", "did", "do", "does",
    "during", "each", "edt", "est", "et", "every", "for", "from", "gmt", "had", "has", "have", "he", "her",
    "his", "if", "in", "into", "is", "it", "its", "last", "least", "less", "like", "may", "might", "more",
    "most", "much", "new", "next", "nor", "not", "of", "off", "on", "once", "only", "or", "other", "our",
    "out", "over", "per", "pm", "pst", "said", "says", "she", "should", "since", "so", "some", "such",
    "than", "that", "the", "their", "them", "then", "there", "these", "they", "this", "those", "through",
    "to", "under", "until", "up", "upon", "us", "utc", "was", "we", "were", "what", "when", "where",
    "which", "while", "who", "will", "with", "would", "yet", "you",
    # adjectives that sit between a number and its noun ("11 big announcements")
    "additional", "big", "consecutive", "different", "entire", "extra", "full", "further", "huge", "key",
    "large", "major", "minor", "separate", "small", "straight", "top", "whole",
}
# Lower-cased words that may precede a figure at the start of a sentence ("Over 5,000 ...").
QUALIFIERS = {
    "about", "almost", "around", "at", "by", "for", "in", "just", "more", "nearly", "on", "only", "over",
    "roughly", "some", "than", "the", "under", "up", "with",
}
TOKEN = re.compile(r"[$£€]?\d+(?:,\d{3})*(?:\.\d+)?(?:-[A-Za-z]+)?%?|[A-Za-z]+(?:['’-][A-Za-z]+)*")
NUMERIC = re.compile(r"([$£€])?(\d+(?:,\d{3})*(?:\.\d+)?)(?:-([A-Za-z]+))?(%)?")
ABBREVIATION = re.compile(
    r"(?:\b[A-Z]\.|\b(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|Mr|Mrs|Ms|Dr|St|Sen|Rep|Gov|Gen|Lt|"
    r"Col|Inc|Corp|Co|Ltd|No|vs|etc|approx|a\.m|p\.m)\.)$"
)
SENTENCE_BREAK = re.compile(r"(?<=[.!?])[\"'”’)\]]*\s+|\n+")
MAX_QUOTE = 700
STATES_CLAIM = 0.75     # share of claim terms a sentence needs to count as stating the claim
CLOSEST_SENTENCE = 0.5  # below this, no sentence is shown for the source
COMPARABLE = 0.5        # share of non-figure claim terms needed before figures are compared


def _claim_terms(value: str) -> set[str]:
    from .engine import claim_terms
    return claim_terms(value)


def _stem(term: str) -> str:
    return term if term.isdigit() or len(term) < 6 else term[:5]


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def figures(text: str) -> list[Figure]:
    """Quantities with a unit: "six months", "5,000 employees", "$500 billion", "12%".

    Years, days of the month, clock times, ordinals, version numbers and labels
    such as "Terminal 3" or "GPT-5" are not figures.
    """
    tokens = [(m.group(0), m.start(), m.end()) for m in TOKEN.finditer(text)]
    found: list[Figure] = []
    i = 0
    while i < len(tokens):
        raw, start, end = tokens[i]
        currency = unit = None
        percent = plain_year = False
        numeric = NUMERIC.fullmatch(raw)
        if numeric:
            sign, digits, hyphen_unit, pct = numeric.groups()
            value = float(digits.replace(",", ""))
            currency = CURRENCY_SIGNS.get(sign or "")
            unit = hyphen_unit.lower() if hyphen_unit else None
            percent = bool(pct)
            plain_year = bool(re.fullmatch(r"(19|20)\d{2}", digits))
        else:
            head, _, tail = raw.lower().partition("-")
            if head not in NUMBER_WORDS:
                i += 1
                continue
            value = float(NUMBER_WORDS[head])
            unit = tail or None
        before = text[start - 1] if start else " "
        after = text[end] if end < len(text) else " "
        previous = tokens[i - 1][0] if i else ""
        if before.isalnum() or before in "-./:" or after.isalnum() or after in ":/" or (
                after in ".," and end + 1 < len(text) and text[end + 1].isdigit()):
            i += 1
            continue  # part of a label, version, time or longer number
        if previous.lower().rstrip(".") in MONTH_NAMES:
            i += 1
            continue  # a day of the month
        if previous[:1].isupper() and previous.lower() not in QUALIFIERS and not currency:
            i += 1
            continue  # a label such as "Terminal 3" or "Windows 11"
        j = i + 1
        if j < len(tokens) and tokens[j][0].lower() in SCALES and not unit and not percent \
                and text[end:tokens[j][1]].strip() == "":
            value *= SCALES[tokens[j][0].lower()]
            end = tokens[j][2]
            j += 1
        if not unit and not percent and not currency and j < len(tokens) and text[end:tokens[j][1]].strip() == "":
            word = tokens[j][0].lower()
            if word == "percent":
                percent, end, j = True, tokens[j][2], j + 1
            elif word == "per" and j + 1 < len(tokens) and tokens[j + 1][0].lower() == "cent":
                percent, end, j = True, tokens[j + 1][2], j + 2
            elif word not in NOT_UNITS and word not in MONTH_NAMES and word not in NUMBER_WORDS \
                    and not NUMERIC.fullmatch(word):
                unit, end, j = word, tokens[j][2], j + 1
        if plain_year and not currency and not percent:
            i += 1
            continue  # "2026 midterms" is a year, not a quantity
        if percent:
            unit_name = "percent"
        elif currency:
            unit_name = currency
        elif unit and unit in CURRENCY_WORDS:
            unit_name = CURRENCY_WORDS[unit]
        elif unit and unit not in NOT_UNITS:
            unit_name = _singular(unit.replace("’", "'"))
        else:
            i += 1
            continue
        found.append(Figure(text=text[start:end][:120], value=value, unit=unit_name[:40]))
        i = j
    return found


def sentences(text: str):
    """Yield (start, sentence) pairs; each sentence is an exact substring of text."""
    start = 0
    for match in SENTENCE_BREAK.finditer(text):
        if "\n" not in match.group(0) and ABBREVIATION.search(text[max(0, match.start() - 12):match.start()]):
            continue  # "U.S. House", "Jan. 14"
        chunk = text[start:match.start()]
        if chunk.strip():
            yield start + len(chunk) - len(chunk.lstrip()), chunk.strip()
        start = match.end()
    tail = text[start:]
    if tail.strip():
        yield start + len(tail) - len(tail.lstrip()), tail.strip()


def _clean_quote(sentence: str) -> str:
    """Drop leading Markdown markers; the result is still a substring of the sentence."""
    return sentence.lstrip("#*>-• \t").strip()


def _is_prose(sentence: str) -> bool:
    if sentence.count("](") > 1 or sentence.count("|") > 1:
        return False
    if len(re.findall(r"%[0-9A-Fa-f]{2}", sentence)) >= 2:
        return False  # URL-encoded link text, not prose
    words = re.sub(r"\]\([^)]*\)", "]", sentence)
    return len(re.findall(r"[A-Za-z]{2,}", words)) >= 6


def _core_terms(claim: str) -> set[str]:
    """Claim terms other than the figures themselves, which a revised statement may change."""
    anchors = {_stem(t) for t in _claim_terms(claim)}
    return {a for a in anchors if not a.isdigit() and a not in NUMBER_WORDS} or anchors


def _coverage(sentence: str, terms: set[str]) -> float:
    return len(terms & {_stem(t) for t in _claim_terms(sentence)}) / len(terms) if terms else 0.0


def extract_statement(claim: str, source: Source) -> ClaimStatement | None:
    """The sentence in which a source states the claim, or None when nothing comes close."""
    anchors = {_stem(t) for t in _claim_terms(claim)}
    if not anchors:
        return None
    if source.stance_basis == "model" and source.claim_stance == "addresses" and source.claim_quote \
            and source.claim_quote in source.text:
        quote = source.claim_quote[:MAX_QUOTE]
        return ClaimStatement(source_id=source.id, quote=quote, basis="model",
                              coverage=round(_coverage(quote, anchors), 3), states_claim=True,
                              figures=figures(quote))
    best: tuple[float, float, str] | None = None
    for _, sentence in sentences(source.text[:30000]):
        quote = _clean_quote(sentence)
        if len(quote) < 20 or len(quote) > MAX_QUOTE or not _is_prose(quote):
            continue
        score = _coverage(quote, anchors)
        # Prefer running prose over headings and link text when the match is equal.
        rank = score + (0.02 if not sentence.startswith("#") and "](" not in quote else 0)
        if best is None or rank > best[0]:
            best = (rank, score, quote)
    if best is None or best[1] < CLOSEST_SENTENCE:
        return None
    _, score, quote = best
    return ClaimStatement(source_id=source.id, quote=quote, basis="lexical", coverage=round(score, 3),
                          states_claim=score >= STATES_CLAIM, figures=figures(quote))


def build_statements(claim: str, sources: list[Source]) -> list[ClaimStatement]:
    return [statement for source in sources if (statement := extract_statement(claim, source)) is not None]


def _short(text: str) -> str:
    return " ".join(text.split())


def compare_statements(claim: str, sources: list[Source],
                       statements: list[ClaimStatement]) -> list[ClaimDifference]:
    """Record pairs of sources whose statements give different figures for one quantity.

    Only sources about the claim are compared, and only quantities that the claim
    itself names or that at least two statements mention. A statement agrees
    when any of its figures for that quantity matches the baseline: the claim's
    figure, or when the claim has none, the earliest statement's. Each
    differing statement is linked to the earliest agreeing one.
    """
    by_id = {s.id: s for s in sources}
    core = _core_terms(claim)
    claim_figures: dict[str, Figure] = {}
    for figure in figures(claim):
        claim_figures.setdefault(figure.unit, figure)

    def comparable(statement: ClaimStatement) -> bool:
        source = by_id.get(statement.source_id)
        if source is None or source.claim_stance in ("related", "unrelated"):
            return False
        return statement.basis == "model" or _coverage(statement.quote, core) >= COMPARABLE

    eligible = [s for s in statements if s.figures and comparable(s)]
    unit_counts: dict[str, int] = {}
    for statement in eligible:
        for unit in {f.unit for f in statement.figures}:
            unit_counts[unit] = unit_counts.get(unit, 0) + 1
    units = [u for u in sorted(unit_counts) if u in claim_figures or unit_counts[u] >= 2]

    def when(source_id: str):
        published = by_id[source_id].published_at
        return (published is None, published or datetime.max.replace(tzinfo=UTC), source_id)

    pairs: dict[tuple[str, str], dict] = {}
    notes: dict[str, list[str]] = {}
    for unit in units:
        stated = [(s, [f for f in s.figures if f.unit == unit]) for s in eligible]
        stated = sorted(((s, fs) for s, fs in stated if fs), key=lambda item: when(item[0].source_id))
        if not stated:
            continue
        baseline = claim_figures[unit].value if unit in claim_figures else stated[0][1][0].value
        agreeing, differing = [], []
        for statement, same_unit in stated:
            match = next((f for f in same_unit if f.value == baseline), None)
            if match is not None:
                agreeing.append((statement, match))
            else:
                differing.append((statement, same_unit[0]))
        if unit in claim_figures:
            for statement, figure in differing:
                notes.setdefault(statement.source_id, []).append(
                    f"{_short(figure.text)} (the claim says {_short(claim_figures[unit].text)})")
        if not agreeing:
            continue
        base_statement, base_figure = agreeing[0]
        for statement, figure in differing:
            entry = pairs.setdefault((base_statement.source_id, statement.source_id), {
                "base": base_statement, "other": statement, "units": [], "base_figures": [], "other_figures": []})
            entry["units"].append(unit)
            entry["base_figures"].append(_short(base_figure.text))
            entry["other_figures"].append(_short(figure.text))

    for statement in statements:
        statement.differs_from_claim = notes.get(statement.source_id, [])

    differences = []
    for (base_id, other_id), entry in pairs.items():
        base, other = by_id[base_id], by_id[other_id]
        changes = "; ".join(f"{a} → {b}" for a, b in zip(entry["base_figures"], entry["other_figures"]))
        differences.append(ClaimDifference(
            source=base_id, target=other_id,
            directed=bool(base.published_at and other.published_at and base.published_at <= other.published_at),
            units=entry["units"], source_figures=entry["base_figures"], target_figures=entry["other_figures"],
            detail=f"States the claim with different figures: {changes}.",
            evidence=[Evidence(source_id=base_id, quote=entry["base"].quote),
                      Evidence(source_id=other_id, quote=entry["other"].quote)],
        ))
    differences.sort(key=lambda d: (when(d.source), when(d.target)))
    return differences
