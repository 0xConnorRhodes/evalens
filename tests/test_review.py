from unittest.mock import patch

import pytest
from pymongo import MongoClient

from main import MONGO_URI
from modules.review import cmd_review

TEST_DB = "camdb_test"
TEST_COLLECTION = "cameras_test"


@pytest.fixture
def mongo_coll():
    client = MongoClient(MONGO_URI)
    client.drop_database(TEST_DB)
    coll = client[TEST_DB][TEST_COLLECTION]
    yield coll
    client.drop_database(TEST_DB)
    client.close()


def _insert_review_cam(coll, changed=None, audited=None, **kwargs):
    doc = {"manufacturer": "axis", "model": "P3738-PLE", "status": "review"}
    if changed is not None:
        doc["changed"] = changed
    if audited is not None:
        doc["audited"] = audited
    doc.update(kwargs)
    coll.insert_one(doc)
    return doc


def _run_review(coll, inputs):
    with (
        patch("modules.review.subprocess.run"),
        patch("builtins.input", side_effect=inputs),
    ):
        cmd_review(None, coll=coll)


class TestAuditedFieldCreated:
    def test_audited_field_added_from_changed(self, mongo_coll):
        _insert_review_cam(mongo_coll, changed=["resolution"], resolution="2MP")
        _run_review(mongo_coll, ["y"])
        doc = mongo_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert doc["audited"] == ["resolution"]

    def test_multiple_changed_specs_all_added(self, mongo_coll):
        _insert_review_cam(
            mongo_coll,
            changed=["resolution", "onvif_profile"],
            resolution="2MP",
            onvif_profile="S",
        )
        _run_review(mongo_coll, ["y"])
        doc = mongo_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert set(doc["audited"]) == {"resolution", "onvif_profile"}

    def test_changed_field_removed_after_audit(self, mongo_coll):
        _insert_review_cam(mongo_coll, changed=["resolution"], resolution="4MP")
        _run_review(mongo_coll, ["y"])
        doc = mongo_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert "changed" not in doc

    def test_status_set_to_audited(self, mongo_coll):
        _insert_review_cam(mongo_coll, changed=["resolution"])
        _run_review(mongo_coll, ["y"])
        doc = mongo_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert doc["status"] == "audited"

    def test_no_changed_field_no_audited_field(self, mongo_coll):
        _insert_review_cam(mongo_coll)
        _run_review(mongo_coll, ["y"])
        doc = mongo_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert "audited" not in doc

    def test_existing_audited_field_appended(self, mongo_coll):
        _insert_review_cam(
            mongo_coll,
            changed=["onvif_profile"],
            audited=["resolution"],
            onvif_profile="S",
        )
        _run_review(mongo_coll, ["y"])
        doc = mongo_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert set(doc["audited"]) == {"resolution", "onvif_profile"}

    def test_no_duplicates_in_audited(self, mongo_coll):
        _insert_review_cam(
            mongo_coll,
            changed=["resolution"],
            audited=["resolution"],
            resolution="2MP",
        )
        _run_review(mongo_coll, ["y"])
        doc = mongo_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert doc["audited"].count("resolution") == 1


class TestSkipDoesNotAudit:
    def test_skip_leaves_no_audited_field(self, mongo_coll):
        _insert_review_cam(mongo_coll, changed=["resolution"])
        _run_review(mongo_coll, ["n"])
        doc = mongo_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert "audited" not in doc
        assert doc["status"] == "review"
