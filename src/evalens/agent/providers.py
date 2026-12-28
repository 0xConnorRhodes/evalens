"""Selectable web search and fetch providers for research runs.

Exa and Parallel are called directly so parameters are pinned and every
call can be counted and priced. Keys come from the environment only and
are never stored or logged.
"""

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from evalens.services.errors import UsageError

SEARCH_PROVIDERS = ("anthropic", "exa", "parallel", "open-websearch")
FETCH_PROVIDERS = ("anthropic", "exa", "parallel", "open-websearch", "none")
EXA_SEARCH_TYPES = ("lite", "auto", "deep-lite", "deep")
PARALLEL_SEARCH_MODES = ("turbo", "fast", "basic", "advanced")
PARALLEL_EXTRACT_MODES = ("fast", "advanced")
MAX_RESULTS = 10
MAX_EXCERPT_CHARS = 2000
MAX_FETCH_CHARS = 12000

# Vendor prices checked 2026-12-21, USD per request unless noted. Request
# shapes checked against the live APIs 2026-12-28.
# Exa: lite $4/1000, auto $7/1000, deep-lite/deep $12-15/1000 (use 12/15),
# contents $1/1000 pages. Parallel: turbo/fast $1/1000, basic/advanced
# $5/1000, extract fast $1/1000 URLs, advanced $5/1000 URLs.
PRICES = {
    ("exa", "search", "lite"): 0.004,
    ("exa", "search", "auto"): 0.007,
    ("exa", "search", "deep-lite"): 0.012,
    ("exa", "search", "deep"): 0.015,
    ("exa", "fetch", ""): 0.001,
    ("parallel", "search", "turbo"): 0.001,
    ("parallel", "search", "fast"): 0.001,
    ("parallel", "search", "basic"): 0.005,
    ("parallel", "search", "advanced"): 0.005,
    ("parallel", "fetch", "fast"): 0.001,
    ("parallel", "fetch", "advanced"): 0.005,
}

HttpPost = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]


