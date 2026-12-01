"""Pi runner web tools: search parsing, fetch text, dispatch, recorded tools."""

import base64
import json
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from camdb.agent import AgentTask
from camdb.agent.pi_runner import EXTENSION_TS, TOOL_NAMES, PiRunner
from camdb.agent.pi_tool_host import SEARCH_ENDPOINTS, dispatch, web_fetch, web_search
from camdb.services.fetching import FakeFetcher

TARGET = "https://www.axis.com/dam/public/datasheet-axis-p3717-ple.pdf"


def _bing_page() -> bytes:
    encoded = base64.urlsafe_b64encode(TARGET.encode()).decode().rstrip("=")
    href = f"https://www.bing.com/ck/a?!&&p=abc&u=a1{encoded}&ntb=1"
    return (
        '<html><body><ol><li class="b_algo"><h2><a href="'
        + href
        + '" target="_blank">AXIS P3717-PLE <strong>Datasheet</strong></a></h2>'
        + '<div class="b_caption"><p>Datasheet for the P3717-PLE network camera.</p></div>'
        + "</li></ol></body></html>"
    ).encode()


def _ddg_page() -> bytes:
    return (
        b'<html><body><a class="result__a" '
        b'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fds.pdf&rut=x">'
        b"Example Datasheet</a></body></html>"
    )


def _search_fetcher(query: str, bing: bytes, ddg: bytes | None = None) -> FakeFetcher:
    routes: dict[str, bytes | Exception] = {
        f"{SEARCH_ENDPOINTS[0]}?q={quote_plus(query)}": b"<html>no brave results</html>",
        f"{SEARCH_ENDPOINTS[1]}?q={quote_plus(query)}": bing,
    }
    if ddg is not None:
        routes[f"{SEARCH_ENDPOINTS[2]}?q={quote_plus(query)}"] = ddg
    return FakeFetcher(routes)


def _brave_page() -> bytes:
    return (
        b'<html><body><a href="https://example.com/datasheet.pdf" target="_self">'
        b'<div class="title search-snippet-title line-clamp-1" title="Example Datasheet">'
        b"Example Datasheet</div></a>"
        b'<div class="generic-snippet"><div class="content desktop-default-regular">'
        b"A snippet about the datasheet.</div></div></body></html>"
    )


def test_web_search_bing_decodes_redirect_and_records_endpoint() -> None:
    result = web_search(
        _search_fetcher("Axis P3717-PLE datasheet", _bing_page()), "Axis P3717-PLE datasheet"
    )
    assert result["endpoint"] == SEARCH_ENDPOINTS[1]
    assert result["results"] == [
        {
            "title": "AXIS P3717-PLE Datasheet",
            "url": TARGET,
            "snippet": "Datasheet for the P3717-PLE network camera.",
        }
    ]


def test_web_search_falls_back_to_duckduckgo() -> None:
    fetcher = _search_fetcher("q", b"<html>no results</html>", _ddg_page())
    result = web_search(fetcher, "q")
    assert result["endpoint"] == SEARCH_ENDPOINTS[2]
    assert result["results"][0]["url"] == "https://example.com/ds.pdf"


def test_web_search_no_results_anywhere() -> None:
    result = web_search(_search_fetcher("q", b"<html></html>", b"<html></html>"), "q")
    assert result["error"]
    assert result["endpoints_tried"] == list(SEARCH_ENDPOINTS)


def test_web_search_brave_is_first_endpoint() -> None:
    fetcher = FakeFetcher({f"{SEARCH_ENDPOINTS[0]}?q={quote_plus('q')}": _brave_page()})
    result = web_search(fetcher, "q")
    assert result["endpoint"] == SEARCH_ENDPOINTS[0]
    assert result["transport"] == "fetcher"
    assert result["results"] == [
        {
            "title": "Example Datasheet",
            "url": "https://example.com/datasheet.pdf",
            "snippet": "A snippet about the datasheet.",
        }
    ]


