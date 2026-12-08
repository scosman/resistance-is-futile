from pathlib import Path
from typing import Any

import pytest
from amp.rig import option1_config_data, per_zone_config_data, shipped_config_data

from stereo.config import SOFTWARE_ROOT


@pytest.fixture
def software_root() -> Path:
    return SOFTWARE_ROOT


@pytest.fixture
def option1_data() -> dict[str, Any]:
    """The both-zones-on-one-target layout (test IR timing, no ``[amp.surround]``), safe to
    mutate. On the IR driver: the IR tests' base.

    Derived from the shipped ``all_denon.toml`` with overrides that give the Option 1 target
    layout (one "stereo" target driving both zones at an offset).
    """
    return option1_config_data()


@pytest.fixture
def all_denon_data() -> dict[str, Any]:
    """Raw merged data of the shipped all_denon config (serial, with `[amp.surround]`)."""
    return shipped_config_data("all_denon.toml")


@pytest.fixture
def per_zone_data() -> dict[str, Any]:
    return per_zone_config_data()
