"""`stereo doctor`: checks the container has what the service needs (architecture, Install and
operations). Every external check is injected, so the logic is tested without the system.
"""

import asyncio
import os
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from irtx.model import CheckStatus, Health

from stereo.config import AUDIO_PATH_B_OUTPUT, Config
from stereo.receivers.shairport_conf import AUDIO_PATH_B_SLAVES

SHAIRPORT_VERSION = "5.6.3"
NQPTP_VERSION = "1.2.9"
SMI = "smi11"
"""NQPTP shared-memory interface; a mismatch makes shairport-sync exit at startup."""
REQUIRED_ENV = ("MQTT_USERNAME", "MQTT_PASSWORD", "HOMEBRIDGE_TOKEN")
SERVICE_USER = "stereo"
"""Owner of stereo.service. Container root can't open /dev/snd (its host owner is unmapped),
so the audio check runs as this user, who is in the audio group."""

type Status = Literal["ok", "warn", "fail", "skip"]
type Runner = Callable[[Sequence[str]], Awaitable[tuple[int, str]]]
"""Runs a command; (exit code, stdout + stderr). 127 if the program is missing."""
type Check = Callable[[], Awaitable[str | None]]
"""A network check: None if fine, else the problem."""
type LircHealth = Callable[[], Health]
"""irtx's LIRC device checks (blocking: run in a thread)."""


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: Status
    detail: str = ""


async def run_command(args: Sequence[str], timeout_s: float = 10.0) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except FileNotFoundError:
        return 127, f"{args[0]}: not found"
    try:
        async with asyncio.timeout(timeout_s):
            out, _ = await proc.communicate()
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, f"{args[0]}: timed out"
    assert proc.returncode is not None
    return proc.returncode, out.decode(errors="replace")


async def run_checks(
    cfg: Config,
    env: Mapping[str, str],
    *,
    runner: Runner = run_command,
    check_ir: Check,
    lirc_health: LircHealth,
    check_mqtt: Check,
    check_homebridge: Check,
) -> list[CheckResult]:
    """`check_ir` is the ESP32 connection, used with `ir.transport = "esphome"`; `lirc_health`
    with `"lirc"`."""
    results = [
        check_env(env),
        await check_version(
            runner,
            "shairport-sync",
            [cfg.receivers.binary, "-V"],
            (SHAIRPORT_VERSION, "AirPlay2", SMI),
        ),
        await check_version(runner, "nqptp", ["nqptp", "-V"], (NQPTP_VERSION, SMI)),
        await check_units(runner, ["nqptp", "avahi-daemon"]),
        await check_outputs(runner, cfg),
        *await check_ir_transport(cfg, check_ir, lirc_health),
        await _network("MQTT login", check_mqtt),
        await _network("Homebridge REST", check_homebridge),
    ]
    running = await unit_active(runner, "stereo")
    if running:
        results += [await check_advertising(runner, cfg), await check_nqptp_order(runner)]
    else:
        reason = "stereo.service is not running"
        results += [
            CheckResult("AirPlay advertising", "skip", reason),
            CheckResult("NQPTP start order", "skip", reason),
        ]
    return results


def check_env(env: Mapping[str, str]) -> CheckResult:
    missing = [key for key in REQUIRED_ENV if not env.get(key)]
    if missing:
        return CheckResult(".env", "fail", f"missing {', '.join(missing)}")
    return CheckResult(".env", "ok")


async def check_version(
    runner: Runner, name: str, args: Sequence[str], needed: Sequence[str]
) -> CheckResult:
    code, out = await runner(args)
    if code == 127:
        return CheckResult(name, "fail", "not installed (run install.sh)")
    missing = [word for word in needed if word not in out]
    first_line = out.strip().splitlines()[0] if out.strip() else ""
    if missing:
        return CheckResult(name, "fail", f"needs {', '.join(missing)}; got {first_line!r}")
    return CheckResult(name, "ok", first_line)


async def unit_active(runner: Runner, unit: str) -> bool:
    code, _ = await runner(["systemctl", "is-active", "--quiet", unit])
    return code == 0


async def check_units(runner: Runner, units: Sequence[str]) -> CheckResult:
    down = [unit for unit in units if not await unit_active(runner, unit)]
    if down:
        return CheckResult("services", "fail", f"not active: {', '.join(down)}")
    return CheckResult("services", "ok", ", ".join(units))


