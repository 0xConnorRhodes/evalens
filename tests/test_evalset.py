"""The eval set and its scoring harness (M5)."""

import json
from pathlib import Path

from evalens.agent.fake import FakeRunner
from evalens.agent.orchestrator import Orchestrator
from evalens.services import cameras, evalset, fetching


def test_packaged_eval_set_spans_all_nine_manufacturers() -> None:
    cameras_ = evalset.load_set()
    assert len(cameras_) == 30
    assert {c.manufacturer for c in cameras_} == {
        "Arecont",
        "Avigilon",
        "Axis",
        "Bosch",
        "Hanwha",
        "Hikvision",
        "Panasonic",
        "Sony",
        "Vivotek",
    }
    for cam in cameras_:
        assert cam.expected["resolution_mp"] > 0
        assert cam.expected["form_factor"]
        assert "notes" not in cam.expected
        assert "channel_status" not in cam.expected


def test_load_set_accepts_legacy_format(tmp_path: Path) -> None:
    """Eval sets written before the rename (format camdb-eval-set) still load."""
    path = tmp_path / "set.json"
    path.write_text(
        json.dumps(
            {
                "format": "camdb-eval-set",
                "cameras": [
                    {
                        "manufacturer": "Axis",
                        "model": "P1",
                        "expected": {"resolution_mp": 2.07},
                    }
                ],
            }
        )
    )
    (cam,) = evalset.load_set(path)
    assert cam.manufacturer == "Axis" and cam.expected["resolution_mp"] == 2.07


def test_seed_and_flag_then_score_perfect_and_missing(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    cameras_ = evalset.load_set()[:3]
    ids = evalset.seed_and_flag(conn, cameras_)
    assert len(ids) == 3
    first = cameras_[0]
    ref = cameras.resolve(conn, first.manufacturer, first.model)
    assert sorted(cameras.show(conn, ref.id).research_fields) == sorted(first.expected)
    values = {k: (bool(v) if isinstance(v, bool) else v) for k, v in first.expected.items()}
    if "channel_count" in values:  # the pair rule: channel_status rides along, unscored
        values["channel_status"] = "inferred"
    cameras.set_fields(conn, ref.id, values, "human")
    scores = evalset.score(conn, cameras_)
    assert scores[0].correct == scores[0].total
    assert scores[1].correct == 0 and scores[2].correct == 0
    report = evalset.EvalReport(scores, 3.0, "completed")
    assert report.cameras == 3
    assert report.cost_per_camera == 1.0
    assert 0 < report.accuracy < 1


def test_resolution_tolerance(conn) -> None:  # type: ignore[no-untyped-def]
    cam = evalset.EvalCamera("Axis", "P3245-LVE", {"resolution_mp": 2.07, "form_factor": "dome"})
    evalset.seed_and_flag(conn, [cam])
    ref = cameras.resolve(conn, "Axis", "P3245-LVE")
    cameras.set_fields(conn, ref.id, {"resolution_mp": 2.0, "form_factor": "dome"}, "human")
    (score,) = evalset.score(conn, [cam])
    assert score.fields == {"resolution_mp": True, "form_factor": True}
    cameras.set_fields(conn, ref.id, {"resolution_mp": 5.0}, "human")
    (score,) = evalset.score(conn, [cam])
    assert score.fields["resolution_mp"] is False


def test_harness_runs_with_any_runner(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    cameras_ = evalset.load_set()[:2]
    ids = evalset.seed_and_flag(conn, cameras_)
    summary = Orchestrator(
        conn,
        data_dir=tmp_path,
        datasheets_dir=tmp_path / "datasheets",
        fetcher=fetching.FakeFetcher({}),
        runner=FakeRunner({}),
        camera_ids=ids,
    ).run()
    report = evalset.EvalReport(evalset.score(conn, cameras_), summary.cost_usd, summary.status)
    assert report.cameras == 2
    assert report.total == sum(len(c.expected) for c in cameras_)
    assert report.correct == 0  # the fake runner sets nothing without datasheets
