import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from aioesphomeapi import (
    APIClient,
    APIConnectionError,
    ConnectionNotEstablishedAPIError,
    ExecuteServiceResponse,
    InvalidEncryptionKeyAPIError,
    SocketAPIError,
    SupportsResponseType,
    UserService,
    UserServiceArg,
    UserServiceArgType,
)
from aioesphomeapi.core import TimeoutAPIError

from stereo.ir.transport import EsphomeTransport, IrNotConnected, IrSendUnknown


def send_raw(
    name: str = "send_raw",
    args: tuple[str, ...] = ("timings", "carrier_hz", "repeat", "gap_us"),
    *,
    int_timings: bool = False,
    supports_response: SupportsResponseType = SupportsResponseType.STATUS,
) -> UserService:
    def arg_type(arg: str) -> UserServiceArgType:
        if arg == "timings" and not int_timings:
            return UserServiceArgType.INT_ARRAY
        return UserServiceArgType.INT

    return UserService(
        name=name,
        key=1234,
        args=[UserServiceArg(name=arg, type=arg_type(arg)) for arg in args],
        supports_response=supports_response,
    )


@dataclass
class StubClient:
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    services: list[UserService] = field(default_factory=lambda: [send_raw()])
    list_error: Exception | None = None
    reply: ExecuteServiceResponse | None = field(
        default_factory=lambda: ExecuteServiceResponse(call_id=1, success=True)
    )
    error: Exception | None = None
    gate: asyncio.Event | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)
    in_flight: int = 0
    max_in_flight: int = 0
    disconnected: bool = False

    async def list_entities_services(self) -> tuple[list[Any], list[UserService]]:
        if self.list_error is not None:
            raise self.list_error
        return [], self.services

    async def execute_service(
        self, service: UserService, data: dict[str, Any], *, return_response: bool, timeout: float
    ) -> ExecuteServiceResponse | None:
        self.calls.append(
            {
                "service": service,
                "data": data,
                "return_response": return_response,
                "timeout": timeout,
            }
        )
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.error is not None:
                raise self.error
            return self.reply
        finally:
            self.in_flight -= 1

    async def disconnect(self) -> None:
        self.disconnected = True


@dataclass
class StubReconnect:
    kwargs: dict[str, Any]
    started: bool = False
    stopped: bool = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def connect(self) -> None:
        await self.kwargs["on_connect"]()

    async def disconnect(self, expected: bool = False) -> None:
        await self.kwargs["on_disconnect"](expected)


@dataclass
class Rig:
    transport: EsphomeTransport
    client: StubClient
    reconnects: list[StubReconnect]
    connection_events: list[bool]

    @property
    def reconnect(self) -> StubReconnect:
        return self.reconnects[-1]


@pytest.fixture
async def rig() -> Rig:
    clients: list[StubClient] = []
    reconnects: list[StubReconnect] = []
    events: list[bool] = []

    def make_client(*args: Any, **kwargs: Any) -> StubClient:
        clients.append(StubClient(args, kwargs))
        return clients[-1]

    def make_reconnect(**kwargs: Any) -> StubReconnect:
        reconnects.append(StubReconnect(kwargs))
        return reconnects[-1]

    transport = EsphomeTransport(
        "192.168.1.229",
        "stereo-ir",
        "psk==",
        5.0,
        events.append,
        client_factory=make_client,  # type: ignore[arg-type]
        reconnect_factory=make_reconnect,  # type: ignore[arg-type]
    )
    await transport.start()
    return Rig(transport, clients[0], reconnects, events)


async def test_client_and_reconnect_logic_configured(rig: Rig) -> None:
    assert rig.client.args == ("192.168.1.229", 6053, None)
    assert rig.client.kwargs == {
        "noise_psk": "psk==",
        "expected_name": "stereo-ir",
        "client_info": "stereo",
    }
    assert rig.reconnect.started
    assert rig.reconnect.kwargs["client"] is rig.client
    assert rig.reconnect.kwargs["name"] == "stereo-ir"
    assert not rig.transport.connected


async def test_connect_finds_send_raw(rig: Rig) -> None:
    await rig.reconnect.connect()
    assert rig.transport.connected
    assert rig.connection_events == [True]


