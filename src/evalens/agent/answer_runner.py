"""The answer-product runner: one outside research run per camera.

Selected with ``--runner answer --answer-product parallel-task|exa-agent``.
Unlike the claude and pi runners there is no model loop and no evalens
tool use. Per camera it:

1. builds one structured request from the requested fields' registry
   definitions and the research prompt's evidence standard,
2. sends it to the product and polls until the provider run finishes,
3. stores the raw response and every returned value with its provenance,
4. runs the verification pass (:func:`evalens.services.answers.verify`)
   as a separate step: fetch each cited datasheet, extract its pages, and
   search them for the provenance excerpt,
5. writes only the verified values to the camera, as pending agent
   changes with page and excerpt evidence.

The orchestrator owns the run row, the queue, the cost cap and stop
requests, exactly as for the other runners. The run is marked with its
answer product so grading keeps it apart from agent runs.
"""

import hashlib
import time
from collections.abc import Mapping
from typing import Any

from evalens import tracing
from evalens.agent import AgentResult, AgentTask
from evalens.agent import answer_products as products
from evalens.agent.tools import AgentTools
from evalens.services import answers


class AnswerRunner:
    auth_route = "api_key"
    #: The orchestrator's manufacturer-template pre-step fetches a datasheet
    #: before the runner starts; an answer product finds its own sources.
    uses_presteps = False

    def __init__(self, cfg: products.ProductConfig, client: products.ProductClient | None = None):
        self.cfg = cfg
        self.model = cfg.label
        self.client = client or products.ProductClient(cfg)

    def run_telemetry(self) -> dict[str, Any]:
        """Run-level configuration the orchestrator records on ``research_run``."""
        return {
            "search_provider": self.cfg.vendor,
            "fetch_provider": self.cfg.vendor,
            "provider_options": self.cfg.options(),
            "tool_names": self.cfg.tool_names(),
            "answer_product": self.cfg.product,
            "procedure_prompt_hash": products.template_hash(),
            "procedure_prompt_source": "answer-product",
        }

    def run(self, task: AgentTask, tools: AgentTools) -> AgentResult:
        started = time.monotonic()
        conn = tools.conn
        names = products.schema_fields(task.fields)
        request = products.build_request(
            self.cfg,
            task.manufacturer,
            task.model,
            names,
            answers.lookup_values(conn, "form_factor"),
            answers.onvif_profile_codes(conn),
        )
        prompt_text = request.get("input") or request.get("query") or ""
        prompt_hash = hashlib.sha256(str(prompt_text).encode()).hexdigest()
        tools._record(self.cfg.product, {"request": request}, {"status": "sent"})
        with tracing.chain(
            self.cfg.product,
            evalens_product=self.cfg.product,
            evalens_vendor=self.cfg.vendor,
            evalens_camera=f"{task.manufacturer} {task.model}",
        ):
            result = self.client.run(request, names)
        latency = time.monotonic() - started
        answers.store_response(
            conn,
            tools.run_id,
            tools.camera_id,
            product=self.cfg.product,
            provider_run_id=result.provider_run_id,
            status=result.status,
            request=request,
            response=result.response,
            cost_usd=result.cost_usd,
            cost_source=result.cost_source,
            latency_s=latency,
            error=result.note or None,
        )
        answers.record_external_cost(
            conn,
            tools.run_id,
            tools.camera_id,
            {f"{self.cfg.vendor}.{self.cfg.product.split('-')[1]}": 1},
            result.cost_usd,
        )
        tools._record(
            self.cfg.product,
            {"provider_run_id": result.provider_run_id},
            {"status": result.status, "cost_usd": result.cost_usd, "note": result.note},
        )
        if result.status != "completed":
            return AgentResult(
                "failed",
                result.note or f"{self.cfg.product} run {result.status}",
                turns=result.calls,
                cost_usd=0.0,
                external_cost_usd=result.cost_usd,
                duration_s=time.monotonic() - started,
                error=result.error_kind,
                prompt_hash=prompt_hash,
            )
        answers.store_fields(conn, tools.run_id, tools.camera_id, result.values)

        def spanned_record(name: str, args: dict[str, Any], result_entry: dict[str, Any]) -> None:
            tools._record(name, args, result_entry)
            tracing.tool(name, args, result_entry)

        # The verification pass: a distinct step over the stored values.
        with tracing.chain("verification", evalens_product=self.cfg.product):
            report = answers.verify(
                conn,
                tools.run_id,
                tools.camera_id,
                manufacturer=task.manufacturer,
                fetcher=tools.fetcher,
                datasheets_dir=tools.datasheets_dir,
                datasheet_url=result.datasheet_url,
                record=spanned_record,
            )
        written = answers.apply_verified(conn, tools.run_id, tools.camera_id)
        returned = [v for v in result.values if v.value is not None]
        note = (
            f"{self.cfg.product}: {len(returned)}/{len(names)} fields returned,"
            f" {report.verified} verified, {len(written)} written to the camera"
        )
        outcome = _outcome(set(written), set(names))
        return AgentResult(
            outcome,
            note,
            turns=result.calls,
            cost_usd=0.0,
            external_cost_usd=result.cost_usd,
            duration_s=time.monotonic() - started,
            prompt_hash=prompt_hash,
        )


def _outcome(written: set[str], requested: set[str]) -> str:
    if requested and written >= requested:
        return "success"
    return "partial" if written else "failed"


def summarize(rows: list[answers.AnswerRow]) -> Mapping[str, int]:
    """Counts by verification status (for CLI output)."""
    out: dict[str, int] = {
        "verified": 0,
        "unverified": 0,
        "unverifiable": 0,
        "pending": 0,
        "no_value": 0,
    }
    for r in rows:
        if r.value is None:
            out["no_value"] += 1
        out[r.verification] = out.get(r.verification, 0) + 1
    return out
