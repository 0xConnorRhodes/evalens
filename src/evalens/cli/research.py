"""`evalens research ...`: the queue, run status, and `research run` itself."""

from typing import Annotated, Any

import typer

from evalens.cli._core import (
    Fmt,
    ObjFmt,
    connect,
    dump_json,
    emit_rows,
    err,
    handle_errors,
    out,
    pick_format,
    require_yes,
    settings,
    table_text,
    usage,
)
from evalens.cli.camera import IdOpt, MfrArg, MfrOpt, ModelArg, WhereOpt
from evalens.cli.spec_select import confirm, resolve_spec
from evalens.services import answers, cameras, research
from evalens.services.errors import UsageError as _UsageError

app = typer.Typer(help="The research queue and research runs.", no_args_is_help=True)

SpecOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--spec",
        metavar="a,b|all",
        help="Fields to research. Required: omit on a terminal for the fzf menu.",
    ),
]


AnswerProductOpt = Annotated[
    str | None,
    typer.Option(
        "--answer-product",
        help="Answer product for --runner answer: parallel-task or exa-agent"
        " (research.answer_product).",
    ),
]
ParallelProcessorOpt = Annotated[
    str | None,
    typer.Option(
        "--parallel-processor",
        help="Parallel Task processor: lite, base, core, pro (research.parallel_processor).",
    ),
]
ExaAgentEffortOpt = Annotated[
    str | None,
    typer.Option(
        "--exa-agent-effort",
        help="Exa Agent effort: minimal, low, medium, high, xhigh (research.exa_agent_effort).",
    ),
]


def _runner_flags(
    model: str | None,
    runner_name: str | None,
    pi_model: str | None,
    answer_product: str | None,
    parallel_processor: str | None,
    exa_agent_effort: str | None,
) -> dict[str, object]:
    return {
        "research.model": model,
        "research.runner": runner_name,
        "research.pi_model": pi_model,
        "research.answer_product": answer_product,
        "research.parallel_processor": parallel_processor,
        "research.exa_agent_effort": exa_agent_effort,
    }


def _make_runner(s: Any, runner_kind: str, cfg: Any, data_dir: Any, datasheets_dir: Any) -> Any:
    """The configured AgentRunner; prints the route line on stderr."""
    from evalens.agent import answer_products, answer_runner, claude_runner, pi_runner
    from evalens.services.store import db_path as store_db_path

    impersonate = bool(s["fetch.impersonate"])
    if runner_kind == "pi":
        pi_model_value = str(s["research.pi_model"])
        if not pi_model_value:
            raise _UsageError(
                "research.runner is pi but research.pi_model is not set",
                fix="evalens config set research.pi_model provider/model",
            )
        pi_runner.check_model(pi_model_value)
        err(f"Runner: Pi, model {pi_model_value}, auth route pi")
        return pi_runner.PiRunner(
            pi_model_value,
            db_path=store_db_path(data_dir),
            data_dir=data_dir,
            datasheets_dir=datasheets_dir,
            impersonate=impersonate,
            providers=cfg,
        )
    if runner_kind == "claude":
        auth_mode = str(s["research.auth"])
        auth = claude_runner.preflight(auth_mode)
        label = auth.label
        if auth.route == "login":
            label += "; costs below are list-price estimates, not billed amounts"
        err(f"auth: {label}")
        return claude_runner.ClaudeRunner(
            str(s["research.model"]), auth, mode=auth_mode, providers=cfg
        )
    if runner_kind == "answer":
        product = answer_products.resolve(
            str(s["research.answer_product"]),
            parallel_processor=str(s["research.parallel_processor"]),
            exa_effort=str(s["research.exa_agent_effort"]),
        )
        err(
            f"Runner: answer product {product.label}; values are verified against the"
            " cited datasheet after each camera"
        )
        return answer_runner.AnswerRunner(product)
    raise _UsageError(f"unknown research.runner {runner_kind!r}")


