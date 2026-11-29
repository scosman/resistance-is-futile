"""`LircTransport`: the `IrTransport` contract over irtx's LIRC backend (MCE USB transceiver).

A LIRC write blocks until its buffer has been transmitted, so sends run on one worker thread.
One thread also keeps them in order: a send whose caller was cancelled still finishes, with its
trailing idle, before the next one starts, so cancellation can never shorten a press gap.

The kernel limits one write (timings, air time); `plan_writes` splits a chunk at its longest
spaces, which are timed in software between writes. A software-timed space can only come out
longer, so splitting at press gaps rather than inside a press keeps every press intact.
"""

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from irtx.backends.lirc import LircSettings, LircTransmitter
from irtx.backends.lirc_device import OsSysIO, SysIO
from irtx.model import Capabilities, CheckStatus, IrFrame, IrSequence, TransmitterError

from stereo.ir.transport import IrNotConnected, IrSendUnknown

log = logging.getLogger("stereo.ir")

RETRY_S = 5.0
"""How often a missing or failed device is checked again."""


@dataclass(frozen=True)
class Write:
    timings: tuple[int, ...]
    """Pulse/space µs, pulse first and last."""
    idle_after_us: int = 0
    """Timed in software after the write."""


def plan_writes(timings: Sequence[int], caps: Capabilities) -> list[Write]:
    """Signed timings (+mark, -space) as LIRC writes within `caps`. Raises `ValueError` if a
    stretch between two spaces can't fit in one write."""
    durations = _alternating(timings)
    marks_end = len(durations) - (len(durations) % 2 == 0)  # a trailing space is idle
    writes: list[Write] = []
    start = 0
    while start < marks_end:
        ends = _fitting_ends(durations, start, marks_end, caps)
        if not ends:
            raise ValueError(f"timings from index {start} don't fit in one LIRC write ({caps})")
        if ends[-1] == marks_end - 1:
            end = ends[-1]
        else:
            # Latest of the longest spaces: max() keeps the first, so search from the end.
            end = max(reversed(ends), key=lambda e: durations[e + 1])
        idle = durations[end + 1] if end + 1 < len(durations) else 0
        writes.append(Write(tuple(durations[start : end + 1]), idle))
        start = end + 2
    return writes


def _alternating(timings: Sequence[int]) -> list[int]:
    """Absolute durations, mark first: zeros dropped, neighbours of the same sign merged."""
    merged: list[int] = []
    for value in timings:
        if value == 0:
            continue
        if merged and (merged[-1] > 0) == (value > 0):
            merged[-1] += value
        else:
            merged.append(value)
    if not merged or merged[0] < 0:
        raise ValueError("timings must start with a mark")
    return [abs(value) for value in merged]


def _fitting_ends(
    durations: list[int], start: int, marks_end: int, caps: Capabilities
) -> list[int]:
    """Indices of the marks a write starting at `start` can end on."""
    ends: list[int] = []
    total = 0
    for end in range(start, marks_end, 2):
        if end > start:
            space = durations[end - 1]
            if caps.max_space_us is not None and space > caps.max_space_us:
                break
            total += space
        total += durations[end]
        too_long = caps.max_send_duration_us is not None and total > caps.max_send_duration_us
        if end - start + 1 > caps.max_timings or too_long:
            break
        ends.append(end)
    return ends


class _WriteTracker:
    """The device syscalls, noting whether a write was attempted (IR may have gone out)."""

    def __init__(self, inner: SysIO) -> None:
        self._inner = inner
        self.wrote = False

    def open(self, path: str) -> int:
        return self._inner.open(path)

    def close(self, fd: int) -> None:
        self._inner.close(fd)

    def ioctl(self, fd: int, request: int, buffer: bytearray) -> int:
        return self._inner.ioctl(fd, request, buffer)

    def write(self, fd: int, data: bytes) -> int:
        self.wrote = True
        return self._inner.write(fd, data)


class _SendFailed(Exception):
    def __init__(self, error: TransmitterError, wrote: bool) -> None:
        super().__init__(str(error))
        self.wrote = wrote


