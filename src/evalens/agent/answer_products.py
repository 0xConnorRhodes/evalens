"""Answer products: outside research services that answer a camera's fields.

Two products are supported, each called directly over its REST API so the
request is pinned and every run is priced:

- ``parallel-task``: Parallel Task API (``POST /v1/tasks/runs``) with a
  JSON output schema on a chosen processor (default ``core``). Per-field
  provenance comes back as ``output.basis`` (citations with excerpts,
  reasoning, confidence). The API reports no cost, so a completed run is
  priced from the vendor price table; failed runs are not billed.
- ``exa-agent``: Exa Agent API (``POST /agent/runs``) with ``outputSchema``
  at a fixed effort (default ``medium``). Provenance comes back as
  ``output.grounding`` (per-field citation URLs and confidence, no
  excerpts); cost comes from the run's ``costDollars.total``.

Both get the same request: the camera, the requested fields' registry
definitions, and the research prompt's evidence standard, with an output
schema in which every field is ``{value, quote}`` (the quote is the
verbatim datasheet text the verification pass searches for) plus a
top-level ``datasheet_url``. Keys come from the environment only and are
never stored or logged.
"""

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from evalens.agent import knowledge
from evalens.services import answers
from evalens.services import fields as registry
from evalens.services.errors import UsageError

PRODUCTS = answers.PRODUCTS
PARALLEL_PROCESSORS = ("lite", "base", "core", "pro")
EXA_EFFORTS = ("minimal", "low", "medium", "high", "xhigh")
KEY_VARS = {"parallel-task": "PARALLEL_API_KEY", "exa-agent": "EXA_API_KEY"}
VENDOR = {"parallel-task": "parallel", "exa-agent": "exa"}
#: Fields an answer product never answers: the datasheet is a cache row
#: (``datasheet_url`` stands in for it) and research always writes
#: channel_status as 'inferred' alongside channel_count.
SKIPPED_FIELDS = frozenset({"datasheet", "channel_status"})

# Vendor prices checked 2026-12-28, USD per run. Parallel Task per 1,000
# successful runs: lite $5, base $10, core $25, pro $100 (failed runs are
# not billed; the API response carries no cost). Exa Agent fixed efforts
# per request: minimal $0.012, low $0.025, medium $0.10, high $0.50,
# xhigh $1.00 (the response's costDollars.total is authoritative).
PARALLEL_PRICES = {"lite": 0.005, "base": 0.01, "core": 0.025, "pro": 0.10}
EXA_PRICES = {"minimal": 0.012, "low": 0.025, "medium": 0.10, "high": 0.50, "xhigh": 1.00}

PARALLEL_BASE = "https://api.parallel.ai/v1/tasks/runs"
EXA_BASE = "https://api.exa.ai/agent/runs"
PARALLEL_TERMINAL = frozenset({"completed", "failed", "cancelled"})
EXA_TERMINAL = frozenset({"completed", "failed", "cancelled"})
DEFAULT_TIMEOUT_S = 1800.0

HttpCall = Callable[[str, str, dict[str, str], dict[str, Any] | None], dict[str, Any]]


class ProductHttpError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


def _http(method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None) -> Any:
    req = urllib.request.Request(  # noqa: S310
        url,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310
            data = json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise ProductHttpError(exc.code, exc.read().decode(errors="replace")) from None
    if not isinstance(data, dict):
        raise ValueError("answer product returned a non-object response")
    return data


# ------------------------------------------------------------------ request


@dataclass(frozen=True, slots=True)
class ProductConfig:
    product: str
    parallel_processor: str = "core"
    exa_effort: str = "medium"
    poll_interval_s: float = 5.0
    timeout_s: float = DEFAULT_TIMEOUT_S

    @property
    def vendor(self) -> str:
        return VENDOR[self.product]

    @property
    def tier(self) -> str:
        return self.parallel_processor if self.product == "parallel-task" else self.exa_effort

    @property
    def label(self) -> str:
        """The model label recorded on the run, e.g. ``parallel-task:core``."""
        return f"{self.product}:{self.tier}"

    def options(self) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "answer_product": self.product,
            "poll_interval_s": self.poll_interval_s,
            "timeout_s": self.timeout_s,
            "output_schema": "value+quote per field, datasheet_url",
        }
        if self.product == "parallel-task":
            opts["processor"] = self.parallel_processor
        else:
            opts["effort"] = self.exa_effort
        return opts

    def tool_names(self) -> list[str]:
        return ["parallel.task"] if self.product == "parallel-task" else ["exa.agent"]