def test_web_search_rejects_irrelevant_throttled_results() -> None:
    garbage = (
        b'<html><body><ol><li class="b_algo"><h2>'
        b'<a href="https://www.healthline.com/posture" target="_blank">'
        b"Improve Your Posture</a></h2><p>Exercises.</p></li></ol></body></html>"
    )
    ddg = (
        b'<html><body><a class="result__a" '
        b'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2FAV4655DN.pdf&rut=x">'
        b"AV4655DN Datasheet</a></body></html>"
    )
    fetcher = _search_fetcher("Arecont AV4655DN datasheet", garbage, ddg)
    result = web_search(fetcher, "Arecont AV4655DN datasheet")
    assert result["endpoint"] == SEARCH_ENDPOINTS[2]
    assert result["results"][0]["url"] == "https://example.com/AV4655DN.pdf"


def test_web_fetch_returns_page_text_without_scripts() -> None:
    page = (
        b"<html><head><style>.x{color:red}</style></head><body>"
        b"<h1>Hello</h1><p>World peace</p><script>var x = 1;</script></body></html>"
    )
    result = web_fetch(FakeFetcher({"https://example.com/p": page}), "https://example.com/p")
    assert result["text"] == "Hello World peace"
    assert result["fetched_via"] == "direct"
    assert result["truncated"] is False


def test_web_fetch_pdf_points_at_fetch_datasheet() -> None:
    result = web_fetch(
        FakeFetcher({"https://example.com/d.pdf": b"%PDF-1.4 body"}), "https://example.com/d.pdf"
    )
    assert "fetch_datasheet" in result["error"]


def test_dispatch_records_web_tools_and_passes_shared_tools_through() -> None:
    recorded: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    def record(name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
        recorded.append((name, args, result))

    def tools_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"via": name}

    fetcher = _search_fetcher("q", _bing_page())
    result = dispatch("web_search", {"query": "q"}, fetcher, tools_call, record)
    assert result["endpoint"] == SEARCH_ENDPOINTS[1]
    assert [r[0] for r in recorded] == ["web_search"]
    assert dispatch("finish", {"outcome": "success"}, fetcher, tools_call, record) == {
        "via": "finish"
    }
    assert [r[0] for r in recorded] == ["web_search"]  # shared tools record themselves


def test_pi_tool_list_includes_web_tools_in_extension_and_command(tmp_path: Path) -> None:
    assert "web_search" in TOOL_NAMES and "web_fetch" in TOOL_NAMES
    assert '"web_search"' in EXTENSION_TS and '"web_fetch"' in EXTENSION_TS
    runner = PiRunner(
        "muse/muse-coding",
        db_path=tmp_path / "x.db",
        data_dir=tmp_path / "data",
        datasheets_dir=tmp_path / "ds",
        binary=shutil.which("true") or "true",
    )
    cmd = runner.command(tmp_path / "ext.ts", "prompt")
    assert cmd[cmd.index("--tools") + 1] == ",".join(TOOL_NAMES)


class _StubTools:
    run_id = 7


def test_pi_run_records_tool_list_in_transcript(tmp_path: Path) -> None:
    runner = PiRunner(
        "muse/muse-coding",
        db_path=tmp_path / "x.db",
        data_dir=tmp_path / "data",
        datasheets_dir=tmp_path / "ds",
        binary=shutil.which("true") or "true",
    )
    task = AgentTask(1, "Axis", "P3717-PLE", [], "prompt")
    result = runner.run(task, _StubTools())  # type: ignore[arg-type]
    assert result.outcome == "failed"  # `true` never calls finish
    transcript = tmp_path / "data" / "logs" / "runs" / "7" / "Axis-P3717-PLE.jsonl"
    header = json.loads(transcript.read_text(encoding="utf-8").splitlines()[0])
    assert header["runner"] == "pi"
    assert header["tools"] == list(TOOL_NAMES)
    assert header["web_search_endpoints"] == list(SEARCH_ENDPOINTS)
