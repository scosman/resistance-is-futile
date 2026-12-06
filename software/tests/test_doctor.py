import errno
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pytest
from irtx.model import CheckStatus, Health, HealthCheck

from stereo import doctor
from stereo.config import Config, validate_config
from stereo.doctor import CheckResult, run_checks

GOOD_ENV = {"MQTT_USERNAME": "stereo", "MQTT_PASSWORD": "pw", "HOMEBRIDGE_TOKEN": "t"}
APLAY = "null\nhw:CARD=HD,DEV=0\n    X-Fi HD, analog\nhw:CARD=HD,DEV=1\nhw:CARD=OUTDOOR,DEV=0\n"
AVAHI = (
    "+;eth0;IPv4;Stereo;_airplay._tcp;local\n"
    '=;eth0;IPv4;Stereo;_airplay._tcp;local;shairport-192-168-1-37-7000.local;192.168.1.37;7000;"x"\n'
    '=;eth0;IPv4;Outdoor\\032Speakers;_airplay._tcp;local;h.local;192.168.1.37;7002;"x"\n'
)


class Runner:
    """Scripted commands: exact argv → (code, output); anything else is 'not installed'."""

    def __init__(self) -> None:
        self.script: dict[str, tuple[int, str]] = {
            "/usr/local/bin/shairport-sync -V": (0, "5.6.3-AirPlay2-smi11-OpenSSL-Avahi-ALSA\n"),
            "nqptp -V": (0, "Version: 1.2.9. Shared Memory Interface Version: smi11.\n"),
            "systemctl is-active --quiet nqptp": (0, ""),
            "systemctl is-active --quiet avahi-daemon": (0, ""),
            "systemctl is-active --quiet stereo": (0, ""),
            "aplay -L": (0, APLAY),
            "avahi-browse -rtp _airplay._tcp": (0, AVAHI),
            "systemctl show --property=ActiveEnterTimestampMonotonic --value nqptp": (0, "100\n"),
            "systemctl show --property=ActiveEnterTimestampMonotonic --value stereo": (0, "200\n"),
        }

    async def __call__(self, args: Sequence[str]) -> tuple[int, str]:
        return self.script.get(" ".join(args), (127, f"{args[0]}: not found"))


def ok_check(problem: str | None = None) -> Any:
    async def check() -> str | None:
        return problem

    return check


@pytest.fixture
def cfg(option1_data: dict[str, Any]) -> Config:
    option1_data["ir"]["transport"] = "esphome"
    return validate_config(option1_data, "option1")


def no_lirc() -> Health:
    raise AssertionError("LIRC checked with another transport")


async def no_serial() -> str | None:
    raise AssertionError("serial port probed with the IR driver")


async def checks(cfg: Config, runner: Runner, env: dict[str, str] = GOOD_ENV, **kw: Any) -> dict:
    network = {
        "check_ir": ok_check(),
        "lirc_health": no_lirc,
        "check_mqtt": ok_check(),
        "check_homebridge": ok_check(),
        "probe_serial": no_serial,
    } | kw
    results = await run_checks(cfg, env, runner=runner, **network)
    return {r.name: r for r in results}


async def test_all_good(cfg: Config) -> None:
    results = await checks(cfg, Runner())
    assert {r.status for r in results.values()} == {"ok"}, results
    assert len(results) == 10
    lines, ok = doctor.report(list(results.values()))
    assert ok and lines[0] == "ok    .env"


async def test_failures_are_reported(cfg: Config) -> None:
    runner = Runner()
    runner.script["nqptp -V"] = (0, "Version: 1.2.4. Shared Memory Interface Version: smi10.\n")
    runner.script["systemctl is-active --quiet avahi-daemon"] = (3, "")
    runner.script["aplay -L"] = (0, "null\nhw:CARD=HD,DEV=0\n")
    runner.script["avahi-browse -rtp _airplay._tcp"] = (0, AVAHI.splitlines()[1])
    runner.script["systemctl show --property=ActiveEnterTimestampMonotonic --value nqptp"] = (
        0,
        "300\n",
    )
    del runner.script["/usr/local/bin/shairport-sync -V"]
    results = await checks(
        cfg, runner, env={"MQTT_USERNAME": "stereo"}, check_mqtt=ok_check("refused")
    )
    detail = {name: (r.status, r.detail) for name, r in results.items()}
    assert detail[".env"] == ("fail", "missing MQTT_PASSWORD, HOMEBRIDGE_TOKEN")
    assert detail["shairport-sync"] == ("fail", "not installed (run install.sh)")
    assert detail["nqptp"][0] == "fail" and "needs 1.2.9, smi11" in detail["nqptp"][1]
    assert detail["services"] == ("fail", "not active: avahi-daemon")
    assert detail["audio outputs"] == ("fail", "not found: hw:CARD=OUTDOOR,DEV=0")
    assert detail["MQTT login"] == ("fail", "refused")
    assert detail["AirPlay advertising"] == ("fail", "not advertised: Outdoor Speakers:7002")
    assert detail["NQPTP start order"][0] == "fail"
    assert detail["ESP32 (send_raw)"] == ("ok", "")
    lines, ok = doctor.report(list(results.values()))
    assert not ok and "FAIL  MQTT login: refused" in lines


