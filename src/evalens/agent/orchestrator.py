"""The research orchestrator: works the queue one camera at a time.

Deterministic code owns control flow: per camera,
the pre-steps run before any model call (manufacturer URL templates, then
a full-text search of the cached datasheets for the model string), then
one fresh runner invocation. Each ``set_fields`` commits immediately as
unreviewed changes. A camera whose invocation fails twice (counted across
runs) lands in review with the failure note and its requests cleared.
Runs are bounded by ``--limit`` and ``--max-cost``; ``research stop`` and
Ctrl-C end the run after the current camera. Transcripts land in
``<data dir>/logs/runs/<run id>/`` and are pruned after 30 days.
"""

import dataclasses
import hashlib
import json
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from evalens import __version__, db, tracing
from evalens.agent import AgentResult, AgentRunner, AgentTask, knowledge
from evalens.agent.providers import ProviderConfig, ProviderTools
from evalens.agent.tools import AgentTools
from evalens.services import cameras, datasheets, fetching, research, status

TRANSCRIPT_DAYS = 30


@dataclass(frozen=True, slots=True)
class RunSummary:
    run_id: int
    status: str
    done: int
    failed: int
    skipped: int
    cost_usd: float
    model_cost_usd: float = 0.0
    external_cost_usd: float = 0.0
    error: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


