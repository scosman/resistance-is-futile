"""`DenonLink`: the serial port, kept open across unplugs, framed into CR-terminated lines.

The port is the FTDI adapter on the amp's CX901 header (9600 8N1, no flow control), opened
with serialx (exclusive). Any open error (the node missing, `ENXIO` from the container's
persistent node with no adapter behind it, `EACCES`, `EBUSY`) means "not connected": the
supervisor retries every `reopen_s`. A read or write error, or EOF, is an unplug.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Protocol

import serialx

from stereo.clock import Clock

log = logging.getLogger("stereo.serial")

BAUD = 9600
MAX_LINE = 256
"""A partial line longer than this is dropped (the protocol's longest is 135 bytes)."""
READ_CHUNK = 256

type LineHandler = Callable[[str], None]
"""One received line without its CR, as latin-1 text (byte for byte)."""
type StateHandler = Callable[[bool], None]


class LinkDown(Exception):
    """The port is not open."""


class Link(Protocol):
    """Implemented by `DenonLink` and the in-process `FakeLink` (fake.py)."""

    @property
    def connected(self) -> bool: ...

    async def start(self) -> None:
        """Start keeping the port open; returns at once."""
        ...

    async def stop(self) -> None: ...

    async def send(self, cmd: str) -> None:
        """Write `cmd` + CR. LinkDown if the port isn't open."""
        ...

    def subscribe(self, on_line: LineHandler, on_state: StateHandler) -> None: ...


class Writer(Protocol):
    def write(self, data: bytes) -> None: ...

    async def drain(self) -> None: ...

    def close(self) -> None: ...

    async def wait_closed(self) -> None: ...


type OpenPort = Callable[[str], Awaitable[tuple[asyncio.StreamReader, Writer]]]


async def open_serialx(device: str) -> tuple[asyncio.StreamReader, Writer]:
    return await serialx.open_serial_connection(
        device,
        baudrate=BAUD,
        parity=serialx.Parity.NONE,
        stopbits=serialx.StopBits.ONE,
        xonxoff=False,
        rtscts=False,
        exclusive=True,
    )


class DenonLink:
    def __init__(
        self, device: str, clock: Clock, *, reopen_s: float, open_port: OpenPort = open_serialx
    ) -> None:
        self._device = device
        self._clock = clock
        self._reopen_s = reopen_s
        self._open = open_port
        self._on_line: LineHandler = lambda line: None
        self._on_state: StateHandler = lambda up: None
        self._writer: Writer | None = None
        self._task: asyncio.Task[None] | None = None
        self._last_error: str | None = None

    @property
    def connected(self) -> bool:
        return self._writer is not None

    @property
    def problem(self) -> str | None:
        """Why the last open failed, until one succeeds."""
        return self._last_error

    def subscribe(self, on_line: LineHandler, on_state: StateHandler) -> None:
        self._on_line, self._on_state = on_line, on_state

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._supervise(), name="serial-link")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self._close()

    async def send(self, cmd: str) -> None:
        writer = self._writer
        if writer is None:
            raise LinkDown(f"{self._device} is not open")
        try:
            writer.write(cmd.encode("ascii") + b"\r")
            await writer.drain()
        except OSError as e:
            log.info("serial write failed", extra={"device": self._device, "error": str(e)})
            await self._close()
            raise LinkDown(str(e)) from e

    # --- supervisor ----------------------------------------------------------------------

    async def _supervise(self) -> None:
        """Never ends except by cancellation: anything that goes wrong with the port, even a
        library bug, is "not connected" and retried."""
        while True:
            try:
                reader, writer = await self._open(self._device)
            except Exception as e:
                self._log_open_error(e)
                await self._clock.sleep(self._reopen_s)
                continue
            self._last_error = None
            self._writer = writer
            log.info("serial port open", extra={"device": self._device})
            self._on_state(True)
            try:
                await self._read(reader)
                log.info("serial port closed (EOF)", extra={"device": self._device})
            except OSError as e:
                log.info("serial port lost", extra={"device": self._device, "error": str(e)})
            except Exception:
                log.exception("serial read failed", extra={"device": self._device})
            finally:
                await self._close()
            await self._clock.sleep(self._reopen_s)

    def _log_open_error(self, e: Exception) -> None:
        error = f"{type(e).__name__}: {e}"
        if error != self._last_error:
            log.info("serial port not available", extra={"device": self._device, "error": error})
            self._last_error = error

    async def _read(self, reader: asyncio.StreamReader) -> None:
        buf = b""
        discarding = False
        while True:
            chunk = await reader.read(READ_CHUNK)
            if not chunk:
                return
            *lines, buf = (buf + chunk).split(b"\r")
            for line in lines:
                if discarding:
                    discarding = False  # the tail of the overlong line
                    continue
                self._on_line(line.decode("latin-1"))
            if len(buf) > MAX_LINE:
                log.warning("overlong serial line dropped", extra={"bytes": len(buf)})
                buf, discarding = b"", True

    async def _close(self) -> None:
        """Drop the writer before awaiting the close (a send racing the close must see the link
        down, the denon-rs232 #13 lesson); report the state change once."""
        writer, self._writer = self._writer, None
        if writer is None:
            return
        self._on_state(False)
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
