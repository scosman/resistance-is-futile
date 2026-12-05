"""The `stereo` command: the service, its status, doctor and the IR and serial bench tools."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

import aiomqtt
import typer
from irtx.backends.lirc import LircTransmitter
from irtx.model import Health

from stereo.amp.factory import serial_link
from stereo.amp.model import ZoneId, level_to_db
from stereo.app import App, Paths, serve
from stereo.clock import RealClock
from stereo.config import (
    SOFTWARE_ROOT,
    Config,
    ConfigError,
    Secrets,
    load_config,
    load_environment,
    resolve_config_path,
)
from stereo.control.store import from_json
from stereo.doctor import report, run_checks, run_command, unit_active
from stereo.homebridge import HomebridgeRest
from stereo.ir import tools
from stereo.ir.fake import FakeAmpConfig, FakeDenonAmp, FakeIrTransport, HeldKeyError
from stereo.ir.lirc import LircTransport
from stereo.ir.tools import ToolError
from stereo.ir.transport import EsphomeTransport, IrError, IrTransport
from stereo.logs import setup_logging
from stereo.serial import tools as serial_tools
from stereo.serial.fake import FakeLink

ENV_FILE = SOFTWARE_ROOT / ".env"
CONNECT_TIMEOUT_S = 15.0

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
ir_app = typer.Typer(
    no_args_is_help=True,
    help="IR bench tools. They move the amp behind the service's tracked state, so they refuse "
    "to run while stereo.service is active (unless --force; press Fix afterwards).",
)
app.add_typer(ir_app, name="ir")
serial_app = typer.Typer(
    no_args_is_help=True,
    help="Serial bench tools for the Denon's UART (the amp.serial settings, whatever amp.driver says). "
    'With amp.driver = "serial" the service holds the port, so they refuse to run while '
    "stereo.service is active (unless --force).",
)
app.add_typer(serial_app, name="serial")

ConfigOpt = Annotated[
    Path | None,
    typer.Option("--config", help="Config file (default: STEREO_CONFIG, else option1.toml)."),
]
DevOpt = Annotated[
    bool, typer.Option("--dev", help="Foreground: readable DEBUG logs, .state/ and .run/.")
]
ZoneOpt = Annotated[ZoneId, typer.Option("--zone")]
TransportOpt = Annotated[
    Literal["esphome", "lirc", "fake"] | None,
    typer.Option("--transport", help="Default: ir.transport from the config."),
]
ForceOpt = Annotated[bool, typer.Option("--force", help="Run even while stereo.service is active.")]
DeviceOpt = Annotated[
    str | None,
    typer.Option("--device", help='Default: amp.serial.device; "fake" is an in-process model amp.'),
]
SerialZoneArg = Annotated[ZoneId, typer.Argument(help="main or zone2.")]


def _load(config: Path | None) -> tuple[Config, dict[str, str]]:
    env = load_environment(ENV_FILE)
    try:
        return load_config(resolve_config_path(config, env)), env
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from None


def _load_ir(config: Path | None) -> tuple[Config, dict[str, str]]:
    """For the IR tools: the config must have an `[ir]` section."""
    cfg, env = _load(config)
    if cfg.ir is None:
        typer.echo("the IR tools need an [ir] section in the config", err=True)
        raise typer.Exit(2)
    return cfg, env


@app.command()
def run(dev: DevOpt = False, config: ConfigOpt = None) -> None:
    """Run the service (systemd runs this; use --dev by hand)."""
    cfg, env = _load(config)
    setup_logging(dev)

    async def main() -> int:
        return await serve(App(cfg, Secrets.from_env(env), Paths.for_mode(dev, env), dev=dev))

    raise typer.Exit(asyncio.run(main()))


@app.command()
def status(dev: DevOpt = False, config: ConfigOpt = None) -> None:
    """Show the saved state (what stereo believes the amp is doing)."""
    _, env = _load(config)
    active = asyncio.run(unit_active(run_command, "stereo"))
    typer.echo(f"stereo.service: {'active' if active else 'not active'}")
    path = Paths.for_mode(dev, env).state_file
    try:
        saved = from_json(path.read_text())
    except FileNotFoundError:
        typer.echo(f"no saved state at {path}")
        raise typer.Exit(1) from None
    except ValueError as e:
        typer.echo(f"{path}: {e}")
        raise typer.Exit(1) from None
    for zone, z in saved.zones.items():
        power = {True: "on", False: "off", None: "unknown"}[z.on]
        lo, hi = level_to_db(z.level.lo), level_to_db(z.level.hi)
        level = f"{lo:.1f} dB" if z.level.exact else f"between {lo:.1f} and {hi:.1f} dB"
        resume = level_to_db(saved.last_level[zone])
        typer.echo(
            f"{zone}: {power}, input {z.input or 'unknown'}, {level} (resume {resume:.1f} dB)"
        )
    for key, db in saved.airplay_db.items():
        typer.echo(f"target {key}: AirPlay volume {db:.2f} dB")
    record = f"on since {saved.record_since:%Y-%m-%d %H:%M}" if saved.record_on else "off"
    typer.echo(f"record player: {record}")
    typer.echo(f"last nightly reset: {saved.last_nightly or 'never'}")


@app.command()
def doctor(config: ConfigOpt = None) -> None:
    """Check everything the service needs; exits non-zero if anything fails."""
    env = load_environment(ENV_FILE)
    path = resolve_config_path(config, env)
    try:
        cfg = load_config(path)
    except ConfigError as e:
        typer.echo(f"FAIL  config: {e}")
        raise typer.Exit(1) from None
    setup_logging(dev=False)
    typer.echo(f"ok    config: {path}")
    secrets = Secrets.from_env(env)
    results = asyncio.run(
        run_checks(
            cfg,
            env,
            check_ir=lambda: _check_ir(cfg, secrets),
            lirc_health=lambda: _lirc_health(cfg),
            check_mqtt=lambda: _check_mqtt(cfg, secrets),
            check_homebridge=lambda: _check_homebridge(cfg, secrets),
            probe_serial=lambda: serial_tools.probe_power(cfg.amp.serial),
        )
    )
    lines, ok = report(results)
    for line in lines:
        typer.echo(line)
    typer.echo("effective config:")
    typer.echo(cfg.model_dump_json(indent=2))
    raise typer.Exit(0 if ok else 1)


async def _check_ir(cfg: Config, secrets: Secrets) -> str | None:
    try:
        async with _esphome(cfg, secrets):
            return None
    except ToolError as e:
        return str(e)


def _lirc_health(cfg: Config) -> Health:
    with LircTransmitter(cfg.require_ir().lirc.settings()) as transmitter:
        return transmitter.health()


async def _check_mqtt(cfg: Config, secrets: Secrets) -> str | None:
    try:
        async with (
            asyncio.timeout(CONNECT_TIMEOUT_S),
            aiomqtt.Client(
                cfg.ha.mqtt_host,
                cfg.ha.mqtt_port,
                username=secrets.mqtt_username,
                password=secrets.mqtt_password,
                identifier="stereo-doctor",
            ),
        ):
            return None
    except (aiomqtt.MqttError, TimeoutError) as e:
        return f"{cfg.ha.mqtt_host}:{cfg.ha.mqtt_port}: {str(e) or 'timed out'}"


async def _check_homebridge(cfg: Config, secrets: Secrets) -> str | None:
    rest = HomebridgeRest(cfg.homebridge.url, secrets.homebridge_token)
    try:
        return await rest.check([t.plug_accessory for t in cfg.targets if t.plug_accessory])
    finally:
        await rest.aclose()


# --- IR tools ------------------------------------------------------------------------------


@asynccontextmanager
async def _esphome(cfg: Config, secrets: Secrets) -> AsyncIterator[IrTransport]:
    ir = cfg.require_ir()
    connected = asyncio.Event()
    transport = EsphomeTransport(
        ir.host,
        ir.expected_name,
        secrets.esphome_noise_psk,
        ir.timeout_s,
        lambda up: connected.set() if up else connected.clear(),
    )
    await transport.start()
    try:
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT_S):
                await connected.wait()
        except TimeoutError:
            raise ToolError(
                f"no connection to {ir.expected_name} at {ir.host} with a send_raw action "
                f"within {CONNECT_TIMEOUT_S:g} s"
            ) from None
        yield transport
    finally:
        await transport.stop()


@asynccontextmanager
async def _lirc(cfg: Config) -> AsyncIterator[IrTransport]:
    ir = cfg.require_ir()
    transport = LircTransport(ir.lirc.settings(), ir.timeout_s, lambda up: None)
    await transport.start()
    try:
        if not transport.connected:
            raise ToolError(f"LIRC transmitter not ready: {transport.problem}")
        yield transport
    finally:
        await transport.stop()


@asynccontextmanager
async def _tool_transport(
    cfg: Config, env: dict[str, str], kind: str | None
) -> AsyncIterator[tuple[IrTransport, FakeDenonAmp | None]]:
    match kind or cfg.require_ir().transport:
        case "esphome":
            async with _esphome(cfg, Secrets.from_env(env)) as transport:
                yield transport, None
            return
        case "lirc":
            async with _lirc(cfg) as transport:
                yield transport, None
            return
    amp = FakeDenonAmp(FakeAmpConfig.from_amp_config(cfg.amp))
    fake = FakeIrTransport(amp, RealClock())
    await fake.start()
    yield fake, amp


FIX_AFTERWARDS = 'press "Fix stereo volume" in Home Assistant afterwards.'


def _guard(force: bool, *, when: bool = True, forced: str = FIX_AFTERWARDS) -> None:
    """Refuse while `stereo.service` is active (if `when`), unless `force`; then say `forced`."""
    if not when or not asyncio.run(unit_active(run_command, "stereo")):
        return
    if not force:
        typer.echo("stereo.service is active: stop it first, or pass --force", err=True)
        raise typer.Exit(1)
    typer.echo(f"--force: {forced}")


class _SendTracker:
    """The tool's transport, noting whether anything went out."""

    def __init__(self, inner: IrTransport) -> None:
        self._inner = inner
        self.sent = False

    @property
    def connected(self) -> bool:
        return self._inner.connected

    async def start(self) -> None:
        await self._inner.start()

    async def stop(self) -> None:
        await self._inner.stop()

    async def send(self, timings: Sequence[int], carrier_hz: int) -> None:
        self.sent = True
        await self._inner.send(timings, carrier_hz)


