"""Dev-only: convert the old tool's CouchDB collections into a camdb export bundle.

Not part of the shipped package (it lives outside ``src/`` and the sdist
excludes ``tools/``). It reads the old CouchDB data through the old tool's
own client and configuration on this host, so it must run under the old
tool's interpreter::

    /path/to/old/camdb/.venv/bin/python tools/parity/couch_to_bundle.py \
        --old-repo /path/to/old/camdb --out /tmp/old.bundle.ndjson

The bundle is then loaded with ``camdb import --bundle``. Never commit a
bundle: the old data includes customer notes.
"""

import argparse
import json
import sys
from pathlib import Path

FORMAT = "camdb-bundle"
VERSION = 1

# Old free-text form factors -> (form_factor lookup value, lens count implied).
FORM_FACTORS: dict[str, tuple[str | None, int | None]] = {
    "dome": ("dome", None),
    "flush mount dome": ("dome", None),
    "mini dome": ("mini", None),
    "bullet": ("bullet", None),
    "box": ("box", None),
    "ptz": ("ptz", None),
    "fisheye": ("fisheye", None),
    "turret": ("turret", None),
    "2 lens multisensor": ("multisensor", 2),
    "3 lens multisensor": ("multisensor", 3),
    "4 lens multisensor": ("multisensor", 4),
    "video encoder": ("encoder", None),
    "4 channel video encoder": ("encoder", None),
    "intercom": ("intercom", None),
    "mullion intercom": ("mullion intercom", None),
    "split camera": ("split", None),
    "remote": ("remote", None),
    "speaker": ("speaker", None),
    "security radar": ("radar", None),
    "audio module": ("audio", None),
    "biometric reader": ("reader", None),
}

# Old research field names -> registry fields.
FIELD_NAMES = {
    "datasheet": "datasheet",
    "resolution": "resolution_mp",
    "form_factor": "form_factor",
    "environment": "environment",
    "onvif": "onvif_status",
    "channel": "channel_count",
    "varifocal": "varifocal",
    "rtsp": "rtsp",
    "mounts": "mounts",
}


def _display(key: str, names: dict[str, dict]) -> tuple[str, list[str]]:
    info = names.get(key, {})
    aliases = [str(a) for a in info.get("alternate_names", []) if str(a).strip()]
    return key.title(), aliases


