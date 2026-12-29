"""Post Phoenix/AX annotations for a traced research run.

The preferred minimum from the Phoenix observability brief: after a run
has been graded (or, for smoke runs, from the run's own verification
outcomes), annotate the traces so the AX UI shows quality next to the
spans.

- Trace level (granularity TRACE, one per camera): ``field_accuracy``,
  a score of verified-or-written fields over requested fields.
- Span level (granularity SPAN): ``verification`` labels — per-field
  verified / unverified / unverifiable on the answer-product
  ``verify_field`` spans, and a summary label on each mode 1/2
  ``set_fields`` span (whose per-field detail is in its output payload).

The exact payload is also written as JSON to --output so cam-agent-eval
can keep it beside graded results and re-post after real grading
(grading accuracy would replace the verification proxy score).

Usage (keys come from with-provider-keys / the environment):

    uv run python tools/phoenix_annotations.py \
        --db "$DATA/evalens.db" --run 15 [--output /tmp/ann.json] [--dry-run]
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

DESCRIPTION = __doc__


def run_rows(conn: sqlite3.Connection, run_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT c.id AS camera_id, m.name AS manufacturer, c.model AS model"
        " FROM camera c JOIN manufacturer m ON m.id = c.manufacturer_id"
        " WHERE c.id IN (SELECT camera_id FROM research_run_item WHERE run_id = ?)"
        " ORDER BY c.id",
        (run_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def field_outcomes(conn: sqlite3.Connection, run_id: int, camera_id: int) -> dict[str, str]:
    """Per-field verification outcome for one camera's run."""
    out: dict[str, str] = {}
    for r in conn.execute(
        "SELECT field, verification FROM answer_field WHERE run_id = ? AND camera_id = ?"
        " AND verification != 'pending' ORDER BY field",
        (run_id, camera_id),
    ):
        out[str(r["field"])] = str(r["verification"])
    for r in conn.execute(
        "SELECT field, quote_verified FROM field_change"
        " WHERE run_id = ? AND camera_id = ? ORDER BY field",
        (run_id, camera_id),
    ):
        name = str(r["field"])
        if name == "datasheet":
            continue
        verified = bool(r["quote_verified"])
        prior = out.get(name)
        # The write-time check is the agent mode's verification: keep the
        # best evidence across retries of the same field.
        if prior in ("verified", None) or verified:
            out[name] = "verified" if verified else (prior or "unverified")
    return out


