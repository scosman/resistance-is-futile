import io
import logging
from collections.abc import Iterator

import pytest

from stereo.logs import setup_logging


class _TtyStream(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    stereo_level = logging.getLogger("stereo").level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    logging.getLogger("stereo").setLevel(stereo_level)


def test_journal_line_has_level_logger_message_and_fields() -> None:
    out = io.StringIO()
    setup_logging(dev=False, stream=out)
    logging.getLogger("stereo.amp").info(
        "press sequence", extra={"zone": "main", "count": 4, "note": 'a "b"', "empty": ""}
    )
    assert out.getvalue() == (
        'INFO stereo.amp press sequence zone=main count=4 note="a \\"b\\"" empty=""\n'
    )


def test_journal_mode_hides_debug() -> None:
    out = io.StringIO()
    setup_logging(dev=False, stream=out)
    logging.getLogger("stereo.x").debug("hidden")
    assert out.getvalue() == ""


def test_dev_mode_adds_timestamp_and_debug() -> None:
    out = io.StringIO()
    setup_logging(dev=True, stream=out)
    logging.getLogger("stereo.x").debug("shown")
    logging.getLogger("other").debug("third-party debug stays hidden")
    line = out.getvalue()
    assert line.count("\n") == 1
    stamp, rest = line.split(" ", 1)
    assert len(stamp) == len("12:34:56.789") and stamp[2] == ":" and stamp[8] == "."
    assert rest == "DEBUG stereo.x shown\n"


def test_dev_mode_colours_only_on_tty() -> None:
    tty = _TtyStream()
    setup_logging(dev=True, stream=tty)
    logging.getLogger("stereo").warning("hi")
    assert "\033[33mWARNING\033[0m" in tty.getvalue()

    plain_tty = _TtyStream()
    setup_logging(dev=False, stream=plain_tty)
    logging.getLogger("stereo").warning("hi")
    assert "\033[" not in plain_tty.getvalue()


def test_exception_traceback_appended() -> None:
    out = io.StringIO()
    setup_logging(dev=False, stream=out)
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logging.getLogger("stereo").exception("failed")
    first, *rest = out.getvalue().splitlines()
    assert first == "ERROR stereo failed"
    assert "Traceback" in rest[0] and rest[-1] == "RuntimeError: boom"


def test_stack_info_appended() -> None:
    out = io.StringIO()
    setup_logging(dev=False, stream=out)
    logging.getLogger("stereo").info("where", stack_info=True)
    assert out.getvalue().startswith("INFO stereo where\nStack (most recent call last):")


def test_setup_twice_keeps_one_handler() -> None:
    first, second = io.StringIO(), io.StringIO()
    setup_logging(dev=False, stream=first)
    setup_logging(dev=False, stream=second)
    logging.getLogger("stereo").info("once")
    assert first.getvalue() == ""
    assert second.getvalue() == "INFO stereo once\n"
