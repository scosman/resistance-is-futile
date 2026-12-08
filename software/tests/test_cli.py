import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from stereo import cli
from stereo.amp.model import ZoneId
from stereo.clock import RealClock
from stereo.config import SOFTWARE_ROOT, validate_config
from stereo.control.store import from_json
from stereo.doctor import CheckResult
from stereo.ir.fake import FakeAmpConfig, FakeDenonAmp, FakeIrTransport

ALL_DENON = str(SOFTWARE_ROOT / "config" / "all_denon.toml")
COMMON = str(SOFTWARE_ROOT / "config" / "common.toml")
POWER_ON_PRONTO = (
    "0000 006D 0000 0020 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 0046 000A "
    "001E 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0046 000A 001E 000A 001E "
    "000A 0679 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 001E 000A 0046 000A "
    "0046 000A 0046 000A 0046 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0679"
)
runner = CliRunner()


@pytest.fixture(autouse=True)
def service(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    """Whether `stereo.service` looks active, without systemctl; no .env from the checkout."""
    state = {"active": False}

    async def unit_active(run: object, unit: str) -> bool:
        return state["active"]

    monkeypatch.setattr(cli, "unit_active", unit_active)
    monkeypatch.setattr(cli, "ENV_FILE", Path("/nonexistent/.env"))
    return state


def test_decode_pronto_and_file(tmp_path: Path) -> None:
    result = runner.invoke(cli.app, ["ir", "decode", POWER_ON_PRONTO])
    assert result.exit_code == 0
    assert result.output == "02-225  POWER_ON  at 0.0 ms\n"
    bad = tmp_path / "capture.txt"
    bad.write_text("1 -2 3")
    result = runner.invoke(cli.app, ["ir", "decode", str(bad)])
    assert result.exit_code == 1 and "no Denon presses" in result.output


def test_send_with_the_fake_transport() -> None:
    result = runner.invoke(
        cli.app, ["ir", "send", "main_on", "--transport", "fake", "--config", ALL_DENON]
    )
    assert result.exit_code == 0, result.output
    assert "fake amp main: on" in result.output
    assert "sent MAIN_ON (02-121) x 1" in result.output


def test_send_refuses_while_the_service_runs(service: dict[str, bool]) -> None:
    service["active"] = True
    result = runner.invoke(cli.app, ["ir", "send", "MAIN_ON", "--transport", "fake"])
    assert result.exit_code == 1
    assert "stereo.service is active" in result.output


def test_send_unknown_command() -> None:
    result = runner.invoke(cli.app, ["ir", "send", "LOUDER", "--config", ALL_DENON])
    assert result.exit_code == 1 and "unknown command 'LOUDER'" in result.output


def test_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATE_DIRECTORY", str(tmp_path))
    assert runner.invoke(cli.app, ["status"]).exit_code == 1  # nothing saved yet
    (tmp_path / "state.json").write_text(
        json.dumps(
            {
                "version": 1,
                "updated": "2026-11-29T21:03:11Z",
                "amp": {
                    "main": {"on": True, "input": "cd", "level": [-75, -75], "last_level": -75},
                    "zone2": {"on": None, "input": None, "level": [-140, 36], "last_level": -98},
                },
                "targets": {"stereo": {"airplay_db": -15.0}},
                "record_player": {"on": False, "since": None},
                "last_nightly": None,
            }
        )
    )
    result = runner.invoke(cli.app, ["status"])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        "stereo.service: not active",
        "main: on, input cd, -37.5 dB (resume -37.5 dB)",
        "zone2: unknown, input unknown, between -70.0 and 18.0 dB (resume -49.0 dB)",
        "target stereo: AirPlay volume -15.00 dB",
        "record player: off",
        "last nightly reset: never",
    ]


