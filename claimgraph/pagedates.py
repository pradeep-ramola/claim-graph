"""Read a page's own publication-date metadata, under tight network guards.

Tavily returns article text as Markdown, which drops the HTML metadata where
most news sites record when a story was published (``article:published_time``,
JSON-LD ``datePublished``, ``<time itemprop="datePublished">``). This module
recovers only that value.

Guards: the URL must already have been returned by Tavily; HTTPS only; every
resolved address must be public (no localhost, private, link-local or reserved
ranges); at most two redirects, each re-validated; 5 s timeout; at most 256 KB
read; nothing but date metadata is kept. Set ``CLAIMGRAPH_FETCH_DATES=0`` to
disable all such requests. Each request connects to the exact address that
passed the public-address check (TLS still verifies the real hostname), so a
DNS answer that changes between the check and the request cannot redirect it.

For pages that state no date at all, ``archive_many`` asks the Internet
Archive when it first captured each URL. A capture shows the page existed by
then, so it is an upper bound on publication, never a publication date. Set
``CLAIMGRAPH_ARCHIVE_DATES=0`` to disable those lookups.
"""
import ipaddress
import json
import os
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

MAX_BYTES = 256 * 1024
TIMEOUT = 5.0
# httpx's timeout applies to each read, so a server that sends a page a byte at a time could hold a
# lookup for as long as it likes. These limits bound one page and one batch of lookups in total.
PAGE_SECONDS = 8.0
BATCH_SECONDS = 15.0
MAX_REDIRECTS = 2
USER_AGENT = "Mozilla/5.0 (compatible; ClaimGraph/0.1; publication-date lookup)"

META_KEYS = (
    "article:published_time", "og:published_time", "og:article:published_time", "datepublished",
    "publishdate", "publish-date", "publish_date", "pubdate", "date", "dc.date", "dc.date.issued",
    "dcterms.created", "dcterms.issued", "sailthru.date", "parsely-pub-date", "article.published",
    "cxenseparse:recs:publishtime", "bt:pubdate", "original-publish-date", "publisheddate",
    "published_date", "date.published", "article_date_original", "displaydate",
)
MONTH_DATE = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+((?:19|20)\d{2})\b", re.I)
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
META_TAG = re.compile(r"<meta\b[^>]*>", re.I)
ATTR = re.compile(r"""([a-zA-Z_:.-]+)\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))""")
JSON_LD = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.I | re.S)
TIME_TAG = re.compile(r"<time\b[^>]*>", re.I)


def fetching_enabled() -> bool:
    return os.environ.get("CLAIMGRAPH_FETCH_DATES", "1").strip().lower() not in ("0", "false", "no", "off")