def build_payload(
    conn: sqlite3.Connection, run_id: int, spans: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The annotation payload: one entry per camera in the run."""
    payload: list[dict[str, Any]] = []
    for camera in run_rows(conn, run_id):
        camera_id = camera["camera_id"]
        outcomes = field_outcomes(conn, run_id, camera_id)
        verified = sum(1 for status in outcomes.values() if status == "verified")
        total = len(outcomes)
        camera_spans = [
            s
            for s in spans
            if s.get("attributes", {}).get("evalens.camera_id") == camera_id
            and s.get("name") == "evalens.camera"
        ]
        root = camera_spans[0] if camera_spans else None
        entry: dict[str, Any] = {
            "camera_id": camera_id,
            "camera": f"{camera['manufacturer']} {camera['model']}",
            "fields": outcomes,
            "field_accuracy": round(verified / total, 4) if total else None,
            "trace_id": root.get("trace_id") if root else None,
            "trace_annotation": {
                "record_id": root.get("span_id") if root else None,
                "name": "field_accuracy",
                "score": round(verified / total, 4) if total else None,
                "label": f"{verified}/{total} verified",
            },
            "span_annotations": [],
        }
        for span in spans:
            if span.get("trace_id") != entry["trace_id"]:
                continue
            name = span.get("name")
            if name == "verify_field":
                input_value = span.get("attributes", {}).get("input.value") or "{}"
                field = json.loads(input_value).get("field")
                status = outcomes.get(str(field))
                if status:
                    entry["span_annotations"].append(
                        {
                            "record_id": span["span_id"],
                            "span_name": name,
                            "name": "verification",
                            "label": status,
                        }
                    )
            elif name == "set_fields":
                counts: dict[str, int] = {}
                for status in outcomes.values():
                    counts[status] = counts.get(status, 0) + 1
                label = ", ".join(f"{n} {status}" for status, n in sorted(counts.items()))
                entry["span_annotations"].append(
                    {
                        "record_id": span["span_id"],
                        "span_name": name,
                        "name": "verification",
                        "label": label or "no fields",
                    }
                )
        payload.append(entry)
    return payload


def load_spans(project: str, space: str, since: datetime) -> list[dict[str, Any]]:
    from arize.client import ArizeClient

    client = ArizeClient(api_key=os.environ["ARIZE_API_KEY"])
    resp = client.spans.list(project=project, space=space, start_time=since, limit=500)
    spans: list[dict[str, Any]] = []
    for span in resp.spans:
        spans.append(
            {
                "name": span.name,
                "span_id": span.context.span_id,
                "trace_id": span.context.trace_id,
                "attributes": dict(span.attributes or {}),
            }
        )
    return spans


def ensure_annotation_configs(space: str, project: str) -> None:
    """AX rejects annotations without a pre-created per-name config in the
    space; create the two this tool posts when they are missing."""
    from arize.annotation_configs.types import OptimizationDirection
    from arize.client import ArizeClient

    client = ArizeClient(api_key=os.environ["ARIZE_API_KEY"])
    existing = {
        config.name
        for config in (client.annotation_configs.list(space=space).annotation_configs or [])
    }
    if "field_accuracy" not in existing:
        client.annotation_configs.create_continuous(
            name="field_accuracy",
            space=space,
            minimum_score=0,
            maximum_score=1,
            optimization_direction=OptimizationDirection.MAXIMIZE,
        )
        print("created annotation config: field_accuracy", file=sys.stderr)
    if "verification" not in existing:
        # Freeform, not categorical: AX requires distinct scores per
        # categorical value and unverified/unverifiable share one meaning.
        client.annotation_configs.create_freeform(name="verification", space=space)
        print("created annotation config: verification", file=sys.stderr)


def post(payload: list[dict[str, Any]], project: str, space: str) -> None:
    from arize.client import ArizeClient
    from arize.spans.types import AnnotateRecordInput, AnnotationInput, RecordGranularity

    client = ArizeClient(api_key=os.environ["ARIZE_API_KEY"])
    trace_annotations: list[AnnotateRecordInput] = []
    span_annotations: list[AnnotateRecordInput] = []
    for entry in payload:
        record = entry["trace_annotation"]
        if record.get("record_id"):
            trace_annotations.append(
                AnnotateRecordInput(
                    record_id=record["record_id"],
                    values=[
                        AnnotationInput(
                            name=record["name"], score=record["score"], label=record["label"]
                        )
                    ],
                )
            )
        for span_annotation in entry["span_annotations"]:
            span_annotations.append(
                AnnotateRecordInput(
                    record_id=span_annotation["record_id"],
                    values=[
                        # Freeform configs take text, not label/score.
                        AnnotationInput(name=span_annotation["name"], text=span_annotation["label"])
                    ],
                )
            )
    for granularity, annotations in (
        (RecordGranularity.TRACE, trace_annotations),
        (RecordGranularity.SPAN, span_annotations),
    ):
        if not annotations:
            continue
        client.spans.annotate(
            project=project,
            space=space,
            granularity=granularity,
            annotations=annotations,
        )
        print(f"posted {len(annotations)} {granularity.value} annotations", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--db", required=True, help="path to evalens.db")
    parser.add_argument("--run", required=True, type=int, help="research run id")
    parser.add_argument("--hours", type=int, default=48, help="span lookup window")
    parser.add_argument("--output", help="write the payload JSON here too")
    parser.add_argument("--dry-run", action="store_true", help="build the payload, post nothing")
    args = parser.parse_args()

    missing = [
        name
        for name in ("ARIZE_API_KEY", "ARIZE_SPACE_ID", "ARIZE_PROJECT_NAME")
        if not os.environ.get(name, "").strip()
    ]
    if missing and not args.dry_run:
        print(
            f"missing environment: {', '.join(missing)} (run under with-provider-keys)",
            file=sys.stderr,
        )
        return 2

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        window = datetime.now(UTC) - timedelta(hours=args.hours)
        spans = load_spans(
            os.environ.get("ARIZE_PROJECT_NAME", "evalens"), os.environ["ARIZE_SPACE_ID"], window
        )
        payload = build_payload(conn, args.run, spans)
        rendered = json.dumps(payload, indent=1)
        if args.output:
            Path(args.output).write_text(rendered + "\n", encoding="utf-8")
            print(f"payload written to {args.output}", file=sys.stderr)
        else:
            print(rendered)
        if not args.dry_run:
            project = os.environ.get("ARIZE_PROJECT_NAME", "evalens")
            space = os.environ["ARIZE_SPACE_ID"]
            ensure_annotation_configs(space, project)
            post(payload, project, space)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
