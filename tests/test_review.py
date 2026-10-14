from unittest.mock import patch

import pytest

from conftest import _find_one
from modules.review import cmd_review


def _insert_review_cam(db, changed=None, audited=None, **kwargs):
    doc = {"manufacturer": "axis", "model": "P3738-PLE", "status": "review"}
    if changed is not None:
        doc["changed"] = changed
    if audited is not None:
        doc["audited"] = audited
    doc.update(kwargs)
    db.save(doc)
    return doc


def _run_review(db, inputs):
    with (
        patch("modules.review.subprocess.run"),
        patch("builtins.input", side_effect=inputs),
    ):
        cmd_review(None, db=db)


class TestAuditedFieldCreated:
    def test_audited_field_added_from_changed(self, couch_db):
        _insert_review_cam(
            couch_db, changed=["resolution"], resolution={"megapixels": 2.0}
        )
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert doc["audited"] == ["resolution"]

    def test_multiple_changed_specs_all_added(self, couch_db):
        _insert_review_cam(
            couch_db,
            changed=["resolution", "onvif_profile"],
            resolution={"megapixels": 2.0},
            onvif_profile="S",
        )
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert set(doc["audited"]) == {"resolution", "onvif_profile"}

    def test_changed_field_removed_after_audit(self, couch_db):
        _insert_review_cam(
            couch_db, changed=["resolution"], resolution={"megapixels": 4.0}
        )
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert "changed" not in doc

    def test_status_set_to_audited(self, couch_db):
        _insert_review_cam(couch_db, changed=["resolution"])
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert doc["status"] == "audited"

    def test_no_changed_field_no_audited_field(self, couch_db):
        _insert_review_cam(couch_db)
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert "audited" not in doc

    def test_existing_audited_field_appended(self, couch_db):
        _insert_review_cam(
            couch_db,
            changed=["onvif_profile"],
            audited=["resolution"],
            onvif_profile="S",
        )
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert set(doc["audited"]) == {"resolution", "onvif_profile"}

    def test_no_duplicates_in_audited(self, couch_db):
        _insert_review_cam(
            couch_db,
            changed=["resolution"],
            audited=["resolution"],
            resolution={"megapixels": 2.0},
        )
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert doc["audited"].count("resolution") == 1

    def test_non_list_audited_field_raises(self, couch_db):
        _insert_review_cam(
            couch_db,
            changed=["channel"],
            audited="datasheet,resolution,form_factor",
            channel={"count": 1},
        )
        with pytest.raises(ValueError, match="audited.*expected list"):
            _run_review(couch_db, ["y"])


def _run_review_with_edit(db, inputs, edited_doc):
    with (
        patch("modules.review.subprocess.run"),
        patch("builtins.input", side_effect=inputs),
        patch("modules.review._open_editor_yaml", return_value=edited_doc),
    ):
        cmd_review(None, db=db)


class TestEditTracksChangedFields:
    def test_edit_adds_changed_field(self, couch_db):
        _insert_review_cam(couch_db, resolution={"megapixels": 2.0})
        edited = {
            "manufacturer": "axis",
            "model": "P3738-PLE",
            "status": "review",
            "resolution": {"megapixels": 4.0},
        }
        _run_review_with_edit(couch_db, ["e", "n"], edited)
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert "resolution" in doc.get("changed", [])

    def test_edit_model_tracked_in_changed(self, couch_db):
        _insert_review_cam(couch_db)
        edited = {
            "manufacturer": "axis",
            "model": "P3738-PLE-NEW",
            "status": "review",
        }
        _run_review_with_edit(couch_db, ["e", "n"], edited)
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE-NEW")
        assert "model" in doc.get("changed", [])

    def test_edit_preserves_existing_changed_fields(self, couch_db):
        _insert_review_cam(
            couch_db, changed=["resolution"], resolution={"megapixels": 2.0}
        )
        edited = {
            "manufacturer": "axis",
            "model": "P3738-PLE",
            "status": "review",
            "resolution": {"megapixels": 2.0},
            "onvif_profile": "G",
        }
        _run_review_with_edit(couch_db, ["e", "n"], edited)
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert "resolution" in doc.get("changed", [])
        assert "onvif_profile" in doc.get("changed", [])

    def test_edit_no_changes_no_changed_update(self, couch_db):
        _insert_review_cam(couch_db)
        edited = {
            "manufacturer": "axis",
            "model": "P3738-PLE",
            "status": "review",
        }
        _run_review_with_edit(couch_db, ["y"], edited)
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert "changed" not in doc

    def test_edit_multiple_fields_all_tracked(self, couch_db):
        _insert_review_cam(couch_db, resolution={"megapixels": 2.0})
        edited = {
            "manufacturer": "axis",
            "model": "P3738-PLE-v2",
            "status": "review",
            "resolution": {"megapixels": 8.0},
            "onvif_profile": "S",
        }
        _run_review_with_edit(couch_db, ["e", "n"], edited)
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE-v2")
        assert set(doc["changed"]) == {"model", "resolution", "onvif_profile"}

    def test_edited_fields_appear_in_audited_after_audit(self, couch_db):
        _insert_review_cam(couch_db, resolution={"megapixels": 2.0})
        edited = {
            "manufacturer": "axis",
            "model": "P3738-PLE",
            "status": "review",
            "resolution": {"megapixels": 5.0},
        }
        _run_review_with_edit(couch_db, ["e", "y"], edited)
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert "resolution" in doc.get("audited", [])

    def test_edited_model_appears_in_audited_after_audit(self, couch_db):
        _insert_review_cam(couch_db)
        edited = {
            "manufacturer": "axis",
            "model": "P3738-PLE-NEW",
            "status": "review",
        }
        _run_review_with_edit(couch_db, ["e", "y"], edited)
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE-NEW")
        assert "model" in doc.get("audited", [])

    def test_edit_and_existing_changed_both_in_audited(self, couch_db):
        _insert_review_cam(
            couch_db, changed=["resolution"], resolution={"megapixels": 2.0}
        )
        edited = {
            "manufacturer": "axis",
            "model": "P3738-PLE-v2",
            "status": "review",
            "resolution": {"megapixels": 2.0},
        }
        _run_review_with_edit(couch_db, ["e", "y"], edited)
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE-v2")
        assert set(doc["audited"]) == {"resolution", "model"}


class TestToResearchClearedOnAudit:
    def test_to_research_cleared_when_audited(self, couch_db):
        _insert_review_cam(
            couch_db,
            changed=["resolution"],
            resolution={"megapixels": 2.0},
            to_research=["resolution", "form_factor"],
        )
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert doc.get("to_research") == []

    def test_to_research_cleared_with_no_changed(self, couch_db):
        _insert_review_cam(couch_db, to_research=["resolution"])
        _run_review(couch_db, ["y"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert doc.get("to_research") == []

    def test_to_research_not_cleared_on_skip(self, couch_db):
        _insert_review_cam(
            couch_db,
            changed=["resolution"],
            to_research=["resolution"],
        )
        _run_review(couch_db, ["n"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert doc["to_research"] == ["resolution"]


class TestSkipDoesNotAudit:
    def test_skip_leaves_no_audited_field(self, couch_db):
        _insert_review_cam(couch_db, changed=["resolution"])
        _run_review(couch_db, ["n"])
        doc = _find_one(couch_db, manufacturer="axis", model="P3738-PLE")
        assert "audited" not in doc
        assert doc["status"] == "review"
