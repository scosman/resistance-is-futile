from pathlib import Path
from typing import Any

import pytest
from amp.rig import shipped_config_data

from stereo.config import SOFTWARE_ROOT


@pytest.fixture
def software_root() -> Path:
    return SOFTWARE_ROOT


@pytest.fixture
def option1_data() -> dict[str, Any]:
    """Raw merged data of the shipped Option 1 config (test IR timing), safe to mutate. On the
    IR driver (the shipped default is serial): the IR tests' base."""
    return _on_ir(shipped_config_data("option1.toml"))


@pytest.fixture
def option2_data() -> dict[str, Any]:
    return _on_ir(shipped_config_data("option2.toml"))


def _on_ir(data: dict[str, Any]) -> dict[str, Any]:
    data["amp"]["driver"] = "ir"
    return data
