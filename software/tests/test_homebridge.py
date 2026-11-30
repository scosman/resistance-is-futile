import json

import httpx
import pytest

from stereo.homebridge import HomebridgeRest
from stereo.outdoor import PlugError

URL = "http://homebridge.local:8581"
PLUG = "0d6adb03"


class FakeHomebridge:
    """The Homebridge UI's REST API as an httpx mock."""

    def __init__(self, *, token: str = "secret", accessories: tuple[str, ...] = ()) -> None:
        self.token = token
        self.accessories = set(accessories)
        self.calls: list[tuple[str, str, object]] = []
        self.fail_with: int | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401)
        if self.fail_with is not None:
            return httpx.Response(self.fail_with)
        if request.url.path.startswith("/api/accessories/"):
            accessory = request.url.path.removeprefix("/api/accessories/")
            return httpx.Response(200 if accessory in self.accessories else 404, json={})
        return httpx.Response(200, json={"status": "OK"})

    def rest(self, token: str | None = "secret") -> HomebridgeRest:
        return HomebridgeRest(URL + "/", token, transport=httpx.MockTransport(self.handle))


async def test_switch_on_and_off() -> None:
    hb = FakeHomebridge(accessories=(PLUG,))
    rest = hb.rest()
    await rest.switch(PLUG, True)
    await rest.switch(PLUG, False)
    assert hb.calls == [
        ("PUT", f"/api/accessories/{PLUG}", {"characteristicType": "On", "value": True}),
        ("PUT", f"/api/accessories/{PLUG}", {"characteristicType": "On", "value": False}),
    ]
    await rest.aclose()


async def test_failures_raise_plug_error() -> None:
    hb = FakeHomebridge()
    hb.fail_with = 500
    with pytest.raises(PlugError, match="HTTP 500"):
        await hb.rest().switch(PLUG, True)
    with pytest.raises(PlugError, match="HTTP 401"):
        await hb.rest(token="wrong").switch(PLUG, True)
    with pytest.raises(PlugError, match="HOMEBRIDGE_TOKEN"):
        await hb.rest(token=None).switch(PLUG, True)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    down = HomebridgeRest(URL, "secret", transport=httpx.MockTransport(refuse))
    with pytest.raises(PlugError, match="connection refused"):
        await down.switch(PLUG, True)


async def test_check() -> None:
    hb = FakeHomebridge(accessories=(PLUG,))
    assert await hb.rest().check([PLUG]) is None
    assert await hb.rest().check(["gone"]) == "no such accessory: gone"
    assert await hb.rest(token="wrong").check([]) == "HOMEBRIDGE_TOKEN rejected (401)"
    assert await hb.rest(token=None).check([]) == "HOMEBRIDGE_TOKEN is not set in .env"
