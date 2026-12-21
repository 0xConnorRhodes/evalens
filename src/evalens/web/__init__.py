"""Local Flask web UI. Imports only evalens.services (plus evalens.platform via CLI serve).

Server-rendered Jinja + htmx, vendored Bootstrap 5, light theme, no build
step and no external assets. Every service operation has
a route here; SERVICE_OPERATIONS is the parity index the tests assert.
"""

import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import platformdirs
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug import Response
from werkzeug.utils import secure_filename

from evalens.services import (
    bundle,
    cameras,
    config,
    datasheets,
    fetching,
    hcl,
    importer,
    maintenance,
    manufacturers,
    pdfview,
    reports,
    research,
    review,
    store,
    system,
    verkada,
)
from evalens.services import fields as registry
from evalens.services.errors import NotFoundError, ServiceError, UsageError

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "testserver"})

# Parity index: service operation -> (method, path). The parity test asserts
# every entry is a real route and every CLI service operation appears here.
SERVICE_OPERATIONS: dict[str, tuple[str, str]] = {
    "import": ("POST", "/"),
    "import_bundle": ("POST", "/import/bundle"),
    "export": ("GET", "/export"),
    "camera_list": ("GET", "/cameras"),
    "camera_show": ("GET", "/cameras/<int:camera_id>"),
    "camera_add": ("POST", "/cameras/new"),
    "camera_set": ("POST", "/cameras/<int:camera_id>/edit"),
    "camera_history": ("GET", "/cameras/<int:camera_id>/history"),
    "camera_undo": ("POST", "/cameras/<int:camera_id>/undo"),
    "camera_rm": ("POST", "/cameras/<int:camera_id>/delete"),
    "manufacturer_list": ("GET", "/manufacturers"),
    "manufacturer_add": ("POST", "/manufacturers/add"),
    "manufacturer_alias": ("POST", "/manufacturers/alias"),
    "manufacturer_merge": ("POST", "/manufacturers/merge"),
    "research_queue": ("GET", "/research"),
    "research_request": ("POST", "/research/request"),
    "research_clear": ("POST", "/research/clear"),
    "research_status": ("GET", "/research/status"),
    "research_stop": ("POST", "/research/stop"),
    "research_run": ("POST", "/research/run"),
    "research_verkada": ("POST", "/research/verkada"),
    "research_eval": ("GET", "/research/eval"),
    "review_list": ("GET", "/review"),
    "review_show": ("GET", "/review/<int:camera_id>"),
    "review_approve": ("POST", "/review/<int:camera_id>/approve"),
    "report_bom": ("POST", "/reports/<kind>"),
    "report_compatibility": ("POST", "/reports/<kind>"),
    "report_ccq": ("POST", "/reports/<kind>"),
    "report_equivalents": ("POST", "/reports/<kind>"),
    "hcl_status": ("GET", "/hcl"),
    "hcl_sync": ("POST", "/hcl/sync"),
    "datasheet_show": ("GET", "/datasheets/<int:datasheet_id>"),
    "datasheet_page": ("GET", "/datasheets/<int:datasheet_id>/page/<int:page_number>"),
    "datasheet_highlight": ("GET", "/datasheets/<int:datasheet_id>/highlight"),
    "datasheet_prune": ("POST", "/datasheets/prune"),
    "config_show": ("GET", "/config"),
    "config_path": ("GET", "/config"),
    "config_set": ("POST", "/config/set"),
    "db_path": ("GET", "/db"),
    "db_backup": ("POST", "/db/backup"),
    "db_check": ("GET", "/db"),
    "doctor": ("GET", "/doctor"),
    "version": ("GET", "/healthz"),
}


def _read_toml(path: Path) -> config.ConfigFile | None:
    if not path.is_file():
        return None
    try:
        return config.ConfigFile(path, tomllib.loads(path.read_text(encoding="utf-8")))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise UsageError(f"{path}: invalid TOML: {exc}", fix=f"fix or remove {path}") from None