def _model_label(s: Any, runner_kind: str) -> str:
    if runner_kind == "pi":
        return str(s["research.pi_model"])
    if runner_kind == "answer":
        product = str(s["research.answer_product"])
        tier = (
            s["research.parallel_processor"]
            if product == "parallel-task"
            else s["research.exa_agent_effort"]
        )
        return f"{product}:{tier}"
    return str(s["research.model"])


def _targets(
    conn: Any,
    mfr: str | None,
    model: str | None,
    camera_id: int | None,
    where: list[str] | None,
    manufacturer: list[str] | None,
) -> list[int]:
    if mfr or model or camera_id is not None:
        return [cameras.resolve(conn, mfr, model, camera_id).id]
    return cameras.query_ids(
        conn, cameras.ListQuery(where=where or [], manufacturers=manufacturer or [])
    )


def _provider_and_prompt(
    s: Any,
    runner_kind: str,
    search: str | None,
    fetch: str | None,
    exa_type: str | None,
    par_search: str | None,
    par_extract: str | None,
    prompt_file: str | None,
    no_procedure: bool,
    mfr_dir: str | None,
    no_mfr: bool,
) -> Any:
    from pathlib import Path as _P

    from evalens.agent import knowledge as _k
    from evalens.agent import providers as _prov

    if runner_kind == "answer":
        if search or fetch or exa_type or par_search or par_extract:
            raise _UsageError(
                "--search, --fetch and their mode flags do not apply to the answer runner;"
                " the answer product does its own searching",
                fix="drop those flags, or use --runner claude",
            )
        opts = _k.PromptOptions(
            prompt_file=_P(prompt_file) if prompt_file else None,
            no_procedure=no_procedure,
            manufacturer_dir=_P(mfr_dir) if mfr_dir else None,
            no_manufacturer=no_mfr,
        )
        if prompt_file or no_procedure or mfr_dir or no_mfr:
            raise _UsageError(
                "prompt override flags do not apply to the answer runner;"
                " its request is built from the field definitions and evidence standard",
            )
        return None, opts
    cfg = _prov.resolve(
        runner_kind,
        search or str(s["research.search"]),
        fetch or str(s["research.fetch"]),
        exa_search_type=exa_type or str(s["research.exa_search_type"]),
        parallel_search_mode=par_search or str(s["research.parallel_search_mode"]),
        parallel_extract_mode=par_extract or str(s["research.parallel_extract_mode"]),
        engines=str(s["research.open_websearch_engines"]),
    )
    opts = _k.PromptOptions(
        prompt_file=_P(prompt_file) if prompt_file else None,
        no_procedure=no_procedure,
        manufacturer_dir=_P(mfr_dir) if mfr_dir else None,
        no_manufacturer=no_mfr,
    )
    opts.validate()
    return cfg, opts


