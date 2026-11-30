"""The Fetcher: the one network retrieval seam (docs/spec/datasheets.md).

Every fetch in the tool goes through a :class:`Fetcher`. The real
implementation tries an honest request first, falls back to a
browser-impersonating request only when the honest one is refused (403),
rate-limits per domain, and falls back to the Wayback Machine when the
direct fetch fails, recording the snapshot URL actually used. Only
http/https URLs are fetched, and hosts that resolve to private or
loopback addresses are refused before any request (the agent chooses
URLs; this is the SSRF guard).

Tests inject a fake transport and a fake resolver, so the suite never
touches the network.
"""

import ipaddress
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

from camdb import __version__
from camdb.services.errors import ServiceError

MAX_BYTES = 100 * 1024 * 1024
TIMEOUT_S = 60.0
WAYBACK_PREFIX = "https://web.archive.org/web/2/"
BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class FetchError(ServiceError):
    """A fetch failed: bad URL, refused address, HTTP error, timeout, oversize."""


@dataclass(frozen=True, slots=True)
class TransportResponse:
    status: int
    body: bytes
    final_url: str
    content_type: str | None = None


@dataclass(frozen=True, slots=True)
class FetchResult:
    body: bytes
    fetched_via: str  # 'direct' or 'wayback' (the datasheet row's vocabulary)
    final_url: str  # for wayback, the snapshot URL actually used
    impersonated: bool = False


#: A transport takes (url, headers, timeout) and returns a response or raises
#: FetchError. The default transport is urllib over the OS trust store.
Transport = Callable[[str, dict[str, str], float], TransportResponse]
Resolver = Callable[[str], list[str]]


def _default_resolver(host: str) -> list[str]:
    import socket

    return sorted({str(info[4][0]) for info in socket.getaddrinfo(host, None)})


def _default_transport(url: str, headers: dict[str, str], timeout: float) -> TransportResponse:
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 - scheme checked by caller
    try:
        import truststore

        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with urllib.request.urlopen(request, timeout=timeout, context=context) as resp:  # noqa: S310
            body = resp.read(MAX_BYTES + 1)
            return TransportResponse(
                int(resp.status), body, resp.geturl(), resp.headers.get_content_type()
            )
    except urllib.error.HTTPError as exc:
        body = exc.read(MAX_BYTES + 1) if exc.fp is not None else b""
        return TransportResponse(int(exc.code), body, exc.geturl() or url, None)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise FetchError(f"fetch failed: {url}: {type(exc).__name__}: {exc}") from exc


def check_url(url: str, resolver: Resolver = _default_resolver) -> str:
    """Validate a fetch URL: http/https only, host resolves to public addresses only.

    Returns the hostname. Raises :class:`FetchError` naming the reason.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise FetchError(f"refusing to fetch {url!r}: only http and https URLs are fetched")
    host = parsed.hostname
    if not host:
        raise FetchError(f"refusing to fetch {url!r}: no host")
    try:
        addresses = resolver(host)
    except Exception as exc:
        raise FetchError(f"fetch failed: {url}: cannot resolve {host}: {exc}") from exc
    if not addresses:
        raise FetchError(f"fetch failed: {url}: cannot resolve {host}")
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise FetchError(
                f"refusing to fetch {url!r}: {host} resolves to {raw},"
                " which is not a public address"
            )
    return host


class HttpFetcher:
    """The real Fetcher. ``transport`` and ``resolver`` are the test seams."""

    def __init__(
        self,
        *,
        transport: Transport | None = None,
        resolver: Resolver | None = None,
        impersonate: bool = True,
        min_interval_s: float = 1.0,
        timeout_s: float = TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport or _default_transport
        self._resolver = resolver or _default_resolver
        self._impersonate = impersonate
        self._min_interval = min_interval_s
        self._timeout = timeout_s
        self._clock = clock
        self._sleep = sleep
        self._last_by_host: dict[str, float] = {}

    def _wait(self, host: str) -> None:
        now = self._clock()
        last = self._last_by_host.get(host)
        if last is not None and now - last < self._min_interval:
            self._sleep(self._min_interval - (now - last))
            now = self._clock()
        self._last_by_host[host] = now

    def _attempt(self, url: str, headers: dict[str, str]) -> TransportResponse:
        host = check_url(url, self._resolver)
        self._wait(host)
        response = self._transport(url, headers, self._timeout)
        if len(response.body) > MAX_BYTES:
            raise FetchError(f"fetch failed: {url}: larger than {MAX_BYTES} bytes (100 MB cap)")
        return response

    def fetch(self, url: str) -> FetchResult:
        """Fetch ``url`` per the spec's fallback chain. Raises :class:`FetchError`."""
        honest = {"User-Agent": f"camdb/{__version__}", "Accept": "application/pdf,*/*"}
        try:
            response = self._attempt(url, honest)
            if response.status == 403 and self._impersonate:
                browser = {
                    "User-Agent": BROWSER_UA,
                    "Accept": "text/html,application/pdf,*/*",
                    "Accept-Language": "en-US,en;q=0.9",
                }
                retry = self._attempt(url, browser)
                if 200 <= retry.status < 300:
                    return FetchResult(retry.body, "direct", retry.final_url, impersonated=True)
                response = retry
            if 200 <= response.status < 300:
                return FetchResult(response.body, "direct", response.final_url)
            raise FetchError(f"fetch failed: {url}: HTTP {response.status}")
        except FetchError as direct_error:
            snapshot = WAYBACK_PREFIX + url
            try:
                archived = self._attempt(snapshot, honest)
            except FetchError:
                raise direct_error from None
            if 200 <= archived.status < 300 and archived.body:
                return FetchResult(archived.body, "wayback", archived.final_url)
            raise direct_error from None


class FakeFetcher:
    """A scripted Fetcher for tests: maps a URL to bytes or an exception.

    Records every URL asked for in ``calls``. An unmapped URL raises
    :class:`FetchError`, like a 404 in the real fetcher.
    """

    def __init__(self, routes: dict[str, bytes | Exception | FetchResult]) -> None:
        self.routes = dict(routes)
        self.calls: list[str] = []

    def fetch(self, url: str) -> FetchResult:
        self.calls.append(url)
        found = self.routes.get(url)
        if found is None:
            raise FetchError(f"fetch failed: {url}: HTTP 404 (fake)")
        if isinstance(found, Exception):
            raise found
        if isinstance(found, FetchResult):
            return found
        return FetchResult(found, "direct", url)