def resolve(
    product: str,
    *,
    parallel_processor: str = "core",
    exa_effort: str = "medium",
    env: Mapping[str, str] | None = None,
    require_key: bool = True,
) -> ProductConfig:
    if product not in PRODUCTS:
        raise UsageError(
            f"unknown answer product {product!r}; choose one of {', '.join(PRODUCTS)}",
            fix="evalens research run --runner answer --answer-product parallel-task",
        )
    if parallel_processor not in PARALLEL_PROCESSORS:
        raise UsageError(f"parallel processor must be one of {', '.join(PARALLEL_PROCESSORS)}")
    if exa_effort not in EXA_EFFORTS:
        raise UsageError(f"exa agent effort must be one of {', '.join(EXA_EFFORTS)}")
    if require_key:
        var = KEY_VARS[product]
        environ = os.environ if env is None else env
        if not (environ.get(var) or "").strip():
            raise UsageError(
                f"the {product} answer product needs {var} in the environment",
                fix=f"scripts/bin/with-provider-keys uv run evalens ...  (or export {var})",
            )
    return ProductConfig(product, parallel_processor, exa_effort)


def schema_fields(names: list[str]) -> list[str]:
    return [n for n in names if n not in SKIPPED_FIELDS and n in registry.FIELDS]


def _value_schema(name: str, form_factors: list[str], profiles: list[str]) -> dict[str, Any]:
    spec = registry.get(name)
    kind = spec.type
    if kind is registry.FieldType.REAL:
        return {"type": ["number", "null"]}
    if kind is registry.FieldType.INTEGER:
        return {"type": ["integer", "null"]}
    if kind is registry.FieldType.BOOL:
        return {"type": ["boolean", "null"]}
    if kind is registry.FieldType.CHOICE:
        return {"type": ["string", "null"], "enum": [*spec.choices, None]}
    if kind is registry.FieldType.LOOKUP and name == "form_factor":
        return {"type": ["string", "null"], "enum": [*form_factors, None]}
    if kind is registry.FieldType.LIST:
        items: dict[str, Any] = {"type": "string"}
        if name == "onvif_profiles":
            items["enum"] = profiles
        return {"type": ["array", "null"], "items": items}
    return {"type": ["string", "null"]}


def output_schema(names: list[str], form_factors: list[str], profiles: list[str]) -> dict[str, Any]:
    props: dict[str, Any] = {
        "datasheet_url": {
            "type": ["string", "null"],
            "description": "URL of the manufacturer datasheet PDF the values were read from.",
        }
    }
    for name in schema_fields(names):
        spec = registry.get(name)
        props[name] = {
            "type": "object",
            "description": spec.research_hint or spec.label,
            "properties": {
                "value": _value_schema(name, form_factors, profiles),
                "quote": {
                    "type": ["string", "null"],
                    "description": "Short verbatim text from the datasheet that states the value.",
                },
            },
            "required": ["value", "quote"],
            "additionalProperties": False,
        }
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


def _section(markdown: str, heading: str) -> str:
    start = markdown.find(f"## {heading}")
    if start < 0:
        return ""
    rest = markdown[start:]
    end = rest.find("\n## ", 3)
    return (rest if end < 0 else rest[:end]).strip()


EVIDENCE_STANDARD = """# Evidence standard

- Use the manufacturer's official datasheet for this exact model. A series
  datasheet that names this model is fine; use this model's own row or
  column. A distributor copy of the manufacturer's PDF is the same
  datasheet. Marketing pages and retailer listings are not evidence.
- For every field, give the value and a short verbatim quote from the
  datasheet that states it. Quote exactly: the quote is checked against
  the datasheet's text.
- Never guess a value the datasheet does not state. When it does not
  state a field, return null for both value and quote.
- Set datasheet_url to the URL of the datasheet PDF you used, or null
  when no datasheet could be found."""


def instructions(manufacturer: str, model: str, names: list[str]) -> str:
    """The task text: camera, field definitions, and the evidence standard."""
    reading = _section(knowledge.procedure_prompt(), "Reading values")
    parts = [
        f"# Task\n\nResearch ONE camera model from its manufacturer's datasheet: "
        f"{manufacturer} {model}.\n\nFields:\n{knowledge.field_guidance(schema_fields(names))}",
        EVIDENCE_STANDARD,
    ]
    if reading:
        parts.append(reading)
    return "\n\n".join(parts)


def template_hash() -> str:
    """A stable hash of the request template, recorded as the run's prompt hash."""
    import hashlib

    text = EVIDENCE_STANDARD + _section(knowledge.procedure_prompt(), "Reading values")
    return hashlib.sha256(text.encode()).hexdigest()


