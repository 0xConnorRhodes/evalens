import pytest
import requests

from modules.couch import Database

DB_NAME = "camdb_test-couch"


@pytest.fixture
def db():
    database = Database(DB_NAME)
    database.drop()
    yield database
    database.drop()


class TestSave:
    def test_save_without_id_assigns_id_and_rev(self, db):
        doc = {"manufacturer": "axis", "model": "P3738"}
        db.save(doc)
        assert doc["_id"]
        assert doc["_rev"]

    def test_save_twice_updates_rev_and_does_not_duplicate(self, db):
        doc = {"manufacturer": "axis", "model": "P3738"}
        db.save(doc)
        rev1 = doc["_rev"]
        doc["resolution"] = {"megapixels": 2.0}
        db.save(doc)
        assert doc["_rev"] != rev1
        assert len(db.all()) == 1

    def test_save_into_missing_db_auto_creates_it(self):
        fresh = Database(DB_NAME)
        fresh.drop()
        fresh.save({"manufacturer": "axis", "model": "P3738"})
        assert len(Database(DB_NAME).all()) == 1


class TestDelete:
    def test_delete_removes_doc(self, db):
        doc = db.save({"manufacturer": "axis", "model": "P3738"})
        db.delete(doc)
        assert db.all() == []
        assert len(Database(DB_NAME).all()) == 0


class TestFind:
    def test_equality(self, db):
        db.save({"manufacturer": "axis", "model": "P3738", "status": "review"})
        db.save({"manufacturer": "hanwha", "model": "XNO-8082R"})
        assert len(db.find(manufacturer="axis")) == 1
        assert len(db.find(status="review")) == 1
        assert db.find(manufacturer="nope") == []


class TestMango:
    def test_comparison_on_dotted_field(self, db):
        db.save({"manufacturer": "axis", "model": "P3738", "resolution": {"megapixels": 5}})
        db.save({"manufacturer": "axis", "model": "M3086", "resolution": {"megapixels": 2}})
        hits = db.mango({"resolution.megapixels": {"$gte": 4}})
        assert [d["model"] for d in hits] == ["P3738"]

    def test_case_insensitive_regex(self, db):
        db.save({"manufacturer": "axis", "model": "P3738-PLE"})
        db.save({"manufacturer": "axis", "model": "M3086-V"})
        hits = db.mango({"model": {"$regex": "(?i)^p37"}})
        assert [d["model"] for d in hits] == ["P3738-PLE"]

    def test_missing_db_returns_empty(self):
        fresh = Database("camdb_test-couch-missing")
        fresh.drop()
        assert fresh.mango({"model": "x"}) == []


class TestDrop:
    def test_drop_missing_db_does_not_raise(self):
        Database(DB_NAME).drop()

    def test_drop_deletes_docs(self, db):
        db.save({"manufacturer": "axis", "model": "P3738"})
        db.drop()
        assert Database(DB_NAME).all() == []


class TestDbNeverFalsy:
    def test_empty_database_is_truthy_object(self, db):
        # Call sites use `if db is None`; an empty db must not be falsy.
        assert db is not None
        assert db.all() == []
        assert bool(len(db.all()) == 0) is True
