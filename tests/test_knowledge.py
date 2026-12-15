"""Manufacturer knowledge files (M5): parsing, overrides, prompt assembly, trap gate."""

from pathlib import Path

from evalens.agent import knowledge

MANUFACTURERS = [
    "arecont",
    "avigilon",
    "axis",
    "bosch",
    "hanwha",
    "hikvision",
    "panasonic",
    "sony",
    "verkada",
    "vivotek",
]


def test_every_manufacturer_has_a_knowledge_file_with_spec_front_matter() -> None:
    for name in MANUFACTURERS:
        found = knowledge.manufacturer_knowledge(name, None)
        assert found.domains, name
        assert found.prose.startswith("#"), name
        assert "## Sources" in found.prose, name
        assert "## Known traps" in found.prose, name


def test_vivotek_template_uses_only_orchestrator_placeholders() -> None:
    found = knowledge.manufacturer_knowledge("vivotek", None)
    assert found.templates == [
        "https://download.vivotek.com/downloadfile/downloads/datasheets/{model_slug}datasheet_en.pdf"
    ]
    assert found.search_hints


def test_parse_knowledge_accepts_spec_keys_block_lists_and_legacy_templates() -> None:
    parsed = knowledge.parse_knowledge(
        "---\ndomains: [example.com]\ndatasheet_url_templates:\n"
        '  - "https://example.com/{model_slug}.pdf"\nsearch_hints:\n'
        '  - "Example MODEL datasheet"\n---\n\n# Example\n\nBody.\n'
    )
    assert parsed.domains == ["example.com"]
    assert parsed.templates == ["https://example.com/{model_slug}.pdf"]
    assert parsed.search_hints == ["Example MODEL datasheet"]
    legacy = knowledge.parse_knowledge(
        "---\ntemplates: [https://x.test/{model}.pdf]\n---\n\nBody\n"
    )
    assert legacy.templates == ["https://x.test/{model}.pdf"]


def test_user_override_wins_over_packaged_file(tmp_path: Path) -> None:
    override = tmp_path / "evalens" / "manufacturers" / "axis.md"
    override.parent.mkdir(parents=True)
    override.write_text(
        "---\ndomains: [override.example]\n---\n\n# Axis override\n\nCustom guidance.\n",
        encoding="utf-8",
    )
    found = knowledge.manufacturer_knowledge("Axis", tmp_path)
    assert found.domains == ["override.example"]
    assert "Custom guidance" in found.prose


def test_build_prompt_injects_search_hints() -> None:
    found = knowledge.manufacturer_knowledge("axis", None)
    prompt = knowledge.build_prompt("Axis", "P3715-PLVE", ["resolution_mp"], found, [])
    assert "# Search hints" in prompt
    assert "Axis MODEL datasheet pdf" in prompt
    assert "Official domains: axis.com" in prompt