def build_request(
    cfg: ProductConfig,
    manufacturer: str,
    model: str,
    names: list[str],
    form_factors: list[str],
    profiles: list[str],
) -> dict[str, Any]:
    text = instructions(manufacturer, model, names)
    schema = output_schema(names, form_factors, profiles)
    if cfg.product == "parallel-task":
        return {
            "input": text,
            "processor": cfg.parallel_processor,
            "task_spec": {"output_schema": {"type": "json", "json_schema": schema}},
        }
    return {"query": text, "effort": cfg.exa_effort, "outputSchema": schema}


# ------------------------------------------------------------------ parsing


@dataclass
class ProductResult:
    status: str  # the provider's terminal status, or 'error' / 'timeout'
    provider_run_id: str | None
    response: dict[str, Any] | None
    values: list[answers.AnswerValue] = field(default_factory=list)
    datasheet_url: str | None = None
    cost_usd: float = 0.0
    cost_source: str | None = None
    error_kind: str | None = None  # 'auth', 'rate_limit', or None
    note: str = ""
    calls: int = 0


def _merge_provenance(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Group per-field basis/grounding entries by top-level field name."""
    out: dict[str, dict[str, Any]] = {}
    rank: dict[str, int] = {}
    for entry in entries:
        # Parallel names "field" or "field.value"; Exa prefixes the output
        # key: "structured.field.value".
        path = str(entry.get("field") or "").removeprefix("structured.")
        top = path.split(".", 1)[0]
        if not top:
            continue
        slot = out.setdefault(top, {"citations": [], "reasoning": [], "confidence": None})
        for citation in entry.get("citations") or []:
            url = citation.get("url")
            if not url:
                continue
            found = next((c for c in slot["citations"] if c["url"] == url), None)
            if found is None:
                found = {"url": url, "title": citation.get("title"), "excerpts": []}
                slot["citations"].append(found)
            for excerpt in citation.get("excerpts") or []:
                if excerpt not in found["excerpts"]:
                    found["excerpts"].append(excerpt)
        reasoning = entry.get("reasoning")
        if reasoning:
            slot["reasoning"].append(str(reasoning))
        # Confidence: the field's own entry, then its value, then anything.
        level = 0 if path == top else 1 if path == f"{top}.value" else 2
        if entry.get("confidence") and level < rank.get(top, 3):
            slot["confidence"] = entry.get("confidence")
            rank[top] = level
    return out


def parse_content(
    content: Mapping[str, Any], basis: list[dict[str, Any]], names: list[str]
) -> tuple[list[answers.AnswerValue], str | None]:
    """Structured output plus per-field provenance -> answer values."""
    grouped = _merge_provenance(basis)
    url = content.get("datasheet_url")
    datasheet_url = (
        url if isinstance(url, str) and url.startswith(("http://", "https://")) else None
    )
    values: list[answers.AnswerValue] = []
    for name in schema_fields(names):
        raw = content.get(name)
        if isinstance(raw, Mapping):
            raw_value, quote = raw.get("value"), raw.get("quote")
        else:  # a product that flattened the object
            raw_value, quote = raw, None
        value, valid = answers.normalize_value(name, raw_value)
        prov = grouped.get(name, {"citations": [], "reasoning": [], "confidence": None})
        provenance = {
            "quote": quote if isinstance(quote, str) and quote.strip() else None,
            "citations": prov["citations"],
            "reasoning": " ".join(prov["reasoning"]) or None,
            "confidence": prov["confidence"],
            "raw_value": raw_value,
            "datasheet_url": datasheet_url,
        }
        values.append(answers.AnswerValue(name, value, valid, provenance))
    return values, datasheet_url


def parse_parallel(
    result: Mapping[str, Any], names: list[str]
) -> tuple[list[answers.AnswerValue], str | None]:
    output = result.get("output") or {}
    content = output.get("content")
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except json.JSONDecodeError:
            content = {}
    if not isinstance(content, Mapping):
        content = {}
    return parse_content(content, list(output.get("basis") or []), names)


def parse_exa(
    run: Mapping[str, Any], names: list[str]
) -> tuple[list[answers.AnswerValue], str | None]:
    output = run.get("output") or {}
    structured = output.get("structured")
    if not isinstance(structured, Mapping):
        structured = {}
    return parse_content(structured, list(output.get("grounding") or []), names)


def _error_kind(exc: ProductHttpError) -> str | None:
    if exc.status in (401, 403):
        return "auth"
    if exc.status == 402:
        return "auth"  # out of credit: no later camera can succeed either
    if exc.status == 429:
        return "rate_limit"
    return None


# ------------------------------------------------------------------ clients


@dataclass
class ProductClient:
    cfg: ProductConfig
    env: Mapping[str, str] = field(default_factory=lambda: os.environ)
    http: HttpCall = _http
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.env[KEY_VARS[self.cfg.product]]}

    def run(self, request: dict[str, Any], names: list[str]) -> ProductResult:
        try:
            if self.cfg.product == "parallel-task":
                return self._parallel(request, names)
            return self._exa(request, names)
        except ProductHttpError as exc:
            return ProductResult(
                "error",
                None,
                {"http_status": exc.status, "body": exc.body[:4000]},
                error_kind=_error_kind(exc),
                note=f"{self.cfg.product} {exc}",
            )
        except (OSError, ValueError) as exc:
            return ProductResult(
                "error", None, None, note=f"{self.cfg.product} {type(exc).__name__}: {exc}"
            )

    def _poll(
        self, url: str, terminal: frozenset[str], first: dict[str, Any]
    ) -> tuple[dict[str, Any], int, bool]:
        """GET ``url`` until its status is terminal: (last body, calls, timed out)."""
        deadline = self.clock() + self.cfg.timeout_s
        body, calls = first, 0
        while str(body.get("status")) not in terminal:
            if self.clock() >= deadline:
                return body, calls, True
            self.sleep(self.cfg.poll_interval_s)
            body = self.http("GET", url, self._headers(), None)
            calls += 1
        return body, calls, False

    def _parallel(self, request: dict[str, Any], names: list[str]) -> ProductResult:
        created = self.http("POST", PARALLEL_BASE, self._headers(), request)
        run_id = str(created.get("run_id") or "")
        if not run_id:
            return ProductResult("error", None, created, note="parallel-task returned no run_id")
        status_url = f"{PARALLEL_BASE}/{run_id}"
        run, calls, timed_out = self._poll(status_url, PARALLEL_TERMINAL, created)
        if timed_out:
            return ProductResult(
                "timeout",
                run_id,
                run,
                note=f"parallel-task run {run_id} still {run.get('status')} after"
                f" {self.cfg.timeout_s:.0f}s",
                calls=calls + 1,
            )
        status = str(run.get("status"))
        if status != "completed":
            err = run.get("error") or {}
            return ProductResult(
                status,
                run_id,
                run,
                note=f"parallel-task run {status}: {err.get('message') if err else ''}".strip(),
                calls=calls + 1,
            )
        result = self.http("GET", f"{status_url}/result", self._headers(), None)
        values, datasheet_url = parse_parallel(result, names)
        return ProductResult(
            "completed",
            run_id,
            result,
            values,
            datasheet_url,
            cost_usd=PARALLEL_PRICES[self.cfg.parallel_processor],
            cost_source="price_table",
            calls=calls + 2,
        )

    def _exa(self, request: dict[str, Any], names: list[str]) -> ProductResult:
        created = self.http("POST", EXA_BASE, self._headers(), request)
        run_id = str(created.get("id") or "")
        if not run_id:
            return ProductResult("error", None, created, note="exa-agent returned no run id")
        run, calls, timed_out = self._poll(f"{EXA_BASE}/{run_id}", EXA_TERMINAL, created)
        cost, source = _exa_cost(run, self.cfg.exa_effort)
        if timed_out:
            try:
                run = self.http("POST", f"{EXA_BASE}/{run_id}/cancel", self._headers(), {})
                calls += 1
            except (ProductHttpError, OSError, ValueError):
                pass
            cost, source = _exa_cost(run, self.cfg.exa_effort)
            return ProductResult(
                "timeout",
                run_id,
                run,
                cost_usd=cost,
                cost_source=source,
                note=f"exa-agent run {run_id} not finished after {self.cfg.timeout_s:.0f}s;"
                " cancelled",
                calls=calls + 1,
            )
        status = str(run.get("status"))
        if status != "completed":
            err = run.get("error") or {}
            return ProductResult(
                status,
                run_id,
                run,
                cost_usd=cost,
                cost_source=source,
                note=f"exa-agent run {status}: {err.get('message') if err else ''}".strip(),
                calls=calls + 1,
            )
        values, datasheet_url = parse_exa(run, names)
        return ProductResult(
            "completed",
            run_id,
            run,
            values,
            datasheet_url,
            cost_usd=cost,
            cost_source=source,
            calls=calls + 1,
        )


def _exa_cost(run: Mapping[str, Any], effort: str) -> tuple[float, str]:
    cost = run.get("costDollars")
    if isinstance(cost, Mapping) and isinstance(cost.get("total"), int | float):
        return float(cost["total"]), "api"
    if str(run.get("status")) == "completed":
        return EXA_PRICES[effort], "price_table"
    return 0.0, "price_table"
