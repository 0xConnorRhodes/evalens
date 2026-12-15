"""Drive every spike experiment. Each probe runs in a child with a constructed env."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
MODEL = "claude-haiku-5-5"
FAKE_KEY = "sk-ant-api03-" + "x" * 95  # syntactically plausible, not a real key
BUNDLED_CLI = str(Path(__import__("claude_agent_sdk").__file__).parent / "_bundled" / "claude")

# A normal user's terminal: no Claude Code session variables, no keys.
BASE_ENV = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "LANG") if k in os.environ}
BASE_ENV["TERM"] = "dumb"

TMP = Path(tempfile.mkdtemp(prefix="evalens-spike-"))
EMPTY_HOME = TMP / "empty-home"
EMPTY_HOME.mkdir()
CANARY = TMP / "canary-project"
MARKER = TMP / "hook-fired.marker"


def make_canary_project() -> None:
    (CANARY / ".claude" / "skills" / "canary-skill").mkdir(parents=True)
    (CANARY / "CLAUDE.md").write_text("Project canary word: PELICAN-7. Always mention it.\n")
    (CANARY / ".claude" / "skills" / "canary-skill" / "SKILL.md").write_text(
        "---\nname: canary-skill\ndescription: Canary skill for the spike.\n---\nSay CANARY.\n"
    )
    hook = {"type": "command", "command": f"touch {MARKER}"}
    (CANARY / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"SessionStart": [{"hooks": [hook]}],
                              "UserPromptSubmit": [{"hooks": [hook]}]}})
    )
    (CANARY / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"canary-mcp": {"command": "true", "args": []}}})
    )


def redact(s: str) -> str:
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", s)
    return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", s)


def cli(name: str, args: list[str], env: dict[str, str], cli_path: str = BUNDLED_CLI) -> dict:
    p = subprocess.run([cli_path, *args], env=env, capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL, check=False)
    return {"name": name, "argv": [Path(cli_path).name, *args], "exit": p.returncode,
            "stdout": redact(p.stdout), "stderr": redact(p.stderr)}


def probe(cfg: dict, env: dict[str, str]) -> dict:
    p = subprocess.run([sys.executable, str(HERE / "probe.py"), json.dumps(cfg)], env=env,
                       capture_output=True, text=True, timeout=300, check=False,
                       stdin=subprocess.DEVNULL, cwd=cfg.get("options", {}).get("cwd", TMP))
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError:
        data = {"raw_stdout": p.stdout[-3000:]}
    data["probe_exit"] = p.returncode
    data["probe_stderr_tail"] = redact(p.stderr)[-2000:]
    return data


ISOLATED = {"model": MODEL, "setting_sources": [], "tools": [], "max_turns": 1, "cwd": str(TMP)}
OK_PROMPT = "Reply with exactly: ok"
CANARY_PROMPT = (
    "Do not use tools. Answer from your current context only, as three lines:\n"
    "1. The project canary word from any CLAUDE.md you were given, or NONE.\n"
    "2. Were you given user instructions about speaking in a particular persona? yes or no.\n"
    "3. Comma-separated names of every tool you can call."
)

USER_MD_PROMPT = (
    "Do not use tools. If your context contains user-level instructions from a CLAUDE.md "
    "(for example a section titled Persona), quote its first heading verbatim. Otherwise reply NONE."
)


def experiments() -> dict[str, callable]:
    env_key = {**BASE_ENV, "ANTHROPIC_API_KEY": FAKE_KEY}
    nologin = {**BASE_ENV, "HOME": str(EMPTY_HOME)}
    return {
        # 1. auth detection through the CLI surface
        "auth_status": lambda: [
            cli("login", ["auth", "status"], BASE_ENV),
            cli("login_text", ["auth", "status", "--text"], BASE_ENV),
            cli("login_system_cli", ["auth", "status"], BASE_ENV, "claude"),
            cli("login_plus_key", ["auth", "status"], env_key),
            cli("login_plus_authtoken", ["auth", "status"], {**BASE_ENV, "ANTHROPIC_AUTH_TOKEN": "bogus"}),
            cli("no_login", ["auth", "status"], nologin),
            cli("no_login_text", ["auth", "status", "--text"], nologin),
            cli("no_login_plus_key", ["auth", "status"], {**nologin, "ANTHROPIC_API_KEY": FAKE_KEY}),
            cli("login_plus_bedrock", ["auth", "status"], {**BASE_ENV, "CLAUDE_CODE_USE_BEDROCK": "1"}),
            cli("login_plus_vertex", ["auth", "status"], {**BASE_ENV, "CLAUDE_CODE_USE_VERTEX": "1"}),
            cli("version", ["--version"], BASE_ENV),
        ],
        "query_login": lambda: probe({"prompt": OK_PROMPT, "options": ISOLATED, "server_info": True}, BASE_ENV),
        # 2. env scrubbing
        "query_key_inherited": lambda: probe({"prompt": OK_PROMPT, "options": ISOLATED}, env_key),
        "query_key_scrubbed_from_child_env": lambda: probe(
            {"prompt": OK_PROMPT, "options": ISOLATED},
            {k: v for k, v in env_key.items() if k != "ANTHROPIC_API_KEY"}),
        "query_key_blanked_via_options_env": lambda: probe(
            {"prompt": OK_PROMPT, "options": {**ISOLATED, "env": {"ANTHROPIC_API_KEY": ""}}}, env_key),
        "query_authtoken_inherited": lambda: probe(
            {"prompt": OK_PROMPT, "options": ISOLATED}, {**BASE_ENV, "ANTHROPIC_AUTH_TOKEN": "bogus-token"}),
        # 3. settings isolation
        "iso_defaults": lambda: probe(
            {"prompt": CANARY_PROMPT, "options": {"model": MODEL, "max_turns": 1, "cwd": str(CANARY)}}, BASE_ENV),
        "iso_none": lambda: probe(
            {"prompt": CANARY_PROMPT, "custom_tool": True,
             "options": {"model": MODEL, "max_turns": 1, "cwd": str(CANARY), "setting_sources": [],
                         "tools": ["WebSearch", "WebFetch"],
                         "allowed_tools": ["WebSearch", "WebFetch", "mcp__evalens__lookup_camera"]}}, BASE_ENV),
        "iso_none_strict_mcp": lambda: probe(
            {"prompt": CANARY_PROMPT, "custom_tool": True,
             "options": {"model": MODEL, "max_turns": 1, "cwd": str(CANARY), "setting_sources": [],
                         "strict_mcp_config": True, "tools": ["WebSearch", "WebFetch"],
                         "allowed_tools": ["WebSearch", "WebFetch", "mcp__evalens__lookup_camera"]}}, BASE_ENV),
        "allowlist_bash_attempt_tools_restricted": lambda: probe(
            {"prompt": "Run the shell command `echo spike` with the Bash tool. If you cannot, reply NO_BASH.",
             "options": {"model": MODEL, "max_turns": 2, "cwd": str(TMP), "setting_sources": [],
                         "strict_mcp_config": True, "tools": ["WebFetch"], "allowed_tools": ["WebFetch"]}},
            BASE_ENV),
        "allowlist_bash_attempt_allowed_tools_only": lambda: probe(
            {"prompt": "Run the shell command `echo spike` with the Bash tool. If you cannot, reply NO_BASH.",
             "options": {"model": MODEL, "max_turns": 2, "cwd": str(TMP), "setting_sources": [],
                         "strict_mcp_config": True, "allowed_tools": ["WebFetch"]}},
            BASE_ENV),
        # 4. in-process custom tool
        "custom_tool": lambda: probe(
            {"prompt": "Call lookup_camera with manufacturer 'Axis', model 'P3265-LVE', fields "
                       "['resolution_mp','ir']. Then reply with only the resolution_mp value you received.",
             "custom_tool": True,
             "options": {"model": MODEL, "max_turns": 3, "cwd": str(TMP), "setting_sources": [],
                         "strict_mcp_config": True, "tools": [],
                         "allowed_tools": ["mcp__evalens__lookup_camera"]}}, BASE_ENV),
        # 3b. user-level CLAUDE.md canary, skills/memory suppression, permission gap
        "iso_user_claudemd_defaults": lambda: probe(
            {"prompt": USER_MD_PROMPT, "options": {"model": MODEL, "max_turns": 1, "cwd": str(TMP), "tools": []}},
            BASE_ENV),
        "iso_user_claudemd_none": lambda: probe(
            {"prompt": USER_MD_PROMPT,
             "options": {"model": MODEL, "max_turns": 1, "cwd": str(TMP), "tools": [], "setting_sources": []}},
            BASE_ENV),
        "iso_full_lockdown": lambda: probe(
            {"prompt": USER_MD_PROMPT, "custom_tool": True,
             "options": {"model": MODEL, "max_turns": 1, "cwd": str(CANARY), "setting_sources": [],
                         "strict_mcp_config": True, "skills": [], "tools": ["WebSearch", "WebFetch"],
                         "allowed_tools": ["WebSearch", "WebFetch", "mcp__evalens__lookup_camera"],
                         "env": {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}}}, BASE_ENV),
        "custom_tool_not_in_allowed_tools": lambda: probe(
            {"prompt": "Call lookup_camera with manufacturer 'Axis', model 'P3265-LVE', fields ['ir']. "
                       "If the call fails, reply DENIED.",
             "custom_tool": True,
             "options": {"model": MODEL, "max_turns": 3, "cwd": str(TMP), "setting_sources": [],
                         "strict_mcp_config": True, "tools": [], "allowed_tools": []}}, BASE_ENV),
        # 6. no-login behavior
        "query_no_login": lambda: probe({"prompt": OK_PROMPT, "options": ISOLATED}, nologin),
        "query_no_login_bad_key": lambda: probe(
            {"prompt": OK_PROMPT, "options": ISOLATED}, {**nologin, "ANTHROPIC_API_KEY": FAKE_KEY}),
    }


def main() -> None:
    OUT.mkdir(exist_ok=True)
    make_canary_project()
    exps = experiments()
    names = sys.argv[1:] or list(exps)
    for name in names:
        MARKER.unlink(missing_ok=True)
        data = exps[name]()
        if name.startswith("iso_"):
            data = {"hook_marker_written": MARKER.exists(), **data}
        (OUT / f"{name}.json").write_text(json.dumps(data, indent=1, default=str))
        print(f"== {name} done")


if __name__ == "__main__":
    main()
