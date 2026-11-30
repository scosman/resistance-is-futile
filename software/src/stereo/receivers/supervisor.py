"""`ReceiverSupervisor`: one shairport-sync child per target, restarted with backoff.

Each child is rendered a fresh config at every spawn (so `default_airplay_volume` is the
target's latest saved level), its stderr is re-logged as `stereo.shairport.<key>` (5.6.3 logs
only to stderr), and its metadata FIFO is read by a `MetadataReader` that outlives the child.
"""

import asyncio
import logging
import os
import signal
from collections import deque
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path

from stereo.clock import Clock
from stereo.config import NetworkConfig, TargetConfig
from stereo.events import ReceiverEvent
from stereo.receivers import shairport_conf
from stereo.receivers.metadata import MetadataReader

log = logging.getLogger("stereo.receivers")

BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 30.0
BACKOFF_RESET_UPTIME_S = 60.0
STDERR_TAIL_LINES = 5


class ReceiverSupervisor:
    def __init__(
        self,
        targets: Sequence[TargetConfig],
        net: NetworkConfig,
        run_dir: Path,
        binary: str,
        emit: Callable[[ReceiverEvent], None],
        get_airplay_db: Callable[[str], float | None],
        clock: Clock,
        *,
        dev: bool = False,
        stop_timeout_s: float = 5.0,
    ) -> None:
        self._targets = list(targets)
        self._net = net
        self._run_dir = run_dir
        self._binary = binary
        self._emit_to = emit
        self._get_airplay_db = get_airplay_db
        self._clock = clock
        self._dev = dev
        self._stop_timeout_s = stop_timeout_s
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._stopping = False
        self._stopped = asyncio.Event()

    async def run(self) -> None:
        """One loop per target. Returns once `stop()` has run; cancelling kills the children."""
        self._run_dir.mkdir(parents=True, exist_ok=True)
        async with asyncio.TaskGroup() as tg:
            for target in self._targets:
                tg.create_task(self._supervise(target), name=f"receiver-{target.key}")

    async def stop(self) -> None:
        """SIGTERM every child, SIGKILL whatever is left after the timeout. The stopping flag is
        set first, so neither the exits nor a final `aend` from the pipe reach the Controller
        (a deliberate stop must not start the amp's standby)."""
        self._stopping = True
        self._stopped.set()
        procs = list(self._procs.values())
        for proc in procs:
            _signal(proc, signal.SIGTERM)
        if not await self._wait_all(procs, self._stop_timeout_s):
            for proc in procs:
                if proc.returncode is None:
                    log.warning("shairport-sync ignored SIGTERM, killing", extra={"pid": proc.pid})
                    _signal(proc, signal.SIGKILL)
            await asyncio.gather(*(p.wait() for p in procs))

    def _emit(self, event: ReceiverEvent) -> None:
        if not self._stopping:
            self._emit_to(event)

    async def _supervise(self, target: TargetConfig) -> None:
        reader = MetadataReader(
            target.key, shairport_conf.pipe_path(self._run_dir, target.key), self._emit, self._clock
        )
        reader.open()
        backoff = BACKOFF_START_S
        try:
            while not self._stopping:
                started = self._clock.monotonic()
                await self._run_child(target)
                if self._stopping:
                    break
                if self._clock.monotonic() - started >= BACKOFF_RESET_UPTIME_S:
                    backoff = BACKOFF_START_S
                await self._sleep_unless_stopped(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX_S)
        finally:
            reader.close()

    async def _run_child(self, target: TargetConfig) -> None:
        """Spawn one child and wait for it to exit."""
        key = target.key
        conf, env = self._write_config(target)
        try:
            proc = await asyncio.create_subprocess_exec(
                self._binary,
                "-c",
                str(conf),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
        except OSError as e:
            log.error(
                "can't start shairport-sync",
                extra={"target": key, "binary": self._binary, "error": str(e)},
            )
            return
        self._procs[key] = proc
        try:
            if self._stopping:  # stop() ran while spawning and didn't see this child
                _signal(proc, signal.SIGTERM)
            log.info("shairport-sync started", extra={"target": key, "pid": proc.pid})
            self._emit(ReceiverEvent(key, "process_started"))
            tail = await self._pump_stderr(proc, logging.getLogger(f"stereo.shairport.{key}"))
            code = await proc.wait()
        finally:
            if proc.returncode is None:  # cancelled: don't leave an orphan playing
                _signal(proc, signal.SIGKILL)
                await proc.wait()
            del self._procs[key]
        if self._stopping:
            return
        log.warning(
            "shairport-sync exited",
            extra={"target": key, "code": code, "stderr_tail": " | ".join(tail)},
        )
        self._emit(ReceiverEvent(key, "process_exited"))

    def _write_config(self, target: TargetConfig) -> tuple[Path, dict[str, str]]:
        conf = shairport_conf.conf_path(self._run_dir, target.key)
        text = shairport_conf.render(
            target, self._net, self._run_dir, self._get_airplay_db(target.key), dev=self._dev
        )
        _write_atomic(conf, text)
        env = dict(os.environ)
        if shairport_conf.uses_audio_path_b(target):
            _write_atomic(shairport_conf.asound_path(self._run_dir), shairport_conf.render_asound())
            env["ALSA_CONFIG_PATH"] = shairport_conf.alsa_config_path(self._run_dir)
        return conf, env

    async def _pump_stderr(
        self, proc: asyncio.subprocess.Process, logger: logging.Logger
    ) -> deque[str]:
        tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        assert proc.stderr is not None
        while True:
            try:
                raw = await proc.stderr.readline()
            except ValueError:  # a line over the stream limit; the rest of it is dropped
                continue
            if not raw:
                return tail
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                tail.append(line)
                logger.info(line)

    async def _sleep_unless_stopped(self, seconds: float) -> None:
        sleep = asyncio.ensure_future(self._clock.sleep(seconds))
        stopped = asyncio.ensure_future(self._stopped.wait())
        try:
            await asyncio.wait([sleep, stopped], return_when=asyncio.FIRST_COMPLETED)
        finally:
            sleep.cancel()
            stopped.cancel()

    async def _wait_all(self, procs: list[asyncio.subprocess.Process], timeout_s: float) -> bool:
        """True if every process exited within `timeout_s` (clock time)."""
        if not procs:
            return True
        exited = asyncio.ensure_future(asyncio.gather(*(p.wait() for p in procs)))
        timeout = asyncio.ensure_future(self._clock.sleep(timeout_s))
        try:
            await asyncio.wait([exited, timeout], return_when=asyncio.FIRST_COMPLETED)
            return exited.done()
        finally:
            timeout.cancel()
            if not exited.done():
                exited.cancel()
                with suppress(asyncio.CancelledError):
                    await exited


def _signal(proc: asyncio.subprocess.Process, sig: int) -> None:
    with suppress(ProcessLookupError):
        proc.send_signal(sig)


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text)
    tmp.replace(path)
