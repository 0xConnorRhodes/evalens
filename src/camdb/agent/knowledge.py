"""Knowledge packaging for a research task (docs/spec/research.md).

The task package is assembled deterministically: the procedure prompt
from this package, field guidance generated from the field registry for
the requested fields only, and the manufacturer's knowledge file when one
exists. A user file at ``<config dir>/camdb/manufacturers/<name>.md``
overrides the packaged one. A knowledge file's front matter may carry
``domains`` and ``templates`` (datasheet URL templates with ``{model}``
and ``{model_slug}`` placeholders); the body is guidance prose.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from camdb.services import fields as registry

_PACKAGE = Path(__file__).parent


@dataclass(frozen=True, slots=True)
class ManufacturerKnowledge:
    domains: list[str] = field(default_factory=list)
    templates: list[str] = field(default_factory=list)
    prose: str = ""


def procedure_prompt() -> str:
    return (_PACKAGE / "prompts" / "research.md").read_text(encoding="utf-8")


def _parse_list(front: str, key: str) -> list[str]:
    match = re.search(rf"^{key}:\s*\[(.*)\]\s*$", front, re.MULTILINE)
    if not match:
        return []
    return [item.strip().strip("'\"") for item in match.group(1).split(",") if item.strip()]


def manufacturer_knowledge(manufacturer: str, config_dir: Path | None) -> ManufacturerKnowledge:
    name = re.sub(r"[^a-z0-9]+", "-", manufacturer.casefold()).strip("-")
    candidates = []
    if config_dir is not None:
        candidates.append(config_dir / "camdb" / "manufacturers" / f"{name}.md")
    candidates.append(_PACKAGE / "manufacturers" / f"{name}.md")
    for path in candidates:
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if text.startswith("---"):
                front, _, rest = text[3:].partition("\n---")
                return ManufacturerKnowledge(
                    _parse_list(front, "domains"),
                    _parse_list(front, "templates"),
                    rest.strip(),
                )
            return ManufacturerKnowledge(prose=text.strip())
    return ManufacturerKnowledge()


def field_guidance(names: list[str]) -> str:
    lines = []
    for name in names:
        spec = registry.FIELDS.get(name)
        if spec is None:
            continue
        hint = spec.research_hint or ""
        lines.append(f"- {name} ({spec.type}): {hint}")
    return "\n".join(lines)


def build_prompt(
    manufacturer: str,
    model: str,
    field_names: list[str],
    knowledge: ManufacturerKnowledge,
    candidates: list[tuple[int, str | None]],
) -> str:
    parts = [
        procedure_prompt(),
        f"# Task\n\nCamera: {manufacturer} {model}\n\n"
        f"Requested fields:\n{field_guidance(field_names)}",
    ]
    if knowledge.prose:
        parts.append(f"# Manufacturer notes\n\n{knowledge.prose}")
    if knowledge.domains:
        parts.append("Official domains: " + ", ".join(knowledge.domains))
    if candidates:
        listing = "\n".join(
            f"- datasheet {ds_id}: {url or '(cached file)'}" for ds_id, url in candidates
        )
        parts.append(
            "# Candidate datasheets already in the cache\n\n"
            "These cached datasheets mention this model. Search/read them before fetching:\n"
            + listing
        )
    return "\n\n".join(parts)