class Orchestrator:
    def __init__(
        self,
        conn: db.Connection,
        *,
        data_dir: Path,
        datasheets_dir: Path,
        fetcher: fetching.HttpFetcher | fetching.FakeFetcher,
        runner: AgentRunner,
        config_dir: Path | None = None,
        limit: int | None = None,
        max_cost: float | None = None,
        camera_ids: list[int] | None = None,
        progress: Callable[[dict[str, Any]], None] | None = None,
        providers: ProviderConfig | None = None,
        prompt_options: knowledge.PromptOptions | None = None,
        runner_name: str = "",
    ) -> None:
        self.conn = conn
        self.data_dir = data_dir
        self.datasheets_dir = datasheets_dir
        self.fetcher = fetcher
        self.runner = runner
        self.config_dir = config_dir
        self.limit = limit
        self.max_cost = max_cost
        self.camera_ids = camera_ids
        self.progress = progress or (lambda event: None)
        self.providers = providers
        self.prompt_options = prompt_options or knowledge.PromptOptions()
        self.prompt_options.validate()
        self.runner_name = runner_name
        self._events: list[dict[str, Any]] = []

    # ------------------------------------------------------------ recording
    def _emit(self, event: dict[str, Any]) -> None:
        self._events.append(event)
        self.progress(event)

    def _prune_transcripts(self) -> None:
        root = self.data_dir / "logs" / "runs"
        if not root.is_dir():
            return
        cutoff = datetime.now(UTC) - timedelta(days=TRANSCRIPT_DAYS)
        for child in root.iterdir():
            if child.is_dir() and datetime.fromtimestamp(child.stat().st_mtime, UTC) < cutoff:
                shutil.rmtree(child, ignore_errors=True)

    def _cancel_requested(self, run_id: int) -> bool:
        row = self.conn.execute(
            "SELECT cancel_requested FROM research_run WHERE id = ?", (run_id,)
        ).fetchone()
        return bool(row and row[0])

    # ------------------------------------------------------------ main loop
    def run(self) -> RunSummary:
        conn = self.conn
        self._prune_transcripts()
        queue = research.queue(conn)
        if self.camera_ids is not None:
            wanted = set(self.camera_ids)
            queue = [entry for entry in queue if entry.camera_id in wanted]
        if self.limit is not None:
            queue = queue[: self.limit]
        with db.transaction(conn):
            procedure, source = self.prompt_options.procedure()
            cfg = self.providers
            config: dict[str, Any] = {
                "search_provider": cfg.search if cfg else None,
                "fetch_provider": cfg.fetch if cfg else None,
                "provider_options": cfg.options() if cfg else None,
                "tool_names": cfg.tool_names(self.runner_name) if cfg else None,
                "answer_product": None,
                "procedure_prompt_hash": hashlib.sha256(procedure.encode()).hexdigest(),
                "procedure_prompt_source": source,
            }
            # A runner that is not a model loop (the answer-product runner)
            # describes its own configuration.
            telemetry = getattr(self.runner, "run_telemetry", None)
            if callable(telemetry):
                config.update(telemetry())
            cur = conn.execute(
                "INSERT INTO research_run (status, pid, model, auth_route, max_cost_usd,"
                " heartbeat_at, runner, search_provider, fetch_provider, provider_options,"
                " tool_names, procedure_prompt_hash, procedure_prompt_source,"
                " manufacturer_prompt_mode, evalens_version, answer_product)"
                " VALUES ('running', ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
                " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    os.getpid(),
                    self.runner.model,
                    self.runner.auth_route,
                    self.max_cost,
                    self.runner_name or None,
                    config["search_provider"],
                    config["fetch_provider"],
                    None
                    if config["provider_options"] is None
                    else json.dumps(config["provider_options"]),
                    None if config["tool_names"] is None else json.dumps(config["tool_names"]),
                    config["procedure_prompt_hash"],
                    config["procedure_prompt_source"],
                    self.prompt_options.manufacturer_mode,
                    __version__,
                    config["answer_product"],
                ),
            )
            run_id = int(cur.lastrowid or 0)
            for entry in queue:
                conn.execute(
                    "INSERT INTO research_run_item (run_id, camera_id) VALUES (?, ?)",
                    (run_id, entry.camera_id),
                )
        self._emit(
            {
                "event": "run_started",
                "run": run_id,
                "cameras": len(queue),
                "model": self.runner.model,
                "auth_route": self.runner.auth_route,
            }
        )
        done = failed = skipped = 0
        spent = 0.0
        model_spent = 0.0
        external_spent = 0.0
        run_status = "completed"
        run_error: str | None = None
        durations: list[float] = []
        for index, entry in enumerate(queue):
            if self._cancel_requested(run_id):
                run_status = "cancelled"
                skipped += len(queue) - index
                for rest in queue[index:]:
                    self._finish_item(run_id, rest.camera_id, "skipped", "run cancelled")
                break
            if self.max_cost is not None and spent >= self.max_cost:
                skipped += len(queue) - index
                for rest in queue[index:]:
                    self._finish_item(run_id, rest.camera_id, "skipped", "max cost reached")
                self._emit(
                    {
                        "event": "max_cost",
                        "run": run_id,
                        "spent_usd": round(spent, 4),
                        "model_cost_usd": round(model_spent, 4),
                        "external_cost_usd": round(external_spent, 4),
                    }
                )
                break
            remaining = len(queue) - index
            eta = None
            if durations:
                eta = round(sum(durations) / len(durations) * remaining, 1)
            self._emit(
                {
                    "event": "camera_started",
                    "run": run_id,
                    "camera": entry.camera_id,
                    "manufacturer": entry.manufacturer,
                    "model": entry.model,
                    "remaining": remaining,
                    "eta_s": eta,
                    "projected_cost_usd": round(spent / max(done + failed, 1) * len(queue), 4)
                    if (done + failed)
                    else None,
                }
            )
            started = time.monotonic()
            outcome = self._work_camera(run_id, entry)
            durations.append(time.monotonic() - started)
            spent += (outcome.cost_usd or 0.0) + (outcome.external_cost_usd or 0.0)
            model_spent += outcome.cost_usd or 0.0
            external_spent += outcome.external_cost_usd or 0.0
            if outcome.state == "done":
                done += 1
            elif outcome.state == "failed":
                failed += 1
            self._emit(
                {
                    "event": "camera_finished",
                    "run": run_id,
                    "camera": entry.camera_id,
                    "state": outcome.state,
                    "message": outcome.message,
                    "cost_usd": outcome.cost_usd,
                }
            )
            if outcome.fatal is not None:
                run_status = "failed"
                run_error = outcome.fatal
                skipped += len(queue) - index - 1
                for rest in queue[index + 1 :]:
                    self._finish_item(run_id, rest.camera_id, "skipped", outcome.fatal)
                break
        with db.transaction(conn):
            self.conn.execute(
                "UPDATE research_run SET status = ?, error = ?,"
                " finished_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
                " heartbeat_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                (run_status, run_error, run_id),
            )
        self._emit(
            {
                "event": "run_finished",
                "run": run_id,
                "status": run_status,
                "done": done,
                "failed": failed,
                "skipped": skipped,
                "cost_usd": round(spent, 4),
                "model_cost_usd": round(model_spent, 4),
                "external_cost_usd": round(external_spent, 4),
            }
        )
        tracing.flush()
        return RunSummary(
            run_id,
            run_status,
            done,
            failed,
            skipped,
            round(spent, 4),
            round(model_spent, 4),
            round(external_spent, 4),
            run_error,
            self._events,
        )

    # ------------------------------------------------------------ one camera
    @dataclass(frozen=True, slots=True)
    class _Outcome:
        state: str
        message: str | None
        cost_usd: float | None
        external_cost_usd: float | None = None
        fatal: str | None = None

    def _finish_item(self, run_id: int, camera_id: int, state: str, message: str | None) -> None:
        with db.transaction(self.conn):
            self.conn.execute(
                "UPDATE research_run_item SET state = ?, message = ?,"
                " finished_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
                " WHERE run_id = ? AND camera_id = ?",
                (state, message, run_id, camera_id),
            )
            self.conn.execute(
                "UPDATE research_run SET heartbeat_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
                " WHERE id = ?",
                (run_id,),
            )

    def _work_camera(self, run_id: int, entry: research.QueueEntry) -> _Outcome:
        conn = self.conn
        transcript_dir = self.data_dir / "logs" / "runs" / str(run_id)
        transcript_dir.mkdir(parents=True, exist_ok=True)
        transcript_path = transcript_dir / f"{entry.manufacturer}-{entry.model}.jsonl"
        lines: list[str] = []

        def record(name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
            lines.append(json.dumps({"tool": name, "args": args, "result": result}, default=str))
            with db.transaction(conn):
                conn.execute(
                    "UPDATE research_run_item SET activity = ? WHERE run_id = ? AND camera_id = ?",
                    (name, run_id, entry.camera_id),
                )
                conn.execute(
                    "UPDATE research_run SET heartbeat_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
                    " WHERE id = ?",
                    (run_id,),
                )

        with db.transaction(conn):
            self.conn.execute(
                "UPDATE research_run_item SET state = 'running',"
                " started_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
                " WHERE run_id = ? AND camera_id = ?",
                (run_id, entry.camera_id),
            )
        provider_tools = ProviderTools(self.providers) if self.providers else None
        tools = AgentTools(
            conn,
            entry.camera_id,
            run_id,
            self.datasheets_dir,
            self.fetcher,
            entry.manufacturer,
            record=record,
            provider_tools=provider_tools,
        )
        self._provider_tools = provider_tools
        providers = self.providers
        mode = (
            "3"
            if not getattr(self.runner, "uses_presteps", True)
            else (
                "2"
                if providers
                and (
                    "exa" in (providers.search, providers.fetch)
                    or "parallel" in (providers.search, providers.fetch)
                )
                else "1"
            )
        )
        camera = tracing.start_camera(
            run_id,
            entry.camera_id,
            entry.manufacturer,
            entry.model,
            runner=self.runner_name,
            mode=mode,
            model_name=self.runner.model,
            search=self.providers.search if self.providers else None,
            fetch=self.providers.fetch if self.providers else None,
            auth_route=self.runner.auth_route,
        )
        # Deterministic pre-steps, before any model call.
        know = knowledge.manufacturer_knowledge(
            entry.manufacturer, self.config_dir, self.prompt_options
        )
        values = cameras.read_values(conn, entry.camera_id)
        if values.get("datasheet") is None and getattr(self.runner, "uses_presteps", True):
            for template in know.templates:
                url = template.format(model=entry.model, model_slug=datasheets.slug(entry.model))
                outcome = tools.fetch_datasheet(url)
                lines.append(json.dumps({"prestep": "template", "url": url, "result": outcome}))
                if "error" not in outcome:
                    break
        candidates = datasheets.find_model_candidates(conn, entry.model)
        prompt = knowledge.build_prompt(
            entry.manufacturer,
            entry.model,
            entry.fields,
            know,
            [(c.id, c.url) for c in candidates],
            options=self.prompt_options,
            extra=self.providers.guidance() if self.providers else "",
        )
        self._prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        task = AgentTask(
            entry.camera_id,
            entry.manufacturer,
            entry.model,
            list(entry.fields),
            prompt,
            [c.id for c in candidates],
        )
        started = time.monotonic()
        try:
            result: AgentResult = self.runner.run(task, tools)
        except Exception as exc:  # a runner failure is this camera's failure
            result = AgentResult(
                "failed", f"{type(exc).__name__}: {exc}", duration_s=time.monotonic() - started
            )
        result = self._reclassify(run_id, entry, result)
        if result.prompt_hash:
            self._prompt_hash = result.prompt_hash
        camera.set(evalens_prompt_hash=self._prompt_hash)
        duration = (
            result.duration_s if result.duration_s is not None else time.monotonic() - started
        )
        camera.finish(
            result.outcome,
            result.note,
            cost_usd=result.cost_usd,
            external_cost_usd=getattr(result, "external_cost_usd", None),
            turns=result.turns,
            duration_s=duration,
        )
        lines.append(
            json.dumps(
                {
                    "result": {
                        "outcome": result.outcome,
                        "note": result.note,
                        "turns": result.turns,
                        "cost_usd": result.cost_usd,
                        "duration_s": duration,
                        "error": result.error,
                    }
                }
            )
        )
        # Append: the Pi tool host writes its own tool lines to this file.
        with transcript_path.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        if result.error == "rate_limit":
            self._finish_item_full(
                run_id, entry.camera_id, "failed", result.note or "rate limit", result, duration
            )
            return self._Outcome(
                "failed",
                result.note,
                result.cost_usd,
                getattr(result, "external_cost_usd", None),
                fatal=f"rate limit: {result.note}",
            )
        if result.error == "auth":
            self._finish_item_full(
                run_id, entry.camera_id, "failed", result.note or "auth failed", result, duration
            )
            return self._Outcome(
                "failed",
                result.note,
                result.cost_usd,
                getattr(result, "external_cost_usd", None),
                fatal=f"auth: {result.note}",
            )
        if result.outcome == "failed":
            self._finish_item_full(run_id, entry.camera_id, "failed", result.note, result, duration)
            self._register_failure(run_id, entry, result.note)
            return self._Outcome(
                "failed", result.note, result.cost_usd, getattr(result, "external_cost_usd", None)
            )
        # success / partial: the worked fields leave the queue.
        with db.transaction(conn):
            if result.outcome == "success":
                conn.execute("DELETE FROM research_request WHERE camera_id = ?", (entry.camera_id,))
            else:
                changed = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT DISTINCT field FROM field_change"
                        " WHERE run_id = ? AND camera_id = ?",
                        (run_id, entry.camera_id),
                    )
                }
                for name in changed:
                    conn.execute(
                        "DELETE FROM research_request WHERE camera_id = ? AND field = ?",
                        (entry.camera_id, name),
                    )
            status.refresh(conn, entry.camera_id)
        self._finish_item_full(run_id, entry.camera_id, "done", result.note, result, duration)
        return self._Outcome(
            "done", result.note, result.cost_usd, getattr(result, "external_cost_usd", None)
        )

    def _reclassify(
        self, run_id: int, entry: research.QueueEntry, result: AgentResult
    ) -> AgentResult:
        """Recompute the outcome from recorded changes, not the model's claim.

        The model's finish call (or a runner's guess at one) is advisory;
        the ground truth is which requested fields actually landed as
        ``field_change`` rows for this run. A claimed success with no
        recorded fields is a failure, and a claimed failure with every
        requested field recorded is a success. The note is kept and the
        correction is appended so review sees both.
        """
        if result.error is not None or not entry.fields:
            return result  # rate limit and auth failures stay failures
        marks = ",".join("?" * len(entry.fields))
        rows = self.conn.execute(
            "SELECT DISTINCT field FROM field_change"  # noqa: S608 - placeholders only, bound params
            f" WHERE run_id = ? AND camera_id = ? AND field IN ({marks})",
            (run_id, entry.camera_id, *entry.fields),
        ).fetchall()
        recorded = {str(r[0]) for r in rows}
        requested = set(entry.fields)
        if recorded >= requested:
            outcome = "success"
        elif recorded:
            outcome = "partial"
            # The partial queue path clears only worked fields; claimed
            # fields that never landed stay requested.
        else:
            outcome = "failed"
        if outcome == result.outcome:
            return result
        detail = f"{len(recorded)}/{len(requested)} requested fields recorded"
        note = f"{result.note} " if result.note else ""
        note = f"{note}[evidence check: {detail}]".strip()
        # Keep every other field: external fees count toward --max-cost.
        return dataclasses.replace(result, outcome=outcome, note=note)

    def _finish_item_full(
        self,
        run_id: int,
        camera_id: int,
        state: str,
        message: str | None,
        result: AgentResult,
        duration: float,
    ) -> None:
        with db.transaction(self.conn):
            # Provider calls persist telemetry per call, accumulating into
            # the row (the Pi tool host is one process per call), so the
            # stored row is authoritative here.
            row = self.conn.execute(
                "SELECT external_tool_counts, external_cost_usd FROM research_run_item"
                " WHERE run_id = ? AND camera_id = ?",
                (run_id, camera_id),
            ).fetchone()
            summary = {
                "counts": json.loads(row[0]) if row and row[0] else {},
                "external_cost_usd": row[1] if row and row[1] is not None else 0.0,
            }
            self.conn.execute(
                "UPDATE research_run_item SET state = ?, message = ?, turns = ?, cost_usd = ?,"
                " duration_s = ?, finished_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
                " external_tool_counts = ?, external_cost_usd = ?, prompt_hash = ?,"
                " input_tokens = ?, output_tokens = ?"
                " WHERE run_id = ? AND camera_id = ?",
                (
                    state,
                    message,
                    result.turns,
                    result.cost_usd,
                    round(duration, 3),
                    json.dumps(summary["counts"]),
                    summary["external_cost_usd"],
                    getattr(self, "_prompt_hash", None),
                    result.input_tokens,
                    result.output_tokens,
                    run_id,
                    camera_id,
                ),
            )
            self.conn.execute(
                "UPDATE research_run SET heartbeat_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
                " WHERE id = ?",
                (run_id,),
            )

    def _register_failure(self, run_id: int, entry: research.QueueEntry, note: str) -> None:
        """After the second failed attempt, the camera lands in review."""
        row = self.conn.execute(
            "SELECT count(*) FROM research_run_item WHERE camera_id = ? AND state = 'failed'",
            (entry.camera_id,),
        ).fetchone()
        if not row or int(row[0]) < 2:
            return
        with db.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO research_failure (camera_id, note, run_id) VALUES (?, ?, ?)"
                " ON CONFLICT (camera_id) DO UPDATE SET note = excluded.note,"
                " run_id = excluded.run_id, failed_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
                (entry.camera_id, note or "research failed", run_id),
            )
            self.conn.execute(
                "DELETE FROM research_request WHERE camera_id = ?", (entry.camera_id,)
            )
            status.refresh(self.conn, entry.camera_id)
