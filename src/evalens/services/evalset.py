"""The research evaluation set.

A fixed set of cameras whose specs are known-correct (drawn from the old
audited CouchDB data) ships with the package as ``evalens/eval_set.json``.
An eval run seeds a scratch database with those cameras and no values,
flags each one for exactly the fields it will be scored on, works the
queue with whatever runner the caller supplies (the harness is
runner-agnostic: it drives the same Orchestrator as `research run`),
then scores the researched values field by field.

Scoring: a field is correct when the researched value equals the
expected one; ``resolution_mp`` allows a small tolerance (the greater of
0.15 MP or 5 percent) because audited values mix rounded and computed
figures (2.07 for 1920x1080, 1.31 for 1280x1024). A field the run left
unset scores as incorrect. Cost is the run's recorded cost divided by
the cameras attempted.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from evalens import __version__
from evalens.services import answers, bundle, cameras, research
from evalens.services.errors import UsageError

DEFAULT_SET = Path(__file__).resolve().parent.parent / "eval_set.json"
FORMAT = "evalens-eval-set"
#: Eval sets written before the Evalens rename carry this format id.
LEGACY_FORMAT = "camdb-eval-set"
RESOLUTION_TOLERANCE = 0.15
RESOLUTION_REL_TOLERANCE = 0.05


@dataclass(frozen=True, slots=True)
class EvalCamera:
    manufacturer: str
    model: str
    expected: dict[str, object]


@dataclass
class CameraScore:
    manufacturer: str
    model: str
    fields: dict[str, bool] = field(default_factory=dict)
    actual: dict[str, object] = field(default_factory=dict)

    @property
    def correct(self) -> int:
        return sum(1 for ok in self.fields.values() if ok)

    @property
    def total(self) -> int:
        return len(self.fields)


@dataclass
class EvalReport:
    scores: list[CameraScore]
    total_cost_usd: float
    run_status: str

    @property
    def cameras(self) -> int:
        return len(self.scores)

    @property
    def correct(self) -> int:
        return sum(s.correct for s in self.scores)

    @property
    def total(self) -> int:
        return sum(s.total for s in self.scores)

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0

    @property
    def cost_per_camera(self) -> float:
        return self.total_cost_usd / self.cameras if self.cameras else 0.0

    def per_field(self) -> dict[str, tuple[int, int]]:
        out: dict[str, list[int]] = {}
        for score in self.scores:
            for name, ok in score.fields.items():
                bucket = out.setdefault(name, [0, 0])
                bucket[1] += 1
                bucket[0] += 1 if ok else 0
        return {name: (v[0], v[1]) for name, v in sorted(out.items())}


def load_set(path: Path | None = None) -> list[EvalCamera]:
    source = path or DEFAULT_SET
    try:
        doc = json.loads(source.read_text(encoding="utf-8"))
    except OSError as exc:
        raise UsageError(f"cannot read eval set {source}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise UsageError(f"eval set {source} is not valid JSON: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("format") not in (FORMAT, LEGACY_FORMAT):
        raise UsageError(f"{source} is not an evalens eval set")
    out: list[EvalCamera] = []
    for entry in doc.get("cameras") or []:
        if not isinstance(entry, dict) or not entry.get("manufacturer") or not entry.get("model"):
            raise UsageError(f"{source}: an eval camera lacks manufacturer or model")
        expected = entry.get("expected")
        if not isinstance(expected, dict) or not expected:
            raise UsageError(
                f"{source}: {entry['manufacturer']} {entry['model']} has no expected fields"
            )
        out.append(EvalCamera(str(entry["manufacturer"]), str(entry["model"]), dict(expected)))
    if not out:
        raise UsageError(f"{source}: the eval set is empty")
    return out


def seed_lines(cameras_: list[EvalCamera]) -> list[str]:
    """A bundle that creates the eval cameras with no values in a scratch database."""
    lines = [
        json.dumps(
            {
                "type": "header",
                "format": bundle.FORMAT,
                "version": bundle.VERSION,
                "evalens": __version__,
                "cameras": len(cameras_),
            }
        )
    ]
    for name in sorted({c.manufacturer for c in cameras_}):
        kind = "verkada" if name == "Verkada" else "third_party"
        record = {"type": "manufacturer", "name": name, "kind": kind, "aliases": []}
        lines.append(json.dumps(record))
    for cam in cameras_:
        lines.append(
            json.dumps(
                {
                    "type": "camera",
                    "manufacturer": cam.manufacturer,
                    "model": cam.model,
                    "status": "new",
                    "datasheet": None,
                    "fields": {},
                    "aliases": [],
                }
            )
        )
    return lines


def seed_and_flag(conn: object, cameras_: list[EvalCamera]) -> list[int]:
    """Load the seed bundle and flag each camera for exactly its scored fields."""
    bundle.load(conn, seed_lines(cameras_), name="eval-set")  # type: ignore[arg-type]
    ids: list[int] = []
    for cam in cameras_:
        ref = cameras.resolve(conn, cam.manufacturer, cam.model)  # type: ignore[arg-type]
        ids.append(ref.id)
        research.request(conn, [ref.id], sorted(cam.expected), note="eval set run")  # type: ignore[arg-type]
    return ids


def _matches(name: str, expected: object, actual: object) -> bool:
    if actual is None:
        return False
    if name == "resolution_mp":
        try:
            want, got = float(expected), float(actual)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False
        return abs(got - want) <= max(RESOLUTION_TOLERANCE, RESOLUTION_REL_TOLERANCE * want)
    if isinstance(expected, list):
        return isinstance(actual, list) and sorted(map(str, actual)) == sorted(map(str, expected))
    if isinstance(expected, bool):
        return bool(actual) is expected
    return actual == expected


def score(conn: object, cameras_: list[EvalCamera]) -> list[CameraScore]:
    out: list[CameraScore] = []
    for cam in cameras_:
        ref = cameras.resolve(conn, cam.manufacturer, cam.model)  # type: ignore[arg-type]
        values = cameras.public_values(cameras.read_values(conn, ref.id))  # type: ignore[arg-type]
        result = CameraScore(cam.manufacturer, cam.model)
        for name, expected in sorted(cam.expected.items()):
            actual = values.get(name)
            result.fields[name] = _matches(name, expected, actual)
            if actual not in (None, []):
                result.actual[name] = actual
        out.append(result)
    return out


def score_answers(
    conn: object, cameras_: list[EvalCamera], run_id: int
) -> tuple[list[CameraScore], dict[str, dict[str, int]], dict[tuple[str, str], dict[str, str]]]:
    """Score an answer-product run from its answer record, not the camera.

    Every returned value counts, verified or not; the split reports how
    the verified, unverified, and unverifiable values scored, and how
    many expected fields came back with no value. Returns the scores, the
    split, and each camera's per-field verification status.
    """
    out: list[CameraScore] = []
    split = {
        "verified": {"correct": 0, "total": 0},
        "unverified": {"correct": 0, "total": 0},
        "unverifiable": {"correct": 0, "total": 0},
        "no_value": {"correct": 0, "total": 0},
    }
    statuses: dict[tuple[str, str], dict[str, str]] = {}
    for cam in cameras_:
        ref = cameras.resolve(conn, cam.manufacturer, cam.model)  # type: ignore[arg-type]
        got = answers.values(conn, run_id, ref.id)  # type: ignore[arg-type]
        result = CameraScore(cam.manufacturer, cam.model)
        per: dict[str, str] = {}
        for name, expected in sorted(cam.expected.items()):
            actual, status_ = got.get(name, (None, "unverified"))
            ok = _matches(name, expected, actual)
            result.fields[name] = ok
            bucket = "no_value" if actual in (None, []) else status_
            if bucket == "pending":
                bucket = "unverified"
            if bucket not in split:  # forward compatibility with new statuses
                bucket = "unverified"
            split[bucket]["total"] += 1
            split[bucket]["correct"] += int(ok)
            per[name] = bucket
            if actual not in (None, []):
                result.actual[name] = actual
        statuses[(cam.manufacturer, cam.model)] = per
        out.append(result)
    return out, split, statuses