@app.command("queue")
@handle_errors
def queue_cmd(
    manufacturer: MfrOpt = None,
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """What is flagged for research, in research order."""
    with connect(settings()) as conn:
        ids = (
            cameras.query_ids(conn, cameras.ListQuery(manufacturers=manufacturer))
            if manufacturer
            else None
        )
        entries = research.queue(conn, ids)
    rows = [
        {
            "id": e.camera_id,
            "manufacturer": e.manufacturer,
            "model": e.model,
            "status": e.status,
            "fields": e.fields,
            "notes": e.notes,
            "requested_at": e.requested_at,
        }
        for e in entries
    ]
    emit_rows(
        rows,
        ["id", "manufacturer", "model", "status", "fields", "notes", "requested_at"],
        pick_format(fmt, as_json),
        empty="research queue is empty",
    )


@app.command("request")
@handle_errors
def request_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    camera_id: IdOpt = None,
    where: WhereOpt = None,
    manufacturer: MfrOpt = None,
    spec: SpecOpt = None,
    note: Annotated[str | None, typer.Option("--note", help="Hint shown to the agent.")] = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Skip the confirmation.")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Flag one camera (MFR MODEL) or a filtered set (-w/-m) for research."""
    one = bool(mfr or model or camera_id is not None)
    if one and (where or manufacturer):
        usage("give MFR MODEL (or --id) or -w/-m filters, not both")
    if not one and not (where or manufacturer):
        usage("nothing to flag", fix="give MFR MODEL, --id N, or -w EXPR / -m NAME")
    if one and camera_id is None and not (mfr and model):
        usage("missing MODEL", fix="evalens research request MFR MODEL")
    s = settings()
    chosen = resolve_spec(
        spec, defaults=s.str_list("research.spec"), as_json=as_json, command="research request"
    )
    with connect(s) as conn:
        ids = _targets(conn, mfr, model, camera_id, where, manufacturer)
        confirm(
            [
                f"Flag {len(ids)} camera(s) for research on: {', '.join(chosen)}.",
            ],
            yes=yes,
            as_json=as_json,
        )
        result = research.request(conn, ids, chosen, note)
    if as_json:
        out(dump_json(result))
    else:
        out(f"flagged {result.cameras} camera(s); {result.added} new field request(s)")


@app.command("clear")
@handle_errors
def clear_cmd(
    where: WhereOpt = None,
    manufacturer: MfrOpt = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Confirm.")] = False,
    dry_run: Annotated[
        bool, typer.Option("-n", "--dry-run", help="Show what would clear.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Drop research flags (all, or those matching -m/-w)."""
    if not dry_run:
        require_yes(yes, "research clear")
    with connect(settings()) as conn:
        ids = (
            cameras.query_ids(
                conn, cameras.ListQuery(where=where or [], manufacturers=manufacturer or [])
            )
            if (where or manufacturer)
            else None
        )
        result = research.clear(conn, ids, dry_run=dry_run)
    if as_json:
        out(dump_json(result))
    else:
        verb = "would clear" if dry_run else "cleared"
        out(f"{verb} {result.removed} request(s) on {result.cameras} camera(s)")


@app.command("status")
@handle_errors
def status_cmd(
    run: Annotated[
        int | None, typer.Argument(metavar="[RUN]", help="Run id (default: current or latest).")
    ] = None,
    fmt: Annotated[ObjFmt, typer.Option("--format")] = ObjFmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """A research run's state and per-camera progress."""
    with connect(settings()) as conn:
        r = research.get_run(conn, run)
    if pick_format(fmt, as_json) is ObjFmt.json:
        out(dump_json(r))
        return
    if r is None:
        err("evalens: no research runs yet")
        return
    out(
        f"run {r.id}: {r.status}"
        + (" (stop requested)" if r.cancel_requested and r.status == "running" else "")
        + f", started {r.started_at}"
        + (f", finished {r.finished_at}" if r.finished_at else "")
    )
    if r.error:
        out(f"error: {r.error}")
    if r.items:
        out(
            table_text(
                [
                    {
                        "manufacturer": i.manufacturer,
                        "model": i.model,
                        "state": i.state,
                        "activity": i.activity or i.message,
                        "turns": i.turns,
                        "cost_usd": i.cost_usd,
                    }
                    for i in r.items
                ],
                ["manufacturer", "model", "state", "activity", "turns", "cost_usd"],
            )
        )


@app.command("stop")
@handle_errors
def stop_cmd() -> None:
    """Ask the running research run to stop after its current camera."""
    with connect(settings()) as conn:
        r = research.stop(conn)
    if r.run_id is None:
        err("evalens: no research run is running")
    elif r.already_requested:
        out(f"run {r.run_id}: stop was already requested")
    else:
        out(f"run {r.run_id}: stop requested; it ends after the current camera")


@app.command("run")
@handle_errors
def run_cmd(
    manufacturer: MfrOpt = None,
    spec: SpecOpt = None,
    limit: Annotated[int | None, typer.Option("--limit", help="Stop after N cameras.")] = None,
    max_cost: Annotated[
        float | None,
        typer.Option("--max-cost", metavar="USD", help="Stop when run cost reaches USD."),
    ] = None,
    camera: Annotated[
        str | None,
        typer.Option("--camera", metavar="MFR,MODEL", help="Run one camera: --camera MFR,MODEL."),
    ] = None,
    model: Annotated[str | None, typer.Option("--model", help="Model (research.model).")] = None,
    runner_name: Annotated[
        str | None,
        typer.Option("--runner", help="Runner: claude, pi, or answer (research.runner)."),
    ] = None,
    pi_model: Annotated[
        str | None, typer.Option("--pi-model", help="Pi model id (research.pi_model).")
    ] = None,
    answer_product: AnswerProductOpt = None,
    parallel_processor: ParallelProcessorOpt = None,
    exa_agent_effort: ExaAgentEffortOpt = None,
    search: Annotated[
        str | None,
        typer.Option("--search", help="Search provider: anthropic, exa, parallel, open-websearch."),
    ] = None,
    fetch: Annotated[
        str | None,
        typer.Option(
            "--fetch", help="Fetch provider: anthropic, exa, parallel, open-websearch, none."
        ),
    ] = None,
    exa_search_type: Annotated[
        str | None,
        typer.Option("--exa-search-type", help="Exa search type: lite, auto, deep-lite, deep."),
    ] = None,
    parallel_search_mode: Annotated[
        str | None,
        typer.Option(
            "--parallel-search-mode", help="Parallel search mode: turbo, fast, basic, advanced."
        ),
    ] = None,
    parallel_extract_mode: Annotated[
        str | None,
        typer.Option("--parallel-extract-mode", help="Parallel extract mode: fast, advanced."),
    ] = None,
    prompt_file: Annotated[
        str | None,
        typer.Option("--prompt-file", help="Replace the procedure prompt with this file."),
    ] = None,
    no_procedure_prompt: Annotated[
        bool, typer.Option("--no-procedure-prompt", help="Run with no procedure prompt.")
    ] = False,
    manufacturer_prompt_dir: Annotated[
        str | None,
        typer.Option(
            "--manufacturer-prompt-dir", help="Directory of per-manufacturer prompt files."
        ),
    ] = None,
    no_manufacturer_prompt: Annotated[
        bool, typer.Option("--no-manufacturer-prompt", help="Disable manufacturer prompt addenda.")
    ] = False,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Skip the confirmation.")] = False,
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Work the research queue with the agent, one fresh invocation per camera."""
    import json as jsonlib

    from evalens.agent.orchestrator import Orchestrator
    from evalens.services import fetching
    from evalens.services.errors import UsageError

    flags = _runner_flags(
        model, runner_name, pi_model, answer_product, parallel_processor, exa_agent_effort
    )
    s = settings(flags)
    runner_kind = str(s["research.runner"])
    cfg, prompt_opts = _provider_and_prompt(
        s,
        runner_kind,
        search,
        fetch,
        exa_search_type,
        parallel_search_mode,
        parallel_extract_mode,
        prompt_file,
        no_procedure_prompt,
        manufacturer_prompt_dir,
        no_manufacturer_prompt,
    )
    impersonate = bool(s["fetch.impersonate"])
    fetcher = fetching.HttpFetcher(impersonate=impersonate)
    ndjson = pick_format(fmt, as_json) == "json"

    def progress(event: dict) -> None:  # type: ignore[type-arg]
        if ndjson:
            out(jsonlib.dumps(event))
        elif event.get("event") == "camera_started":
            err(f"researching {event['manufacturer']} {event['model']} ({event['remaining']} left)")
        elif event.get("event") == "camera_finished":
            err(f"  {event['state']}: {event.get('message') or ''}")

    with connect(s) as conn:
        camera_ids: list[int] | None = None
        if camera:
            parts = [p.strip() for p in camera.split(",", 1)]
            if len(parts) != 2 or not all(parts):
                raise UsageError(
                    "--camera needs MFR,MODEL", fix="evalens research run --camera Axis,P3715-PLVE"
                )
            camera_ids = [cameras.resolve(conn, parts[0], parts[1], None).id]
        elif manufacturer:
            camera_ids = cameras.query_ids(conn, cameras.ListQuery(manufacturers=manufacturer))
        queue = research.queue(conn, camera_ids)
        if limit is not None:
            queue = queue[:limit]
        if not queue:
            raise UsageError(
                "research queue is empty", fix="flag cameras first: evalens research request"
            )
        chosen = resolve_spec(
            spec,
            defaults=s.str_list("research.spec"),
            as_json=ndjson,
            command="research run",
        )
        model_label = _model_label(s, runner_kind)
        confirm(
            [
                f"Research {len(queue)} camera(s) with runner {runner_kind}, model {model_label}.",
                f"Fields added as research requests for those cameras"
                f" (existing flags kept): {', '.join(chosen)}.",
                "Max cost: "
                + (
                    f"${max_cost:.2f} counting model cost plus external search/fetch fees;"
                    " checked before each camera, so a camera in progress can overshoot."
                    if max_cost is not None
                    else "none set."
                ),
            ],
            yes=yes,
            as_json=ndjson,
        )
        research.request(conn, [e.camera_id for e in queue], chosen, None)
        data_dir = s.path("data_dir")
        datasheets_dir = s.path("datasheets_dir")
        runner = _make_runner(s, runner_kind, cfg, data_dir, datasheets_dir)
        summary = Orchestrator(
            conn,
            data_dir=data_dir,
            datasheets_dir=datasheets_dir,
            fetcher=fetcher,
            runner=runner,
            limit=limit,
            max_cost=max_cost,
            camera_ids=camera_ids,
            progress=progress,
            providers=cfg,
            prompt_options=prompt_opts,
            runner_name=runner_kind,
        ).run()
    if ndjson:
        out(
            jsonlib.dumps(
                {
                    "run": summary.run_id,
                    "status": summary.status,
                    "done": summary.done,
                    "failed": summary.failed,
                    "skipped": summary.skipped,
                    "cost_usd": summary.cost_usd,
                    "error": summary.error,
                }
            )
        )
    else:
        out(
            f"run {summary.run_id}: {summary.status}; {summary.done} done,"
            f" {summary.failed} failed, {summary.skipped} skipped;"
            f" cost ${summary.cost_usd:.2f}"
        )
        if summary.error:
            err(f"evalens: {summary.error}")


@app.command("answers")
@handle_errors
def answers_cmd(
    run: Annotated[
        int | None,
        typer.Argument(metavar="[RUN]", help="Answer-product run id (default: the latest)."),
    ] = None,
    camera: Annotated[
        str | None,
        typer.Option("--camera", metavar="MFR,MODEL", help="Only this camera."),
    ] = None,
    responses: Annotated[
        bool, typer.Option("--responses", help="Include the raw provider requests and responses.")
    ] = False,
    fmt: Annotated[ObjFmt, typer.Option("--format")] = ObjFmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """An answer-product run's returned values, provenance, and verification status."""
    with connect(settings()) as conn:
        run_id = run if run is not None else answers.latest_run(conn)
        if run_id is None:
            raise _UsageError(
                "no answer-product runs yet",
                fix="evalens research run --runner answer --answer-product parallel-task",
            )
        product = answers.run_product(conn, run_id)
        if product is None:
            raise _UsageError(f"research run {run_id} is not an answer-product run")
        camera_id = None
        if camera:
            parts = [p.strip() for p in camera.split(",", 1)]
            if len(parts) != 2 or not all(parts):
                raise _UsageError("--camera needs MFR,MODEL")
            camera_id = cameras.resolve(conn, parts[0], parts[1], None).id
        found = answers.rows(conn, run_id, camera_id)
        raw = answers.responses(conn, run_id) if responses else None
    if raw is not None and camera_id is not None:
        raw = [r for r in raw if r["camera_id"] == camera_id]
    summary: dict[str, int] = {
        "verified": 0,
        "unverified": 0,
        "unverifiable": 0,
        "pending": 0,
        "no_value": 0,
    }
    for r in found:
        key = "no_value" if r.value is None else r.verification
        summary[key] = summary.get(key, 0) + 1
    if pick_format(fmt, as_json) is ObjFmt.json:
        doc: dict[str, Any] = {
            "run": run_id,
            "answer_product": product,
            "summary": summary,
            "fields": [
                {
                    "camera_id": r.camera_id,
                    "manufacturer": r.manufacturer,
                    "model": r.model,
                    "field": r.field,
                    "value": r.value,
                    "valid": r.valid,
                    "verification": r.verification,
                    "verified_url": r.verified_url,
                    "verified_page": r.verified_page,
                    "verified_excerpt": r.verified_excerpt,
                    "verification_note": r.verification_note,
                    "provenance": r.provenance,
                }
                for r in found
            ],
        }
        if raw is not None:
            doc["responses"] = raw
        out(dump_json(doc))
        return
    out(
        f"run {run_id}: answer product {product};"
        + ", ".join(f" {v} {k.replace('_', ' ')}" for k, v in summary.items())
    )
    out(
        table_text(
            [
                {
                    "manufacturer": r.manufacturer,
                    "model": r.model,
                    "field": r.field,
                    "value": r.value,
                    "verification": r.verification
                    + (f" p{r.verified_page}" if r.verified_page else ""),
                    "note": r.verification_note or "",
                }
                for r in found
            ],
            ["manufacturer", "model", "field", "value", "verification", "note"],
        )
    )


@app.command("verkada")
@handle_errors
def verkada_cmd(
    url: Annotated[
        str | None,
        typer.Option("--url", help="Pricing page to read (default: verkada.pricing_url)."),
    ] = None,
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Sync the built-in Verkada catalog from Verkada's published pricing page."""
    from evalens.services import fetching, verkada

    s = settings({"verkada.pricing_url": url})
    page_url = str(s["verkada.pricing_url"])
    fetcher = fetching.HttpFetcher(impersonate=bool(s["fetch.impersonate"]))
    with connect(s) as conn:
        result = verkada.run_catalog(conn, fetcher, page_url)
    if pick_format(fmt, as_json) == "json":
        out(
            dump_json(
                {
                    "source_url": result.source_url,
                    "lineup": result.lineup,
                    "created": result.created,
                    "existing": result.existing,
                    "requests_added": result.requests_added,
                    "prices": result.prices,
                    "price_quotes": result.price_quotes,
                    "unpriced": result.unpriced,
                    "no_longer_listed": result.no_longer_listed,
                }
            )
        )
    else:
        out(
            f"verkada catalog: {result.lineup} models in the published lineup;"
            f" {len(result.created)} created, {result.existing} already present;"
            f" {result.requests_added} research request(s) added;"
            f" {len(result.prices)} price(s) recorded"
        )
        for model in result.created:
            out(f"  created Verkada {model}")
        for model, price in sorted(result.prices.items()):
            out(f"  Verkada {model}: msrp_usd {price:g} (source: {result.source_url})")
            out(f"    quote: {result.price_quotes[model]}")
        for model in result.unpriced:
            out(f"  Verkada {model}: no published price; msrp_usd left unset")
        for model in result.no_longer_listed:
            out(f"  Verkada {model}: no longer in the published lineup; latest cleared")


@app.command("eval")
@handle_errors
def eval_cmd(
    set_path: Annotated[
        str | None,
        typer.Option("--set", help="Eval set JSON (default: the packaged eval set)."),
    ] = None,
    limit: Annotated[
        int | None, typer.Option("--limit", help="Score only the first N cameras.")
    ] = None,
    max_cost: Annotated[
        float | None,
        typer.Option("--max-cost", metavar="USD", help="Stop when run cost reaches USD."),
    ] = None,
    runner_name: Annotated[
        str | None,
        typer.Option("--runner", help="Runner: claude, pi, or answer (research.runner)."),
    ] = None,
    pi_model: Annotated[
        str | None, typer.Option("--pi-model", help="Pi model id (research.pi_model).")
    ] = None,
    answer_product: AnswerProductOpt = None,
    parallel_processor: ParallelProcessorOpt = None,
    exa_agent_effort: ExaAgentEffortOpt = None,
    model: Annotated[str | None, typer.Option("--model", help="Model (research.model).")] = None,
    db_dir: Annotated[
        str | None,
        typer.Option("--db", help="Keep the eval scratch database in this directory."),
    ] = None,
    search: Annotated[
        str | None,
        typer.Option("--search", help="Search provider: anthropic, exa, parallel, open-websearch."),
    ] = None,
    fetch: Annotated[
        str | None,
        typer.Option(
            "--fetch", help="Fetch provider: anthropic, exa, parallel, open-websearch, none."
        ),
    ] = None,
    exa_search_type: Annotated[
        str | None,
        typer.Option("--exa-search-type", help="Exa search type: lite, auto, deep-lite, deep."),
    ] = None,
    parallel_search_mode: Annotated[
        str | None,
        typer.Option(
            "--parallel-search-mode", help="Parallel search mode: turbo, fast, basic, advanced."
        ),
    ] = None,
    parallel_extract_mode: Annotated[
        str | None,
        typer.Option("--parallel-extract-mode", help="Parallel extract mode: fast, advanced."),
    ] = None,
    prompt_file: Annotated[
        str | None,
        typer.Option("--prompt-file", help="Replace the procedure prompt with this file."),
    ] = None,
    no_procedure_prompt: Annotated[
        bool, typer.Option("--no-procedure-prompt", help="Run with no procedure prompt.")
    ] = False,
    manufacturer_prompt_dir: Annotated[
        str | None,
        typer.Option(
            "--manufacturer-prompt-dir", help="Directory of per-manufacturer prompt files."
        ),
    ] = None,
    no_manufacturer_prompt: Annotated[
        bool, typer.Option("--no-manufacturer-prompt", help="Disable manufacturer prompt addenda.")
    ] = False,
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Run research against the eval set in a scratch database and score field accuracy."""
    import tempfile
    from pathlib import Path

    from evalens.agent.orchestrator import Orchestrator
    from evalens.services import evalset, fetching, store

    flags = _runner_flags(
        model, runner_name, pi_model, answer_product, parallel_processor, exa_agent_effort
    )
    s = settings(flags)
    cameras_ = evalset.load_set(Path(set_path) if set_path else None)
    if limit is not None:
        cameras_ = cameras_[:limit]
    runner_kind = str(s["research.runner"])
    cfg, prompt_opts = _provider_and_prompt(
        s,
        runner_kind,
        search,
        fetch,
        exa_search_type,
        parallel_search_mode,
        parallel_extract_mode,
        prompt_file,
        no_procedure_prompt,
        manufacturer_prompt_dir,
        no_manufacturer_prompt,
    )
    impersonate = bool(s["fetch.impersonate"])
    fetcher = fetching.HttpFetcher(impersonate=impersonate)

    scratch = Path(db_dir) if db_dir else Path(tempfile.mkdtemp(prefix="evalens-eval-"))
    scratch.mkdir(parents=True, exist_ok=True)
    data_dir = scratch
    datasheets_dir = scratch / "datasheets"
    conn = store.open_store(store.db_path(data_dir), notify=err)
    try:
        runner = _make_runner(s, runner_kind, cfg, data_dir, datasheets_dir)
        ids = evalset.seed_and_flag(conn, cameras_)
        summary = Orchestrator(
            conn,
            data_dir=data_dir,
            datasheets_dir=datasheets_dir,
            fetcher=fetcher,
            runner=runner,
            max_cost=max_cost,
            camera_ids=ids,
            providers=cfg,
            prompt_options=prompt_opts,
            runner_name=runner_kind,
        ).run()
        product = answers.run_product(conn, summary.run_id)
        split: dict[str, dict[str, int]] | None = None
        statuses: dict[tuple[str, str], dict[str, str]] = {}
        if product is not None:
            scores, split, statuses = evalset.score_answers(conn, cameras_, summary.run_id)
        else:
            scores = evalset.score(conn, cameras_)
        report = evalset.EvalReport(scores, summary.cost_usd, summary.status)
        run_row = conn.execute(
            "SELECT runner, model, auth_route, search_provider, fetch_provider,"
            " provider_options, tool_names, procedure_prompt_hash, procedure_prompt_source,"
            " manufacturer_prompt_mode, evalens_version FROM research_run WHERE id = ?",
            (summary.run_id,),
        ).fetchone()
        item_rows = conn.execute(
            "SELECT external_tool_counts, external_cost_usd FROM research_run_item"
            " WHERE run_id = ?",
            (summary.run_id,),
        ).fetchall()
        import json as _json

        counts: dict[str, int] = {}
        external_cost = 0.0
        for c_json, c_cost in item_rows:
            for k, v in (_json.loads(c_json) if c_json else {}).items():
                counts[k] = counts.get(k, 0) + v
            external_cost += c_cost or 0.0
        run_config = {
            "runner": run_row[0],
            "model": run_row[1],
            "auth_route": run_row[2],
            "search_provider": run_row[3],
            "fetch_provider": run_row[4],
            "provider_options": _json.loads(run_row[5]) if run_row[5] else None,
            "tool_names": _json.loads(run_row[6]) if run_row[6] else None,
            "procedure_prompt_hash": run_row[7],
            "procedure_prompt_source": run_row[8],
            "manufacturer_prompt_mode": run_row[9],
            "evalens_version": run_row[10],
            "answer_product": product,
        }
    finally:
        conn.close()
    if pick_format(fmt, as_json) == "json":
        out(
            dump_json(
                {
                    "run_status": report.run_status,
                    "cameras": report.cameras,
                    "fields_correct": report.correct,
                    "fields_total": report.total,
                    "accuracy": round(report.accuracy, 4),
                    "total_cost_usd": round(report.total_cost_usd + external_cost, 4),
                    "model_cost_usd": round(report.total_cost_usd, 4),
                    "external_cost_usd": round(external_cost, 4),
                    "tool_call_counts": counts,
                    "run_configuration": run_config,
                    "cost_per_camera_usd": round(report.cost_per_camera, 4),
                    "per_field": {
                        name: {"correct": c, "total": t}
                        for name, (c, t) in report.per_field().items()
                    },
                    "answer_product": product,
                    "verification_split": split,
                    "per_camera": [
                        {
                            "manufacturer": sc.manufacturer,
                            "model": sc.model,
                            "correct": sc.correct,
                            "total": sc.total,
                            "fields": sc.fields,
                            "actual": sc.actual,
                            **(
                                {"verification": statuses.get((sc.manufacturer, sc.model), {})}
                                if product is not None
                                else {}
                            ),
                        }
                        for sc in report.scores
                    ],
                }
            )
        )
    else:
        out(
            f"eval: {report.cameras} cameras, run {report.run_status};"
            f" field accuracy {report.correct}/{report.total}"
            f" ({report.accuracy:.1%}); cost ${report.total_cost_usd:.2f}"
            f" (${report.cost_per_camera:.2f} per camera)"
        )
        for name, (c, t) in report.per_field().items():
            out(f"  {name}: {c}/{t}")
        if split is not None:
            out(f"  answer product {product}; graded separately from agent runs:")
            for status_name, b in split.items():
                out(f"    {status_name}: {b.get('correct', 0)}/{b['total']} correct")
        for sc in report.scores:
            missed = [name for name, ok in sc.fields.items() if not ok]
            out(
                f"  {sc.manufacturer} {sc.model}: {sc.correct}/{sc.total}"
                + (f" (missed: {', '.join(missed)})" if missed else "")
            )
