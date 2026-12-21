"""Knowledge packaging for a research task.

The task package is assembled deterministically: the procedure prompt
from this package, field guidance generated from the field registry for
the requested fields only, and the manufacturer's knowledge file when one
exists. A user file at ``<config dir>/evalens/manufacturers/<name>.md``
overrides the packaged one.

A knowledge file is Markdown with YAML-style front matter carrying
``domains``, ``datasheet_url_templates`` and ``search_hints`` (the M4-era
key ``templates`` is still accepted as an alias for
``datasheet_url_templates``). List values may be inline (``key: [a, b]``)
or block style (one ``- item`` per line). Datasheet URL templates may use
``{model}`` and ``{model_slug}`` placeholders; the orchestrator tries
them before any model search. The body is guidance prose: naming, series
structure, and known traps for that manufacturer. These files are data
for the orchestrator, not Agent SDK skills.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from evalens.services import fields as registry

_PACKAGE = Path(__file__).parent


@dataclass(frozen=True, slots=True)
class ManufacturerKnowledge:
    domains: list[str] = field(default_factory=list)
    templates: list[str] = field(default_factory=list)
    prose: str = ""
    search_hints: list[str] = field(default_factory=list)


def procedure_prompt() -> str:
    return (_PACKAGE / "prompts" / "research.md").read_text(encoding="utf-8")


@dataclass(frozen=True, slots=True)
class PromptOptions:
    prompt_file: Path | None = None
    no_procedure: bool = False
    manufacturer_dir: Path | None = None
    no_manufacturer: bool = False

    def validate(self) -> None:
        from evalens.services.errors import UsageError

        if self.prompt_file is not None and not self.prompt_file.is_file():
            raise UsageError(f"prompt file {self.prompt_file} does not exist")
        if self.manufacturer_dir is not None and not self.manufacturer_dir.is_dir():
            raise UsageError(f"manufacturer prompt dir {self.manufacturer_dir} does not exist")

    def procedure(self) -> tuple[str, str]:
        if self.no_procedure:
            return "", "none"
        if self.prompt_file is not None:
            return self.prompt_file.read_text(encoding="utf-8"), "file"
        return procedure_prompt(), "packaged"

    @property
    def manufacturer_mode(self) -> str:
        if self.no_manufacturer:
            return "none"
        if self.manufacturer_dir is not None:
            return "directory"
        return "packaged"


def _parse_list(front: str, *keys: str) -> list[str]:
    """One front-matter list under the first of ``keys`` that is present.

    Supports inline ``key: [a, b]`` and block style::

        key:
          - a
          - b
    """
    for key in keys:
        match = re.search(rf"^{re.escape(key)}:\s*\[(.*)\]\s*$", front, re.MULTILINE)
        if match:
            return [item.strip().strip("'\"") for item in match.group(1).split(",") if item.strip()]
        block = re.search(rf"^{re.escape(key)}:\s*$((?:\n[ \t]+-[^\n]*)+)", front, re.MULTILINE)
        if block:
            return [
                line.strip().removeprefix("-").strip().strip("'\"")
                for line in block.group(1).splitlines()
                if line.strip().startswith("-")
            ]
    return []


def parse_knowledge(text: str) -> ManufacturerKnowledge:
    """Parse one knowledge file (front matter plus prose body)."""
    if text.startswith("---"):
        front, _, rest = text[3:].partition("\n---")
        return ManufacturerKnowledge(
            _parse_list(front, "domains"),
            _parse_list(front, "datasheet_url_templates", "templates"),
            rest.strip(),
            _parse_list(front, "search_hints"),
        )
    return ManufacturerKnowledge(prose=text.strip())


def manufacturer_knowledge(
    manufacturer: str,
    config_dir: Path | None,
    options: PromptOptions | None = None,
) -> ManufacturerKnowledge:
    name = re.sub(r"[^a-z0-9]+", "-", manufacturer.casefold()).strip("-")
    if options is not None and options.no_manufacturer:
        base = manufacturer_knowledge(manufacturer, config_dir)
        return ManufacturerKnowledge(base.domains, base.templates, "", base.search_hints)
    candidates = []
    if options is not None and options.manufacturer_dir is not None:
        candidates.append(options.manufacturer_dir / f"{name}.md")
    if config_dir is not None:
        candidates.append(config_dir / "evalens" / "manufacturers" / f"{name}.md")
    candidates.append(_PACKAGE / "manufacturers" / f"{name}.md")
    for path in candidates:
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if not text.strip():
                return ManufacturerKnowledge()
            return parse_knowledge(text)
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
    options: PromptOptions | None = None,
    extra: str = "",
) -> str:
    procedure, _source = (options or PromptOptions()).procedure()
    parts = []
    if procedure:
        parts.append(procedure)
    if extra:
        parts.append(extra)
    parts.append(
        f"# Task\n\nCamera: {manufacturer} {model}\n\n"
        f"Requested fields:\n{field_guidance(field_names)}"
    )
    if knowledge.prose:
        parts.append(f"# Manufacturer notes\n\n{knowledge.prose}")
    if knowledge.domains:
        parts.append("Official domains: " + ", ".join(knowledge.domains))
    if knowledge.search_hints:
        hints = "\n".join(f"- {hint}" for hint in knowledge.search_hints)
        parts.append("# Search hints\n\n" + hints)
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