async def test_service_checks_skipped_when_stereo_is_not_running(cfg: Config) -> None:
    runner = Runner()
    runner.script["systemctl is-active --quiet stereo"] = (3, "")
    results = await checks(cfg, runner)
    assert results["AirPlay advertising"] == CheckResult(
        "AirPlay advertising", "skip", "stereo.service is not running"
    )
    assert doctor.report(list(results.values()))[1]


def with_transport(cfg: Config, transport: str) -> Config:
    return cfg.model_copy(update={"ir": cfg.ir.model_copy(update={"transport": transport})})


async def test_lirc_transport_reports_irtx_health(cfg: Config) -> None:
    health = Health(
        (
            HealthCheck("device", CheckStatus.OK, "/dev/lirc-mce -> /dev/lirc0"),
            HealthCheck("driver", CheckStatus.WARN, "mceusb module not loaded"),
            HealthCheck("permissions", CheckStatus.FAIL, "no read/write access to /dev/lirc0"),
        )
    )

    async def esp32_unused() -> str | None:
        raise AssertionError("ESP32 checked with the lirc transport")

    results = await checks(
        with_transport(cfg, "lirc"), Runner(), check_ir=esp32_unused, lirc_health=lambda: health
    )
    assert "ESP32 (send_raw)" not in results
    assert [(r.status, r.detail) for name, r in results.items() if name.startswith("LIRC")] == [
        ("ok", "/dev/lirc-mce -> /dev/lirc0"),
        ("warn", "mceusb module not loaded"),
        ("fail", "no read/write access to /dev/lirc0"),
    ]
    lines, ok = doctor.report(list(results.values()))
    assert not ok and "warn  LIRC driver: mceusb module not loaded" in lines


async def test_fake_transport_checks_no_transmitter(cfg: Config) -> None:
    results = await checks(with_transport(cfg, "fake"), Runner(), check_ir=ok_check("unused"))
    assert results["IR transmitter"] == CheckResult(
        "IR transmitter", "skip", 'ir.transport is "fake"'
    )


DEVICE = "/dev/stereo-serial/denon-serial"
ACCESS = f"test -r {DEVICE} -a -w {DEVICE}"


def serial_cfg(data: dict[str, Any], device: str = DEVICE) -> Config:
    data["amp"]["driver"] = "serial"
    data["amp"]["serial"] = {"device": device}
    del data["ir"]
    return validate_config(data, "serial")


def node(major: int = 188, minor: int = 0, mode: int = stat.S_IFCHR | 0o660) -> Any:
    """A `stat` for the device: a node with these numbers and mode."""

    @dataclass
    class StatResult:
        st_mode: int
        st_rdev: int

    def stat_path(path: str) -> StatResult:
        assert path == DEVICE
        return StatResult(mode, os.makedev(major, minor))

    return stat_path


def reply(answer: str | None = "PWON") -> Any:
    async def probe() -> str | None:
        return answer

    return probe


def failing_probe(error: Exception) -> Any:
    async def probe() -> str | None:
        raise error

    return probe


def serial_runner(stereo_active: bool = False, access: int = 0) -> Runner:
    """The access check answers as the user (and, under root, through runuser)."""
    runner = Runner()
    runner.script[ACCESS] = runner.script[f"runuser -u stereo -- {ACCESS}"] = (access, "")
    if not stereo_active:
        runner.script["systemctl is-active --quiet stereo"] = (3, "")
    return runner


async def serial_checks(
    cfg: Config, runner: Runner, probe: Any = None, stat_path: Any = None
) -> dict[str, CheckResult]:
    results = await run_checks(
        cfg,
        GOOD_ENV,
        runner=runner,
        check_ir=ok_check("unused"),
        lirc_health=no_lirc,
        check_mqtt=ok_check(),
        check_homebridge=ok_check(),
        probe_serial=probe or reply(),
        stat_path=stat_path or node(),
    )
    return {r.name: r for r in results}


def serial_detail(results: dict[str, CheckResult]) -> list[tuple[str, str, str]]:
    names = ("IR transmitter", "serial device", "serial access", "serial port", "amp answers PW?")
    return [(n, results[n].status, results[n].detail) for n in names if n in results]


async def test_serial_checks_all_good(option1_data: dict[str, Any]) -> None:
    results = await serial_checks(serial_cfg(option1_data), serial_runner())
    assert serial_detail(results) == [
        ("IR transmitter", "skip", 'amp.driver is "serial"'),
        ("serial device", "ok", f"{DEVICE} (188:0)"),
        ("serial access", "ok", "stereo can read and write"),
        ("serial port", "ok", "opens"),
        ("amp answers PW?", "ok", "PWON"),
    ]
    assert "ESP32 (send_raw)" not in results


