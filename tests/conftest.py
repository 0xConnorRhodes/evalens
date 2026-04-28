from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def _no_saved_column_config():
    with patch("modules.camera_processing._load_column_config", return_value=None):
        yield
