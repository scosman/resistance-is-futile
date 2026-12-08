"""Supervisor against real child processes (`tests/fake_shairport.py`), backoff in virtual time."""

import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from stereo.clock import FakeClock
from stereo.config import Config, TargetConfig, validate_config
from stereo.events import ReceiverEvent
from stereo.receivers.supervisor import ReceiverSupervisor

from .waits import wait_until

FAKE = Path(__file__).parent.parent / "fake_shairport.py"


class SupervisorRig:
    def __init__(self, cfg: Config, targets: Sequence[TargetConfig], tmp: Path, binary: str):
        self.run_dir = tmp / "run"
        self.clock = FakeClock()
        self.events: list[ReceiverEvent] = []
        self.airplay_db: dict[str, float] = {}
        self.supervisor = ReceiverSupervisor(
            targets,
            cfg.network,
            self.run_dir,
            binary,
            self.events.append,
            self.airplay_db.get,
            self.clock,
        )
        self.task: asyncio.Task[None] | None = None

    def script(self, key: str, text: str) -> None:
        self.run_dir.mkdir(exist_ok=True)
        (self.run_dir / f"{key}.script").write_text(text)

    def touch(self, name: str) -> None:
        (self.run_dir / name).touch()

    def kinds(self, key: str | None = None) -> list[str]:
        return [e.kind for e in self.events if key is None or e.target == key]

    def count(self, kind: str) -> int:
        return self.kinds().count(kind)

    def pid(self, key: str) -> int:
        return int((self.run_dir / f"{key}.pid").read_text())

    def conf(self, key: str) -> str:
        return (self.run_dir / f"{key}.conf").read_text()

    def start(self) -> None:
        self.task = asyncio.create_task(self.supervisor.run())

    async def until(self, predicate: Callable[[], bool]) -> None:
        await wait_until(lambda: predicate() or bool(self.task and self.task.done()))
        if self.task and self.task.done():
            self.task.result()  # surface a crash
        assert predicate()

    async def backoff_pending(self) -> None:
        await self.until(lambda: self.clock.pending > 0)

    async def no_spawn_for_a_moment(self, started: int) -> None:
        await asyncio.sleep(0.2)
        assert self.count("process_started") == started

    async def stop(self) -> None:
        await self.supervisor.stop()
        assert self.task is not None
        async with asyncio.timeout(5):
            await self.task


@pytest.fixture
def option1(option1_data: dict[str, Any]) -> Config:
    return validate_config(option1_data, "option1")


@pytest.fixture
def all_denon(all_denon_data: dict[str, Any]) -> Config:
    return validate_config(all_denon_data, "all_denon")


@pytest.fixture
def binary(tmp_path: Path) -> str:
    wrapper = tmp_path / "shairport-sync"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    wrapper.chmod(0o755)
    return str(wrapper)


@pytest.fixture
async def rig(option1: Config, tmp_path: Path, binary: str) -> AsyncIterator[SupervisorRig]:
    r = SupervisorRig(option1, [option1.target("stereo")], tmp_path, binary)
    yield r
    if r.task is not None and not r.task.done():
        r.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await r.task


async def test_items_become_events(rig: SupervisorRig) -> None:
    rig.script("stereo", "item abeg\nitem pvol -10.00,0.00,0.00,0.00\nitem paus\nhold\n")
    rig.start()
    await rig.until(lambda: len(rig.events) == 4)
    assert rig.events == [
        ReceiverEvent("stereo", "process_started"),
        ReceiverEvent("stereo", "active_start"),
        ReceiverEvent("stereo", "volume", airplay_db=-10.0),
        ReceiverEvent("stereo", "pause"),
    ]
    await rig.stop()
    assert len(rig.events) == 4


async def test_config_rendered_with_latest_saved_volume(rig: SupervisorRig) -> None:
    rig.airplay_db["stereo"] = -12.5
    rig.script("stereo", "exit 1\n---\nhold\n")
    rig.start()
    await rig.until(lambda: rig.count("process_exited") == 1)
    assert "default_airplay_volume = -12.50;" in rig.conf("stereo")
    rig.airplay_db["stereo"] = -5.0
    await rig.backoff_pending()
    await rig.clock.advance(1)
    await rig.until(lambda: rig.count("process_started") == 2)
    assert "default_airplay_volume = -5.00;" in rig.conf("stereo")
    await rig.stop()


async def test_crash_restarts_with_backoff(rig: SupervisorRig) -> None:
    rig.script("stereo", "exit 3\n")
    rig.start()
    for started, backoff in [(1, 1.0), (2, 2.0), (3, 4.0)]:
        await rig.until(lambda n=started: rig.count("process_exited") == n)
        assert rig.count("process_started") == started
        await rig.backoff_pending()
        await rig.clock.advance(backoff - 0.1)
        await rig.no_spawn_for_a_moment(started)
        await rig.clock.advance(0.1)
        await rig.until(lambda n=started: rig.count("process_started") == n + 1)
    assert rig.kinds()[:6] == ["process_started", "process_exited"] * 3
    await rig.stop()