def _post(url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(  # noqa: S310
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310
        data = json.loads(resp.read().decode())
    if not isinstance(data, dict):
        raise ValueError("provider returned a non-object response")
    return data


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    search: str
    fetch: str
    exa_search_type: str = "auto"
    parallel_search_mode: str = "basic"
    parallel_extract_mode: str = "fast"
    open_websearch_engines: tuple[str, ...] = ("bing",)

    def options(self) -> dict[str, Any]:
        return {
            "exa_search_type": self.exa_search_type,
            "parallel_search_mode": self.parallel_search_mode,
            "parallel_extract_mode": self.parallel_extract_mode,
            "open_websearch_engines": list(self.open_websearch_engines),
            "max_results": MAX_RESULTS,
            "max_excerpt_chars": MAX_EXCERPT_CHARS,
            "max_fetch_chars": MAX_FETCH_CHARS,
        }

    def tool_names(self, runner: str) -> list[str]:
        """The actual runner allowlist: web tools plus the five evalens tools."""
        names: list[str] = []
        if self.search == "anthropic":
            names.append("WebSearch")
        elif self.search in ("exa", "parallel"):
            names.append("web_search" if runner == "pi" else "mcp__evalens__web_search")
        elif self.search == "open-websearch":
            names.append(
                "open_websearch_search" if runner == "pi" else "mcp__open-websearch__search"
            )
        if self.fetch == "anthropic":
            names.append("WebFetch")
        elif self.fetch in ("exa", "parallel"):
            names.append("web_fetch" if runner == "pi" else "mcp__evalens__web_fetch")
        elif self.fetch == "open-websearch":
            names.append(
                "open_websearch_fetchwebcontent"
                if runner == "pi"
                else "mcp__open-websearch__fetchWebContent"
            )
        prefix = "" if runner == "pi" else "mcp__evalens__"
        five = [
            prefix + n
            for n in (
                "fetch_datasheet",
                "read_datasheet",
                "search_datasheet",
                "set_fields",
                "finish",
            )
        ]
        return [*five, *names] if runner == "pi" else [*names, *five]

    def guidance(self) -> str:
        lines = ["# Web tools", ""]
        if self.search == "parallel":
            lines.append(
                "web_search takes an objective (a natural language goal) plus "
                "search_queries (1 to 5 short keyword queries). Write both; do "
                "not repeat the objective as the only query."
            )
        elif self.search == "exa":
            lines.append("web_search takes one query string.")
        elif self.search == "anthropic":
            lines.append("Use WebSearch to find pages.")
        elif self.search == "open-websearch":
            lines.append("Use the open-websearch search tool to find pages.")
        if self.fetch == "none":
            lines.append("There is no general page fetch tool in this run.")
        elif self.fetch in ("exa", "parallel"):
            lines.append("web_fetch takes one URL and returns page text.")
        elif self.fetch == "anthropic":
            lines.append("Use WebFetch to read a page.")
        elif self.fetch == "open-websearch":
            lines.append("Use the open-websearch fetch tool to read a page.")
        lines.append(
            "Search and fetch only help find the datasheet. Field values still "
            "require a cached datasheet page and a verbatim quote."
        )
        return "\n".join(lines)


def resolve(
    runner: str,
    search: str = "",
    fetch: str = "",
    *,
    exa_search_type: str = "auto",
    parallel_search_mode: str = "basic",
    parallel_extract_mode: str = "fast",
    engines: str = "bing",
    env: Mapping[str, str] | None = None,
    require_keys: bool = True,
) -> ProviderConfig:
    default = "anthropic" if runner == "claude" else "open-websearch"
    cfg = ProviderConfig(
        search=search or default,
        fetch=fetch or default,
        exa_search_type=exa_search_type or "auto",
        parallel_search_mode=parallel_search_mode or "basic",
        parallel_extract_mode=parallel_extract_mode or "fast",
        open_websearch_engines=tuple(e.strip() for e in engines.split(",") if e.strip())
        or ("bing",),
    )
    if cfg.search not in SEARCH_PROVIDERS:
        raise UsageError(f"research.search must be one of {', '.join(SEARCH_PROVIDERS)}")
    if cfg.fetch not in FETCH_PROVIDERS:
        raise UsageError(f"research.fetch must be one of {', '.join(FETCH_PROVIDERS)}")
    if runner == "pi" and "anthropic" in (cfg.search, cfg.fetch):
        raise UsageError("the anthropic search/fetch provider needs the claude runner")
    if cfg.exa_search_type not in EXA_SEARCH_TYPES:
        raise UsageError(f"exa search type must be one of {', '.join(EXA_SEARCH_TYPES)}")
    if cfg.parallel_search_mode not in PARALLEL_SEARCH_MODES:
        raise UsageError(f"parallel search mode must be one of {', '.join(PARALLEL_SEARCH_MODES)}")
    if cfg.parallel_extract_mode not in PARALLEL_EXTRACT_MODES:
        raise UsageError(
            f"parallel extract mode must be one of {', '.join(PARALLEL_EXTRACT_MODES)}"
        )
    if require_keys:
        environ = os.environ if env is None else env
        for provider, var in (("exa", "EXA_API_KEY"), ("parallel", "PARALLEL_API_KEY")):
            if provider in (cfg.search, cfg.fetch) and not (environ.get(var) or "").strip():
                raise UsageError(
                    f"the {provider} provider needs {var} in the environment",
                    fix=f"export {var}=<redacted>",
                )
    return cfg


@dataclass
class CallRecord:
    provider: str
    operation: str  # search or fetch
    ok: bool
    cost_usd: float
    latency_s: float
    error: str | None = None


@dataclass
class ProviderTools:
    cfg: ProviderConfig
    env: Mapping[str, str] = field(default_factory=lambda: os.environ)
    post: HttpPost = _post
    records: list[CallRecord] = field(default_factory=list)

    def _call(
        self, provider: str, operation: str, mode: str, fn: Callable[[], dict[str, Any]]
    ) -> dict[str, Any]:
        started = time.monotonic()
        try:
            result = fn()
        except Exception as exc:
            self.records.append(
                CallRecord(provider, operation, False, 0.0, time.monotonic() - started, str(exc))
            )
            return {"error": f"{provider} {operation} failed: {exc}"}
        cost = PRICES.get((provider, operation, mode), 0.0)
        self.records.append(CallRecord(provider, operation, True, cost, time.monotonic() - started))
        return result

    def web_search(self, **args: Any) -> dict[str, Any]:
        if self.cfg.search == "exa":
            query = str(args.get("query") or "")
            return self._call(
                "exa", "search", self.cfg.exa_search_type, lambda: self._exa_search(query)
            )
        if self.cfg.search == "parallel":
            return self._call(
                "parallel",
                "search",
                self.cfg.parallel_search_mode,
                lambda: self._parallel_search(args),
            )
        return {"error": f"web_search is not provided by {self.cfg.search}"}

    def web_fetch(self, url: str = "", **_args: Any) -> dict[str, Any]:
        if self.cfg.fetch == "exa":
            return self._call("exa", "fetch", "", lambda: self._exa_fetch(url))
        if self.cfg.fetch == "parallel":
            return self._call(
                "parallel",
                "fetch",
                self.cfg.parallel_extract_mode,
                lambda: self._parallel_fetch(url),
            )
        return {"error": f"web_fetch is not provided by {self.cfg.fetch}"}

    def _exa_search(self, query: str) -> dict[str, Any]:
        data = self.post(
            "https://api.exa.ai/search",
            {"x-api-key": self.env["EXA_API_KEY"]},
            {
                "query": query,
                "type": self.cfg.exa_search_type,
                "numResults": MAX_RESULTS,
                "contents": {"text": {"maxCharacters": MAX_EXCERPT_CHARS}, "highlights": True},
            },
        )
        results = []
        for item in (data.get("results") or [])[:MAX_RESULTS]:
            text = str(item.get("text") or " ".join(item.get("highlights") or []))
            results.append(
                {
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "excerpt": text[:MAX_EXCERPT_CHARS],
                }
            )
        return {"results": results}

    def _exa_fetch(self, url: str) -> dict[str, Any]:
        data = self.post(
            "https://api.exa.ai/contents",
            {"x-api-key": self.env["EXA_API_KEY"]},
            {"urls": [url], "text": {"maxCharacters": MAX_FETCH_CHARS}},
        )
        items = data.get("results") or []
        if not items:
            return {"error": "exa contents returned no result for that URL"}
        item = items[0]
        return {
            "url": item.get("url", url),
            "title": item.get("title"),
            "text": str(item.get("text") or "")[:MAX_FETCH_CHARS],
        }

    def _parallel_search(self, args: dict[str, Any]) -> dict[str, Any]:
        queries = args.get("search_queries") or []
        if isinstance(queries, str):
            queries = [queries]
        data = self.post(
            "https://api.parallel.ai/v1/search",
            {"x-api-key": self.env["PARALLEL_API_KEY"]},
            {
                "objective": str(args.get("objective") or ""),
                "search_queries": [str(q) for q in queries][:5],
                "mode": self.cfg.parallel_search_mode,
                # The Search API rejects a top-level max_results (HTTP 422).
                "advanced_settings": {"max_results": MAX_RESULTS},
            },
        )
        results = []
        for item in (data.get("results") or [])[:MAX_RESULTS]:
            excerpt = " ".join(str(e) for e in (item.get("excerpts") or []))
            results.append(
                {
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "excerpt": excerpt[:MAX_EXCERPT_CHARS],
                }
            )
        return {"results": results}

    def _parallel_fetch(self, url: str) -> dict[str, Any]:
        data = self.post(
            "https://api.parallel.ai/v1/extract",
            {"x-api-key": self.env["PARALLEL_API_KEY"]},
            {
                "urls": [url],
                "mode": self.cfg.parallel_extract_mode,
                "advanced_settings": {"full_content": {"max_chars_per_result": MAX_FETCH_CHARS}},
            },
        )
        items = data.get("results") or []
        if not items:
            return {"error": "parallel extract returned no result for that URL"}
        item = items[0]
        text = item.get("full_content") or " ".join(str(e) for e in (item.get("excerpts") or []))
        return {
            "url": item.get("url", url),
            "title": item.get("title"),
            "text": str(text)[:MAX_FETCH_CHARS],
        }

    def summary(self, since: int = 0) -> dict[str, Any]:
        """Counts and fees for ``records[since:]`` (all calls by default)."""
        counts: dict[str, int] = {}
        failed: dict[str, int] = {}
        for r in self.records[since:]:
            key = f"{r.provider}.{r.operation}"
            counts[key] = counts.get(key, 0) + 1
            if not r.ok:
                failed[key] = failed.get(key, 0) + 1
        return {
            "counts": counts,
            "failed": failed,
            "external_cost_usd": round(sum(r.cost_usd for r in self.records[since:]), 6),
        }
