"""MQTT for the Home Assistant side: the `MqttClient` protocol, the aiomqtt implementation, an
in-memory fake broker for tests, and the retained `stereo/state` mirror of the `StateStore`.

Availability: the client's last will is `stereo/status` = `offline` (retained); it publishes
`online` on every connect and `offline` on a clean shutdown (`close()`), because a clean
disconnect makes the broker drop the will.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import aiomqtt

from stereo.clock import Clock

log = logging.getLogger("stereo.mqtt")

STATUS_TOPIC = "stereo/status"
STATE_TOPIC = "stereo/state"
ONLINE = "online"
OFFLINE = "offline"
RECONNECT_START_S = 1.0
RECONNECT_MAX_S = 60.0
CLOSE_TIMEOUT_S = 2.0
QOS = 1


@dataclass(frozen=True)
class MqttMessage:
    topic: str
    payload: str
    retain: bool
    """Set only on retained messages the broker replays to a new subscription."""


type Handler = Callable[[MqttMessage], None]


class MqttClient(Protocol):
    @property
    def connected(self) -> bool: ...

    def publish(self, topic: str, payload: str, *, retain: bool = False) -> None:
        """Queued in order while connected; dropped while not (retained state is re-published
        by the on-connect callbacks)."""
        ...

    def subscribe(self, topic: str, handler: Handler) -> None:
        """Exact topic; kept across reconnects."""
        ...

    def unsubscribe(self, topic: str) -> None: ...

    def add_on_connect(self, callback: Callable[[], None]) -> None:
        """Called after every (re)connect; what it publishes goes out after the
        subscriptions and `online`."""
        ...

    async def run(self) -> None:
        """Connect and reconnect forever."""
        ...

    async def close(self) -> None:
        """Publish `offline` before a clean shutdown (best effort)."""
        ...


type _Op = tuple[Literal["publish"], str, str, bool] | tuple[Literal["sub", "unsub"], str]


class AiomqttClient:
    def __init__(
        self,
        host: str,
        port: int,
        *,
        username: str | None,
        password: str | None,
        clock: Clock,
        identifier: str = "stereo",
        client_factory: Callable[..., Any] = aiomqtt.Client,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._clock = clock
        self._identifier = identifier
        self._factory = client_factory
        self._handlers: dict[str, Handler] = {}
        self._on_connect: list[Callable[[], None]] = []
        self._client: Any = None
        self._ops: asyncio.Queue[_Op] = asyncio.Queue()

    @property
    def connected(self) -> bool:
        return self._client is not None

    def publish(self, topic: str, payload: str, *, retain: bool = False) -> None:
        if self.connected:
            self._ops.put_nowait(("publish", topic, payload, retain))
        else:
            log.debug("MQTT down, not published", extra={"topic": topic})

    def subscribe(self, topic: str, handler: Handler) -> None:
        self._handlers[topic] = handler
        if self.connected:
            self._ops.put_nowait(("sub", topic))

    def unsubscribe(self, topic: str) -> None:
        if self._handlers.pop(topic, None) is not None and self.connected:
            self._ops.put_nowait(("unsub", topic))

    def add_on_connect(self, callback: Callable[[], None]) -> None:
        self._on_connect.append(callback)

    async def run(self) -> None:
        backoff = RECONNECT_START_S
        while True:
            try:
                async with self._factory(
                    self._host,
                    self._port,
                    username=self._username,
                    password=self._password,
                    identifier=self._identifier,
                    will=aiomqtt.Will(STATUS_TOPIC, OFFLINE, qos=QOS, retain=True),
                ) as client:
                    backoff = RECONNECT_START_S
                    await self._serve(client)
            except aiomqtt.MqttError as e:
                log.warning(
                    "MQTT connection failed",
                    extra={"host": self._host, "error": str(e), "retry_s": backoff},
                )
            finally:
                if self._client is not None:
                    log.info("MQTT disconnected")
                self._client = None
            await self._clock.sleep(backoff)
            backoff = min(backoff * 2, RECONNECT_MAX_S)

    async def close(self) -> None:
        client = self._client
        if client is None:
            return
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT_S):
                await client.publish(STATUS_TOPIC, OFFLINE, qos=QOS, retain=True)
        except (aiomqtt.MqttError, TimeoutError) as e:
            log.warning("MQTT offline not published", extra={"error": str(e)})

    async def _serve(self, client: Any) -> None:
        # Everything goes through one queue, in order: subscriptions, `online`, then what the
        # on-connect callbacks publish. Nothing queued for an earlier connection carries over.
        self._ops = asyncio.Queue()
        for topic in self._handlers:
            self._ops.put_nowait(("sub", topic))
        self._ops.put_nowait(("publish", STATUS_TOPIC, ONLINE, True))
        self._client = client
        log.info("MQTT connected", extra={"host": self._host})
        for callback in self._on_connect:
            callback()
        receiver = asyncio.create_task(self._receive(client))
        sender = asyncio.create_task(self._send(client))
        try:
            done, _ = await asyncio.wait({receiver, sender}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # re-raises MqttError (or a handler bug)
        finally:
            for task in (receiver, sender):
                task.cancel()
            await asyncio.gather(receiver, sender, return_exceptions=True)

    async def _receive(self, client: Any) -> None:
        async for message in client.messages:
            topic = message.topic.value
            handler = self._handlers.get(topic)
            if handler is not None:
                handler(MqttMessage(topic, _text(message.payload), bool(message.retain)))

    async def _send(self, client: Any) -> None:
        while True:
            match await self._ops.get():
                case ("publish", topic, payload, retain):
                    await client.publish(topic, payload, qos=QOS, retain=retain)
                case ("sub", topic):
                    await client.subscribe(topic, qos=QOS)
                case ("unsub", topic):
                    await client.unsubscribe(topic)


def _text(payload: object) -> str:
    if isinstance(payload, bytes | bytearray):
        return payload.decode("utf-8", errors="replace")
    return "" if payload is None else str(payload)


# --- retained state mirror -----------------------------------------------------------------


class MqttStateMirror:
    """`StateMirror` for the `StateStore`: every write retained on `stereo/state`."""

    def __init__(self, client: MqttClient, clock: Clock, topic: str = STATE_TOPIC) -> None:
        self._client = client
        self._clock = clock
        self._topic = topic
        self._latest: str | None = None
        client.add_on_connect(self._republish)

    def publish(self, payload: str) -> None:
        self._latest = payload
        self._client.publish(self._topic, payload, retain=True)

    def _republish(self) -> None:
        if self._latest is not None:
            self._client.publish(self._topic, self._latest, retain=True)

    async def retained(self, timeout_s: float) -> str | None:
        """The retained copy, or None if none arrives within `timeout_s` (connecting
        included). Unsubscribes after, so later writes of our own don't echo back."""
        got: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()

        def on_message(message: MqttMessage) -> None:
            if message.retain and not got.done():
                got.set_result(message.payload)

        def expire() -> None:
            if not got.done():
                got.set_result(None)

        self._client.subscribe(self._topic, on_message)
        timer = self._clock.call_later(timeout_s, expire)
        try:
            return await got
        finally:
            timer.cancel()
            self._client.unsubscribe(self._topic)