async def test_backoff_resets_after_a_minute_up(rig: SupervisorRig) -> None:
    rig.script("stereo", "exit 1\n---\nexit 1\n---\nwait go\nexit 1\n---\nhold\n")
    rig.start()
    for n, backoff in [(1, 1.0), (2, 2.0)]:
        await rig.until(lambda n=n: rig.count("process_exited") == n)
        await rig.backoff_pending()
        await rig.clock.advance(backoff)
    await rig.until(lambda: rig.count("process_started") == 3)
    await rig.clock.advance(61)
    rig.touch("go")
    await rig.until(lambda: rig.count("process_exited") == 3)
    await rig.backoff_pending()
    await rig.clock.advance(1)  # not 4 s: it had been up for over a minute
    await rig.until(lambda: rig.count("process_started") == 4)
    await rig.stop()


async def test_stderr_relogged_and_exit_logged(
    rig: SupervisorRig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    rig.script("stereo", "stderr warning: hello world\nstderr second line\nexit 2\n---\nhold\n")
    rig.start()
    await rig.until(lambda: rig.count("process_exited") == 1)
    child = [(r.name, r.getMessage()) for r in caplog.records if r.name.startswith("stereo.sh")]
    assert child == [
        ("stereo.shairport.stereo", "warning: hello world"),
        ("stereo.shairport.stereo", "second line"),
    ]
    (exited,) = [r for r in caplog.records if r.getMessage() == "shairport-sync exited"]
    assert exited.levelno == logging.WARNING
    assert exited.__dict__["code"] == 2
    assert exited.__dict__["stderr_tail"] == "warning: hello world | second line"
    await rig.stop()


async def test_stop_emits_nothing_and_kills_a_stubborn_child(rig: SupervisorRig) -> None:
    rig.script("stereo", "ignore_term\nitem abeg\nwait go\nitem aend\nhold\n")
    rig.start()
    await rig.until(lambda: rig.kinds() == ["process_started", "active_start"])
    pid = rig.pid("stereo")
    stopping = asyncio.create_task(rig.supervisor.stop())
    await rig.backoff_pending()  # the SIGTERM grace period
    rig.touch("go")  # the child writes `aend` after the stop flag
    await asyncio.sleep(0.3)
    assert not stopping.done()
    await rig.clock.advance(5)
    async with asyncio.timeout(5):
        await stopping
        await rig.task  # type: ignore[misc]
    assert rig.kinds() == ["process_started", "active_start"]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_stop_during_backoff_returns_at_once(rig: SupervisorRig) -> None:
    rig.script("stereo", "exit 1\n")
    rig.start()
    await rig.until(lambda: rig.count("process_exited") == 1)
    await rig.backoff_pending()
    await rig.stop()
    assert rig.count("process_started") == 1


async def test_cancel_kills_children(rig: SupervisorRig) -> None:
    rig.script("stereo", "hold\n")
    rig.start()
    await rig.until(lambda: rig.count("process_started") == 1)
    await wait_until(lambda: (rig.run_dir / "stereo.pid").exists())
    pid = rig.pid("stereo")
    assert rig.task is not None
    rig.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await rig.task
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_missing_binary_is_logged_and_retried(
    option1: Config, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig = SupervisorRig(option1, [option1.target("stereo")], tmp_path, str(tmp_path / "nope"))
    rig.start()

    def errors() -> int:
        return sum(r.getMessage() == "can't start shairport-sync" for r in caplog.records)

    await rig.until(lambda: errors() == 1)
    await rig.backoff_pending()
    await rig.clock.advance(1)
    await rig.until(lambda: errors() == 2)
    assert rig.events == []
    await rig.stop()


async def test_audio_path_b_child_gets_alsa_config(
    all_denon_data: dict[str, Any], tmp_path: Path, binary: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    all_denon_data["targets"][0]["output"] = "stereo_both"
    cfg = validate_config(all_denon_data, "all_denon path B")
    rig = SupervisorRig(cfg, cfg.targets, tmp_path, binary)
    rig.script("stereo", "env ALSA_CONFIG_PATH\nhold\n")
    rig.script("outdoor", "env ALSA_CONFIG_PATH\nhold\n")
    rig.start()

    def env_lines() -> dict[str, str]:
        return {
            r.name: r.getMessage() for r in caplog.records if r.name.startswith("stereo.shairport")
        }

    await rig.until(lambda: len(env_lines()) == 2)
    asound = rig.run_dir / "asound.conf"
    assert env_lines() == {
        "stereo.shairport.stereo": f"ALSA_CONFIG_PATH=/usr/share/alsa/alsa.conf:{asound}",
        "stereo.shairport.outdoor": f"ALSA_CONFIG_PATH={os.environ.get('ALSA_CONFIG_PATH', '')}",
    }
    assert "pcm.stereo_both" in asound.read_text()
    await rig.stop()


async def test_two_targets_side_by_side(all_denon: Config, tmp_path: Path, binary: str) -> None:
    rig = SupervisorRig(all_denon, all_denon.targets, tmp_path, binary)
    rig.script("stereo", "item abeg\nhold\n")
    rig.script("outdoor", "exit 1\n---\nitem pvol -3.00,-13.00,-60.00,-10.00\nhold\n")
    rig.start()
    await rig.until(lambda: "active_start" in rig.kinds("stereo"))
    await rig.until(lambda: "process_exited" in rig.kinds("outdoor"))
    await rig.backoff_pending()
    await rig.clock.advance(1)
    await rig.until(lambda: "volume" in rig.kinds("outdoor"))
    assert rig.kinds("stereo") == ["process_started", "active_start"]
    assert rig.kinds("outdoor") == [
        "process_started",
        "process_exited",
        "process_started",
        "volume",
    ]
    await rig.stop()
