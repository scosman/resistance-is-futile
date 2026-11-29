import json

import httpx
import pytest

from stereo.ha.rest import HaRest
from stereo.outdoor import PlugError

URL = "http://ha.local:8123"


class FakeHa:
    """Home Assistant's REST API as an httpx mock."""

    def __init__(self, *, token: str = "secret", entities: tuple[str, ...] = ()) -> None:
        self.token = token
        self.entities = set(entities)
        self.calls: list[tuple[str, str, object]] = []
        self.fail_with: int | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401)
        if self.fail_with is not None:
            return httpx.Response(self.fail_with)
        if request.url.path.startswith("/api/states/"):
            entity = request.url.path.removeprefix("/api/states/")
            return httpx.Response(200 if entity in self.entities else 404)
        return httpx.Response(200, json=[])

    def rest(self, token: str | None = "secret") -> HaRest:
        return HaRest(URL + "/", token, transport=httpx.MockTransport(self.handle))


async def test_switch_on_and_off() -> None:
    ha = FakeHa()
    rest = ha.rest()
    await rest.switch("switch.outdoor_amp", True)
    await rest.switch("switch.outdoor_amp", False)
    assert ha.calls == [
        ("POST", "/api/services/switch/turn_on", {"entity_id": "switch.outdoor_amp"}),
        ("POST", "/api/services/switch/turn_off", {"entity_id": "switch.outdoor_amp"}),
    ]
    await rest.aclose()


async def test_failures_raise_plug_error() -> None:
    ha = FakeHa()
    ha.fail_with = 500
    with pytest.raises(PlugError, match="HTTP 500"):
        await ha.rest().switch("switch.x", True)
    with pytest.raises(PlugError, match="HA_TOKEN"):
        await ha.rest(token=None).switch("switch.x", True)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    down = HaRest(URL, "secret", transport=httpx.MockTransport(refuse))
    with pytest.raises(PlugError, match="connection refused"):
        await down.switch("switch.x", True)


async def test_check() -> None:
    ha = FakeHa(entities=("switch.outdoor_amp",))
    assert await ha.rest().check(["switch.outdoor_amp"]) is None
    assert await ha.rest().check(["switch.gone"]) == "no such entity: switch.gone"
    assert await ha.rest(token="wrong").check([]) == "HA_TOKEN rejected (401)"
    assert await ha.rest(token=None).check([]) == "HA_TOKEN is not set in .env"