class LircTransport:
    """Sends through a LIRC device (default /dev/lirc-mce). Connected while the device passes
    irtx's health checks; after a failure it is checked again every `retry_s`."""

    def __init__(
        self,
        settings: LircSettings,
        timeout_s: float,
        on_connection: Callable[[bool], None],
        *,
        io: SysIO | None = None,
        dev_root: Path = Path("/dev"),
        sleep: Callable[[float], None] = time.sleep,
        retry_s: float = RETRY_S,
    ) -> None:
        self._io = _WriteTracker(io if io is not None else OsSysIO())
        self._transmitter = LircTransmitter(settings, self._io, dev_root=dev_root, sleep=sleep)
        self._timeout_s = timeout_s
        self._on_connection = on_connection
        self._sleep = sleep
        self._retry_s = retry_s
        self._connected = False
        self._executor: ThreadPoolExecutor | None = None
        self._watch: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self.problem: str | None = "not started"
        """Why the transmitter isn't connected (failed health checks), or None."""

    @property
    def connected(self) -> bool:
        return self._connected

    async def start(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lirc")
        await self._check()
        self._watch = asyncio.get_running_loop().create_task(self._recheck_forever())

    async def stop(self) -> None:
        if self._watch is not None:
            self._watch.cancel()
            with suppress(asyncio.CancelledError):
                await self._watch
            self._watch = None
        if self._executor is not None:
            # Queued behind any send still on the air; never wait longer than a send could take.
            closing = self._executor.submit(self._transmitter.close)
            self._executor.shutdown(wait=False)
            self._executor = None
            with suppress(TimeoutError, TransmitterError):
                async with asyncio.timeout(self._timeout_s):
                    await asyncio.wrap_future(closing)
        self.problem = "stopped"
        self._set_connected(False)

    async def send(self, timings: Sequence[int], carrier_hz: int) -> None:
        async with self._lock:
            if not self._connected or self._executor is None:
                raise IrNotConnected(f"LIRC transmitter not ready: {self.problem}")
            future = self._executor.submit(self._play, tuple(timings), carrier_hz)
            timeout = self._timeout_s + sum(abs(t) for t in timings) / 1e6
            try:
                async with asyncio.timeout(timeout):
                    await asyncio.wrap_future(future)
            except _SendFailed as err:
                self._lost(str(err))
                if err.wrote:
                    raise IrSendUnknown(str(err)) from err
                raise IrNotConnected(str(err)) from err
            except TimeoutError as err:
                self._lost(f"send not finished in {timeout:.2f} s")
                raise IrSendUnknown(f"LIRC send not finished in {timeout:.2f} s") from err

    def _play(self, timings: tuple[int, ...], carrier_hz: int) -> None:
        """Worker thread: the whole chunk, including its trailing idle."""
        self._io.wrote = False
        try:
            writes = plan_writes(timings, self._transmitter.capabilities())
            for write in writes:
                frame = IrFrame(carrier_hz, write.timings)
                self._transmitter.send(IrSequence.single(frame))
                if write.idle_after_us:
                    self._sleep(write.idle_after_us / 1e6)
        except TransmitterError as err:
            raise _SendFailed(err, self._io.wrote) from err

    async def _recheck_forever(self) -> None:
        while True:
            await asyncio.sleep(self._retry_s)
            if not self._connected:
                await self._check()

    async def _check(self) -> None:
        assert self._executor is not None
        health = await asyncio.wrap_future(self._executor.submit(self._transmitter.health))
        failed = [f"{c.name}: {c.detail}" for c in health.checks if c.status is CheckStatus.FAIL]
        problem = "; ".join(failed) or None
        if problem is not None and problem != self.problem:
            log.warning("LIRC transmitter not ready", extra={"problem": problem})
        self.problem = problem
        self._set_connected(problem is None)

    def _lost(self, problem: str) -> None:
        log.warning("LIRC send failed, checking the device again", extra={"error": problem})
        self.problem = problem
        self._set_connected(False)

    def _set_connected(self, connected: bool) -> None:
        if connected == self._connected:
            return
        self._connected = connected
        log.info(
            "IR transmitter connected" if connected else "IR transmitter disconnected",
            extra={"device": "lirc"},
        )
        self._on_connection(connected)
