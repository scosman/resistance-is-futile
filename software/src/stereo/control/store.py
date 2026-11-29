"""`StateStore`: tracked amp state and policy state, persisted across restarts.

Written atomically to `state.json` (temp file + rename) at most every 0.5 s, and mirrored to a
retained MQTT message so a rebuilt container can seed from it. Schema version 1:

    {"version": 1, "updated": "2026-11-29T21:03:11Z",
     "amp": {"main": {"on": false, "input": "dvd", "level": [-70, -70], "last_level": -70},
             "zone2": {"on": null, "input": null, "level": [-140, 36], "last_level": -76}},
     "targets": {"stereo": {"airplay_db": -12.5}},
     "record_player": {"on": false, "since": null},
     "last_nightly": "2026-11-29"}

The architecture's example stores one `level` number per zone. Here `level` is the believed
range `[lo, hi]` (a range since Phase 3: a failed send leaves a range, which a restart must not
narrow), and `last_level` is the resume level a repair restores (the Record Volume slider
changes it without changing any `airplay_db`, so it can't be derived).
"""

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError

from stereo.amp.model import Level, LevelRange, ZoneId, ZoneState
from stereo.clock import Clock, TimerHandle

log = logging.getLogger("stereo.store")

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class SavedState:
    zones: Mapping[ZoneId, ZoneState]
    """Believed amp state."""
    last_level: Mapping[ZoneId, Level]
    airplay_db: Mapping[str, float] = field(default_factory=dict)
    """Latest receiver volume per target key."""
    record_on: bool = False
    record_since: datetime | None = None
    last_nightly: date | None = None


class StateMirror(Protocol):
    """The retained MQTT copy (`stereo/state`)."""

    def publish(self, payload: str) -> None:
        """Best effort; never raises."""
        ...

    async def retained(self, timeout_s: float) -> str | None:
        """The retained payload, or None if none arrives within `timeout_s`."""
        ...


# --- JSON ----------------------------------------------------------------------------------


def _airplay_db(value: float) -> float:
    if value != -144.0 and not -30.0 <= value <= 0.0:
        raise ValueError("must be -144 or within [-30, 0]")
    return value


class _Json(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class _ZoneJson(_Json):
    on: bool | None
    input: str | None
    level: tuple[int, int]
    last_level: int


class _TargetJson(_Json):
    airplay_db: Annotated[float, AfterValidator(_airplay_db)] | None = None


class _RecordJson(_Json):
    on: bool
    since: datetime | None


class _StateJson(_Json):
    version: Literal[1]
    updated: datetime
    amp: dict[ZoneId, _ZoneJson]
    targets: dict[str, _TargetJson]
    record_player: _RecordJson
    last_nightly: date | None


def to_json(state: SavedState, updated: datetime) -> str:
    stamp = updated.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    since = state.record_since.isoformat() if state.record_since else None
    data = {
        "version": SCHEMA_VERSION,
        "updated": stamp,
        "amp": {
            zone.value: {
                "on": z.on,
                "input": z.input,
                "level": [z.level.lo, z.level.hi],
                "last_level": state.last_level[zone],
            }
            for zone, z in state.zones.items()
        },
        "targets": {key: {"airplay_db": db} for key, db in state.airplay_db.items()},
        "record_player": {"on": state.record_on, "since": since},
        "last_nightly": state.last_nightly.isoformat() if state.last_nightly else None,
    }
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


def from_json(text: str) -> SavedState:
    """Raises ValueError for anything that isn't a valid version 1 state."""
    try:
        data = _StateJson.model_validate_json(text)
        zones = {
            zone: ZoneState(z.on, z.input, LevelRange(*z.level)) for zone, z in data.amp.items()
        }
    except (ValidationError, ValueError) as e:
        raise ValueError(f"invalid state: {e}") from None
    if data.record_player.since is not None and data.record_player.since.tzinfo is None:
        raise ValueError("invalid state: record_player.since has no time zone")
    return SavedState(
        zones=zones,
        last_level={zone: z.last_level for zone, z in data.amp.items()},
        airplay_db={k: t.airplay_db for k, t in data.targets.items() if t.airplay_db is not None},
        record_on=data.record_player.on,
        record_since=data.record_player.since,
        last_nightly=data.last_nightly,
    )


# --- store ---------------------------------------------------------------------------------


class StateStore:
    def __init__(
        self,
        path: Path,
        clock: Clock,
        mirror: StateMirror | None = None,
        *,
        min_interval_s: float = 0.5,
        retained_timeout_s: float = 3.0,
    ) -> None:
        self.path = path
        self._clock = clock
        self._mirror = mirror
        self._min_interval_s = min_interval_s
        self._retained_timeout_s = retained_timeout_s
        self._latest: SavedState | None = None
        self._written: SavedState | None = None
        self._last_write = -float("inf")
        self._timer: TimerHandle | None = None

    async def load(self) -> SavedState | None:
        """The saved state from the file; if there is no file (rebuilt container), from the
        retained MQTT copy; else None (start with everything unknown). A corrupt file is
        renamed to `<name>.bad` and counts as none."""
        try:
            text = self.path.read_text()
        except FileNotFoundError:
            return await self._load_retained()
        except OSError as e:
            log.error("can't read saved state", extra={"path": self.path, "error": str(e)})
            return None
        try:
            state = from_json(text)
        except ValueError as e:
            bad = self.path.with_name(self.path.name + ".bad")
            log.error("saved state corrupt", extra={"path": self.path, "moved_to": bad})
            log.debug("corrupt state detail", extra={"error": str(e)})
            self.path.replace(bad)
            return None
        self._written = self._latest = state
        return state

    async def _load_retained(self) -> SavedState | None:
        if self._mirror is None:
            return None
        text = await self._mirror.retained(self._retained_timeout_s)
        if text is None:
            log.info("no saved state (no file, no retained copy)")
            return None
        try:
            state = from_json(text)
        except ValueError as e:
            log.error("retained state invalid", extra={"error": str(e)})
            return None
        log.info("seeded state from the retained MQTT copy")
        return state

    def save(self, state: SavedState) -> None:
        """Record the latest state; it is written now, or once `min_interval_s` has passed
        since the last write."""
        if state == self._latest:
            return
        self._latest = state
        if self._timer is not None:
            return  # a write is already due and will pick this up
        wait = self._last_write + self._min_interval_s - self._clock.monotonic()
        if wait <= 0:
            self._write()
        else:
            self._timer = self._clock.call_later(wait, self._write)

    def flush(self) -> None:
        self._write()

    def _write(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        state = self._latest
        if state is None or state == self._written:
            return
        self._last_write = self._clock.monotonic()
        text = to_json(state, self._clock.now())
        try:
            write_atomic(self.path, text)
        except OSError as e:
            # Losing persistence isn't a safety problem (the next repair re-anchors), so the
            # service carries on; the next change tries again.
            log.error("can't write state", extra={"path": self.path, "error": str(e)})
            return
        self._written = state
        if self._mirror is not None:
            self._mirror.publish(text)


def write_atomic(path: Path, text: str) -> None:
    """Temp file in the same directory, fsync, rename: a reader sees the old or the new file."""
    tmp = path.with_name(path.name + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tmp.open("w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