def _run_tool(
    cfg: Config,
    env: dict[str, str],
    kind: str | None,
    zones: Collection[ZoneId],
    body: Any,
) -> None:
    """Run `body(transport)`. Once anything went out to the real amp, `zones` are marked
    unknown in the saved state; `--transport fake` reports the fake amp instead."""

    async def main() -> FakeDenonAmp | None:
        async with _tool_transport(cfg, env, kind) as (transport, amp):
            tracker = _SendTracker(transport)
            try:
                await body(tracker)
            finally:
                if amp is None and tracker.sent:
                    state_file = Paths.for_mode(False, env).state_file
                    typer.echo(tools.mark_unknown(state_file, cfg, zones, RealClock().now()))
            return amp

    try:
        amp = asyncio.run(main())
    except (ToolError, IrError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    except HeldKeyError as e:
        typer.echo(f"fake amp: held key: {e}", err=True)
        raise typer.Exit(1) from None
    if amp is not None:
        for zone, z in amp.zones.items():
            power = "on" if z.on else "off"
            typer.echo(f"fake amp {zone}: {power}, input {z.input}, {level_to_db(z.level):.1f} dB")


@ir_app.command("send")
def ir_send(
    name: Annotated[str, typer.Argument(help="Command (e.g. MAIN_PRESET_M40) or input name.")],
    zone: ZoneOpt = ZoneId.MAIN,
    times: Annotated[int, typer.Option("--times", min=1)] = 1,
    transport: TransportOpt = None,
    force: ForceOpt = False,
    config: ConfigOpt = None,
) -> None:
    """Send a named code, e.g. `stereo ir send MAIN_PRESET_M40`."""
    cfg, env = _load_ir(config)
    try:
        label, code = tools.resolve(name, zone)
    except ToolError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    _guard(force)
    setup_logging(dev=False)
    _run_tool(
        cfg,
        env,
        transport,
        tools.zones_touched(code),
        lambda t: tools.send(t, cfg.require_ir(), code, times),
    )
    typer.echo(f"sent {label} ({code}) x {times}")


@ir_app.command("test-volume")
def ir_test_volume(
    gap_ms: Annotated[
        int,
        typer.Option("--gap-ms", min=tools.MIN_TEST_GAP_MS, help="Idle time after each press."),
    ],
    zone: ZoneOpt = ZoneId.MAIN,
    pattern: Annotated[Literal["up", "down", "reverse"], typer.Option("--pattern")] = "up",
    count: Annotated[int, typer.Option("--count", min=1)] = 20,
    transport: TransportOpt = None,
    force: ForceOpt = False,
    config: ConfigOpt = None,
) -> None:
    """IR timing test: play a pattern at a gap, then compare the display with the expected
    level."""
    cfg, env = _load_ir(config)
    _guard(force)
    setup_logging(dev=False)
    _run_tool(
        cfg,
        env,
        transport,
        [zone],
        lambda t: tools.test_volume(
            t,
            RealClock(),
            cfg,
            zone=zone,
            gap_ms=gap_ms,
            pattern=pattern,
            count=count,
            out=typer.echo,
        ),
    )


@ir_app.command("test-settle")
def ir_test_settle(
    zone: ZoneOpt = ZoneId.MAIN,
    presses: Annotated[int, typer.Option("--presses", min=1)] = 20,
    interval_ms: Annotated[int, typer.Option("--interval-ms", min=1)] = 500,
    transport: TransportOpt = None,
    force: ForceOpt = False,
    config: ConfigOpt = None,
) -> None:
    """Settle test: how long the amp ignores commands after waking."""
    cfg, env = _load_ir(config)
    _guard(force)
    setup_logging(dev=False)
    _run_tool(
        cfg,
        env,
        transport,
        [zone],
        lambda t: tools.test_settle(
            t,
            RealClock(),
            cfg,
            zone=zone,
            presses=presses,
            interval_ms=interval_ms,
            out=typer.echo,
        ),
    )


@ir_app.command("decode")
def ir_decode(
    source: Annotated[str, typer.Argument(help="A learned Pronto code, or a file of timings.")],
) -> None:
    """Decode a capture into Denon codes."""
    path = Path(source)
    text = path.read_text() if path.is_file() else source
    try:
        lines = tools.decode_text(text)
    except ToolError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    for line in lines:
        typer.echo(line)


# --- serial tools --------------------------------------------------------------------------


def _load_serial(config: Path | None, device: str | None, force: bool) -> Config:
    """The config with `--device` applied; guarded only under the serial driver, where the
    service holds the port."""
    cfg, _ = _load(config)
    _guard(
        force,
        when=cfg.amp.driver == "serial",
        forced="the service holds the port, so this may not open it. Press "
        '"Fix stereo volume" in Home Assistant afterwards if it did.',
    )
    setup_logging(dev=False)
    # The bench prints every line and link change itself.
    logging.getLogger("stereo.serial").setLevel(logging.WARNING)
    if device is None:
        return cfg
    s = cfg.amp.serial.model_copy(update={"device": device})
    return cfg.model_copy(update={"amp": cfg.amp.model_copy(update={"serial": s})})


def _run_bench(
    cfg: Config, body: Callable[[serial_tools.Bench], Awaitable[object]], *, raw: bool = False
) -> None:
    """`body(bench)` on the configured port; the tools check what they send before the port
    opens. With the fake device the model amp's state is printed afterwards."""

    async def main() -> None:
        clock = RealClock()
        link = serial_link(cfg, clock)
        bench = serial_tools.Bench(
            link, clock, typer.echo, min_gap_ms=cfg.amp.serial.min_gap_ms, raw=raw
        )
        try:
            await body(bench)
        finally:
            await bench.close()
        if isinstance(link, FakeLink):
            for line in serial_tools.describe_fake(link.model):
                typer.echo(line)

    try:
        asyncio.run(main())
    except serial_tools.ToolError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    except KeyboardInterrupt:
        pass


@serial_app.command("listen")
def serial_listen(
    seconds: Annotated[
        float | None, typer.Option("--seconds", min=0, help="Default: until Ctrl-C.")
    ] = None,
    device: DeviceOpt = None,
    force: ForceOpt = False,
    config: ConfigOpt = None,
) -> None:
    """Print every line the amp sends (time, text, bytes, how it parses); sends nothing."""
    cfg = _load_serial(config, device, force)
    _run_bench(cfg, lambda bench: serial_tools.listen(bench, seconds), raw=True)


@serial_app.command("send", context_settings={"ignore_unknown_options": True})
def serial_send(
    cmd: Annotated[str, typer.Argument(help="Raw command, e.g. PW? or ZMON (CR is appended).")],
    wait_ms: Annotated[int, typer.Option("--wait-ms", min=0)] = 500,
    device: DeviceOpt = None,
    force: ForceOpt = False,
    config: ConfigOpt = None,
) -> None:
    """Send one raw command and print what comes back. Level sets above the cap are refused."""
    cfg = _load_serial(config, device, force)
    _run_bench(cfg, lambda bench: serial_tools.send(bench, cfg, cmd, wait_ms))


@serial_app.command("query")
def serial_query(
    device: DeviceOpt = None, force: ForceOpt = False, config: ConfigOpt = None
) -> None:
    """Read and print the amp's full state (the service's startup read)."""
    cfg = _load_serial(config, device, force)
    _run_bench(cfg, lambda bench: serial_tools.query(bench, cfg))


@serial_app.command("set", context_settings={"ignore_unknown_options": True})
def serial_set(
    zone: SerialZoneArg,
    db: Annotated[float, typer.Argument(help="Exact level in dB, e.g. -40 or -40.5 (main).")],
    device: DeviceOpt = None,
    force: ForceOpt = False,
    config: ConfigOpt = None,
) -> None:
    """Set one exact level (never above the zone's cap) and print the time to confirmation."""
    cfg = _load_serial(config, device, force)
    _run_bench(cfg, lambda bench: serial_tools.set_level(bench, cfg, zone, db))


ZONE_CHOICES: dict[str, tuple[ZoneId, ...]] = {
    "main": (ZoneId.MAIN,),
    "zone2": (ZoneId.ZONE2,),
    "both": (ZoneId.MAIN, ZoneId.ZONE2),
}


@serial_app.command("test-volume")
def serial_test_volume(
    zone: Annotated[Literal["main", "zone2", "both"], typer.Option("--zone")] = "both",
    pattern: Annotated[
        str, typer.Option("--pattern", help="dB levels, comma separated.")
    ] = "-50,-40,-60,-45",
    allow_above: Annotated[
        bool, typer.Option("--allow-above", help="Allow levels above -30 dB (never the cap).")
    ] = False,
    hold_s: Annotated[
        float, typer.Option("--hold-s", min=0, help="Pause after each jump to read the display.")
    ] = 2.0,
    device: DeviceOpt = None,
    force: ForceOpt = False,
    config: ConfigOpt = None,
) -> None:
    """Exact-level jumps per zone, with each one's confirmation latency; check the display."""
    cfg = _load_serial(config, device, force)
    _run_bench(
        cfg,
        lambda bench: serial_tools.test_volume(
            bench,
            cfg,
            ZONE_CHOICES[zone],
            serial_tools.parse_pattern(pattern),
            allow_above=allow_above,
            hold_s=hold_s,
        ),
    )


@serial_app.command("test-power")
def serial_test_power(
    device: DeviceOpt = None, force: ForceOpt = False, config: ConfigOpt = None
) -> None:
    """From standby: wake the amp, measure the settle (first answered MV?), then standby."""
    cfg = _load_serial(config, device, force)
    _run_bench(cfg, lambda bench: serial_tools.test_power(bench, cfg))