async def test_serial_access_is_checked_as_the_service_user_under_root(
    option1_data: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor.os, "geteuid", lambda: 0)
    runner = serial_runner()
    del runner.script[ACCESS]
    results = await serial_checks(serial_cfg(option1_data), runner)
    assert results["serial access"].status == "ok"


@pytest.mark.parametrize(
    ("stat_path", "detail"),
    [
        (None, "missing: set up the host"),
        (node(major=4), "is not a USB serial device"),
        (node(mode=stat.S_IFREG | 0o660), "is not a USB serial device"),
    ],
)
async def test_serial_device_missing_or_not_usb_serial(
    option1_data: dict[str, Any], stat_path: Any, detail: str
) -> None:
    def missing(path: str) -> os.stat_result:
        raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)

    results = await serial_checks(
        serial_cfg(option1_data), serial_runner(), stat_path=stat_path or missing
    )
    assert results["serial device"].status == "fail"
    assert detail in results["serial device"].detail
    assert "serial access" not in results and "serial port" not in results


async def test_serial_access_denied(option1_data: dict[str, Any]) -> None:
    results = await serial_checks(serial_cfg(option1_data), serial_runner(access=1))
    assert results["serial access"].status == "fail"
    assert "dialout" in results["serial access"].detail
    assert "serial port" not in results


async def test_serial_port_skipped_while_the_service_runs(option1_data: dict[str, Any]) -> None:
    probe = failing_probe(AssertionError("the service holds the port"))
    results = await serial_checks(serial_cfg(option1_data), serial_runner(True), probe)
    reason = "stereo.service is running (it holds the port)"
    assert serial_detail(results)[-2:] == [
        ("serial port", "skip", reason),
        ("amp answers PW?", "skip", reason),
    ]


@pytest.mark.parametrize(
    ("error", "detail"),
    [
        (
            OSError(errno.ENXIO, "No such device or address"),
            "[Errno 6] No such device or address (the FTDI adapter is unplugged)",
        ),
        (OSError(errno.EBUSY, "Device or resource busy"), "[Errno 16] Device or resource busy"),
        (RuntimeError(), "RuntimeError"),
    ],
)
async def test_serial_open_error(
    option1_data: dict[str, Any], error: Exception, detail: str
) -> None:
    results = await serial_checks(serial_cfg(option1_data), serial_runner(), failing_probe(error))
    assert results["serial port"] == CheckResult("serial port", "fail", detail)
    assert "amp answers PW?" not in results
    assert not doctor.report(list(results.values()))[1]


async def test_serial_no_reply_warns(option1_data: dict[str, Any]) -> None:
    results = await serial_checks(serial_cfg(option1_data), serial_runner(), reply(None))
    assert results["amp answers PW?"].status == "warn"
    assert "no power" in results["amp answers PW?"].detail
    serial = [results[name] for name, _, _ in serial_detail(results)]
    assert doctor.report(serial)[1]  # a warning doesn't fail the doctor


async def test_serial_fake_device_skipped(option1_data: dict[str, Any]) -> None:
    def no_stat(path: str) -> os.stat_result:
        raise AssertionError("the fake device has no node")

    results = await serial_checks(
        serial_cfg(option1_data, "fake"), serial_runner(), failing_probe(AssertionError()), no_stat
    )
    assert serial_detail(results) == [
        ("IR transmitter", "skip", 'amp.driver is "serial"'),
        ("serial device", "skip", 'amp.serial.device is "fake"'),
    ]


def test_audio_path_b_needs_both_x_fi_outputs(option1_data: dict[str, Any]) -> None:
    option1_data["targets"][0]["output"] = "stereo_both"
    cfg = validate_config(option1_data, "b")
    assert doctor.output_devices(cfg) == [
        "hw:CARD=HD,DEV=1",
        "hw:CARD=HD,DEV=0",
        "hw:CARD=OUTDOOR,DEV=0",
    ]


def test_avahi_parsing_unescapes_names() -> None:
    assert doctor.advertised(AVAHI) == {("Stereo", 7000), ("Outdoor Speakers", 7002)}


async def test_run_command() -> None:
    assert await doctor.run_command(["sh", "-c", "echo hi; exit 3"]) == (3, "hi\n")
    assert (await doctor.run_command(["no-such-program-here"]))[0] == 127
    assert (await doctor.run_command(["sleep", "5"], timeout_s=0.05))[0] == 124


async def test_audio_outputs_run_as_the_service_user_under_root(
    cfg: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor.os, "geteuid", lambda: 0)
    runner = Runner()
    runner.script["runuser -u stereo -- aplay -L"] = runner.script.pop("aplay -L")
    result = await doctor.check_outputs(runner, cfg)
    assert result.status == "ok", result
