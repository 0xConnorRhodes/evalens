from unittest.mock import patch

import pytest

from modules.couch import Database


@pytest.fixture(autouse=True)
def _no_saved_column_config():
    with patch("modules.camera_processing._load_full_config", return_value={}):
        yield


@pytest.fixture
def couch_db():
    db = Database("camdb_test-third_party")
    db.drop()
    yield db
    db.drop()


@pytest.fixture
def verkada_db():
    db = Database("camdb_test-verkada")
    db.drop()
    yield db
    db.drop()


def _find_one(db, **fields):
    """First doc from Database.find matching all equality fields, or None."""
    return next(iter(db.find(**fields)), None)