# --- fakes ---------------------------------------------------------------------------------


class FakeBroker:
    """In-memory broker with MQTT 3.1.1 retain semantics, exact topics only. Tests publish to
    it as Home Assistant would."""

    def __init__(self) -> None:
        self.retained: dict[str, str] = {}
        self.log: list[MqttMessage] = []
        """Every publish, with the publisher's retain flag."""
        self._clients: list[FakeMqttClient] = []

    def publish(self, topic: str, payload: str, *, retain: bool = False) -> None:
        self.log.append(MqttMessage(topic, payload, retain))
        if retain:
            if payload:
                self.retained[topic] = payload
            else:
                self.retained.pop(topic, None)
        for client in list(self._clients):
            # Established subscriptions get the retain flag cleared (MQTT 3.1.1, 3.3.1.3).
            client.deliver(MqttMessage(topic, payload, False))

    def published(self, topic: str) -> list[str]:
        return [m.payload for m in self.log if m.topic == topic]

    def _connect(self, client: FakeMqttClient) -> None:
        self._clients.append(client)

    def _disconnect(self, client: FakeMqttClient) -> None:
        self._clients.remove(client)

    def _subscribed(self, client: FakeMqttClient, topic: str) -> None:
        if topic in self.retained:
            client.deliver(MqttMessage(topic, self.retained[topic], True))


class FakeMqttClient:
    """`MqttClient` on a `FakeBroker`. `run()` connects at once; `set_connected` simulates
    drops (an unclean drop publishes the will)."""

    def __init__(self, broker: FakeBroker) -> None:
        self.broker = broker
        self._handlers: dict[str, Handler] = {}
        self._on_connect: list[Callable[[], None]] = []
        self._connected = False
        self._forever = asyncio.Event()

    @property
    def connected(self) -> bool:
        return self._connected

    def publish(self, topic: str, payload: str, *, retain: bool = False) -> None:
        if self._connected:
            self.broker.publish(topic, payload, retain=retain)

    def subscribe(self, topic: str, handler: Handler) -> None:
        self._handlers[topic] = handler
        if self._connected:
            self.broker._subscribed(self, topic)

    def unsubscribe(self, topic: str) -> None:
        self._handlers.pop(topic, None)

    def add_on_connect(self, callback: Callable[[], None]) -> None:
        self._on_connect.append(callback)

    def deliver(self, message: MqttMessage) -> None:
        handler = self._handlers.get(message.topic)
        if handler is not None:
            handler(message)

    def set_connected(self, connected: bool) -> None:
        if connected == self._connected:
            return
        self._connected = connected
        if not connected:
            self.broker._disconnect(self)
            self.broker.publish(STATUS_TOPIC, OFFLINE, retain=True)  # the will
            return
        self.broker._connect(self)
        for topic in list(self._handlers):
            self.broker._subscribed(self, topic)
        self.broker.publish(STATUS_TOPIC, ONLINE, retain=True)
        for callback in self._on_connect:
            callback()

    async def run(self) -> None:
        self.set_connected(True)
        await self._forever.wait()

    async def close(self) -> None:
        self.publish(STATUS_TOPIC, OFFLINE, retain=True)
