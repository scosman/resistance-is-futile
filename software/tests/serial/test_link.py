"""`DenonLink` over serialx on a real pty, with the model amp on the master side (Linux)."""

import asyncio
import contextlib
import logging
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
import serialx
from serial_rig import MAIN, on, serial_config, zones

from stereo.amp.amp import AmpCallbacks
from stereo.clock import RealClock
from stereo.serial.amp import SerialAmp
from stereo.serial.fake import FakeDenon, PtyFake, serve_pty
from stereo.serial.link import DenonLink, LinkDown, open_serialx
from stereo.serial.protocol import Power, Volume, parse

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="pty hangup semantics: Linux")

REOPEN_S = 0.05


async def until(predicate: Callable[[], bool], timeout_s: float = 3.0) -> None:
    async with asyncio.timeout(timeout_s):
        while not predicate():
            await asyncio.sleep(0.005)


class Rx:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.states: list[bool] = []


@pytest.fixture
async def pty(tmp_path: Path) -> AsyncIterator[PtyFake]:
    fake = await serve_pty(FakeDenon(RealClock(), settle_s=0.2, power=True), tmp_path / "denon")
    yield fake
    fake.close()


@pytest.fixture
async def link(pty: PtyFake) -> AsyncIterator[tuple[DenonLink, Rx]]:
    rx = Rx()
    link = DenonLink(str(pty.path), RealClock(), reopen_s=REOPEN_S)
    link.subscribe(rx.lines.append, rx.states.append)
    await link.start()
    await until(lambda: link.connected)
    yield link, rx
    await link.stop()


async def test_a_round_trip(pty: PtyFake, link: tuple[DenonLink, Rx]) -> None:
    denon, rx = link
    await denon.send("PW?")
    await until(lambda: rx.lines == ["PWON"])
    assert pty.model.received == ["PW?"]
    assert rx.states == [True]


async def test_lines_split_across_reads(pty: PtyFake, link: tuple[DenonLink, Rx]) -> None:
    _, rx = link
    pty.push(b"PW")
    await asyncio.sleep(0.02)
    pty.push(b"ON\rMV4")
    await asyncio.sleep(0.02)
    pty.push(b"55\r")
    await until(lambda: len(rx.lines) == 2)
    assert [parse(line) for line in rx.lines] == [Power(True), Volume(MAIN, -69)]


async def test_lf_and_nul_tolerated(pty: PtyFake, link: tuple[DenonLink, Rx]) -> None:
    _, rx = link
    pty.push(b"\x00\x00PWON\r\nMV80\r")
    await until(lambda: len(rx.lines) == 2)
    assert [parse(line) for line in rx.lines] == [Power(True), Volume(MAIN, 0)]


async def test_overlong_line_dropped(
    pty: PtyFake, link: tuple[DenonLink, Rx], caplog: pytest.LogCaptureFixture
) -> None:
    _, rx = link
    with caplog.at_level(logging.WARNING, logger="stereo.serial"):
        pty.push(b"X" * 300)
        await asyncio.sleep(0.05)
        pty.push(b"tail of it\rPWON\r")
        await until(lambda: len(rx.lines) == 1)
    assert rx.lines == ["PWON"]
    assert "overlong serial line dropped" in caplog.text


async def test_unplug_reconnects(pty: PtyFake, link: tuple[DenonLink, Rx]) -> None:
    denon, rx = link
    pty.unplug()
    await until(lambda: rx.states == [True, False])
    assert not denon.connected
    with pytest.raises(LinkDown):
        await denon.send("PW?")
    await asyncio.sleep(5 * REOPEN_S)
    assert rx.states == [True, False]  # still gone: retried quietly
    pty.replug()  # a new pty behind the re-pointed symlink
    await until(lambda: rx.states == [True, False, True])
    await denon.send("PW?")
    await until(lambda: rx.lines[-1:] == ["PWON"])


async def test_missing_device_retries_quietly(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    attempts: list[str] = []

    async def counting(device: str) -> tuple[asyncio.StreamReader, object]:
        attempts.append(device)
        return await open_serialx(device)

    rx = Rx()
    link = DenonLink(str(tmp_path / "nothing"), RealClock(), reopen_s=REOPEN_S, open_port=counting)  # type: ignore[arg-type]
    link.subscribe(rx.lines.append, rx.states.append)
    with caplog.at_level(logging.INFO, logger="stereo.serial"):
        await link.start()
        await until(lambda: len(attempts) >= 4)
        await link.stop()
    lines = [r for r in caplog.records if r.getMessage() == "serial port not available"]
    assert len(lines) == 1 and "FileNotFoundError" in lines[0].error  # type: ignore[attr-defined]
    assert rx.states == [] and not link.connected


async def test_a_bug_in_the_port_library_is_retried_too(caplog: pytest.LogCaptureFixture) -> None:
    async def broken(device: str) -> tuple[asyncio.StreamReader, object]:
        raise RuntimeError("library bug")

    link = DenonLink("/dev/null-ish", RealClock(), reopen_s=REOPEN_S, open_port=broken)  # type: ignore[arg-type]
    with caplog.at_level(logging.INFO, logger="stereo.serial"):
        await link.start()
        await asyncio.sleep(4 * REOPEN_S)
        await link.stop()
    errors = [getattr(r, "error", "") for r in caplog.records]
    assert errors == ["RuntimeError: library bug"]  # logged once, retried quietly


async def test_exclusive_open(pty: PtyFake, link: tuple[DenonLink, Rx]) -> None:
    with pytest.raises(OSError):
        _, writer = await serialx.open_serial_connection(str(pty.path), baudrate=9600)
        writer.close()


async def test_stop_is_idempotent_and_sends_fail_after(link: tuple[DenonLink, Rx]) -> None:
    denon, rx = link
    await denon.stop()
    await denon.stop()
    assert rx.states == [True, False]
    with pytest.raises(LinkDown):
        await denon.send("PW?")


async def test_serial_amp_over_a_pty(tmp_path: Path) -> None:
    clock = RealClock()
    model = FakeDenon(clock, settle_s=0.1, power=True, zones=zones((True, "DVD", -50.0)))
    fake = await serve_pty(model, tmp_path / "denon")
    cfg = serial_config(device=str(fake.path), settle_s=0.1, reopen_s=REOPEN_S, z2_collect_ms=50)
    connections: list[bool] = []
    amp = SerialAmp(
        cfg,
        clock,
        AmpCallbacks(lambda s: None, lambda z, s: None, lambda j, o: None, connections.append),
        DenonLink(str(fake.path), clock, reopen_s=REOPEN_S),
    )
    await amp.start()
    task = asyncio.create_task(amp.run())
    try:
        async with asyncio.timeout(5):
            await amp.wait_idle()
        assert model.received == ["PW?", "ZM?", "MV?", "SI?", "MS?", "Z2?"]
        assert amp.state.zones[MAIN].input == "dvd"
        amp.set_desired(MAIN, on("cd", -40.0), playing=True)
        async with asyncio.timeout(5):
            await amp.wait_idle()
        assert model.received[-2:] == ["SICD", "MV40"]
        assert connections == [True]
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await amp.stop()
        fake.close()
