"""`OutdoorController`: the outdoor amp's smart plug follows the outdoor receiver's activity.

On at active start, off after the standby delay. Volume is shairport-sync's own software
volume, so it is only logged. The plug's state isn't tracked (Homebridge is the source of
truth): every transition is sent, and a failed call is retried a few times, then again at the
next transition.
"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from stereo.clock import Clock
from stereo.config import TargetConfig
from stereo.control.scheduler import Timers
from stereo.events import ReceiverEvent

log = logging.getLogger("stereo.outdoor")


class PlugError(Exception):
    """The plug couldn't be switched (Homebridge unreachable, bad token, ...)."""


class PlugSwitch(Protocol):
    async def switch(self, accessory_id: str, on: bool) -> None:
        """Raises PlugError on failure."""
        ...


@dataclass
class _Plug:
    accessory: str
    wanted: bool | None = None
    pending: bool = False
    """A transition not yet sent (or being retried)."""


class OutdoorController:
    def __init__(
        self,
        targets: Sequence[TargetConfig],
        plug: PlugSwitch,
        clock: Clock,
        *,
        standby_delay_s: float,
        retries: int = 3,
        backoff_s: float = 1.0,
    ) -> None:
        self._switch = plug
        self._clock = clock
        self._standby_delay_s = standby_delay_s
        self._retries = retries
        self._backoff_s = backoff_s
        self._plugs = {
            t.key: _Plug(t.plug_accessory)
            for t in targets
            if t.kind == "outdoor" and t.plug_accessory is not None
        }
        self._timers = Timers(clock)
        self._wake = asyncio.Event()

    def handles(self, target: str) -> bool:
        return target in self._plugs

    def start(self) -> None:
        """A restart mid-session ends that session (shairport-sync restarts with `stereo`), so a
        plug that was on is switched off after the standby delay unless playback starts."""
        for key in self._plugs:
            self._arm_standby(key)

    def handle(self, event: ReceiverEvent) -> None:
        key = event.target
        if key not in self._plugs:
            raise KeyError(f"{key} is not an outdoor target")
        match event.kind:
            case "active_start" | "resume":
                self._timers.cancel(key)
                self._want(key, True)
            case "pause" | "active_end" | "process_exited":
                self._arm_standby(key)
            case "volume":
                log.debug("outdoor volume", extra={"target": key, "airplay_db": event.airplay_db})
            case "process_started":
                pass

    def _arm_standby(self, key: str) -> None:
        self._timers.start(
            key, self._standby_delay_s, lambda: self._want(key, False), restart=False
        )

    def _want(self, key: str, on: bool) -> None:
        plug = self._plugs[key]
        plug.wanted, plug.pending = on, True
        log.info("outdoor plug", extra={"target": key, "on": on})
        self._wake.set()

    async def run(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            for key, plug in self._plugs.items():
                while plug.pending:
                    plug.pending = False
                    await self._send(key, plug)

    async def _send(self, key: str, plug: _Plug) -> None:
        for attempt in range(self._retries + 1):
            on = plug.wanted
            assert on is not None  # pending is only set together with wanted
            try:
                await self._switch.switch(plug.accessory, on)
                return
            except PlugError as e:
                if attempt == self._retries:
                    log.error(
                        "outdoor plug switch failed; next try at the next transition",
                        extra={"target": key, "on": on, "error": str(e)},
                    )
                    return
                log.warning("outdoor plug switch failed", extra={"target": key, "error": str(e)})
                await self._clock.sleep(self._backoff_s * 2**attempt)
                if plug.pending:
                    return  # a newer transition: the caller's loop sends that one instead
