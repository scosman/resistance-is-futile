"""shairport-sync metadata pipe: FIFO reader and item parser → `ReceiverEvent`s.

The 5.6.3 wire format (`metadata/pipe.c`), one item per event:

    <item><type>73736e63</type><code>70766f6c</code><length>21</length>
    <data encoding="base64">
    LTE1LjAwLDAuMDAsMC4wMCwwLjAw</data></item>

with no `<data>` element when the length is 0. The stream is a sequence of fragments, not one
XML document, so each fragment is matched with a regex.
"""

import asyncio
import base64
import binascii
import logging
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from stereo.clock import Clock
from stereo.control.curve import valid_airplay_db
from stereo.events import ReceiverEvent, ReceiverEventKind

log = logging.getLogger("stereo.receivers")

ITEM_END = b"</item>\n"
ITEM_START = b"<item>"
MAX_BUFFER = 64 * 1024
SILENT_WARNING_S = 10.0
"""`too_late` rising this long while active means "playing but silent" (upstream #2345)."""

_ITEM = re.compile(
    rb"<item><type>([0-9a-f]{1,8})</type><code>([0-9a-f]{1,8})</code><length>(\d+)</length>"
    rb'\s*(?:<data encoding="base64">([A-Za-z0-9+/=\s]*)</data>)?\s*$'
)

_EVENTS: dict[str, ReceiverEventKind] = {
    "abeg": "active_start",
    "aend": "active_end",
    "paus": "pause",
    "pres": "resume",
    "prsm": "resume",
}
_FORMAT_CODES = {"odsc": "output format", "sdsc": "source format", "styp": "stream type"}


@dataclass(frozen=True)
class Item:
    type: str
    code: str
    data: bytes


def parse_item(fragment: bytes) -> Item | None:
    """One `<item>…</item>` fragment (without the closing tag), or None if malformed."""
    match = _ITEM.search(fragment)
    if match is None:
        return None
    raw_type, raw_code, length, encoded = match.groups()
    try:
        data = base64.b64decode(re.sub(rb"\s", b"", encoded or b""), validate=True)
    except binascii.Error:
        return None
    if len(data) != int(length):
        return None
    return Item(_fourcc(raw_type), _fourcc(raw_code), data)


def _fourcc(hex_code: bytes) -> str:
    return int(hex_code, 16).to_bytes(4).decode("latin-1")


class MetadataParser:
    """Turns a byte stream, split at any boundary, into events (one target)."""

    def __init__(self, target: str, clock: Clock) -> None:
        self._target = target
        self._clock = clock
        self._buffer = b""
        self._active = False
        self._too_late: int | None = None
        self._late_since: float | None = None
        self._warned_silent = False

    def feed(self, chunk: bytes) -> list[ReceiverEvent]:
        self._buffer += chunk
        *fragments, self._buffer = self._buffer.split(ITEM_END)
        events = [e for f in fragments if (e := self._handle(f)) is not None]
        if len(self._buffer) > MAX_BUFFER:
            log.warning("metadata buffer overflow, dropped", extra={"target": self._target})
            start = self._buffer.find(ITEM_START, 1)
            self._buffer = self._buffer[start:] if start >= 0 else b""
        return events

    def _handle(self, fragment: bytes) -> ReceiverEvent | None:
        item = parse_item(fragment)
        if item is None:
            log.debug("malformed metadata item skipped", extra={"target": self._target})
            return None
        if item.type != "ssnc":
            return None
        if kind := _EVENTS.get(item.code):
            self._track_activity(kind)
            return ReceiverEvent(self._target, kind)
        if item.code == "pvol":
            return self._volume(item.data)
        if item.code in _FORMAT_CODES:
            log.info(
                _FORMAT_CODES[item.code],
                extra={"target": self._target, "value": _text(item.data)},
            )
        elif item.code == "arst":
            self._stats(item.data)
        return None

    def _volume(self, data: bytes) -> ReceiverEvent | None:
        try:
            db = float(_text(data).split(",", 1)[0])
        except ValueError:
            db = None
        if not valid_airplay_db(db):
            log.debug("bad pvol dropped", extra={"target": self._target, "data": _text(data)})
            return None
        return ReceiverEvent(self._target, "volume", airplay_db=db)

    def _track_activity(self, kind: ReceiverEventKind) -> None:
        if kind == "active_start":
            self._active = True
        elif kind == "active_end":
            self._active = False
            self._too_late = None
            self._stop_late()

    def _stats(self, data: bytes) -> None:
        """`arst`: cumulative "missing/too_late/retries", about once a second while playing."""
        text = _text(data)
        log.debug("stream stats", extra={"target": self._target, "arst": text})
        try:
            too_late = int(text.split("/")[1])
        except IndexError, ValueError:
            return
        rising = self._too_late is not None and too_late > self._too_late
        self._too_late = too_late
        if not (rising and self._active):
            self._stop_late()
            return
        now = self._clock.monotonic()
        if self._late_since is None:
            self._late_since = now
        elif now - self._late_since >= SILENT_WARNING_S and not self._warned_silent:
            self._warned_silent = True
            log.warning(
                "playing but silent: packets keep arriving too late",
                extra={"target": self._target, "too_late": too_late},
            )

    def _stop_late(self) -> None:
        self._late_since = None
        self._warned_silent = False


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


class MetadataReader:
    """Reads one target's FIFO on the event loop.

    Opened before the child is spawned and kept open across its restarts: `O_RDWR` holds a
    writer reference, so the reader never sees EOF when the child exits, and shairport-sync
    never finds "no reader" (which would make it drop items).
    """

    def __init__(
        self,
        target: str,
        path: Path,
        emit: Callable[[ReceiverEvent], None],
        clock: Clock,
    ) -> None:
        self._path = path
        self._emit = emit
        self._parser = MetadataParser(target, clock)
        self._fd: int | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def open(self) -> None:
        if self._fd is not None:
            return
        self._ensure_fifo()
        self._fd = os.open(self._path, os.O_RDWR | os.O_NONBLOCK)
        self._loop = asyncio.get_running_loop()
        self._loop.add_reader(self._fd, self._on_readable)

    def close(self) -> None:
        if self._fd is None:
            return
        if self._loop is not None:
            self._loop.remove_reader(self._fd)
        os.close(self._fd)
        self._fd = None

    def _ensure_fifo(self) -> None:
        try:
            if stat.S_ISFIFO(self._path.stat().st_mode):
                return
            self._path.unlink()  # a stale non-FIFO (e.g. a file left by a manual run)
        except FileNotFoundError:
            pass
        self._path.parent.mkdir(parents=True, exist_ok=True)
        os.mkfifo(self._path, 0o600)

    def _on_readable(self) -> None:
        assert self._fd is not None
        while True:
            try:
                chunk = os.read(self._fd, 65536)
            except BlockingIOError:
                return
            if not chunk:
                return
            for event in self._parser.feed(chunk):
                self._emit(event)