class Converter:
    def __init__(self, names: dict[str, dict]) -> None:
        self.names = names
        self.manufacturers: dict[str, dict] = {}
        self.datasheets: dict[str, int] = {}
        self.cameras: list[dict] = []
        self.requests: list[dict] = []
        self.notes: list[str] = []  # conversion decisions, counts only

    def manufacturer(self, key: str, kind: str) -> str:
        if key not in self.manufacturers:
            name, aliases = ("Verkada", []) if kind == "verkada" else _display(key, self.names)
            self.manufacturers[key] = {
                "type": "manufacturer",
                "name": name,
                "kind": kind,
                "aliases": aliases,
            }
        return str(self.manufacturers[key]["name"])

    def datasheet(self, doc: dict) -> int | None:
        url = doc.get("datasheet")
        if isinstance(url, list):
            url = url[0] if url else None
        if not isinstance(url, str) or not url.strip().startswith(("http://", "https://")):
            return None
        url = url.strip()
        return self.datasheets.setdefault(url, len(self.datasheets) + 1)

    def fields(self, doc: dict, kind: str) -> tuple[dict, list[str]]:
        """Registry values for one old document, plus what was left out.

        Each item left out is ``(field, why)``: ``field`` is the registry field to
        queue for research (the value exists in the old data but has no registry
        value), or ``None`` for old fields with no registry counterpart.
        """
        out: dict[str, object] = {}
        dropped: list[tuple[str | None, str]] = []
        res = doc.get("resolution")
        if (
            isinstance(res, dict)
            and isinstance(res.get("megapixels"), int | float)
            and res["megapixels"] > 0
        ):
            out["resolution_mp"] = float(res["megapixels"])
        ff = doc.get("form_factor")
        lenses = None
        if isinstance(ff, str) and ff.strip():
            mapped = FORM_FACTORS.get(ff.strip().lower())
            if mapped is None:
                # No lookup value for it (schema.md): the field stays unknown and is
                # queued for research, whatever the old status says.
                dropped.append(("form_factor", f"form_factor {ff!r} has no lookup value"))
            else:
                out["form_factor"], lenses = mapped
        env = doc.get("environment")
        if env in ("indoor", "outdoor", "both"):
            out["environment"] = env
        channel = doc.get("channel")
        if isinstance(channel, dict) and isinstance(channel.get("count"), int):
            if channel["count"] < 1:
                dropped.append(("channel_count", f"channel count {channel['count']}"))
            else:
                out["channel_count"] = channel["count"]
                out["channel_status"] = (
                    channel.get("status")
                    if channel.get("status") in ("inferred", "verified")
                    else "inferred"
                )
        elif kind == "verkada" and isinstance(doc.get("lens_count"), int):
            out["channel_count"] = doc["lens_count"]
            out["channel_status"] = "inferred"
        elif lenses is not None:
            out["channel_count"] = lenses
            out["channel_status"] = "inferred"
        onvif = doc.get("onvif")
        if isinstance(onvif, dict):
            status = onvif.get("status")
            if status in ("supported", "unsupported", "unspecified"):
                out["onvif_status"] = status
            elif status is not None:
                dropped.append(("onvif_status", f"onvif status {status!r}"))
            profiles = [p for p in onvif.get("profiles") or [] if isinstance(p, str)]
            if profiles:
                out["onvif_profiles"] = sorted({p.strip().upper() for p in profiles})
        if isinstance(doc.get("varifocal"), bool):
            out["varifocal"] = doc["varifocal"]
        if kind == "verkada" and doc.get("lens_type") == "varifocal":
            out["varifocal"] = True
        rtsp = doc.get("rtsp")
        if isinstance(rtsp, dict) and isinstance(rtsp.get("supported"), bool):
            out["rtsp"] = rtsp["supported"]
        mounts = doc.get("mounts")
        if isinstance(mounts, list) and mounts:
            out["mounts"] = [str(m) for m in mounts if str(m).strip()]
        if kind == "verkada":
            if isinstance(doc.get("latest"), bool):
                out["latest"] = doc["latest"]
            if doc.get("skip") is True:
                out["no_equivalent"] = True
        notes = [str(doc[k]).strip() for k in ("notes", "note") if isinstance(doc.get(k), str)]
        if notes:
            out["notes"] = "\n".join(n for n in notes if n)
        for k in (
            "dates",
            "is_camera",
            "datasheets",
            "resolution_per_sensor",
            "optical_zoom",
            "credentials_supported",
            "channels",
            "resolution_mp",
        ):
            if k in doc:
                dropped.append((None, k))
        return out, dropped

    def camera(self, doc: dict, kind: str) -> None:
        mfr_key, model = doc.get("manufacturer"), doc.get("model")
        if not isinstance(mfr_key, str) or not isinstance(model, str) or not model.strip():
            self.notes.append("skipped a record with no manufacturer or model")
            return
        if kind == "third_party" and mfr_key == "verkada":
            self.notes.append("skipped a Verkada model filed in the third-party collection")
            return
        mfr = self.manufacturer(mfr_key, kind)
        values, dropped = self.fields(doc, kind)
        for field, why in dropped:
            self.notes.append(f"dropped {why}")
            if field is not None:
                self.requests.append(
                    {
                        "type": "research_request",
                        "manufacturer": mfr,
                        "model": model.strip(),
                        "field": field,
                        "note": f"converted value not usable: {why}",
                    }
                )
        aliases: list[str] = []
        for alias in doc.get("also_matches") or []:
            aliases += [p.strip() for p in str(alias).split("/") if p.strip()]
        self.cameras.append(
            {
                "type": "camera",
                "manufacturer": mfr,
                "model": model.strip(),
                "status": "audited" if doc.get("status") == "audited" else "new",
                "datasheet": self.datasheet(doc),
                "fields": values,
                "aliases": [a for a in aliases if a.lower() != model.strip().lower()],
            }
        )
        for name in doc.get("to_research") or []:
            field = FIELD_NAMES.get(str(name))
            if field is not None:
                self.requests.append(
                    {
                        "type": "research_request",
                        "manufacturer": mfr,
                        "model": model.strip(),
                        "field": field,
                        "note": None,
                    }
                )

    def lines(self) -> list[str]:
        out = [
            {
                "type": "header",
                "format": FORMAT,
                "version": VERSION,
                "camdb": "parity-converter",
                "cameras": len(self.cameras),
            }
        ]
        out += list(self.manufacturers.values())
        out += [
            {"type": "datasheet", "ref": ref, "url": url, "fetched_via": "direct"}
            for url, ref in self.datasheets.items()
        ]
        out += self.cameras
        out += self.requests
        return [json.dumps(r, ensure_ascii=False) for r in out]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--old-repo", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    sys.dont_write_bytecode = True  # never write into the old repo
    sys.path.insert(0, str(args.old_repo.resolve()))
    from modules import couch  # the old tool's client, configured by its own config.toml
    from modules.camera_processing import load_manufacturer_config

    conv = Converter(load_manufacturer_config())
    third_party = sorted(couch.third_party().all(), key=lambda d: d["_id"])
    verkada = sorted(couch.verkada().all(), key=lambda d: d["_id"])
    for doc in verkada:
        if "model" in doc:
            conv.camera(doc, "verkada")
    for doc in third_party:
        if "model" in doc or "manufacturer" in doc:
            conv.camera(doc, "third_party")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(conv.lines()) + "\n", encoding="utf-8")
    from collections import Counter

    summary = {
        "cameras": len(conv.cameras),
        "manufacturers": len(conv.manufacturers),
        "datasheets": len(conv.datasheets),
        "research_requests": len(conv.requests),
        "notes": dict(Counter(conv.notes)),
    }
    sys.stderr.write(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
