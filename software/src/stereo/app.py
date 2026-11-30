"""The service: builds every component from config and runs them as watched tasks.

Wiring order (each step needs the one before):

1. HA bridge subscriptions, then the MQTT task (the state load may need the retained copy).
2. `StateStore.load()`: `state.json`, else retained `stereo/state` (3 s), else unknown.
3. IR transport (`ir.transport`: ESP32, LIRC or fake) → `IrAmpDriver` (believed state
   from 2) → `AmpReconciler`.
4. `OutdoorController`, then the `Controller` (status → bridge), then HA commands → Controller.
5. `ReceiverSupervisor` (events → Controller, `default_airplay_volume` from the Controller).
6. Transport started, then the reconciler, Controller, outdoor and supervisor tasks.

Every task runs under a watcher: a crash is logged with the task's name and traceback, and a
task that returns while the service isn't stopping counts as a crash. Either stops the whole
service non-zero, and systemd restarts it (state is on disk, so a restart is safe).
"""

import asyncio
import logging
import signal
from collections.abc import Coroutine, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stereo.amp.ir_driver import IrAmpDriver, initial_state
from stereo.amp.model import AmpState, ZoneId
from stereo.amp.reconciler import AmpReconciler
from stereo.clock import Clock, RealClock
from stereo.config import SOFTWARE_ROOT, Config, Secrets
from stereo.control.controller import Controller
from stereo.control.store import StateStore
from stereo.ha.bridge import HaBridge
from stereo.ha.mqtt import AiomqttClient, MqttClient, MqttStateMirror
from stereo.homebridge import HomebridgeRest
from stereo.ir.fake import FakeAmpConfig, FakeDenonAmp, FakeIrTransport, FakeZoneState
from stereo.ir.lirc import LircTransport
from stereo.ir.transport import EsphomeTransport, IrTransport
from stereo.outdoor import OutdoorController, PlugSwitch
from stereo.receivers.supervisor import ReceiverSupervisor

log = logging.getLogger("stereo.app")


@dataclass(frozen=True)
class Paths:
    state_dir: Path
    run_dir: Path
    """Generated shairport-sync configs and metadata FIFOs."""

    @property
    def state_file(self) -> Path:
        return self.state_dir / "state.json"

    @classmethod
    def for_mode(cls, dev: bool, env: Mapping[str, str], root: Path = SOFTWARE_ROOT) -> Paths:
        """`--dev`: git-ignored `.state/` and `.run/` in the software directory. Otherwise the
        directories systemd made (`StateDirectory=`, `RuntimeDirectory=`), else their usual
        locations."""
        if dev:
            return cls(root / ".state", root / ".run")

        def systemd_dir(name: str, default: str) -> Path:
            return Path((env.get(name) or default).split(":")[0])

        return cls(
            systemd_dir("STATE_DIRECTORY", "/var/lib/stereo"),
            systemd_dir("RUNTIME_DIRECTORY", "/run/stereo"),
        )


class TaskFailed(RuntimeError):
    """A service task crashed or returned; already logged."""


