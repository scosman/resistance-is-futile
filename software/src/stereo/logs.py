"""Logging setup: plain lines for the journal, timestamps and colour for `--dev`.

Structured fields go in `extra` and are appended as `key=value`:
`log.info("press sequence", extra={"zone": "main", "count": 4})`
→ `INFO stereo.amp press sequence zone=main count=4`.
"""

import logging
import sys
from datetime import datetime
from typing import TextIO

_STANDARD_ATTRS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}

_COLOURS = {
    logging.DEBUG: "\033[2m",
    logging.INFO: "\033[32m",
    logging.WARNING: "\033[33m",
    logging.ERROR: "\033[31m",
    logging.CRITICAL: "\033[1;31m",
}
_RESET = "\033[0m"


class LineFormatter(logging.Formatter):
    def __init__(self, *, timestamps: bool, colour: bool) -> None:
        super().__init__()
        self.timestamps = timestamps
        self.colour = colour

    def format(self, record: logging.LogRecord) -> str:
        level = record.levelname
        if self.colour:
            level = f"{_COLOURS.get(record.levelno, '')}{level}{_RESET}"
        parts = [level, record.name, record.getMessage()]
        if self.timestamps:
            stamp = datetime.fromtimestamp(record.created).strftime("%H:%M:%S.%f")[:-3]
            parts.insert(0, stamp)
        parts += [f"{key}={_format_value(value)}" for key, value in _fields(record)]
        line = " ".join(parts)
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        if record.stack_info:
            line += "\n" + self.formatStack(record.stack_info)
        return line


def _fields(record: logging.LogRecord) -> list[tuple[str, object]]:
    return [(k, v) for k, v in vars(record).items() if k not in _STANDARD_ATTRS]


def _format_value(value: object) -> str:
    text = str(value)
    if not text or any(c.isspace() or c in '"=' for c in text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


class _StereoHandler(logging.StreamHandler[TextIO]):
    """Marker type so `setup_logging` can replace its own handler and nothing else."""


def setup_logging(dev: bool, stream: TextIO | None = None) -> None:
    """Journal mode: `LEVEL logger message k=v` to stdout (journald adds timestamps), INFO.
    Dev mode: adds timestamps, colours the level on a TTY, and logs `stereo.*` at DEBUG."""
    out = stream if stream is not None else sys.stdout
    handler = _StereoHandler(out)
    handler.setFormatter(LineFormatter(timestamps=dev, colour=dev and _is_tty(out)))
    root = logging.getLogger()
    for existing in [h for h in root.handlers if isinstance(h, _StereoHandler)]:
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("stereo").setLevel(logging.DEBUG if dev else logging.NOTSET)


def _is_tty(stream: TextIO) -> bool:
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())
