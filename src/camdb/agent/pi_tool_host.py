"""Tool host for the Pi runner: one tool call per process.

The Pi extension (see pi_runner.py) spawns ``python -m camdb.agent.pi_tool_host``
with a JSON request ``{"tool": name, "args": {...}}`` on stdin and a state
file path in ``CAMDB_PI_STATE`` (database path, camera id, run id,
datasheets dir, manufacturer, impersonation setting). The host opens the
database, runs the same :class:`camdb.agent.tools.AgentTools` implementation
the other runners use, and prints the JSON result on stdout. Tool-call
activity is recorded against the run item here, because the orchestrator's
own connection never sees these calls.

The Pi-only web tools also live here, alongside the five shared tools:
``web_fetch`` retrieves a page through the same Fetcher discipline as
``fetch_datasheet`` (honest request first, browser-impersonation fallback,
Wayback fallback, SSRF guard, per-domain rate limit) and returns its text;
``web_search`` queries keyless public search endpoints (Brave first,
then Bing, then the DuckDuckGo HTML endpoint, using the first that
returns parseable results) and records which endpoint produced the
results and how the page was retrieved. Search endpoints bot-throttle
aggressively: DuckDuckGo serves a CAPTCHA to this class of client and
Brave 429s the Fetcher's urllib transport while answering curl, so
when the Fetcher fails for a search page, ``web_search`` retries that
page with curl (same browser user agent the Fetcher's impersonation
fallback uses) before moving on to the next endpoint. A throttled
endpoint may also answer with plausible-looking but irrelevant
results, so a result set only counts when at least one result names
the query's most distinctive token (a model number, when the query
has one) in its title or URL. The Claude runner keeps its
own built-in WebSearch/WebFetch and the fake runner is unchanged; these
two tools exist only in the Pi extension.
"""

import base64
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from camdb import db
from camdb.agent.tools import AgentTools
from camdb.services import fetching
from camdb.services.errors import ServiceError

SEARCH_ENDPOINTS = (
    "https://search.brave.com/search",
    "https://www.bing.com/search",
    "https://html.duckduckgo.com/html/",
)
WEB_TOOLS = ("web_search", "web_fetch")
_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)


def _text_of(fragment: str) -> str:
    return " ".join(html_lib.unescape(_TAG.sub(" ", fragment)).split())


def _decode_bing(href: str) -> str:
    href = html_lib.unescape(href)
    if "bing.com/ck/a" not in href:
        return href
    values = parse_qs(urlparse(href).query).get("u") or []
    if values and values[0].startswith("a1"):
        payload = values[0][2:]
        try:
            return base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode(
                "utf-8", errors="replace"
            )
        except Exception:
            return href
    return href


