"""``irtx`` command line: doctor | send | send-code | timing-test."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from irtx.backends import BACKENDS, make_transmitter
from irtx.backends.fake import FakeTransmitter, describe
from irtx.backends.lirc import LircTransmitter
from irtx.backends.lirc_device import SysIO
from irtx.codes import bundled_codes_path, load_codes
from irtx.config import Config, load_config
from irtx.model import (
    Capabilities,
    Emitters,
    IrFrame,
    IrSequence,
    SendResult,
    TransmitterError,
)
from irtx.shaping import plan_chunks
from irtx.timing_test import (
    Pattern,
    build_timing_sequence,
    expected_steps,
    format_expectation,
)
from irtx.transmitter import Transmitter

DEFAULT_CARRIER_HZ = 38_000
DEFAULT_GAP_MS = 100.0


def parse_raw_timings(text: str) -> tuple[int, ...]:
    """Timings separated by spaces or commas, pulse first.

    ``ir-ctl``-style signs are optional; when given they must match the position
    (``+`` pulse, ``-`` space).
    """
    tokens = [token for token in re.split(r"[\s,]+", text.strip()) if token]
    if not tokens:
        raise ValueError("--raw needs at least one timing")
    timings = []
    for index, token in enumerate(tokens):
        sign, digits = (token[0], token[1:]) if token[0] in "+-" else ("", token)
        if not digits.isdigit():
            raise ValueError(f"invalid timing {token!r}")
        expected = "+" if index % 2 == 0 else "-"
        if sign and sign != expected:
            kind = "pulse" if expected == "+" else "space"
            raise ValueError(f"timing {index + 1} ({token!r}) is a {kind}; expected {expected}")
        timings.append(int(digits))
    return tuple(timings)


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, help="TOML config (default: $IRTX_CONFIG)")
    common.add_argument("--transmitter", choices=BACKENDS, help="backend (overrides config)")
    common.add_argument("--device", help="LIRC device path (overrides config)")
    common.add_argument(
        "--emitter", choices=["1", "2", "both"], help="emitter jack (overrides config)"
    )
    common.add_argument("--codes", type=Path, help="code file (default: bundled Denon codes)")

    repeat = argparse.ArgumentParser(add_help=False)
    repeat.add_argument("--repeat", type=int, default=1, help="times to send (default 1)")
    repeat.add_argument(
        "--gap", type=float, default=DEFAULT_GAP_MS, help="ms between sends (default 100)"
    )

    parser = argparse.ArgumentParser(prog="irtx", description="Send raw IR through LIRC.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", parents=[common], help="check the transmitter")

    send = commands.add_parser("send", parents=[common, repeat], help="send raw timings")
    send.add_argument("--raw", required=True, help='pulse/space µs, e.g. "9000 4500 560"')
    send.add_argument("--carrier", type=int, default=DEFAULT_CARRIER_HZ, help="Hz; 0 = unmodulated")
    send.add_argument("--duty", type=int, help="duty cycle percent")

    send_code = commands.add_parser("send-code", parents=[common, repeat], help="send a named code")
    send_code.add_argument("name")

    timing = commands.add_parser(
        "timing-test", parents=[common], help="send a volume pattern to find a reliable gap"
    )
    timing.add_argument("--gap", type=float, required=True, help="ms between presses")
    timing.add_argument("--up", default="volume_up", help="code name (default volume_up)")
    timing.add_argument("--down", default="volume_down", help="code name (default volume_down)")
    timing.add_argument("--pattern", type=Pattern, choices=list(Pattern), default=Pattern.UP)
    timing.add_argument(
        "--count", type=int, default=10, help="presses (up/down) or 3-up-1-down cycles (reverse)"
    )
    timing.add_argument("--start", type=float, help="volume (dB) you set before running")
    timing.add_argument("--step", type=float, default=0.5, help="dB per press (default 0.5)")
    return parser


def _config(args: argparse.Namespace, env: Mapping[str, str] | None) -> Config:
    config = load_config(args.config, env)
    lirc = config.lirc
    if args.device:
        lirc = replace(lirc, device=args.device)
    if args.emitter:
        lirc = replace(lirc, emitters=Emitters.parse(args.emitter))
    return replace(
        config,
        transmitter=args.transmitter or config.transmitter,
        codes=args.codes or config.codes,
        lirc=lirc,
    )


def _codes(config: Config) -> dict[str, IrFrame]:
    return load_codes(config.codes or bundled_codes_path())


def _code(codes: Mapping[str, IrFrame], name: str) -> IrFrame:
    try:
        return codes[name]
    except KeyError:
        raise ValueError(f"unknown code {name!r}; available: {', '.join(sorted(codes))}") from None


def _describe_capabilities(caps: Capabilities) -> str:
    duration = (
        f"{caps.max_send_duration_us / 1000:g} ms" if caps.max_send_duration_us else "no limit"
    )
    space = f"{caps.max_space_us} us" if caps.max_space_us else "no limit"
    low, high = caps.carrier_range_hz
    return (
        f"capabilities: max {caps.max_timings} timings and {duration} per send, "
        f"max space {space}, carrier {low}..{high} Hz, "
        f"unmodulated {'yes' if caps.supports_unmodulated else 'no'}, "
        f"duty cycle {'yes' if caps.supports_duty_cycle else 'no'}, "
        f"{caps.emitter_count} emitter(s) "
        f"({'selectable' if caps.emitter_selection else 'fixed'}), "
        f"{'blocking' if caps.blocking_send else 'non-blocking'} send"
    )


def _doctor(transmitter: Transmitter, config: Config, out: TextIO) -> int:
    print(f"irtx doctor (backend: {config.transmitter})", file=out)
    health = transmitter.health()
    for check in health.checks:
        print(f"  {check.status.value:<4}  {check.name:<12} {check.detail}", file=out)
    if not health.ok:
        print("result: FAIL", file=out)
        return 1
    print(_describe_capabilities(transmitter.capabilities()), file=out)
    print("result: ok", file=out)
    return 0


def _send(
    transmitter: Transmitter,
    sequence: IrSequence,
    out: TextIO,
    codes: Mapping[str, IrFrame] | None = None,
) -> SendResult:
    result = transmitter.send(sequence)
    if isinstance(transmitter, FakeTransmitter):
        print(describe(sequence, codes), file=out)
    print(
        f"sent {result.chunks} chunk(s): expected {result.expected_s * 1000:.1f} ms, "
        f"took {result.elapsed_s * 1000:.1f} ms",
        file=out,
    )
    return result


def _timing_test(
    transmitter: Transmitter, args: argparse.Namespace, config: Config, out: TextIO
) -> None:
    codes = _codes(config)
    sequence = build_timing_sequence(
        args.pattern, args.count, args.gap, _code(codes, args.up), _code(codes, args.down)
    )
    chunks = plan_chunks(sequence, transmitter.capabilities())
    print(
        f"timing test: pattern {args.pattern}, {sequence.frame_count} presses, "
        f"gap {args.gap:g} ms, {len(chunks)} hardware-timed chunk(s), "
        f"about {sequence.expected_duration_us / 1e6:.1f} s",
        file=out,
    )
    _send(transmitter, sequence, out, codes)
    steps = expected_steps(args.pattern, args.count)
    print(format_expectation(args.start, steps, args.step), file=out)


def _run(args: argparse.Namespace, transmitter: Transmitter, config: Config, out: TextIO) -> int:
    match args.command:
        case "doctor":
            return _doctor(transmitter, config, out)
        case "send":
            frame = IrFrame(args.carrier, parse_raw_timings(args.raw), args.duty)
            _send(transmitter, IrSequence.single(frame, args.repeat, args.gap), out)
        case "send-code":
            codes = _codes(config)
            frame = _code(codes, args.name)
            _send(transmitter, IrSequence.single(frame, args.repeat, args.gap), out, codes)
        case "timing-test":
            _timing_test(transmitter, args, config, out)
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    io: SysIO | None = None,
    env: Mapping[str, str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    args = _parser().parse_args(argv)
    transmitter: Transmitter | None = None
    try:
        config = _config(args, env)
        transmitter = make_transmitter(config.transmitter, config.lirc, io)
        return _run(args, transmitter, config, out)
    except (TransmitterError, ValueError) as error:  # ConfigError, CodeFileError are ValueErrors
        print(f"irtx: error: {error}", file=err)
        return 1
    finally:
        if isinstance(transmitter, LircTransmitter):
            transmitter.close()


if __name__ == "__main__":
    sys.exit(main())
