import json

import pytest

from evalens.agent import knowledge, providers
from evalens.agent.claude_runner import AuthInfo, ClaudeRunner
from evalens.agent.pi_runner import PiRunner
from evalens.services.errors import UsageError


def fake_post_factory(payload, seen):
    def post(url, headers, body):
        seen.append((url, headers, body))
        return payload

    return post


def test_defaults_and_validation():
    assert providers.resolve("claude").search == "anthropic"
    assert providers.resolve("pi").search == "open-websearch"
    with pytest.raises(UsageError):
        providers.resolve("pi", "anthropic")
    with pytest.raises(UsageError, match="EXA_API_KEY"):
        providers.resolve("claude", "exa", env={})
    with pytest.raises(UsageError):
        providers.resolve("claude", "exa", env={"EXA_API_KEY": "x"}, exa_search_type="bad")


def test_exa_search_shape_truncation_fee():
    seen = []
    cfg = providers.resolve("claude", "exa", "exa", env={"EXA_API_KEY": "k"})
    tools = providers.ProviderTools(
        cfg,
        env={"EXA_API_KEY": "k"},
        post=fake_post_factory({"results": [{"title": "t", "url": "u", "text": "x" * 5000}]}, seen),
    )
    out = tools.web_search(query="axis datasheet")
    assert seen[0][0] == "https://api.exa.ai/search"
    assert seen[0][2]["type"] == "auto" and seen[0][2]["numResults"] == 10
    assert len(out["results"][0]["excerpt"]) == providers.MAX_EXCERPT_CHARS
    assert tools.summary()["external_cost_usd"] == 0.007
    assert tools.summary()["counts"] == {"exa.search": 1}


def test_parallel_search_shape_and_fetch():
    seen = []
    cfg = providers.resolve("pi", "parallel", "parallel", env={"PARALLEL_API_KEY": "k"})
    tools = providers.ProviderTools(
        cfg,
        env={"PARALLEL_API_KEY": "k"},
        post=fake_post_factory(
            {"results": [{"title": "t", "url": "u", "excerpts": ["a", "b"]}]}, seen
        ),
    )
    out = tools.web_search(objective="find datasheet", search_queries=["axis", "pdf"])
    assert seen[0][2]["objective"] == "find datasheet"
    assert seen[0][2]["search_queries"] == ["axis", "pdf"]
    assert "max_results" not in seen[0][2]  # the API answers 422 to a top-level max_results
    assert seen[0][2]["advanced_settings"] == {"max_results": providers.MAX_RESULTS}
    assert out["results"][0]["excerpt"] == "a b"
    tools.web_fetch("https://example.com")
    assert seen[1][0].endswith("/v1/extract")
    assert seen[1][2]["advanced_settings"] == {
        "full_content": {"max_chars_per_result": providers.MAX_FETCH_CHARS}
    }
    assert tools.summary()["counts"] == {"parallel.search": 1, "parallel.fetch": 1}


def test_provider_error_recorded_no_fee():
    cfg = providers.resolve("claude", "exa", "none", env={"EXA_API_KEY": "k"})

    def boom(url, headers, body):
        raise RuntimeError("HTTP 500")

    tools = providers.ProviderTools(cfg, env={"EXA_API_KEY": "k"}, post=boom)
    out = tools.web_search(query="q")
    assert "error" in out
    assert tools.summary()["external_cost_usd"] == 0.0
    assert tools.records[0].ok is False


def test_tool_allowlists():
    claude = ClaudeRunner(
        "sonnet",
        AuthInfo("login", "x"),
        providers=providers.resolve("claude", "exa", "none", env={"EXA_API_KEY": "k"}),
    )
    names = claude.tool_names()
    assert "mcp__evalens__web_search" in names
    assert "WebSearch" not in names and "WebFetch" not in names
    assert "mcp__evalens__set_fields" in names
    pi = PiRunner.__new__(PiRunner)
    pi.providers = providers.resolve("pi", "parallel", "none", env={"PARALLEL_API_KEY": "k"})
    pi._web_tools = []
    assert pi.tool_names()[-1] == "web_search"
    assert not any("open_websearch" in n for n in pi.tool_names())


