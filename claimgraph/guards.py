"""Hard limits on what a request may point ClaimGraph at.

These checks run in code when a request is validated, before any model or search call, and a
request that breaks one is refused with HTTP 422 and logged as "Request refused". The model is
never asked whether a link is safe: it cannot reach a link that this module refuses.
"""
import ipaddress
from urllib.parse import urlsplit

# Names that only resolve inside a private network.
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".intranet", ".lan", ".home.arpa", ".corp")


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