async def test_missing_action_stays_disconnected(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.client.services = [send_raw(name="something_else")]
    await rig.reconnect.connect()
    assert not rig.transport.connected
    assert rig.connection_events == []
    assert "flash esphome/stereo-ir-thin.yaml" in caplog.text
    assert caplog.records[-1].levelno == logging.ERROR


@pytest.mark.parametrize(
    ("service", "message"),
    [
        (send_raw(args=("timings", "carrier_hz")), "arguments don't match"),
        (send_raw(int_timings=True), "arguments don't match"),
        (send_raw(supports_response=SupportsResponseType.NONE), "does not respond"),
    ],
)
async def test_unusable_action_stays_disconnected(
    rig: Rig, caplog: pytest.LogCaptureFixture, service: UserService, message: str
) -> None:
    rig.client.services = [service]
    await rig.reconnect.connect()
    assert not rig.transport.connected
    assert message in caplog.text
    assert "flash esphome/stereo-ir-thin.yaml" in caplog.text
    assert not rig.client.disconnected  # needs a reflash, not a reconnect


async def test_listing_failure_forces_a_reconnect(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.client.list_error = TimeoutAPIError("slow")
    await rig.reconnect.connect()
    assert not rig.transport.connected
    assert "listing actions failed" in caplog.text
    await asyncio.sleep(0)
    assert rig.client.disconnected
    rig.client.list_error = None
    await rig.reconnect.disconnect(expected=True)
    await rig.reconnect.connect()
    assert rig.transport.connected


async def test_send_payload(rig: Rig) -> None:
    await rig.reconnect.connect()
    await rig.transport.send((264, -792, 264, -43560), 38_000)
    (call,) = rig.client.calls
    assert call["service"].name == "send_raw"
    assert call["data"] == {
        "timings": [264, -792, 264, -43560],
        "carrier_hz": 38_000,
        "repeat": 1,
        "gap_us": 0,
    }
    assert type(call["data"]["timings"]) is list
    assert call["return_response"] is False
    assert call["timeout"] == pytest.approx(5.0 + 44_880 / 1e6)


async def test_send_timeout_covers_air_time(rig: Rig) -> None:
    await rig.reconnect.connect()
    press = [264, -792] * 15 + [-1_000_000]  # one press, then a 1000 ms gap
    await rig.transport.send(press * 4, 38_000)
    (call,) = rig.client.calls
    air_time_s = 4 * (15 * (264 + 792) + 1_000_000) / 1e6
    assert call["timeout"] == pytest.approx(5.0 + air_time_s)


async def test_send_when_not_connected(rig: Rig) -> None:
    with pytest.raises(IrNotConnected):
        await rig.transport.send([264], 38_000)
    assert rig.client.calls == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ConnectionNotEstablishedAPIError("not ready"), IrNotConnected),
        (TimeoutError(), IrSendUnknown),
        (SocketAPIError("closed"), IrSendUnknown),
        (APIConnectionError("other"), IrSendUnknown),
    ],
)
async def test_send_errors(rig: Rig, error: Exception, expected: type[Exception]) -> None:
    await rig.reconnect.connect()
    rig.client.error = error
    with pytest.raises(expected):
        await rig.transport.send([264], 38_000)


@pytest.mark.parametrize(
    "reply",
    [ExecuteServiceResponse(call_id=1, success=False, error_message="busy"), None],
)
async def test_send_failure_reply(rig: Rig, reply: ExecuteServiceResponse | None) -> None:
    await rig.reconnect.connect()
    rig.client.reply = reply
    with pytest.raises(IrSendUnknown, match="busy" if reply else "no response"):
        await rig.transport.send([264], 38_000)


async def test_sends_are_serialized(rig: Rig) -> None:
    await rig.reconnect.connect()
    rig.client.gate = asyncio.Event()
    sends = [asyncio.create_task(rig.transport.send([264], 38_000)) for _ in range(3)]
    await asyncio.sleep(0)
    assert len(rig.client.calls) == 1
    rig.client.gate.set()
    await asyncio.gather(*sends)
    assert len(rig.client.calls) == 3
    assert rig.client.max_in_flight == 1


async def test_disconnect(rig: Rig) -> None:
    await rig.reconnect.connect()
    await rig.reconnect.disconnect()
    assert not rig.transport.connected
    assert rig.connection_events == [True, False]
    with pytest.raises(IrNotConnected):
        await rig.transport.send([264], 38_000)


async def test_reconnect_reports_again(rig: Rig) -> None:
    await rig.reconnect.connect()
    await rig.reconnect.disconnect()
    await rig.reconnect.connect()
    assert rig.connection_events == [True, False, True]


async def test_stop(rig: Rig) -> None:
    await rig.reconnect.connect()
    reconnect = rig.reconnect
    await rig.transport.stop()
    assert reconnect.stopped
    assert rig.client.disconnected
    assert not rig.transport.connected
    assert rig.connection_events == [True, False]


async def test_stop_before_start_is_a_no_op() -> None:
    never: Callable[..., Any] = lambda *_, **__: pytest.fail("built before start")  # noqa: E731
    events: list[bool] = []
    transport = EsphomeTransport(
        "h", "n", None, 1.0, events.append, client_factory=never, reconnect_factory=never
    )
    await transport.stop()
    assert events == []


def test_constructs_outside_an_event_loop() -> None:
    EsphomeTransport("192.168.1.229", "stereo-ir", None, 5.0, lambda _: None)


async def test_start_builds_the_real_client() -> None:
    reconnects: list[StubReconnect] = []

    def make_reconnect(**kwargs: Any) -> StubReconnect:
        reconnects.append(StubReconnect(kwargs))
        return reconnects[-1]

    transport = EsphomeTransport(
        "192.168.1.229",
        "stereo-ir",
        None,
        5.0,
        lambda _: None,
        reconnect_factory=make_reconnect,  # type: ignore[arg-type]
    )
    await transport.start()
    client = reconnects[0].kwargs["client"]
    assert isinstance(client, APIClient)
    assert "192.168.1.229" in client.log_name
    await transport.stop()


async def test_connect_error_logged(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    await rig.reconnect.kwargs["on_connect_error"](InvalidEncryptionKeyAPIError("bad key"))
    assert "connect failed" in caplog.text
    assert "bad key" in caplog.records[-1].error


async def test_stop_cancels_a_pending_redial(rig: Rig) -> None:
    rig.client.list_error = TimeoutAPIError("slow")
    await rig.reconnect.connect()
    redial = rig.transport._redial
    await rig.transport.stop()
    assert redial is not None
    assert redial.cancelled()


async def test_connect_callback_after_stop_does_nothing(rig: Rig) -> None:
    reconnect = rig.reconnect
    await rig.transport.stop()
    await reconnect.connect()
    assert not rig.transport.connected
