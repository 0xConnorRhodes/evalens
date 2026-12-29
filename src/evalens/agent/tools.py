"""The agent tools: the single Python implementations behind every runner.

One :class:`AgentTools` is bound to one camera and one run. Each method
returns a JSON-ready dict; expected failures come back as
``{"error": ...}`` so the model can react, instead of raising through
the runner. ``set_fields`` commits immediately (its own transaction, via
the service) as unreviewed agent changes, so partial progress survives a
mid-camera failure.

Evidence discipline: every value except ``datasheet`` itself must carry a
datasheet page number and a short verbatim quote. The service here
mechanically checks the quote against the cited page's extracted text
(:func:`evalens.services.answers.find_excerpt`, the same matcher the
answer-product verification pass uses, falling back to the pages
immediately before and after when the cited page misses) and stores the
outcome as ``quote_verified``.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from evalens import db, tracing
from evalens.services import answers, cameras, datasheets, fetching
from evalens.services.cameras import Evidence
from evalens.services.errors import ServiceError

MAX_PAGE_TEXT = 12000


class AgentTools:
    def __init__(
        self,
        conn: db.Connection,
        camera_id: int,
        run_id: int,
        datasheets_dir: Path,
        fetcher: fetching.HttpFetcher | fetching.FakeFetcher,
        manufacturer: str,
        *,
        record: Callable[[str, dict[str, Any], dict[str, Any]], None] | None = None,
        provider_tools: Any = None,
    ) -> None:
        self.conn = conn
        self.camera_id = camera_id
        self.run_id = run_id
        self.datasheets_dir = datasheets_dir
        self.fetcher = fetcher
        self.manufacturer = manufacturer
        self._record = record or (lambda name, args, result: None)
        self.provider_tools = provider_tools
        self.finished: tuple[str, str] | None = None
        self.calls = 0
        self._persisted = 0  # provider records already added to the run item

    # -------------------------------------------------------------- plumbing
    def _done(self, name: str, args: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        self._record(name, args, result)
        tracing.tool(name, args, result)
        return result

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch by tool name (the fake runner and the Pi tool host use this)."""
        methods: dict[str, Callable[..., dict[str, Any]]] = {
            "fetch_datasheet": self.fetch_datasheet,
            "read_datasheet": self.read_datasheet,
            "search_datasheet": self.search_datasheet,
            "set_fields": self.set_fields,
            "finish": self.finish,
            "web_search": self.web_search,
            "web_fetch": self.web_fetch,
        }
        method = methods.get(name)
        if method is None:
            return {"error": f"unknown tool {name!r}"}
        return method(**args)

    # -------------------------------------------------------------- tools
    def _persist_provider(self) -> None:
        import json as _json

        # Only the calls since the last persist: in-process runners (Claude)
        # keep one ProviderTools for the whole camera, so its records grow
        # across calls, while the Pi tool host starts fresh on every call.
        s = self.provider_tools.summary(self._persisted)
        self._persisted = len(self.provider_tools.records)
        try:
            with db.transaction(self.conn):
                # Accumulate: merge this call's counts and fees into stored.
                row = self.conn.execute(
                    "SELECT external_tool_counts, external_cost_usd FROM research_run_item"
                    " WHERE run_id = ? AND camera_id = ?",
                    (self.run_id, self.camera_id),
                ).fetchone()
                counts = _json.loads(row[0]) if row and row[0] else {}
                for key, n in s["counts"].items():
                    counts[key] = counts.get(key, 0) + n
                cost = (
                    round((row[1] or 0.0) + s["external_cost_usd"], 6)
                    if row
                    else s["external_cost_usd"]
                )
                self.conn.execute(
                    "UPDATE research_run_item SET external_tool_counts = ?,"
                    " external_cost_usd = ? WHERE run_id = ? AND camera_id = ?",
                    (_json.dumps(counts), cost, self.run_id, self.camera_id),
                )
        except Exception:  # noqa: S110 - telemetry must not break the tool call
            pass

    def web_search(self, **args: Any) -> dict[str, Any]:
        if self.provider_tools is None:
            return self._done("web_search", args, {"error": "no web search provider configured"})
        result = self.provider_tools.web_search(**args)
        self._persist_provider()
        return self._done("web_search", args, result)

    def web_fetch(self, url: str = "", **args: Any) -> dict[str, Any]:
        if self.provider_tools is None:
            return self._done("web_fetch", args, {"error": "no web fetch provider configured"})
        result = self.provider_tools.web_fetch(url)
        self._persist_provider()
        return self._done("web_fetch", {"url": url}, result)

    def fetch_datasheet(self, url: str) -> dict[str, Any]:
        args = {"url": url}
        try:
            outcome = datasheets.fetch_and_cache(
                self.conn, url, self.manufacturer, self.fetcher, self.datasheets_dir
            )
        except ServiceError as exc:
            return self._done("fetch_datasheet", args, {"error": exc.message})
        record = outcome.datasheet
        result: dict[str, Any] = {
            "datasheet_id": record.id,
            "page_count": record.page_count,
            "fetched_via": record.fetched_via,
            "cached": not outcome.created,
            "scanned": outcome.scanned,
        }
        if outcome.scanned:
            result["error"] = "scanned, no text: the PDF has no text layer"
            return self._done("fetch_datasheet", args, result)
        try:
            cameras.set_fields(
                self.conn, self.camera_id, {"datasheet": record.id}, "agent", self.run_id
            )
        except ServiceError as exc:
            result["error"] = exc.message
        return self._done("fetch_datasheet", args, result)

    def read_datasheet(self, datasheet_id: int, pages: list[int] | None = None) -> dict[str, Any]:
        args = {"datasheet_id": datasheet_id, "pages": pages}
        try:
            found = datasheets.read_pages(self.conn, int(datasheet_id), pages)
        except ServiceError as exc:
            return self._done("read_datasheet", args, {"error": exc.message})
        return self._done(
            "read_datasheet",
            args,
            {
                "datasheet_id": int(datasheet_id),
                "pages": [{"page": p, "text": t[:MAX_PAGE_TEXT]} for p, t in found],
            },
        )

    def search_datasheet(self, query: str, datasheet_id: int | None = None) -> dict[str, Any]:
        args = {"query": query, "datasheet_id": datasheet_id}
        try:
            if datasheet_id is not None:
                hits = [
                    {"datasheet_id": int(datasheet_id), "page": p, "excerpt": t[:600]}
                    for p, t in datasheets.search_pages(self.conn, int(datasheet_id), query)
                ]
            else:
                hits = []
                for record in datasheets.find_model_candidates(self.conn, query):
                    for p, t in datasheets.search_pages(self.conn, record.id, query):
                        hits.append({"datasheet_id": record.id, "page": p, "excerpt": t[:600]})
        except ServiceError as exc:
            return self._done("search_datasheet", args, {"error": exc.message})
        return self._done("search_datasheet", args, {"hits": hits})

    def set_fields(self, values: dict[str, Any]) -> dict[str, Any]:
        args = {"values": values}
        if not isinstance(values, dict) or not values:
            return self._done("set_fields", args, {"error": "values must be a non-empty object"})
        plain: dict[str, object] = {}
        evidence: dict[str, Evidence] = {}
        for name, spec in values.items():
            if name == "datasheet":
                if isinstance(spec, dict):
                    plain[name] = spec.get("value")
                else:
                    plain[name] = spec
                continue
            if not isinstance(spec, dict) or "value" not in spec:
                return self._done(
                    "set_fields",
                    args,
                    {"error": f"{name}: give an object with value, page, and quote"},
                )
            page, quote = spec.get("page"), spec.get("quote")
            if not isinstance(page, int) or not isinstance(quote, str) or not quote.strip():
                return self._done(
                    "set_fields",
                    args,
                    {"error": f"{name}: a page number and a verbatim quote are required"},
                )
            plain[name] = spec["value"]
            evidence[name] = Evidence(page, quote, None)  # verified below
        # The datasheet link lands first: the database trigger requires it
        # before any other agent field write for the camera.
        try:
            if "datasheet" in plain:
                cameras.set_fields(
                    self.conn,
                    self.camera_id,
                    {"datasheet": plain.pop("datasheet")},
                    "agent",
                    self.run_id,
                )
            verified: dict[str, Evidence] = {}
            for name, ev in evidence.items():
                if ev.source_page is None or ev.source_quote is None:
                    raise ValueError(f"{name}: evidence is missing its page or quote")
                found = self._verify(ev)
                verified[name] = Evidence(ev.source_page, ev.source_quote, found)
            changes = cameras.set_fields(
                self.conn, self.camera_id, plain, "agent", self.run_id, verified
            )
        except ServiceError as exc:
            return self._done("set_fields", args, {"error": exc.message})
        except Exception as exc:  # database hard rules raise sqlite errors via the service
            return self._done("set_fields", args, {"error": f"{type(exc).__name__}: {exc}"})
        return self._done(
            "set_fields",
            args,
            {
                "changed": [c.field for c in changes],
                "quote_verified": {
                    c.field: c.quote_verified for c in changes if c.field in verified
                },
            },
        )

    def _verify(self, ev: Evidence) -> bool:
        row = self.conn.execute(
            "SELECT datasheet_id FROM camera WHERE id = ?", (self.camera_id,)
        ).fetchone()
        if row is None or row[0] is None:
            return False
        try:
            pages = datasheets.read_pages(self.conn, int(row[0]))
        except ServiceError:
            return False
        cited = ev.source_page or 0
        nearby = [(p, t) for p, t in pages if abs(p - cited) <= 1]
        return answers.find_excerpt(nearby, [ev.source_quote or ""]) is not None

    def finish(self, outcome: str, note: str = "") -> dict[str, Any]:
        if outcome not in ("success", "partial", "failed"):
            return self._done("finish", {"outcome": outcome}, {"error": "bad outcome"})
        self.finished = (outcome, note)
        return self._done("finish", {"outcome": outcome, "note": note}, {"finished": True})
