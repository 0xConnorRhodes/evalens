"""`python -m camdb.web`: the web UI server process (docs/spec/web.md).

Binds 127.0.0.1 by default; a non-loopback host prints a no-auth warning.
Default port 8765: when busy, if a CamDB serving the same database answers
/healthz, open the browser to it and exit; otherwise take the next free port.
Foreground only, no daemon mode.
"""

import argparse
import http.client
import json
import socket
import sys
from pathlib import Path

from camdb import platform
from camdb.services import store
from camdb.web import create_app


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


def _probe(port: int) -> dict[str, object] | None:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        conn.request("GET", "/healthz")
        resp = conn.getresponse()
        if resp.status != 200:
            return None
        data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("status") == "ok" and "camdb" in data:
            return data
        return None
    except Exception:
        return None


def _free(host: str, port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(prog="camdb-web")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--datasheets-dir", type=Path, default=None)
    parser.add_argument("--start-path", default="/")
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()
    db_path = str(store.db_path(args.data_dir))
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        _err(
            "camdb: warning: serving on a non-loopback address with no authentication;"
            " anyone who can reach this host can use the UI and start research"
        )
    port = args.port
    if not _free(args.host, port):
        found = _probe(port)
        if found is not None and found.get("db") == db_path:
            url = f"http://127.0.0.1:{port}{args.start_path}"
            _err(f"camdb: already serving this database at {url}")
            if not args.no_open:
                platform.open_url(url)
            return 0
        while not _free(args.host, port):
            port += 1
        _err(f"camdb: port {args.port} is busy; using {port}")
    app = create_app(data_dir=args.data_dir, datasheets_dir=args.datasheets_dir)
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        app.config["CAMDB_ALLOWED_HOSTS"] = (args.host,)
    url = f"http://{args.host}:{port}{args.start_path}"
    _err(f"camdb: serving at {url} (database {db_path})")
    if not args.no_open:
        platform.open_url(url)
    from waitress import serve

    serve(app, host=args.host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
