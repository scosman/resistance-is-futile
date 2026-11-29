"""IR transports: the `IrTransport` protocol and the ESPHome native-API implementation.

The ESP32 runs a `send_raw` user action (esphome/stereo-ir-thin.yaml) that plays raw timings with
`non_blocking: false` and answers through `api.respond`, so an awaited call returns once the
last timing (including the trailing idle gap) has been played.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from contextlib import suppress
from typing import Any, Protocol

from aioesphomeapi import (
    APIClient,
    APIConnectionError,
    ConnectionNotEstablishedAPIError,
    ReconnectLogic,
    SupportsResponseType,
    UserService,
    UserServiceArgType,
)

log = logging.getLogger("stereo.ir")

ESPHOME_API_PORT = 6053
SEND_RAW_ACTION = "send_raw"
SEND_RAW_ARGS = {
    "timings": UserServiceArgType.INT_ARRAY,
    "carrier_hz": UserServiceArgType.INT,
    "repeat": UserServiceArgType.INT,
    "gap_us": UserServiceArgType.INT,
}


class IrError(Exception):
    """An IR transmit did not complete."""


class IrNotConnected(IrError):
    """Nothing was sent; safe to retry once connected."""


class IrSendUnknown(IrError):
    """Failed after sending started: any part of the timings may have gone out."""


class IrTransport(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    @property
    def connected(self) -> bool: ...

    async def send(self, timings: Sequence[int], carrier_hz: int) -> None:
        """Return once every timing has been played. Raises `IrError`."""
        ...


class EsphomeTransport:
    """Sends through the `send_raw` action of an ESPHome device, reconnecting forever."""

    def __init__(
        self,
        host: str,
        expected_name: str,
        noise_psk: str | None,
        timeout_s: float,
        on_connection: Callable[[bool], None],
        *,
        client_factory: Callable[..., APIClient] = APIClient,
        reconnect_factory: Callable[..., ReconnectLogic] = ReconnectLogic,
    ) -> None:
        self._host = host
        self._name = expected_name
        self._noise_psk = noise_psk
        self._timeout_s = timeout_s
        self._on_connection = on_connection
        self._client_factory = client_factory
        self._reconnect_factory = reconnect_factory
        # Built in start(): APIClient needs a running event loop.
        self._client: APIClient | None = None
        self._reconnect: ReconnectLogic | None = None
        self._service: UserService | None = None
        self._lock = asyncio.Lock()
        self._redial: asyncio.Task[None] | None = None

    @property
    def connected(self) -> bool:
        return self._service is not None

    async def start(self) -> None:
        self._client = self._client_factory(
            self._host,
            ESPHOME_API_PORT,
            None,
            noise_psk=self._noise_psk,
            expected_name=self._name,
            client_info="stereo",
        )
        self._reconnect = self._reconnect_factory(
            client=self._client,
            on_connect=self._handle_connect,
            on_disconnect=self._handle_disconnect,
            on_connect_error=self._handle_connect_error,
            name=self._name,
        )
        await self._reconnect.start()

    async def stop(self) -> None:
        if self._reconnect is not None:
            await self._reconnect.stop()
            self._reconnect = None
        if self._redial is not None:
            self._redial.cancel()
            with suppress(asyncio.CancelledError):
                await self._redial
            self._redial = None
        if self._client is not None:
            await self._client.disconnect()
            self._client = None
        self._set_service(None)

    async def send(self, timings: Sequence[int], carrier_hz: int) -> None:
        async with self._lock:
            client, service = self._client, self._service
            if client is None or service is None:
                raise IrNotConnected(f"{self._name} is not connected")
            payload: dict[str, Any] = {
                "timings": list(timings),
                "carrier_hz": carrier_hz,
                "repeat": 1,  # gaps between presses are inside the timings
                "gap_us": 0,
            }
            # The device replies only after the whole chunk has played (`non_blocking: false`).
            timeout = self._timeout_s + sum(abs(t) for t in timings) / 1e6
            try:
                response = await client.execute_service(
                    service, payload, return_response=False, timeout=timeout
                )
            except ConnectionNotEstablishedAPIError as err:
                raise IrNotConnected(str(err)) from err
            except TimeoutError as err:
                raise IrSendUnknown(f"no reply from {self._name} in {timeout:.2f} s") from err
            except APIConnectionError as err:
                # Only "not established" is known to fail before the request is written; any
                # other connection error may come after, so the frame may have gone out.
                raise IrSendUnknown(str(err)) from err
            if response is None or not response.success:
                detail = response.error_message if response is not None else "no response"
                raise IrSendUnknown(f"{self._name} reported failure: {detail}")

    async def _handle_connect(self) -> None:
        client = self._client
        if client is None:  # stopped while connecting
            return
        try:
            _, services = await client.list_entities_services()
        except APIConnectionError as err:
            log.warning(
                "listing actions failed, reconnecting",
                extra={"device": self._name, "error": str(err)},
            )
            self._schedule_redial()
            return
        service = next((s for s in services if s.name == SEND_RAW_ACTION), None)
        problem = _send_raw_problem(service)
        if problem is not None:
            log.error(f"{problem}: flash esphome/stereo-ir-thin.yaml", extra={"device": self._name})
            return
        log.info("IR transmitter connected", extra={"device": self._name})
        self._set_service(service)

    def _schedule_redial(self) -> None:
        """Drop the link so ReconnectLogic connects (and lists) again. It runs as a task because
        this is called inside ReconnectLogic's connect callback, which holds the lock that its
        disconnect handling needs. A graceful disconnect counts as expected, so ReconnectLogic
        waits its cooldown before redialling rather than looping."""
        if self._client is not None and (self._redial is None or self._redial.done()):
            self._redial = asyncio.get_running_loop().create_task(self._client.disconnect())

    async def _handle_disconnect(self, expected: bool) -> None:
        log.info("IR transmitter disconnected", extra={"device": self._name, "expected": expected})
        self._set_service(None)

    async def _handle_connect_error(self, err: Exception) -> None:
        log.warning(
            "IR transmitter connect failed", extra={"device": self._name, "error": str(err)}
        )

    def _set_service(self, service: UserService | None) -> None:
        was_connected = self.connected
        self._service = service
        if self.connected != was_connected:
            self._on_connection(self.connected)


def _send_raw_problem(service: UserService | None) -> str | None:
    """Why the device's `send_raw` action can't be used, or None if it matches the firmware."""
    if service is None:
        return "device has no send_raw action"
    args = {arg.name: arg.type for arg in service.args}
    if args != SEND_RAW_ARGS:
        return (
            "send_raw action arguments don't match (timings int[]; carrier_hz, repeat, gap_us int)"
        )
    if service.supports_response != SupportsResponseType.STATUS:
        # Without `api.respond` the device never answers and every send would time out.
        return "send_raw action does not respond (no api.respond)"
    return None