def parse_brave(page: str, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for match in re.finditer(r'search-snippet-title[^>]*?title="([^"]+)"', page):
        window = page[max(0, match.start() - 12000) : match.start()]
        anchors = re.findall(r'<a[^>]*href="([^"]+)"', window)
        url = html_lib.unescape(anchors[-1]) if anchors else ""
        if "click_url=" in url:  # a Brave ad redirect: the target rides in the query
            targets = parse_qs(urlparse(url).query).get("click_url") or []
            url = targets[0] if targets else ""
        if not url.startswith(("http://", "https://")) or "search.brave.com" in url or url in seen:
            continue
        seen.add(url)
        snippet = ""
        tail = re.search(
            r'generic-snippet.*?<div class="content[^"]*"[^>]*>(.*?)</div>',
            page[match.end() : match.end() + 4000],
            re.S,
        )
        if tail:
            snippet = _text_of(tail.group(1))
        out.append({"title": html_lib.unescape(match.group(1)), "url": url, "snippet": snippet})
        if len(out) >= limit:
            break
    return out


def parse_bing(page: str, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for chunk in page.split('<li class="b_algo"')[1:]:
        head = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', chunk, re.S)
        if head is None:
            continue
        url = _decode_bing(head.group(1))
        if not url.startswith(("http://", "https://")):
            continue
        snippet_match = re.search(r"<p[^>]*>(.*?)</p>", chunk, re.S)
        out.append(
            {
                "title": _text_of(head.group(2)),
                "url": url,
                "snippet": _text_of(snippet_match.group(1)) if snippet_match else "",
            }
        )
        if len(out) >= limit:
            break
    return out


def parse_duckduckgo(page: str, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for match in re.finditer(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S
    ):
        href = html_lib.unescape(match.group(1))
        values = parse_qs(urlparse(href).query).get("uddg") or []
        url = unquote(values[0]) if values else href
        if not url.startswith(("http://", "https://")):
            continue
        out.append({"title": _text_of(match.group(2)), "url": url, "snippet": ""})
        if len(out) >= limit:
            break
    return out


def web_search(
    fetcher: fetching.HttpFetcher | fetching.FakeFetcher, query: str, limit: int = 5
) -> dict[str, Any]:
    """Search a keyless public endpoint; the result names the endpoint used."""
    limit = max(1, min(int(limit or 5), 10))
    if not query.strip():
        return {"error": "query must not be empty"}
    distinctive = _distinctive_token(query)
    tried: list[str] = []
    parsers = (
        (SEARCH_ENDPOINTS[0], parse_brave),
        (SEARCH_ENDPOINTS[1], parse_bing),
        (SEARCH_ENDPOINTS[2], parse_duckduckgo),
    )
    for endpoint, parser in parsers:
        tried.append(endpoint)
        url = f"{endpoint}?q={quote_plus(query)}"
        body: bytes | None = None
        transport = "fetcher"
        try:
            body = fetcher.fetch(url).body
        except ServiceError:
            body = _curl_page(url) if isinstance(fetcher, fetching.HttpFetcher) else None
            transport = "curl"
        if body is None:
            continue
        results = parser(body.decode("utf-8", errors="replace"), limit)
        if results and _relevant(results, distinctive):
            return {
                "query": query,
                "endpoint": endpoint,
                "transport": transport,
                "results": results,
            }
    return {"error": "no relevant search results from any endpoint", "endpoints_tried": tried}


def _distinctive_token(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]{2,}", query)
    with_digit = [t for t in tokens if any(c.isdigit() for c in t)]
    pool = with_digit or tokens
    return max(pool, key=len).casefold() if pool else ""


def _relevant(results: list[dict[str, str]], token: str) -> bool:
    if not token:
        return True
    return any(token in (r["title"] + " " + r["url"]).casefold() for r in results)


def _curl_page(url: str) -> bytes | None:
    """Retrieve a search page with curl when the Fetcher's transport is refused."""
    binary = shutil.which("curl")
    if binary is None:
        return None
    curl = subprocess.run(  # noqa: S603 - fixed argv, URL is scheme-checked by callers' use
        [binary, "-sL", "--max-time", "30", "-A", fetching.BROWSER_UA, url],
        capture_output=True,
        timeout=40,
        check=False,
    )
    if curl.returncode != 0 or not curl.stdout:
        return None
    return curl.stdout


def web_fetch(
    fetcher: fetching.HttpFetcher | fetching.FakeFetcher, url: str, max_chars: int = 20000
) -> dict[str, Any]:
    """Fetch a page through the shared Fetcher and return its text."""
    max_chars = max(1000, min(int(max_chars or 20000), 50000))
    try:
        fetched = fetcher.fetch(url)
    except ServiceError as exc:
        return {"error": exc.message}
    if fetched.body.startswith(b"%PDF"):
        return {"error": "the URL returned a PDF; use fetch_datasheet for datasheets"}
    text = _text_of(_SCRIPT.sub(" ", fetched.body.decode("utf-8", errors="replace")))
    return {
        "url": url,
        "final_url": fetched.final_url,
        "fetched_via": fetched.fetched_via,
        "text": text[:max_chars],
        "truncated": len(text) > max_chars,
    }


def dispatch(
    name: str,
    args: dict[str, Any],
    fetcher: fetching.HttpFetcher | fetching.FakeFetcher,
    tools_call: Callable[[str, dict[str, Any]], dict[str, Any]],
    record: Callable[[str, dict[str, Any], dict[str, Any]], None],
) -> dict[str, Any]:
    """Route one Pi tool call: web tools here, the five shared tools via AgentTools."""
    if name == "web_search":
        result = web_search(fetcher, str(args.get("query", "")), int(args.get("limit") or 5))
        record(name, args, result)
        return result
    if name == "web_fetch":
        result = web_fetch(fetcher, str(args.get("url", "")), int(args.get("max_chars") or 20000))
        record(name, args, result)
        return result
    return tools_call(name, args)


def main() -> int:
    state = json.loads(Path(os.environ["CAMDB_PI_STATE"]).read_text(encoding="utf-8"))
    request: dict[str, Any] = json.load(sys.stdin)
    conn = db.open_database(Path(state["db_path"]), notify=lambda _line: None)
    try:

        def record(name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
            with db.transaction(conn):
                conn.execute(
                    "UPDATE research_run_item SET activity = ? WHERE run_id = ? AND camera_id = ?",
                    (name, state["run_id"], state["camera_id"]),
                )
                conn.execute(
                    "UPDATE research_run SET heartbeat_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
                    " WHERE id = ?",
                    (state["run_id"],),
                )
            log = Path(state["transcript_path"])
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"tool": name, "args": args, "result": result}) + "\n")

        fetcher = fetching.HttpFetcher(impersonate=bool(state.get("impersonate", True)))
        tools = AgentTools(
            conn,
            int(state["camera_id"]),
            int(state["run_id"]),
            Path(state["datasheets_dir"]),
            fetcher,
            str(state["manufacturer"]),
            record=record,
        )
        result = dispatch(
            str(request["tool"]), dict(request.get("args") or {}), fetcher, tools.call, record
        )
        print(json.dumps(result))  # noqa: T201 - stdout is the tool protocol channel
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