def public_addresses(url: str) -> list[str]:
    """Resolved addresses of an https URL, or [] unless every one is public."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return []
    if parts.port not in (None, 443):
        return []
    try:
        infos = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        return []
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    try:
        if not addresses or not all(ipaddress.ip_address(address.split("%")[0]).is_global for address in addresses):
            return []
    except ValueError:
        return []
    return addresses


def is_public_https(url: str) -> bool:
    """True only for https URLs whose host resolves exclusively to public addresses."""
    return bool(public_addresses(url))


def pinned_url(url: str, address: str) -> str:
    """The same URL with its host replaced by an already-checked IP address."""
    parts = urlsplit(url)
    host = f"[{address.split('%')[0]}]" if ":" in address else address
    return urlunsplit(("https", host, parts.path or "/", parts.query, ""))


def _parse_date(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    candidate = None
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})?", value)
    if match:
        year, month, day, hour, minute, second, zone = match.groups()
        try:
            if hour is None:
                candidate = datetime(int(year), int(month), int(day), 12, tzinfo=UTC)
            else:
                iso = f"{year}-{month}-{day}T{hour}:{minute}:{second or '00'}"
                if zone and zone != "Z":
                    zone = zone if ":" in zone else f"{zone[:3]}:{zone[3:]}"
                    candidate = datetime.fromisoformat(iso + zone)
                else:
                    candidate = datetime.fromisoformat(iso).replace(tzinfo=UTC)
        except ValueError:
            return None
    elif month_name := MONTH_DATE.search(value):
        # Human-readable values such as "March 22, 2024, 1:30 PM EST": keep the day only.
        try:
            candidate = datetime(int(month_name[3]), MONTHS[month_name[1][:3].lower()], int(month_name[2]), 12, tzinfo=UTC)
        except ValueError:
            return None
    if candidate is None or candidate.year < 1995 or candidate > datetime.now(UTC):
        return None
    return candidate


def _attrs(tag: str) -> dict[str, str]:
    return {m.group(1).lower(): (m.group(3) if m.group(3) is not None else m.group(4) if m.group(4) is not None else m.group(5))
            for m in ATTR.finditer(tag)}


def _json_ld_dates(node, found: list[str]):
    if isinstance(node, dict):
        if isinstance(node.get("datePublished"), str):
            found.append(node["datePublished"])
        for value in node.values():
            _json_ld_dates(value, found)
    elif isinstance(node, list):
        for value in node:
            _json_ld_dates(value, found)


def parse_published_meta(html: str) -> datetime | None:
    """Return the earliest-ranked publication date declared in page markup."""
    by_key: dict[str, str] = {}
    for tag in META_TAG.findall(html):
        attrs = _attrs(tag)
        key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
        if key in META_KEYS and attrs.get("content"):
            by_key.setdefault(key, attrs["content"])
    for key in META_KEYS:
        if key in by_key and (value := _parse_date(by_key[key])):
            return value
    for block in JSON_LD.findall(html):
        found: list[str] = []
        try:
            _json_ld_dates(json.loads(block.strip()), found)
        except (ValueError, RecursionError):
            continue
        for raw in found:
            if value := _parse_date(raw):
                return value
    for tag in TIME_TAG.findall(html):
        attrs = _attrs(tag)
        if "datepublished" in (attrs.get("itemprop") or "").lower() or "pubdate" in attrs:
            if value := _parse_date(attrs.get("datetime", "")):
                return value
    return None


def fetch_published_at(url: str) -> datetime | None:
    current = url
    started = time.monotonic()
    for _ in range(MAX_REDIRECTS + 1):
        addresses = public_addresses(current)
        if not addresses:
            return None
        hostname = urlsplit(current).hostname
        try:
            with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client, client.stream(
                    "GET", pinned_url(current, addresses[0]),
                    headers={"User-Agent": USER_AGENT, "Accept": "text/html", "Host": hostname},
                    extensions={"sni_hostname": hostname}) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        return None
                    current = urljoin(current, location)
                    continue
                if response.status_code != 200 or "html" not in response.headers.get("content-type", "html"):
                    return None
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) >= MAX_BYTES or time.monotonic() - started > PAGE_SECONDS:
                        break  # the head of a page carries its publish-date tags
            return parse_published_meta(body[:MAX_BYTES].decode("utf-8", errors="replace"))
        except (httpx.HTTPError, OSError, ValueError):
            return None
    return None


ARCHIVE_CDX = "https://web.archive.org/cdx/search/cdx"


def archiving_enabled() -> bool:
    return os.environ.get("CLAIMGRAPH_ARCHIVE_DATES", "1").strip().lower() not in ("0", "false", "no", "off")


def first_archived(url: str) -> datetime | None:
    """When the Internet Archive first captured this URL, or None."""
    try:
        response = httpx.get(ARCHIVE_CDX, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, params={
            "url": url, "output": "json", "limit": "1", "fl": "timestamp", "filter": "statuscode:200"})
        if response.status_code != 200:
            return None
        rows = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(rows, list) or len(rows) < 2 or not isinstance(rows[1], list) or not rows[1]:
        return None
    stamp = str(rows[1][0])
    try:
        value = datetime.strptime(stamp[:14].ljust(14, "0"), "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    return value if value.year >= 1996 and value <= datetime.now(UTC) else None


def within(seconds: float, function, items: list, workers: int) -> dict:
    """Run function over items in parallel; return what finished in time and leave the rest behind."""
    pool = ThreadPoolExecutor(max_workers=workers)
    futures = {pool.submit(function, item): item for item in items}
    done, _ = wait(futures, timeout=seconds)
    pool.shutdown(wait=False, cancel_futures=True)
    return {futures[future]: future.result() for future in done if future.exception() is None}


def archive_many(urls: list[str]) -> dict[str, datetime]:
    """First-capture times for several pages; failures and slow lookups are simply absent from the result."""
    unique = list(dict.fromkeys(u for u in urls if urlsplit(u).scheme in ("http", "https")))[:8]
    if not unique or not archiving_enabled():
        return {}
    results = within(BATCH_SECONDS, first_archived, unique, min(4, len(unique)))
    return {url: value for url, value in results.items() if value}


def fetch_many(urls: list[str]) -> dict[str, datetime]:
    """Look up several pages in parallel; failures and slow pages are simply absent from the result."""
    if not urls or not fetching_enabled():
        return {}
    unique = list(dict.fromkeys(urls))[:12]
    results = within(BATCH_SECONDS, fetch_published_at, unique, min(6, len(unique)))
    return {url: value for url, value in results.items() if value}
