import asyncio
import os
import stat
from pathlib import Path

from fake_shairport import item_bytes

from stereo.clock import FakeClock
from stereo.events import ReceiverEvent
from stereo.receivers.metadata import MetadataReader

from .waits import wait_until

T = "stereo"


def write(path: Path, data: bytes) -> int:
    fd = os.open(path, os.O_WRONLY)
    os.write(fd, data)
    return fd


async def test_events_arrive_in_order_across_writers(tmp_path: Path) -> None:
    path = tmp_path / "stereo.metadata"
    events: list[ReceiverEvent] = []
    reader = MetadataReader(T, path, events.append, FakeClock())
    reader.open()
    try:
        assert stat.S_ISFIFO(path.stat().st_mode)
        first = write(path, item_bytes("abeg") + item_bytes("pvol", b"-10.00,0.00,0.00,0.00"))
        await wait_until(lambda: len(events) == 2)
        os.close(first)  # the child exits: no EOF, since the reader holds a writer reference
        await asyncio.sleep(0.05)
        raw = item_bytes("paus")
        second = write(path, raw[:20])
        await asyncio.sleep(0.02)
        os.write(second, raw[20:] + item_bytes("aend"))
        await wait_until(lambda: len(events) == 4)
        os.close(second)
    finally:
        reader.close()
    assert [e.kind for e in events] == ["active_start", "volume", "pause", "active_end"]
    assert events[1].airplay_db == -10.0


async def test_open_replaces_a_stale_file_and_close_releases(tmp_path: Path) -> None:
    path = tmp_path / "run" / "stereo.metadata"
    path.parent.mkdir()
    path.write_text("left over")
    reader = MetadataReader(T, path, lambda e: None, FakeClock())
    reader.open()
    reader.open()  # idempotent
    assert stat.S_ISFIFO(path.stat().st_mode)
    fds_open = len(os.listdir("/proc/self/fd"))
    reader.close()
    reader.close()
    assert len(os.listdir("/proc/self/fd")) == fds_open - 1


async def test_reopen_keeps_an_existing_fifo(tmp_path: Path) -> None:
    path = tmp_path / "stereo.metadata"
    os.mkfifo(path)
    inode = path.stat().st_ino
    reader = MetadataReader(T, path, lambda e: None, FakeClock())
    reader.open()
    reader.close()
    assert path.stat().st_ino == inode