def test_prompt_overrides(tmp_path):
    pf = tmp_path / "p.md"
    pf.write_text("CUSTOM PROCEDURE")
    opts = knowledge.PromptOptions(prompt_file=pf)
    prompt = knowledge.build_prompt(
        "Axis", "M1", [], knowledge.ManufacturerKnowledge(), [], options=opts
    )
    assert "CUSTOM PROCEDURE" in prompt
    prompt = knowledge.build_prompt(
        "Axis",
        "M1",
        [],
        knowledge.ManufacturerKnowledge(),
        [],
        options=knowledge.PromptOptions(no_procedure=True),
    )
    assert prompt.startswith("# Task")
    mdir = tmp_path / "mfr"
    mdir.mkdir()
    (mdir / "axis.md").write_text("AXIS OVERRIDE")
    know = knowledge.manufacturer_knowledge(
        "Axis", None, knowledge.PromptOptions(manufacturer_dir=mdir)
    )
    assert know.prose == "AXIS OVERRIDE"
    (mdir / "axis.md").write_text("")
    know = knowledge.manufacturer_knowledge(
        "Axis", None, knowledge.PromptOptions(manufacturer_dir=mdir)
    )
    assert know.prose == ""
    know = knowledge.manufacturer_knowledge(
        "Axis", None, knowledge.PromptOptions(no_manufacturer=True)
    )
    assert know.prose == ""
    with pytest.raises(UsageError):
        knowledge.PromptOptions(prompt_file=tmp_path / "missing.md").validate()


def test_run_configuration_recorded(tmp_path):
    # Orchestrator with fake runner records config and prompt hash.
    from evalens.agent.fake import FakeRunner
    from evalens.agent.orchestrator import Orchestrator
    from evalens.services import evalset, fetching, store

    conn = store.open_store(store.db_path(tmp_path), notify=lambda s: None)
    cams = evalset.load_set()[:1]
    ids = evalset.seed_and_flag(conn, cams)
    cfg = providers.resolve("claude", "exa", "none", env={"EXA_API_KEY": "k"})
    summary = Orchestrator(
        conn,
        data_dir=tmp_path,
        datasheets_dir=tmp_path / "ds",
        fetcher=fetching.FakeFetcher({}),
        runner=FakeRunner(),
        camera_ids=ids,
        providers=cfg,
        runner_name="claude",
        prompt_options=knowledge.PromptOptions(no_procedure=True),
    ).run()
    row = conn.execute(
        "SELECT search_provider, fetch_provider, procedure_prompt_source,"
        " manufacturer_prompt_mode FROM research_run WHERE id = ?",
        (summary.run_id,),
    ).fetchone()
    assert tuple(row) == ("exa", "none", "none", "packaged")
    item = conn.execute(
        "SELECT prompt_hash, external_tool_counts FROM research_run_item WHERE run_id = ?",
        (summary.run_id,),
    ).fetchone()
    assert item[0] and json.loads(item[1]) == {}
    conn.close()


EVALENS5 = ["fetch_datasheet", "read_datasheet", "search_datasheet", "set_fields", "finish"]


def _pi(search, fetch, env):
    pi = PiRunner.__new__(PiRunner)
    pi.providers = providers.resolve("pi", search, fetch, env=env)
    pi._web_tools = ["open_websearch_search", "open_websearch_fetchwebcontent"]
    return pi


def test_pi_mixed_provider_allowlists_exact():
    env = {"EXA_API_KEY": "k", "PARALLEL_API_KEY": "k"}
    assert list(_pi("exa", "open-websearch", env).tool_names()) == [
        *EVALENS5,
        "web_search",
        "open_websearch_fetchwebcontent",
    ]
    assert list(_pi("open-websearch", "exa", env).tool_names()) == [
        *EVALENS5,
        "open_websearch_search",
        "web_fetch",
    ]
    assert list(_pi("open-websearch", "open-websearch", env).tool_names()) == [
        *EVALENS5,
        "open_websearch_search",
        "open_websearch_fetchwebcontent",
    ]
    assert list(_pi("parallel", "none", env).tool_names()) == [*EVALENS5, "web_search"]


