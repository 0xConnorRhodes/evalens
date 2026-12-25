"""A settled run with no finish call reports the model's closing words.

The flash models occasionally end their turn with prose instead of the
finish tool. The failure note must carry that prose so the CLI, the
review UI, and the transcript show what the model thought it did.
"""

from evalens.agent import AgentTask
from evalens.agent.pi_runner import PiRunner
from tests.test_pi_teardown import _StubTools

FAKE_PI_EVENTS = """
import json, os, sys
text = os.environ.get("FAKE_PI_TEXT", "")
if text:
    print(json.dumps({"type": "message_end", "message": {
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
    }}), flush=True)
print(json.dumps({"type": "agent_settled"}), flush=True)
"""


def _run(tmp_path, monkeypatch, text):
    fake = tmp_path / "fake-pi"
    fake.write_text("#!/usr/bin/env python3\n" + FAKE_PI_EVENTS, encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("FAKE_PI_TEXT", text)
    runner = PiRunner(
        "provider/model",
        db_path=tmp_path / "x.db",
        data_dir=tmp_path / "data",
        datasheets_dir=tmp_path / "ds",
        binary=str(fake),
        web_tools=[],
        timeout_s=60,
    )
    task = AgentTask(1, "Axis", "P3717-PLE", [], "prompt")
    return runner.run(task, _StubTools())  # type: ignore[arg-type]


def test_no_finish_note_carries_model_text(tmp_path, monkeypatch) -> None:
    result = _run(tmp_path, monkeypatch, "Could not find a datasheet for this model.")
    assert result.outcome == "failed"
    assert result.note == (
        "pi run ended without a finish call; model said: Could not find a datasheet for this model."
    )


def test_no_finish_note_truncates_long_text(tmp_path, monkeypatch) -> None:
    result = _run(tmp_path, monkeypatch, "word " * 80)
    assert result.outcome == "failed"
    assert len(result.note) < len("pi run ended without a finish call; model said: ") + 210
    assert result.note.endswith("...")


def test_silent_settle_keeps_bare_note(tmp_path, monkeypatch) -> None:
    result = _run(tmp_path, monkeypatch, "")
    assert result.outcome == "failed"
    assert result.note == "pi run ended without a finish call"