class App:
    def __init__(
        self,
        cfg: Config,
        secrets: Secrets,
        paths: Paths,
        *,
        dev: bool = False,
        clock: Clock | None = None,
        mqtt: MqttClient | None = None,
        plug: PlugSwitch | None = None,
    ) -> None:
        self._cfg = cfg
        self._secrets = secrets
        self._paths = paths
        self._dev = dev
        self._clock = clock or RealClock()
        self._mqtt = mqtt or AiomqttClient(
            cfg.ha.mqtt_host,
            cfg.ha.mqtt_port,
            username=secrets.mqtt_username,
            password=secrets.mqtt_password,
            clock=self._clock,
        )
        self._rest: HomebridgeRest | None = None
        """The REST client this app made (and closes)."""
        if plug is None:
            plug = self._rest = HomebridgeRest(cfg.homebridge.url, secrets.homebridge_token)
        self._plug = plug
        self._stop = asyncio.Event()
        self._stopping = False
        self.fake_amp: FakeDenonAmp | None = None
        """With `ir.transport = "fake"`: the model amp the fake transport plays into."""

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        """Until `stop()`. Raises (an ExceptionGroup) if a task fails."""
        cfg, clock = self._cfg, self._clock
        bridge = HaBridge(cfg, self._mqtt)
        bridge.start()
        store = StateStore(self._paths.state_file, clock, MqttStateMirror(self._mqtt, clock))
        transport: IrTransport | None = None
        tasks: list[asyncio.Task[None]] = []
        try:
            async with asyncio.TaskGroup() as tg:
                tasks.append(self._spawn(tg, "mqtt", self._mqtt.run()))
                saved = await store.load()
                amp_state = initial_state(cfg.amp, saved.zones if saved else None)

                def on_ir_connection(connected: bool) -> None:
                    reconciler.on_connection(connected)
                    bridge.on_ir_connection(connected)

                transport = self._transport(amp_state, on_ir_connection)
                driver = IrAmpDriver(
                    transport,
                    cfg.amp,
                    cfg.ir,
                    clock,
                    amp_state,
                    on_change=lambda state: controller.on_amp_state(state),
                )
                reconciler = AmpReconciler(
                    driver,
                    clock,
                    debounce_s=cfg.schedule.debounce_ms / 1000,
                    on_job_done=lambda job, outcome: controller.on_job_done(job, outcome),
                )
                outdoor = OutdoorController(
                    cfg.targets, self._plug, clock, standby_delay_s=cfg.schedule.standby_delay_s
                )
                controller = Controller(
                    cfg,
                    reconciler,
                    clock,
                    amp_state=driver.state,
                    saved=saved,
                    store=store,
                    outdoor=outdoor,
                    on_status=bridge.on_status,
                )
                bridge.attach(controller.post)
                supervisor = ReceiverSupervisor(
                    cfg.targets,
                    cfg.network,
                    self._paths.run_dir,
                    cfg.receivers.binary,
                    controller.post,
                    controller.airplay_db,
                    clock,
                    dev=self._dev,
                )
                await transport.start()
                tasks += [
                    self._spawn(tg, "reconciler", reconciler.run()),
                    self._spawn(tg, "controller", controller.run()),
                    self._spawn(tg, "outdoor", outdoor.run()),
                    self._spawn(tg, "receivers", supervisor.run()),
                ]
                log.info("stereo running", extra={"targets": len(cfg.targets)})
                await self._stop.wait()
                self._stopping = True
                log.info("stopping")
                # Receivers first: a deliberate stop must not reach the Controller as events.
                await supervisor.stop()
                store.flush()
                await self._mqtt.close()
                for task in tasks:
                    task.cancel()
        finally:
            store.flush()
            if transport is not None:
                with suppress(Exception):
                    await transport.stop()
            if self._rest is not None:
                await self._rest.aclose()
        log.info("stopped")

    def _spawn(
        self, tg: asyncio.TaskGroup, name: str, aw: Coroutine[Any, Any, None]
    ) -> asyncio.Task[None]:
        async def watched() -> None:
            try:
                await aw
            except Exception as e:
                log.exception("task crashed, stopping", extra={"task": name})
                raise TaskFailed(name) from e
            if not self._stopping:
                log.error("task exited, stopping", extra={"task": name})
                raise TaskFailed(name)

        return tg.create_task(watched(), name=name)

    def _transport(self, believed: AmpState, on_connection: Any) -> IrTransport:
        cfg = self._cfg
        if cfg.ir.transport == "esphome":
            return EsphomeTransport(
                cfg.ir.host,
                cfg.ir.expected_name,
                self._secrets.esphome_noise_psk,
                cfg.ir.timeout_s,
                on_connection,
            )
        if cfg.ir.transport == "lirc":
            return LircTransport(cfg.ir.lirc.settings(), cfg.ir.timeout_s, on_connection)
        self.fake_amp = FakeDenonAmp(FakeAmpConfig.from_amp_config(cfg.amp), _fake_zones(believed))
        log.warning("IR transport is fake: no IR is sent")
        return FakeIrTransport(self.fake_amp, self._clock, on_connection=on_connection)


def _fake_zones(believed: AmpState) -> dict[ZoneId, FakeZoneState]:
    """The model amp starts inside what is believed (the quietest believed level), so a
    `--dev` restart carries on consistently."""
    return {
        zone: FakeZoneState(on=z.on is True, input=z.input, level=z.level.lo)
        for zone, z in believed.zones.items()
    }


async def serve(app: App) -> int:
    """Run until SIGTERM/SIGINT. 0 after a clean stop, 1 if anything failed."""
    loop = asyncio.get_running_loop()
    signals = (signal.SIGTERM, signal.SIGINT)
    for sig in signals:
        loop.add_signal_handler(sig, app.stop)
    code = 0
    try:
        await app.run()
    except* TaskFailed:
        code = 1  # the watcher logged it
    except* Exception:
        log.exception("stereo stopped by an error")
        code = 1
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)
    return code