def output_devices(cfg: Config) -> list[str]:
    devices: list[str] = []
    for t in cfg.targets:
        wanted = AUDIO_PATH_B_SLAVES if t.output == AUDIO_PATH_B_OUTPUT else (t.output,)
        devices += [d for d in wanted if d not in devices]
    return devices


async def check_outputs(runner: Runner, cfg: Config) -> CheckResult:
    args = ["aplay", "-L"]
    if os.geteuid() == 0:
        args = ["runuser", "-u", SERVICE_USER, "--", *args]
    code, out = await runner(args)
    if code != 0:
        return CheckResult("audio outputs", "fail", f"aplay -L failed: {out.strip()[:80]}")
    listed = {line.strip() for line in out.splitlines()}
    missing = [d for d in output_devices(cfg) if d not in listed]
    if missing:
        return CheckResult("audio outputs", "fail", f"not found: {', '.join(missing)}")
    return CheckResult("audio outputs", "ok", ", ".join(output_devices(cfg)))


def _avahi_unescape(text: str) -> str:
    return re.sub(r"\\(\d{3})", lambda m: chr(int(m[1])), text)


def advertised(avahi_output: str) -> set[tuple[str, int]]:
    """(service name, port) for each resolved line of `avahi-browse -rtp` output."""
    found = set()
    for line in avahi_output.splitlines():
        fields = line.split(";")
        if fields[0] == "=" and len(fields) >= 9 and fields[8].isdigit():
            found.add((_avahi_unescape(fields[3]), int(fields[8])))
    return found


async def check_advertising(runner: Runner, cfg: Config) -> CheckResult:
    code, out = await runner(["avahi-browse", "-rtp", "_airplay._tcp"])
    if code != 0:
        return CheckResult("AirPlay advertising", "fail", f"avahi-browse failed: {out[:80]}")
    found = advertised(out)
    missing = [f"{t.name}:{t.port}" for t in cfg.targets if (t.name, t.port) not in found]
    if missing:
        return CheckResult("AirPlay advertising", "fail", f"not advertised: {', '.join(missing)}")
    return CheckResult("AirPlay advertising", "ok", f"{len(cfg.targets)} targets")


async def check_nqptp_order(runner: Runner) -> CheckResult:
    """shairport-sync keeps NQPTP's old shared memory if NQPTP restarts under it."""
    started = {}
    for unit in ("nqptp", "stereo"):
        code, out = await runner(
            ["systemctl", "show", "--property=ActiveEnterTimestampMonotonic", "--value", unit]
        )
        if code != 0 or not out.strip().isdigit():
            return CheckResult("NQPTP start order", "fail", f"can't read {unit} start time")
        started[unit] = int(out.strip())
    if started["nqptp"] > started["stereo"]:
        return CheckResult(
            "NQPTP start order", "fail", "nqptp restarted after stereo: systemctl restart stereo"
        )
    return CheckResult("NQPTP start order", "ok")


async def check_ir_transport(
    cfg: Config, esphome: Check, lirc_health: LircHealth
) -> list[CheckResult]:
    if cfg.ir is None or cfg.amp.driver == "serial":
        # The serial checks come with the serial tools; the IR transmitter isn't used.
        return [CheckResult("IR transmitter", "skip", 'amp.driver is "serial"')]
    match cfg.ir.transport:
        case "esphome":
            return [await _network("ESP32 (send_raw)", esphome)]
        case "lirc":
            return lirc_results(await asyncio.to_thread(lirc_health))
        case "fake":
            return [CheckResult("IR transmitter", "skip", 'ir.transport is "fake"')]


_LIRC_STATUS: dict[CheckStatus, Status] = {
    CheckStatus.OK: "ok",
    CheckStatus.WARN: "warn",
    CheckStatus.FAIL: "fail",
}


def lirc_results(health: Health) -> list[CheckResult]:
    return [CheckResult(f"LIRC {c.name}", _LIRC_STATUS[c.status], c.detail) for c in health.checks]


async def _network(name: str, check: Check) -> CheckResult:
    problem = await check()
    return CheckResult(name, "ok") if problem is None else CheckResult(name, "fail", problem)


def report(results: Sequence[CheckResult]) -> tuple[list[str], bool]:
    """(lines, all fine)."""
    marks = {"ok": "ok  ", "warn": "warn", "fail": "FAIL", "skip": "skip"}
    lines = [
        f"{marks[r.status]}  {r.name}" + (f": {r.detail}" if r.detail else "") for r in results
    ]
    return lines, all(r.status != "fail" for r in results)