def test_claude_mixed_provider_allowlists_exact():
    env = {"EXA_API_KEY": "k"}
    five = [f"mcp__evalens__{n}" for n in EVALENS5]
    for search, fetch, web in [
        (
            "exa",
            "open-websearch",
            ["mcp__evalens__web_search", "mcp__open-websearch__fetchWebContent"],
        ),
        ("open-websearch", "exa", ["mcp__open-websearch__search", "mcp__evalens__web_fetch"]),
        ("anthropic", "anthropic", ["WebSearch", "WebFetch"]),
    ]:
        cfg = providers.resolve("claude", search, fetch, env=env)
        assert cfg.tool_names("claude") == [*web, *five]
        runner = ClaudeRunner("sonnet", AuthInfo("login", "x"), providers=cfg)
        assert runner.tool_names() == [*web, *five]
    cfg = providers.resolve("pi", "open-websearch", "open-websearch", env={})
    assert cfg.tool_names("pi") == [
        *EVALENS5,
        "open_websearch_search",
        "open_websearch_fetchwebcontent",
    ]


def test_external_telemetry_accumulates_across_tool_hosts(tmp_path):
    # Simulate Pi: fresh ProviderTools per call, same run item row.
    from evalens.agent.tools import AgentTools
    from evalens.services import fetching, store

    conn = store.open_store(store.db_path(tmp_path), notify=lambda s: None)
    conn.execute("INSERT INTO research_run (status) VALUES ('running')")
    conn.execute("INSERT INTO manufacturer (name, kind) VALUES ('Acme', 'third_party')")
    conn.execute("INSERT INTO camera (manufacturer_id, model, model_key) VALUES (1, 'M1', 'm1')")
    conn.execute("INSERT INTO research_run_item (run_id, camera_id) VALUES (1, 1)")
    conn.commit()
    cfg = providers.resolve("pi", "exa", "exa", env={"EXA_API_KEY": "k"})
    for _ in range(2):
        pt = providers.ProviderTools(
            cfg, env={"EXA_API_KEY": "k"}, post=fake_post_factory({"results": []}, [])
        )
        tools = AgentTools(
            conn, 1, 1, tmp_path, fetching.FakeFetcher({}), "Acme", provider_tools=pt
        )
        tools.web_search(query="q")
    row = conn.execute(
        "SELECT external_tool_counts, external_cost_usd FROM research_run_item"
    ).fetchone()
    assert json.loads(row[0]) == {"exa.search": 2}
    assert row[1] == 0.014
    conn.close()


def test_in_process_provider_calls_are_counted_once(conn, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """One ProviderTools across a camera's calls (the Claude runner) must not
    re-add earlier calls to the run item on every new call."""
    from evalens.agent.tools import AgentTools
    from evalens.services import cameras, fetching, manufacturers

    manufacturers.add(conn, "Acme")
    cam = cameras.add(conn, "Acme", "C100", {}).id
    run = conn.execute("INSERT INTO research_run (status, pid) VALUES ('running', 1)").lastrowid
    conn.execute("INSERT INTO research_run_item (run_id, camera_id) VALUES (?, ?)", (run, cam))
    conn.commit()
    cfg = providers.resolve("claude", "exa", "exa", env={"EXA_API_KEY": "k"})
    ptools = providers.ProviderTools(
        cfg,
        env={"EXA_API_KEY": "k"},
        post=fake_post_factory({"results": [{"url": "u", "text": "t"}]}, []),
    )
    tools = AgentTools(
        conn, cam, run, tmp_path, fetching.FakeFetcher({}), "Acme", provider_tools=ptools
    )
    for _ in range(5):
        tools.web_search(query="q")
    tools.web_fetch("https://example.com/x")
    row = conn.execute(
        "SELECT external_tool_counts, external_cost_usd FROM research_run_item"
    ).fetchone()
    assert json.loads(row[0]) == {"exa.search": 5, "exa.fetch": 1}
    assert row[1] == round(5 * 0.007 + 0.001, 6)
