import io
from pathlib import Path

import pytest

from irtx.backends import lirc_device as ld
from irtx.cli import main, parse_raw_timings
from irtx.codes import save_codes
from tests.fakes import FakeLircKernel, frame


def run(*argv: str, kernel: FakeLircKernel | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), io=kernel, env={}, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def lirc(tmp_path: Path) -> tuple[FakeLircKernel, str]:
    path = tmp_path / "lirc0"
    path.touch()
    kernel = FakeLircKernel()
    kernel.add(path)
    return kernel, str(path)


class TestParseRaw:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("9000 4500 560", (9000, 4500, 560)),
            ("9000,4500, 560", (9000, 4500, 560)),
            ("+9000 -4500 +560\n", (9000, 4500, 560)),
            ("+9000 4500 560", (9000, 4500, 560)),
        ],
    )
    def test_accepts(self, text: str, expected: tuple[int, ...]) -> None:
        assert parse_raw_timings(text) == expected

    @pytest.mark.parametrize("text", ["", "  ", "9000 abc", "1.5", "+-5", "--5", "+", "5-"])
    def test_rejects(self, text: str) -> None:
        with pytest.raises(ValueError):  # noqa: PT011
            parse_raw_timings(text)

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("-9000 +4500 -560", r"timing 1 \('-9000'\) is a pulse; expected \+"),
            ("9000 +4500 560", r"timing 2 \('\+4500'\) is a space; expected -"),
        ],
    )
    def test_rejects_signs_that_contradict_position(self, text: str, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            parse_raw_timings(text)


class TestSend:
    def test_fake_prints_what_was_sent(self) -> None:
        code, out, _ = run(
            "send", "--transmitter", "fake", "--raw", "500 400 500", "--repeat", "2", "--gap", "1"
        )
        assert code == 0
        assert "sequence: 1 frame(s) x 2, gap 1 ms" in out
        assert "38000 Hz, 3 timings" in out
        assert "sent 1 chunk(s): expected 3.8 ms" in out

    def test_unmodulated_and_duty(self) -> None:
        code, out, _ = run(
            "send", "--transmitter", "fake", "--raw", "500", "--carrier", "0", "--duty", "30"
        )
        assert code == 0
        assert "unmodulated, duty 30%" in out

    def test_invalid_timings_fail(self) -> None:
        code, _, err = run("send", "--transmitter", "fake", "--raw", "500 400")
        assert code == 1
        assert err.startswith("irtx: error: timings must start and end with a pulse")

    def test_lirc_writes_to_the_device(self, lirc: tuple[FakeLircKernel, str]) -> None:
        kernel, path = lirc
        code, out, _ = run(
            "send", "--device", path, "--emitter", "1", "--raw", "500 400 500", kernel=kernel
        )
        assert code == 0
        node = kernel.nodes[path]
        assert node.writes[0].timings == (500, 400, 500)
        assert (node.writes[0].mask, node.writes[0].carrier_hz) == (1, 38_000)
        assert "sent 1 chunk(s)" in out
        assert kernel.closed  # device closed on exit

    def test_lirc_device_missing(self, tmp_path: Path) -> None:
        code, _, err = run(
            "send", "--device", str(tmp_path / "nope"), "--raw", "1", kernel=FakeLircKernel()
        )
        assert code == 1
        assert "ENOENT" in err

    def test_esphome_backend_is_not_provided_here(self) -> None:
        code, _, err = run("send", "--transmitter", "esphome", "--raw", "1")
        assert code == 1
        assert "provided by the main stereo plan" in err


class TestSendCode:
    def test_sends_a_bundled_code(self) -> None:
        code, out, _ = run(
            "send-code", "volume_up", "--transmitter", "fake", "--repeat", "3", "--gap", "80"
        )
        assert code == 0
        assert "frame 1: volume_up: 38029 Hz, 95 timings" in out
        assert "x 3, gap 80 ms" in out

    def test_unknown_code_lists_available(self) -> None:
        code, _, err = run("send-code", "nope", "--transmitter", "fake")
        assert code == 1
        assert "unknown code 'nope'; available: input_aux, input_phono" in err

    def test_codes_and_transmitter_from_config(self, tmp_path: Path) -> None:
        save_codes(tmp_path / "mine.toml", {"beep": frame(700)})
        config = tmp_path / "irtx.toml"
        config.write_text('[ir]\ntransmitter = "fake"\ncodes = "mine.toml"\n')
        code, out, _ = run("send-code", "beep", "--config", str(config))
        assert code == 0
        assert "frame 1: beep: 38000 Hz, 1 timings" in out

    def test_codes_flag(self, tmp_path: Path) -> None:
        save_codes(tmp_path / "mine.toml", {"beep": frame(700)})
        code, _, _ = run(
            "send-code", "beep", "--transmitter", "fake", "--codes", str(tmp_path / "mine.toml")
        )
        assert code == 0

    def test_bad_config_fails(self, tmp_path: Path) -> None:
        config = tmp_path / "irtx.toml"
        config.write_text("[ir]\nnope = 1\n")
        code, _, err = run("send-code", "volume_up", "--config", str(config))
        assert code == 1
        assert "unknown keys in ir: nope" in err


class TestTimingTest:
    def test_reverse_pattern_prints_plan_and_end_point(self) -> None:
        code, out, _ = run(
            "timing-test",
            "--transmitter",
            "fake",
            "--gap",
            "120",
            "--pattern",
            "reverse",
            "--count",
            "3",
            "--start",
            "-40",
        )
        assert code == 0
        lines = out.splitlines()
        assert lines[0].startswith("timing test: pattern reverse, 12 presses, gap 120 ms, ")
        assert "hardware-timed chunk(s)" in lines[0]
        assert "frame 4: volume_down" in out
        assert lines[-1] == "expected end point: -37 dB (start -40 dB, +6 steps of 0.5 dB)"

    def test_defaults_to_up_without_start(self) -> None:
        code, out, _ = run("timing-test", "--transmitter", "fake", "--gap", "200")
        assert code == 0
        assert "pattern up, 10 presses" in out
        assert out.splitlines()[-1].startswith("expected end point: +5 dB from the start level")

    def test_unknown_code(self) -> None:
        code, _, err = run("timing-test", "--transmitter", "fake", "--gap", "1", "--up", "x")
        assert code == 1
        assert "unknown code 'x'" in err

    def test_lirc_splits_into_kernel_sized_writes(self, lirc: tuple[FakeLircKernel, str]) -> None:
        kernel, path = lirc
        code, out, _ = run("timing-test", "--device", path, "--gap", "100", kernel=kernel)
        assert code == 0
        writes = kernel.nodes[path].writes
        assert len(writes) > 1
        assert all(sum(w.timings) <= 500_000 for w in writes)
        assert f"{len(writes)} hardware-timed chunk(s)" in out


class TestDoctor:
    def test_fake_is_ok(self) -> None:
        code, out, _ = run("doctor", "--transmitter", "fake")
        assert code == 0
        assert out.splitlines()[0] == "irtx doctor (backend: fake)"
        assert "capabilities: max 1023 timings and 500 ms per send" in out
        assert out.splitlines()[-1] == "result: ok"

    def test_lirc_ok(self, lirc: tuple[FakeLircKernel, str]) -> None:
        kernel, path = lirc
        code, out, _ = run("doctor", "--device", path, kernel=kernel)
        assert code == 0
        assert f"  ok    device       {path}" in out
        assert "2 emitter(s) (selectable), blocking send" in out

    def test_lirc_failure_exits_1(self, lirc: tuple[FakeLircKernel, str]) -> None:
        kernel, path = lirc
        kernel.nodes[path].features = ld.LIRC_CAN_SET_SEND_CARRIER
        code, out, _ = run("doctor", "--device", path, kernel=kernel)
        assert code == 1
        assert "  FAIL  send mode" in out
        assert out.splitlines()[-1] == "result: FAIL"

    def test_capabilities_without_limits(self, tmp_path: Path) -> None:
        config = tmp_path / "irtx.toml"
        config.write_text("[ir.lirc]\nmax_send_duration_us = 0\nmax_space_us = 40000\n")
        path = tmp_path / "lirc0"
        path.touch()
        kernel = FakeLircKernel()
        kernel.add(path)
        code, out, _ = run("doctor", "--config", str(config), "--device", str(path), kernel=kernel)
        assert code == 0
        assert "1023 timings and no limit per send, max space 40000 us" in out


def test_usage_error_exits_2() -> None:
    with pytest.raises(SystemExit) as raised:
        main(["send"], out=io.StringIO(), err=io.StringIO())
    assert raised.value.code == 2
