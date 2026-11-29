import asyncio
import contextlib
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import aiomqtt
import pytest

from stereo.clock import FakeClock
from stereo.ha.mqtt import (
    OFFLINE,
    ONLINE,
    STATE_TOPIC,
    STATUS_TOPIC,
    AiomqttClient,
    FakeBroker,
    FakeMqttClient,
    MqttMessage,
    MqttStateMirror,
)

# --- fake broker ---------------------------------------------------------------------------


def test_fake_broker_retain_semantics() -> None:
    broker = FakeBroker()
    broker.publish("a", "1", retain=True)
    client = FakeMqttClient(broker)
    got: list[MqttMessage] = []
    client.subscribe("a", got.append)
    client.set_connected(True)
    broker.publish("a", "2", retain=True)
    broker.publish("a", "", retain=True)  # clears the retained copy
    assert got == [
        MqttMessage("a", "1", True),
        MqttMessage("a", "2", False),
        MqttMessage("a", "", False),
    ]
    assert "a" not in broker.retained
    assert broker.retained[STATUS_TOPIC] == ONLINE
    client.set_connected(False)
    assert broker.retained[STATUS_TOPIC] == OFFLINE  # the will


# --- state mirror --------------------------------------------------------------------------


async def test_mirror_returns_the_retained_copy_and_unsubscribes() -> None:
    broker, clock = FakeBroker(), FakeClock()
    broker.publish(STATE_TOPIC, '{"version": 1}', retain=True)
    client = FakeMqttClient(broker)
    mirror = MqttStateMirror(client, clock)
    run = asyncio.create_task(client.run())
    assert await clock.run(mirror.retained(3.0)) == '{"version": 1}'
    assert clock.monotonic() == 0
    assert STATE_TOPIC not in client._handlers  # our own writes don't come back
    mirror.publish("{}")
    assert broker.retained[STATE_TOPIC] == "{}"
    run.cancel()


async def test_mirror_gives_up_after_the_timeout() -> None:
    broker, clock = FakeBroker(), FakeClock()
    client = FakeMqttClient(broker)
    mirror = MqttStateMirror(client, clock)
    assert await clock.run(mirror.retained(3.0)) is None  # never connects
    assert clock.monotonic() == 3.0


async def test_mirror_republishes_the_latest_on_reconnect() -> None:
    broker = FakeBroker()
    client = FakeMqttClient(broker)
    mirror = MqttStateMirror(client, FakeClock())
    mirror.publish("dropped while down")
    client.set_connected(True)
    assert broker.retained[STATE_TOPIC] == "dropped while down"
    mirror.publish("v2")
    client.set_connected(False)
    broker.retained.pop(STATE_TOPIC)
    client.set_connected(True)
    assert broker.retained[STATE_TOPIC] == "v2"


# --- aiomqtt client ------------------------------------------------------------------------


class StubConnection:
    """Stands in for `aiomqtt.Client` as an async context manager."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.ops: list[tuple[Any, ...]] = []
        self.incoming: asyncio.Queue[Any] = asyncio.Queue()
        self.kwargs: dict[str, Any] = {}

    async def __aenter__(self) -> StubConnection:
        if self.fail:
            raise aiomqtt.MqttError("connection refused")
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.ops.append(("disconnect",))

    async def subscribe(self, topic: str, qos: int = 0) -> None:
        self.ops.append(("sub", topic))

    async def unsubscribe(self, topic: str) -> None:
        self.ops.append(("unsub", topic))

    async def publish(self, topic: str, payload: str, qos: int = 0, retain: bool = False) -> None:
        self.ops.append(("pub", topic, payload, retain))

    @property
    def messages(self) -> AsyncIterator[Any]:
        async def gen() -> AsyncIterator[Any]:
            while True:
                item = await self.incoming.get()
                if isinstance(item, Exception):
                    raise item
                yield item

        return gen()

    def receive(self, topic: str, payload: bytes, retain: bool = False) -> None:
        self.incoming.put_nowait(
            SimpleNamespace(topic=SimpleNamespace(value=topic), payload=payload, retain=retain)
        )


class Rig:
    def __init__(self, connections: list[StubConnection]) -> None:
        self.clock = FakeClock()
        self.connections = connections
        self.made: list[StubConnection] = []

        def factory(host: str, port: int, **kwargs: Any) -> StubConnection:
            conn = self.connections[len(self.made)]
            conn.kwargs = {"host": host, "port": port, **kwargs}
            self.made.append(conn)
            return conn

        self.client = AiomqttClient(
            "broker", 1883, username="u", password="p", clock=self.clock, client_factory=factory
        )
        self.task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self.task = asyncio.create_task(self.client.run())
        await self.clock.settle()

    async def stop(self) -> None:
        assert self.task is not None
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    r = Rig([StubConnection() for _ in range(5)])
    yield r
    await r.stop()


async def test_connect_subscribes_announces_and_publishes_in_order(rig: Rig) -> None:
    got: list[MqttMessage] = []
    rig.client.subscribe("stereo/cmd/fix", got.append)
    rig.client.publish("dropped", "while down")
    rig.client.add_on_connect(lambda: rig.client.publish("a", "1", retain=True))
    rig.client.add_on_connect(lambda: rig.client.publish("b", "2"))
    await rig.start()
    conn = rig.made[0]
    assert rig.client.connected
    assert conn.ops == [
        ("sub", "stereo/cmd/fix"),
        ("pub", STATUS_TOPIC, ONLINE, True),
        ("pub", "a", "1", True),
        ("pub", "b", "2", False),
    ]
    will = conn.kwargs["will"]
    assert (will.topic, will.payload, will.retain) == (STATUS_TOPIC, OFFLINE, True)
    assert (conn.kwargs["username"], conn.kwargs["password"]) == ("u", "p")

    conn.receive("stereo/cmd/fix", b"PRESS", retain=True)
    conn.receive("unknown/topic", b"x")
    await rig.clock.settle()
    assert got == [MqttMessage("stereo/cmd/fix", "PRESS", True)]

    rig.client.subscribe("late", got.append)
    rig.client.unsubscribe("late")
    await rig.clock.settle()
    assert conn.ops[-2:] == [("sub", "late"), ("unsub", "late")]


async def test_reconnects_with_backoff(rig: Rig) -> None:
    rig.connections[1].fail = True
    rig.connections[2].fail = True
    await rig.start()
    first = rig.made[0]
    first.incoming.put_nowait(aiomqtt.MqttError("lost"))
    await rig.clock.settle()
    assert not rig.client.connected
    rig.client.publish("x", "dropped while down")
    await rig.clock.advance(1.0)  # retry 1 fails
    await rig.clock.advance(1.9)
    assert len(rig.made) == 2
    await rig.clock.advance(0.1)  # retry 2 (after 2 s) fails
    assert len(rig.made) == 3
    await rig.clock.advance(4.0)  # retry 3 (after 4 s) connects
    assert len(rig.made) == 4
    assert rig.client.connected
    assert ("pub", "x", "dropped while down", False) not in rig.made[3].ops


async def test_close_publishes_offline(rig: Rig) -> None:
    await rig.client.close()  # not connected: nothing to do
    await rig.start()
    await rig.client.close()
    assert rig.made[0].ops[-1] == ("pub", STATUS_TOPIC, OFFLINE, True)
