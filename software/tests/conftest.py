from pathlib import Path
from typing import Any

import pytest
from amp.rig import per_zone_config_data, shipped_config_data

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
def all_denon_data() -> dict[str, Any]:
    """Raw merged data of the shipped all_denon config (serial, with `[amp.surround]`)."""
    return shipped_config_data("all_denon.toml")


@pytest.fixture
def per_zone_data() -> dict[str, Any]:
    return per_zone_config_data()


def _on_ir(data: dict[str, Any]) -> dict[str, Any]:
    data["amp"]["driver"] = "ir"
    return data