def test_ir_tools_need_an_ir_section(
    option1_data: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    option1_data["amp"]["driver"] = "serial"
    del option1_data["ir"]
    cfg = validate_config(option1_data, "serial")
    monkeypatch.setattr(cli, "load_config", lambda path: cfg)
    for args in (
        ["ir", "send", "MAIN_ON"],
        ["ir", "test-settle"],
        ["ir", "test-volume", "--gap-ms", "300"],
    ):
        result = runner.invoke(cli.app, args)
        assert result.exit_code == 2, result.output
        assert "need an [ir] section" in result.output


def test_invalid_config_exits_2(tmp_path: Path) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text('include = "nothing.toml"\n')
    result = runner.invoke(cli.app, ["run", "--config", str(bad)])
    assert result.exit_code == 2
    assert "can't read" in result.output


def test_force_runs_while_the_service_runs_and_reminds_to_fix(service: dict[str, bool]) -> None:
    service["active"] = True
    args = ["ir", "send", "MAIN_ON", "--transport", "fake", "--force", "--config", ALL_DENON]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert 'press "Fix stereo volume"' in result.output


def test_doctor_prints_checks_and_config(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run_checks(cfg: object, env: object, **checks: object) -> list[CheckResult]:
        assert set(checks) == {
            "check_ir",
            "lirc_health",
            "check_mqtt",
            "probe_serial",
        }
        return [CheckResult(".env", "ok"), CheckResult("nqptp", "fail", "not installed")]

    monkeypatch.setattr(cli, "run_checks", run_checks)
    result = runner.invoke(cli.app, ["doctor", "--config", ALL_DENON])
    assert result.exit_code == 1
    assert "ok    .env\nFAIL  nqptp: not installed\neffective config:\n" in result.output
    assert '"device_id": "0x02A1B2C3D4E0"' in result.output
    bad = runner.invoke(cli.app, ["doctor", "--config", "/nonexistent.toml"])
    assert bad.exit_code == 1 and bad.output.startswith("FAIL  config:")


@pytest.fixture
def esphome_is_fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeDenonAmp:
    """`--transport esphome` and `lirc` reach a fake amp; the saved state lives in tmp_path."""
    amp = FakeDenonAmp(FakeAmpConfig())

    @asynccontextmanager
    async def real(cfg: object, *secrets: object) -> AsyncIterator[FakeIrTransport]:
        transport = FakeIrTransport(amp, RealClock())
        await transport.start()
        yield transport

    monkeypatch.setattr(cli, "_esphome", real)
    monkeypatch.setattr(cli, "_lirc", real)
    monkeypatch.setenv("STATE_DIRECTORY", str(tmp_path))
    return amp


@pytest.mark.parametrize("transport", ["esphome", "lirc"])
def test_real_sends_mark_the_zones_unknown(
    esphome_is_fake: FakeDenonAmp, tmp_path: Path, transport: str
) -> None:
    args = ["ir", "send", "ZONE2_ON", "--transport", transport, "--config", ALL_DENON]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert f"zone2 marked unknown in {tmp_path / 'state.json'}" in result.output
    zone2 = from_json((tmp_path / "state.json").read_text()).zones[ZoneId.ZONE2]
    assert zone2.on is None and zone2.input is None and not zone2.level.exact


def test_nothing_sent_nothing_marked(esphome_is_fake: FakeDenonAmp, tmp_path: Path) -> None:
    args = ["ir", "test-volume", "--gap-ms", "300", "--zone", "zone2", "--transport", "esphome"]
    result = runner.invoke(cli.app, [*args, "--config", ALL_DENON])
    assert result.exit_code == 1 and "could pass the zone2 cap" in result.output
    assert "marked unknown" not in result.output
    assert not (tmp_path / "state.json").exists()


def test_lirc_without_a_device_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATE_DIRECTORY", str(tmp_path))
    config = tmp_path / "lirc.toml"
    missing = tmp_path / "lirc-mce"
    config.write_text(f'include = "{ALL_DENON}"\n[ir.lirc]\ndevice = "{missing}"\n')
    result = runner.invoke(
        cli.app, ["ir", "send", "MAIN_ON", "--transport", "lirc", "--config", str(config)]
    )
    assert result.exit_code == 1
    assert f"LIRC transmitter not ready: device: {missing} does not exist" in result.output
    assert not (tmp_path / "state.json").exists()


# --- serial tools --------------------------------------------------------------------------


@pytest.fixture
def serial_toml(tmp_path: Path) -> Path:
    """All-Denon config on the serial driver, with the fake amp and short timeouts."""
    path = tmp_path / "serial.toml"
    path.write_text(
        f'include = "{ALL_DENON}"\n[amp]\ndriver = "serial"\n'
        '[amp.serial]\ndevice = "fake"\nreply_timeout_s = 0.05\nz2_collect_ms = 50\n'
    )
    return path


def test_serial_send_on_the_fake(serial_toml: Path) -> None:
    result = runner.invoke(
        cli.app, ["serial", "send", "PWON", "--wait-ms", "100", "--config", str(serial_toml)]
    )
    assert result.exit_code == 0, result.output
    lines = [line.split("  ", 1)[1] for line in result.output.splitlines() if line[0] == "+"]
    assert lines == [
        "link up",
        "tx  PWON",
        "rx  PWON  power on",
        "rx  ZMON  main on",
        "rx  MUOFF  main mute off",
        "rx  PSFRONT A  (not parsed)",
    ]
    assert "fake amp: on" in result.output


def test_serial_query_on_the_fake_in_standby(serial_toml: Path) -> None:
    result = runner.invoke(cli.app, ["serial", "query", "--config", str(serial_toml)])
    assert result.exit_code == 0, result.output
    assert "amp: standby" in result.output  # the fake answers PW? in standby
    assert "main: off, input unknown, level unknown" in result.output
    assert "fake amp: standby" in result.output


def test_serial_device_overrides_the_config() -> None:
    """Under the IR driver too: the tools read [amp.serial] whatever amp.driver says."""
    args = ["serial", "send", "PW?", "--wait-ms", "10", "--device", "fake", "--config", ALL_DENON]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert "no reply within 10 ms" in result.output and "fake amp: standby" in result.output


def test_serial_guard_only_under_the_serial_driver(
    service: dict[str, bool], serial_toml: Path, tmp_path: Path
) -> None:
    service["active"] = True
    ir_toml = tmp_path / "ir.toml"
    ir_toml.write_text(
        f'include = "{COMMON}"\n[amp]\ndriver = "ir"\n'
        "[[targets]]\n"
        'key = "stereo"\nname = "Stereo"\nzones = ["main", "zone2"]\n'
        "zone2_offset_db = -11.5\nport = 7000\n"
        'device_id = "0x02A1B2C3D4E0"\noutput = "hw:CARD=HD,DEV=0"\n'
    )
    ir = runner.invoke(
        cli.app,
        ["serial", "send", "PW?", "--wait-ms", "10", "--device", "fake", "--config", str(ir_toml)],
    )
    assert ir.exit_code == 0, ir.output  # the IR service doesn't hold the port
    args = ["serial", "send", "PW?", "--wait-ms", "10", "--config", str(serial_toml)]
    refused = runner.invoke(cli.app, args)
    assert refused.exit_code == 1 and "stereo.service is active" in refused.output
    forced = runner.invoke(cli.app, [*args, "--force"])
    assert forced.exit_code == 0, forced.output
    assert "--force: the service holds the port" in forced.output


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["set", "main", "-5"], "main: -5.0 dB is above the cap (-7.5 dB)"),
        (["set", "zone2", "-40.5"], "not a whole dB"),
        (["send", "MV80"], "above the cap"),
        (["test-volume", "--zone", "main", "--pattern", "-50,-20"], "pass --allow-above"),
        (["test-volume", "--pattern", "soft"], "--pattern must be dB values"),
    ],
)
def test_serial_refusals_exit_1(serial_toml: Path, args: list[str], error: str) -> None:
    result = runner.invoke(cli.app, ["serial", *args, "--config", str(serial_toml)])
    assert result.exit_code == 1, result.output
    assert "error: " in result.output and error in result.output
    assert "tx  " not in result.output and "fake amp" not in result.output


def test_serial_set_negative_level(serial_toml: Path) -> None:
    result = runner.invoke(
        cli.app, ["serial", "set", "main", "-40.5", "--config", str(serial_toml)]
    )
    assert result.exit_code == 0, result.output
    assert "tx  MV395" in result.output  # the fake is in standby: no confirmation
    assert "main -40.5 dB (MV395): not confirmed (queried: no reply)" in result.output


def test_serial_open_failure_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.serial_tools, "OPEN_TIMEOUT_S", 0.1)
    missing = tmp_path / "denon-serial"
    args = ["serial", "query", "--device", str(missing), "--config", ALL_DENON]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 1
    assert "error: can't open the serial port: FileNotFoundError" in result.output