def _app_dir(kind: str) -> Path:
    """The app's platformdirs directory, after the one-time legacy migration.

    Mirrors evalens.cli._core (the front ends are independent): when the
    evalens config or data directory does not exist yet and the pre-rename
    camdb one does, the legacy directory is renamed into place so local
    data and config carry over.
    """
    dirs = {"config": platformdirs.user_config_dir, "data": platformdirs.user_data_dir}
    new = Path(dirs[kind]("evalens", appauthor=False))
    legacy = Path(dirs[kind]("camdb", appauthor=False))
    if not new.exists() and legacy.is_dir():
        try:
            new.parent.mkdir(parents=True, exist_ok=True)
            legacy.rename(new)
        except OSError:
            pass
    return new


def _user_config_path() -> Path:
    return _app_dir("config") / config.USER_CONFIG_NAME


def _local_config_path() -> Path:
    path = Path.cwd() / config.LOCAL_CONFIG_NAME
    if not path.is_file():
        legacy = Path.cwd() / config.LEGACY_LOCAL_CONFIG_NAME
        if legacy.is_file():
            return legacy
    return path


def _resolve_settings(data_dir: Path | None, datasheets_dir: Path | None) -> config.Settings:
    import os

    flags: dict[str, object] = {}
    if data_dir is not None:
        flags["data_dir"] = data_dir
    if datasheets_dir is not None:
        flags["datasheets_dir"] = datasheets_dir
    env = {k: v for k, v in os.environ.items() if k.startswith("EVALENS_")}
    for key, value in os.environ.items():
        if key.startswith("CAMDB_"):
            env.setdefault("EVALENS_" + key.removeprefix("CAMDB_"), value)
    user_path = _user_config_path()
    default_dir = _app_dir("data")
    return config.resolve(
        flags=flags,
        env=env,
        local=_read_toml(_local_config_path()),
        user=_read_toml(user_path),
        defaults={"data_dir": default_dir},
    )


def _display(name: str, value: object) -> str:
    return cameras.value_for_display(name, value)


