from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any

import pytest

from .rig import Rig, make_config


@pytest.fixture
async def make_rig(option1_data: dict[str, Any]) -> AsyncIterator[Callable[..., Rig]]:
    rigs: list[Rig] = []

    def factory(*, zone_cfg: Mapping[str, dict[str, Any]] | None = None, **kwargs: Any) -> Rig:
        rig = Rig(make_config(option1_data, **(zone_cfg or {})), **kwargs)
        rigs.append(rig)
        return rig

    yield factory
    for rig in rigs:
        await rig.stop()
