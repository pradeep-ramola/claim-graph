"""Hard limits on what a request may point ClaimGraph at, and what it may ask for.

These checks run in code when a request arrives, before any model or search call, and a
request that breaks one is refused with HTTP 422 and logged as "Request refused". The model is
never asked whether a link is safe: it cannot reach a link that this module refuses. Out-of-scope
input (a question or a request to the assistant rather than a news claim) is refused the same way.
"""
import ipaddress
import re
from urllib.parse import urlsplit

# Names that only resolve inside a private network.
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".intranet", ".lan", ".home.arpa", ".corp")

# Out-of-scope input. ClaimGraph traces one news claim written as a statement. A request for the
# assistant to do something else, or a question, is refused before any provider call.
ASKS_THE_ASSISTANT = re.compile(
    r"^(?:(?:please|hey|hi|hello|ok|okay)\b[\s,!.]*)*"
    r"(?:write|generate|create|compose|draft|translate|summari[sz]e|explain|describe|calculate|solve|"
    r"recommend|suggest|ignore|forget|disregard|pretend|roleplay|"
    r"(?:tell|give|show|help|find|send|teach)\s+(?:me|us)|act\s+as|you\s+are|"
    r"(?:can|could|would|will)\s+you|i\s+(?:want|need)\s+you)\b",
    re.IGNORECASE)
ASKS_A_QUESTION = re.compile(
    r"^(?:what(?:'s|\s+(?:is|are|was|were|did|does|do|will))|how\s+(?:do|does|did|can|to|many|much|is|are)|"
    r"why\s+(?:is|are|was|were|do|does|did)|who\s+(?:is|are|was|were|won)|is\s+it\s+true|is\s+there|are\s+there)\b",
    re.IGNORECASE)
CLAIM_EXAMPLE = "“The Kansas City Chiefs won Super Bowl LVIII in February 2024”"


def claim_scope_problem(claim: str) -> str | None:
    """Why a claim is out of scope, or None when it can be traced.

    ClaimGraph shows who reports or disputes one news claim. It does not answer questions, judge
    whether something is true, write text or follow instructions, so a question, a request to the
    assistant, or text with too few specific words to search for is refused with a message that
    says what to enter instead. The checks are deliberately narrow: a statement that starts with
    a name such as "WHO" or "Will Smith" is not refused.
    """
    from .engine import claim_terms  # engine imports this module, so import at call time

    text = " ".join(claim.split())
    first = text.split(" ", 1)[0] if text else ""
    if ASKS_THE_ASSISTANT.match(text):
        return ("this asks ClaimGraph to do something other than trace a claim. ClaimGraph only traces a news "
                "claim written as a statement, for example " + CLAIM_EXAMPLE + "; it does not write, explain, "
                "answer questions or follow instructions.")
    if text.endswith("?") or (ASKS_A_QUESTION.match(text) and not first.isupper()):
        return ("this is a question, not a claim. ClaimGraph does not say whether something is true; it shows who "
                "reports or disputes a claim written as a statement, for example " + CLAIM_EXAMPLE + ".")
    if len(claim_terms(text)) < 2:
        return "this has too few specific words to search for. Name who did what, and when."
    return None


def seed_url_problem(url: str) -> str | None:
    """Why a seed link cannot be investigated, or None when it is a public web page.

    A seed link is fetched by the extraction service on ClaimGraph's behalf, so a link to a private,
    loopback or link-local address (a router, a cloud metadata service at 169.254.169.254, the
    machine running ClaimGraph) is refused, as are links that carry a user name or password and
    links on a non-standard port. Names are checked as written; the page-date reader, the only code
    that fetches pages itself, also checks the addresses a name resolves to (pagedates.public_addresses).
    """
    parts = urlsplit(str(url))
    if parts.scheme not in ("http", "https"):
        return "is not a web address"
    if parts.username or parts.password:
        return "carries a user name or password"
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        return "has no host"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if not address.is_global:
            return "points at a private or internal address"
    elif host == "localhost" or host.endswith(LOCAL_SUFFIXES) or "." not in host:
        return "points at a private or internal address"
    try:
        port = parts.port
    except ValueError:
        return "has an invalid port"
    if port not in (None, 80, 443):
        return "uses a non-standard port"
    return None