def _input_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def create_app(
    data_dir: Path | None = None,
    datasheets_dir: Path | None = None,
    *,
    spawner: Callable[[list[str]], None] | None = None,
    fetcher: Any = None,
) -> Flask:
    app = Flask(__name__)
    import os

    app.secret_key = os.urandom(24)
    settings = _resolve_settings(data_dir, datasheets_dir)
    app.config["EVALENS_SETTINGS"] = settings
    app.config["EVALENS_DATA_DIR"] = settings.path("data_dir")
    app.config["EVALENS_DATASHEETS_DIR"] = settings.path("datasheets_dir")
    app.config["EVALENS_DB_PATH"] = store.db_path(settings.path("data_dir"))
    if spawner is not None:
        app.config["EVALENS_SPAWNER"] = spawner
    if fetcher is not None:
        app.config["EVALENS_FETCHER"] = fetcher
    app.jinja_env.filters["display"] = _display
    app.jinja_env.filters["input_value"] = _input_value
    app.jinja_env.globals["all_fields"] = list(registry.FIELDS.values())
    app.jinja_env.globals["field_types"] = {n: str(f.type) for n, f in registry.FIELDS.items()}

    # ------------------------------------------------------------ plumbing
    def get_conn() -> Any:
        if "conn" not in g:
            g.conn = store.open_store(app.config["EVALENS_DB_PATH"])
        return g.conn

    @app.teardown_appcontext
    def _close(_exc: BaseException | None) -> None:
        conn = g.pop("conn", None)
        if conn is not None:
            conn.close()

    @app.before_request
    def _guard() -> Response | None:
        host = (request.host or "").rsplit(":", 1)[0].strip("[]")
        allowed = LOCAL_HOSTS | set(app.config.get("EVALENS_ALLOWED_HOSTS", ()))
        if host not in allowed:
            return Response("forbidden: non-localhost Host header", status=403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if origin:
                from urllib.parse import urlparse

                if (urlparse(origin).hostname or "") not in allowed:
                    return Response("forbidden: cross-site Origin", status=403)
            fetch_site = request.headers.get("Sec-Fetch-Site")
            if fetch_site and fetch_site not in ("same-origin", "none"):
                return Response("forbidden: cross-site request", status=403)
        return None

    @app.errorhandler(ServiceError)
    def _service_error(exc: ServiceError) -> tuple[str, int]:
        status = 404 if isinstance(exc, NotFoundError) else 400
        return render_template("error.html", summary=exc.message, raw=f"{exc}", fix=exc.fix), status

    @app.errorhandler(404)
    def _not_found(_exc: object) -> tuple[str, int]:
        return render_template(
            "error.html", summary="page not found", raw="404 Not Found", fix=None
        ), 404

    @app.errorhandler(Exception)
    def _unexpected(exc: Exception) -> tuple[str, int]:
        if isinstance(exc, ServiceError):
            return _service_error(exc)
        from werkzeug.exceptions import HTTPException

        if isinstance(exc, HTTPException):
            return render_template(
                "error.html", summary=exc.name, raw=f"{type(exc).__name__}: {exc}", fix=None
            ), exc.code or 500
        return render_template(
            "error.html",
            summary="unexpected error",
            raw=f"{type(exc).__name__}: {exc}",
            fix=None,
        ), 500

    def spawn(args: list[str]) -> None:
        fn = app.config.get("EVALENS_SPAWNER")
        if fn is not None:
            fn(args)
            return

        def _default(a: list[str]) -> None:
            subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                [
                    sys.executable,
                    "-m",
                    "evalens",
                    "--data-dir",
                    str(app.config["EVALENS_DATA_DIR"]),
                    *a,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

        _default(args)

    def get_fetcher() -> Any:
        f = app.config.get("EVALENS_FETCHER")
        if f is not None:
            return f
        return fetching.HttpFetcher(impersonate=bool(settings["fetch.impersonate"]))

    def save_upload(name: str = "file") -> Path:
        file = request.files.get(name)
        if file is None or not file.filename:
            raise UsageError("no file uploaded", fix="choose a file")
        dest_dir = Path(app.config["EVALENS_DATA_DIR"]) / "uploads"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / secure_filename(file.filename)
        file.save(dest)
        return dest

    # ------------------------------------------------------------ health
    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        info = system.version_info()
        return {"status": "ok", "evalens": info.evalens, "db": str(app.config["EVALENS_DB_PATH"])}

    # ------------------------------------------------------------ home / import
    def home_context(result: importer.ImportResult | None = None) -> dict[str, Any]:
        conn = get_conn()
        pending = review.pending(conn)
        queue = research.queue(conn)
        ctx: dict[str, Any] = {
            "result": result,
            "pending_count": len(pending),
            "queue_count": len(queue),
            "camera_count": len(cameras.list_cameras(conn, cameras.ListQuery())),
        }
        if result is not None:
            ctx["matched"] = len(result.cameras) - len(result.added)
            ctx["new"] = len(result.added)
            ctx["pending"] = len(result.flagged)
        return ctx

    @app.get("/")
    def home() -> str:
        return render_template("home.html", **home_context())

    @app.post("/")
    def home_upload() -> str:
        path = save_upload()
        s = settings
        req = importer.ImportRequest(
            files=[path],
            spec=s.str_list("research.spec"),
            research="no_research" not in request.form,
            manufacturer_column=str(s["import.manufacturer_column"]) or None,
            model_column=str(s["import.model_column"]) or None,
        )
        result = importer.run(get_conn(), importer.prepare(req))
        return render_template("home.html", **home_context(result))

    @app.post("/import/bundle")
    def import_bundle() -> Response:
        path = save_upload()
        lines = path.read_text(encoding="utf-8").splitlines()
        bundle.parse(lines, path.name)
        result = bundle.load(get_conn(), lines, name=path.name)
        flash(f"bundle: {len(result.cameras_added)} camera(s) added")
        return redirect(url_for("home"))

    @app.get("/export")
    def export() -> Response:
        conn = get_conn()
        ids = None
        where = request.args.getlist("w")
        mfr = request.args.getlist("m")
        if where or mfr:
            ids = cameras.query_ids(conn, cameras.ListQuery(where=where, manufacturers=mfr))
        text = "\n".join(bundle.export(conn, ids)) + "\n"
        return Response(
            text,
            mimetype="application/x-ndjson",
            headers={"Content-Disposition": "attachment; filename=evalens-bundle.ndjson"},
        )

    # ------------------------------------------------------------ cameras
    @app.get("/cameras")
    def camera_list() -> str:
        conn = get_conn()
        where = request.args.getlist("w")
        field = request.args.get("field", "")
        if field:
            op = request.args.get("op", "=")
            value = request.args.get("value", "")
            where = [*where, f"{field}?" if op == "?" else f"{field} {op} {value}"]
        rows = cameras.list_cameras(
            conn,
            cameras.ListQuery(
                where=where,
                manufacturers=request.args.getlist("m"),
                kind=request.args.get("kind") or None,
                statuses=request.args.getlist("status"),
            ),
        )
        return render_template("cameras.html", rows=rows, where=where)

    @app.get("/cameras/new")
    def camera_new_form() -> str:
        return render_template("camera_form.html", camera=None, values={})

    @app.post("/cameras/new")
    def camera_add() -> Response:
        values: dict[str, object] = {}
        for f in registry.FIELDS.values():
            raw = request.form.get(f"field_{f.name}", "")
            if raw != "":
                values[f.name] = raw
        cam = cameras.add(
            get_conn(), request.form["manufacturer"], request.form["model"], values, actor="human"
        )
        flash(f"added {cam.manufacturer} {cam.model}")
        return redirect(url_for("camera_show", camera_id=cam.id))

    @app.get("/cameras/<int:camera_id>")
    def camera_show(camera_id: int) -> str:
        cam = cameras.show(get_conn(), camera_id)
        return render_template("camera.html", camera=cam)

    @app.post("/cameras/<int:camera_id>/edit")
    def camera_set(camera_id: int) -> Response:
        values: dict[str, object] = {}
        for f in registry.FIELDS.values():
            key = f"field_{f.name}"
            if key in request.form:
                raw = request.form[key]
                values[f.name] = raw if raw != "" else None
        cameras.set_fields(get_conn(), camera_id, values, actor="human")
        flash("saved")
        return redirect(url_for("camera_show", camera_id=camera_id))

    @app.get("/cameras/<int:camera_id>/history")
    def camera_history(camera_id: int) -> str:
        conn = get_conn()
        cam = cameras.show(conn, camera_id)
        return render_template("history.html", camera=cam, changes=cameras.history(conn, camera_id))

    @app.post("/cameras/<int:camera_id>/undo")
    def camera_undo(camera_id: int) -> Response:
        change = request.form.get("change", "")
        cameras.undo(get_conn(), camera_id, int(change) if change else None)
        flash("change undone")
        return redirect(url_for("camera_history", camera_id=camera_id))

    @app.post("/cameras/<int:camera_id>/delete")
    def camera_delete(camera_id: int) -> Response:
        if "confirm" not in request.form:
            raise UsageError("deleting a camera needs confirmation", fix="tick the confirm box")
        ref = cameras.remove(get_conn(), camera_id)
        flash(f"removed {ref.manufacturer} {ref.model}")
        return redirect(url_for("camera_list"))

    # ------------------------------------------------------------ manufacturers
    @app.get("/manufacturers")
    def manufacturer_list() -> str:
        rows = manufacturers.list_all(get_conn(), request.args.get("kind") or None)
        return render_template("manufacturers.html", rows=rows)

    @app.post("/manufacturers/add")
    def manufacturer_add() -> Response:
        m = manufacturers.add(
            get_conn(), request.form["name"], request.form.get("kind", "third_party")
        )
        flash(f"added {m.name}")
        return redirect(url_for("manufacturer_list"))

    @app.post("/manufacturers/alias")
    def manufacturer_alias() -> Response:
        m = manufacturers.add_alias(get_conn(), request.form["name"], request.form["alias"])
        flash(f"{request.form['alias']} -> {m.name}")
        return redirect(url_for("manufacturer_list"))

    @app.post("/manufacturers/merge")
    def manufacturer_merge() -> Response:
        if "confirm" not in request.form:
            raise UsageError("merging manufacturers needs confirmation", fix="tick the confirm box")
        r = manufacturers.merge(get_conn(), request.form["source"], request.form["target"])
        flash(f"merged {r.source} into {r.target}: {r.cameras_moved} camera(s) moved")
        return redirect(url_for("manufacturer_list"))

    # ------------------------------------------------------------ review
    def review_context(conn: Any, camera_id: int) -> dict[str, Any]:
        pending = review.pending(conn)
        ids = [p.camera_id for p in pending]
        if camera_id not in ids:
            raise NotFoundError("camera is not in the review queue", fix="evalens review list")
        entry = pending[ids.index(camera_id)]
        cam = cameras.show(conn, camera_id)
        changes = review.changes(conn, camera_id)
        next_id = ids[ids.index(camera_id) + 1] if ids.index(camera_id) + 1 < len(ids) else None
        next_ds = None
        if next_id is not None:
            next_ds = cameras.show(conn, next_id).fields.get("datasheet")
        first_page = next((c.source_page for c in changes if c.source_page), 1)
        return {
            "entry": entry,
            "camera": cam,
            "changes": changes,
            "position": ids.index(camera_id) + 1,
            "total": len(ids),
            "next_id": next_id,
            "next_datasheet": next_ds,
            "datasheet_id": cam.fields.get("datasheet"),
            "first_page": first_page or 1,
            "last_approved": session.get("last_approved"),
        }

    @app.get("/review")
    def review_list() -> str:
        return render_template("review_list.html", rows=review.pending(get_conn()))

    @app.get("/review/<int:camera_id>")
    def review_show(camera_id: int) -> str:
        ctx = review_context(get_conn(), camera_id)
        return render_template("review.html", **ctx)

    @app.post("/review/<int:camera_id>/approve")
    def review_approve(camera_id: int) -> Response:
        conn = get_conn()
        pending_ids = [p.camera_id for p in review.pending(conn)]
        edits = {
            k.removeprefix("set_"): (v or None)
            for k, v in request.form.items()
            if k.startswith("set_")
        }
        result = review.approve(conn, camera_id, edits or None)
        session["last_approved"] = camera_id
        flash(f"approved {result.manufacturer} {result.model}: {result.approved} change(s)")
        remaining = [p.camera_id for p in review.pending(conn)]
        next_id = next((i for i in pending_ids if i != camera_id and i in remaining), None)
        if next_id is None and remaining:
            next_id = remaining[0]
        if request.headers.get("HX-Request"):
            if next_id is None:
                body = render_template("review_done.html")
            else:
                body = render_template("review_pane.html", **review_context(conn, next_id))
            resp = Response(body)
            resp.headers["HX-Push-Url"] = (
                url_for("review_show", camera_id=next_id) if next_id else url_for("review_list")
            )
            return resp
        if next_id is None:
            return redirect(url_for("review_list"))
        return redirect(url_for("review_show", camera_id=next_id))

    @app.post("/review/<int:camera_id>/edit")
    def review_edit(camera_id: int) -> Response:
        field_name = request.form["field"]
        raw = request.form.get("value", "")
        cameras.set_fields(get_conn(), camera_id, {field_name: raw or None}, actor="human")
        flash(f"{field_name} edited")
        return redirect(url_for("review_show", camera_id=camera_id))

    @app.post("/review/<int:camera_id>/reject")
    def review_reject(camera_id: int) -> Response:
        cameras.undo(get_conn(), camera_id, int(request.form["change"]))
        flash("field rejected")
        return redirect(url_for("review_show", camera_id=camera_id))

    @app.post("/review/<int:camera_id>/verify-channels")
    def review_verify(camera_id: int) -> Response:
        cameras.set_fields(get_conn(), camera_id, {"channel_status": "verified"}, actor="human")
        flash("channel count verified")
        return redirect(url_for("review_show", camera_id=camera_id))

    @app.post("/review/<int:camera_id>/requeue")
    def review_requeue(camera_id: int) -> Response:
        conn = get_conn()
        fields = [c.field for c in review.changes(conn, camera_id) if c.field != "datasheet"]
        research.request(
            conn,
            [camera_id],
            fields or settings.str_list("research.spec"),
            request.form.get("note") or None,
        )
        flash("requeued for research")
        return redirect(url_for("review_list"))

    @app.post("/review/<int:camera_id>/wrong-datasheet")
    def review_wrong_datasheet(camera_id: int) -> Response:
        conn = get_conn()
        cameras.set_fields(conn, camera_id, {"datasheet": None}, actor="human")
        research.request(
            conn,
            [camera_id],
            settings.str_list("research.spec"),
            "wrong datasheet detached by reviewer",
        )
        flash("datasheet detached; requeued for research")
        return redirect(url_for("review_list"))

    @app.get("/review/<int:camera_id>/skip")
    def review_skip(camera_id: int) -> Response:
        ids = [p.camera_id for p in review.pending(get_conn())]
        later = [i for i in ids if i != camera_id]
        if not later:
            return redirect(url_for("review_list"))
        idx = ids.index(camera_id) if camera_id in ids else 0
        return redirect(url_for("review_show", camera_id=later[idx % len(later)]))

    @app.post("/review/undo")
    def review_undo() -> Response:
        last = session.get("last_approved")
        if not last:
            raise UsageError("nothing to undo", fix="approve a camera first")
        count = review.undo_approval(get_conn(), int(last))
        session.pop("last_approved", None)
        flash(f"approval undone: {count} change(s) back in review")
        return redirect(url_for("review_show", camera_id=int(last)))

    @app.post("/review/<int:camera_id>/datasheet-url")
    def review_datasheet_url(camera_id: int) -> Response:
        conn = get_conn()
        cam = cameras.show(conn, camera_id)
        outcome = datasheets.fetch_and_cache(
            conn,
            request.form["url"],
            cam.manufacturer,
            get_fetcher(),
            app.config["EVALENS_DATASHEETS_DIR"],
        )
        cameras.set_fields(conn, camera_id, {"datasheet": outcome.datasheet.id}, actor="human")
        flash("datasheet recorded")
        return redirect(url_for("review_show", camera_id=camera_id))

    @app.post("/review/<int:camera_id>/datasheet-upload")
    def review_datasheet_upload(camera_id: int) -> Response:
        conn = get_conn()
        cam = cameras.show(conn, camera_id)
        file = request.files.get("file")
        if file is None or not file.filename:
            raise UsageError("no PDF uploaded", fix="choose a PDF file")
        ds = datasheets.record_manual(
            conn, file.read(), app.config["EVALENS_DATASHEETS_DIR"], cam.manufacturer
        )
        cameras.set_fields(conn, camera_id, {"datasheet": ds.id}, actor="human")
        flash("datasheet uploaded")
        return redirect(url_for("review_show", camera_id=camera_id))

    # ------------------------------------------------------------ datasheets
    @app.get("/datasheets/<int:datasheet_id>")
    def datasheet_show(datasheet_id: int) -> Response:
        ds = datasheets.get(get_conn(), datasheet_id)
        if not ds.local_path:
            abort(404)
        path = Path(ds.local_path)
        if not path.is_absolute():
            path = app.config["EVALENS_DATASHEETS_DIR"] / path
        if not path.is_file():
            abort(404)
        return send_file(path, mimetype="application/pdf", as_attachment=False)

    def datasheet_path(datasheet_id: int) -> Path:
        ds = datasheets.get(get_conn(), datasheet_id)
        if not ds.local_path:
            abort(404)
        path = Path(ds.local_path)
        if not path.is_absolute():
            path = app.config["EVALENS_DATASHEETS_DIR"] / path
        if not path.is_file():
            abort(404)
        return path

    @app.get("/datasheets/<int:datasheet_id>/page/<int:page_number>")
    def datasheet_page(datasheet_id: int, page_number: int) -> Response:
        try:
            png = pdfview.render_page_png(datasheet_path(datasheet_id), page_number)
        except IndexError:
            abort(404)
        return Response(png, mimetype="image/png")

    @app.get("/datasheets/<int:datasheet_id>/highlight")
    def datasheet_highlight(datasheet_id: int) -> Response:
        path = datasheet_path(datasheet_id)
        page_number = request.args.get("page", type=int) or 1
        quote = request.args.get("quote", "")
        rects = pdfview.find_quote_rects(path, page_number, quote)
        return jsonify(
            {
                "found": bool(rects),
                "page": page_number,
                "page_count": pdfview.page_count(path),
                "rects": [{"x": r.x, "y": r.y, "w": r.w, "h": r.h} for r in rects],
            }
        )

    @app.post("/datasheets/prune")
    def datasheet_prune() -> Response:
        result = datasheets.prune(
            get_conn(), app.config["EVALENS_DATASHEETS_DIR"], dry_run="dry_run" in request.form
        )
        verb = "would remove" if result.dry_run else "removed"
        flash(f"{verb} {result.rows} datasheet row(s) and {result.files} file(s)")
        return redirect(url_for("db_page"))

    # ------------------------------------------------------------ research
    def research_context(message: str | None = None) -> dict[str, Any]:
        conn = get_conn()
        return {
            "queue": research.queue(conn),
            "run": research.get_run(conn),
            "message": message,
            "spec": ",".join(settings.str_list("research.spec")),
        }

    @app.get("/research")
    def research_page() -> str:
        return render_template("research.html", **research_context())

    @app.get("/research/status")
    def research_status() -> str:
        return render_template("research.html", **research_context())

    @app.get("/research/fragment")
    def research_fragment() -> str:
        return render_template(
            "research_fragment.html",
            run=research.get_run(get_conn()),
            queue=research.queue(get_conn()),
        )

    @app.post("/research/request")
    def research_request() -> Response:
        conn = get_conn()
        ids = cameras.query_ids(
            conn,
            cameras.ListQuery(
                where=request.form.getlist("w"), manufacturers=request.form.getlist("m")
            ),
        )
        if request.form.get("camera_id"):
            ids = [int(request.form["camera_id"])]
        spec = [
            s for s in request.form.get("spec", "").split(",") if s.strip()
        ] or settings.str_list("research.spec")
        result = research.request(conn, ids, spec, request.form.get("note") or None)
        flash(f"flagged {result.cameras} camera(s); {result.added} new request(s)")
        return redirect(url_for("research_page"))

    @app.post("/research/clear")
    def research_clear() -> Response:
        result = research.clear(get_conn(), None, dry_run="dry_run" in request.form)
        flash(f"cleared {result.removed} request(s) on {result.cameras} camera(s)")
        return redirect(url_for("research_page"))

    @app.post("/research/stop")
    def research_stop() -> Response:
        r = research.stop(get_conn())
        flash(f"run {r.run_id}: stop requested" if r.run_id else "no research run is running")
        return redirect(url_for("research_page"))

    @app.post("/research/run")
    def research_run() -> Response:
        args = ["research", "run"]
        if request.form.get("limit"):
            args += ["--limit", request.form["limit"]]
        if request.form.get("max_cost"):
            args += ["--max-cost", request.form["max_cost"]]
        if request.form.get("manufacturer"):
            args += ["-m", request.form["manufacturer"]]
        if request.form.get("spec"):
            args += ["--spec", request.form["spec"]]
        spawn(args)
        flash("research run started")
        return redirect(url_for("research_page"))

    @app.post("/research/verkada")
    def research_verkada() -> str:
        result = verkada.run_catalog(
            get_conn(), get_fetcher(), str(settings["verkada.pricing_url"])
        )
        msg = (
            f"verkada catalog: {result.lineup} models; {len(result.created)} created;"
            f" {result.requests_added} request(s) added; {len(result.prices)} price(s) recorded"
        )
        return render_template("research.html", **research_context(msg))

    @app.get("/research/eval")
    def research_eval() -> str:
        from evalens.services import evalset

        return render_template("eval.html", cameras=evalset.load_set())

    @app.post("/research/eval")
    def research_eval_run() -> Response:
        args = ["research", "eval"]
        if request.form.get("limit"):
            args += ["--limit", request.form["limit"]]
        spawn(args)
        flash("eval run started")
        return redirect(url_for("research_eval"))

    # ------------------------------------------------------------ reports
    @app.get("/reports")
    def report_list() -> str:
        return render_template("reports.html", kinds=reports.KINDS)

    @app.get("/reports/<kind>")
    def report_form(kind: str) -> str:
        if kind not in reports.KINDS:
            abort(404)
        return render_template("reports.html", kinds=reports.KINDS, selected=kind)

    @app.post("/reports/<kind>")
    def report_run(kind: str) -> Response:
        if kind not in reports.KINDS:
            abort(404)
        input_path = save_upload()
        s = settings
        out_dir = app.config["EVALENS_DATA_DIR"] / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        output = out_dir / reports.default_output(input_path, kind)
        assumed = (
            "report.count_column",
            "report.encoder_mp",
            "report.missing_mp",
            "report.replace",
            "report.msrp",
            "report.encoder_equivalent",
            "report.exclude_form_factors",
            "research.spec",
            "import.manufacturer_column",
            "import.model_column",
            "hcl.max_age_days",
        )

        def show(v: object) -> str:
            if v is None or v == "" or v == []:
                return "(unset)"
            if isinstance(v, bool):
                return "yes" if v else "no"
            if isinstance(v, list):
                return ", ".join(str(x) for x in v)
            return str(v)

        req = reports.ReportRequest(
            kind=kind,
            input=input_path,
            output=output,
            spec=s.str_list("research.spec"),
            manufacturer_column=str(s["import.manufacturer_column"]) or None,
            model_column=str(s["import.model_column"]) or None,
            count_column=request.form.get("count_column") or None,
            encoder_mp=float(request.form["encoder_mp"])
            if request.form.get("encoder_mp")
            else None,
            missing_mp=float(request.form["missing_mp"])
            if request.form.get("missing_mp")
            else None,
            replace=[p.strip() for p in request.form.get("replace", "").split(",") if p.strip()]
            if kind == "bom"
            else [],
            msrp="no_msrp" not in request.form,
            exclude_form_factors=s.str_list("report.exclude_form_factors"),
            assumptions=[reports.Assumption(k, show(s[k]), s.values[k].source) for k in assumed],
        )
        prepared = reports.prepare(req)
        conn = get_conn()
        reports.resolve_replace(conn, req)
        fresh = hcl.ensure_fresh(conn, str(s["hcl.url"]), int(str(s["hcl.max_age_days"])))
        result = reports.run(conn, prepared, fresh.describe())
        return send_file(
            result.output,
            as_attachment=True,
            download_name=result.output.name,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    # ------------------------------------------------------------ hcl / config / db / doctor
    @app.get("/hcl")
    def hcl_page() -> str:
        st = hcl.status(get_conn(), int(str(settings["hcl.max_age_days"])))
        return render_template("hcl.html", status=st)

    @app.post("/hcl/sync")
    def hcl_sync() -> Response:
        result = hcl.sync(get_conn(), str(settings["hcl.url"]))
        flash(f"synced {result.entries} HCL entries")
        return redirect(url_for("hcl_page"))

    @app.get("/config")
    def config_page() -> str:
        user_path = _user_config_path()
        rows = [
            {"key": v.key, "value": v.value, "source": v.source} for v in settings.values.values()
        ]
        return render_template(
            "config.html", rows=rows, user_path=user_path, db_path=app.config["EVALENS_DB_PATH"]
        )

    @app.post("/config/set")
    def config_set() -> Response:
        key = request.form["key"]
        config.get_setting(key)
        user_path = _user_config_path()
        data: dict[str, object] = {}
        if user_path.is_file():
            data = tomllib.loads(user_path.read_text(encoding="utf-8"))
        value = request.form.get("value", "")
        new = config.set_in(data, key, None if "unset" in request.form else value)
        user_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = user_path.with_suffix(".toml.tmp")
        tmp.write_text(config.dumps(new), encoding="utf-8")
        tmp.replace(user_path)
        flash(f"{key} written to {user_path}")
        return redirect(url_for("config_page"))

    @app.get("/db")
    def db_page() -> str:
        report = maintenance.check(get_conn(), app.config["EVALENS_DATASHEETS_DIR"])
        return render_template(
            "db.html", db_path=app.config["EVALENS_DB_PATH"], findings=report.findings, ok=report.ok
        )

    @app.post("/db/backup")
    def db_backup() -> Response:
        path = maintenance.backup(get_conn(), app.config["EVALENS_DATA_DIR"] / "backups")
        flash(f"backup written to {path}")
        return redirect(url_for("db_page"))

    @app.get("/doctor")
    def doctor_page() -> str:
        data_dir = app.config["EVALENS_DATA_DIR"]
        user_path = _user_config_path()
        local = _local_config_path()
        inputs = maintenance.DoctorInputs(
            sqlite_version=system.version_info().sqlite,
            data_dir=data_dir,
            db_path=app.config["EVALENS_DB_PATH"],
            datasheets_dir=app.config["EVALENS_DATASHEETS_DIR"],
            user_config=user_path,
            local_config=local if local.is_file() else None,
            claude_cli=shutil.which("claude"),
        )
        report = maintenance.doctor(get_conn(), inputs)
        return render_template("doctor.html", findings=report.findings, ok=report.ok)

    return app
