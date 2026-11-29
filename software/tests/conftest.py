import copy
from pathlib import Path
from typing import Any

import pytest

from stereo.config import SOFTWARE_ROOT, read_config_data

CONFIG_DIR = SOFTWARE_ROOT / "config"


@pytest.fixture
def software_root() -> Path:
    return SOFTWARE_ROOT


@pytest.fixture
def option1_data() -> dict[str, Any]:
    """Raw merged data of the shipped Option 1 config, safe to mutate."""
    return copy.deepcopy(read_config_data(CONFIG_DIR / "option1.toml"))


@pytest.fixture
def option2_data() -> dict[str, Any]:
    return copy.deepcopy(read_config_data(CONFIG_DIR / "option2.toml"))
