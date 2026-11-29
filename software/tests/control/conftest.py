from collections.abc import AsyncIterator, Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from amp.rig import make_config

from stereo.amp.model import ZoneId
from stereo.config import Config
from stereo.control.store import SavedState
from stereo.ir.fake import FakeZoneState

from .rig import ControllerRig, saved_exact

type MakeRig = Callable[..., ControllerRig]

EXACT = "exact"
"""`saved=EXACT`: saved state that matches the fake amp."""


@pytest.fixture
async def make_crig(
    option1_data: dict[str, Any], tmp_path: Path
) -> AsyncIterator[Callable[..., ControllerRig]]:
    rigs: list[ControllerRig] = []

    def factory(
        *,
        cfg: Config | None = None,
        zones: Mapping[ZoneId, FakeZoneState],
        saved: SavedState | str | None = EXACT,
        airplay_db: Mapping[str, float] | None = None,
        zone_cfg: Mapping[str, dict[str, Any]] | None = None,
        state_dir: Path | None = None,
        **kwargs: Any,
    ) -> ControllerRig:
        config = cfg or make_config(option1_data, **(zone_cfg or {}))
        if saved == EXACT:
            saved = saved_exact(zones, airplay_db=airplay_db)
        assert not isinstance(saved, str)
        rig = ControllerRig(config, state_dir or tmp_path, zones=zones, saved=saved, **kwargs)
        rigs.append(rig)
        return rig

    yield factory
    for rig in rigs:
        await rig.stop()
