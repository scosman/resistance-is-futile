"""The service: builds every component from config and runs them as watched tasks.

Wiring order (each step needs the one before):

1. HA bridge subscriptions, then the MQTT task (the state load may need the retained copy).
2. `StateStore.load()`: `state.json`, else retained `stereo/state` (3 s), else unknown.
3. The amp (`make_amp`: over IR, the transport `ir.transport` names, with the believed state
   from 2; over serial, the port `amp.serial.device` names, read at startup); its callbacks
   reach the Controller and the bridge.
4. `OutdoorController`, then the `Controller` (status → bridge), then HA commands → Controller.
5. `ReceiverSupervisor` (events → Controller, `default_airplay_volume` from the Controller).
6. Amp started (`amp.start()`), then the amp, Controller, outdoor and supervisor tasks.

Every task runs under a watcher: a crash is logged with the task's name and traceback, and a
task that returns while the service isn't stopping counts as a crash. Either stops the whole
service non-zero, and systemd restarts it (state is on disk, so a restart is safe).
"""

import asyncio
import logging
import signal
from collections.abc import Coroutine, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stereo.amp.amp import Amp, AmpCallbacks
from stereo.amp.button import ButtonAmp
from stereo.amp.factory import make_amp
from stereo.clock import Clock, RealClock
from stereo.config import SOFTWARE_ROOT, Config, Secrets
from stereo.control.controller import Controller
from stereo.control.store import StateStore
from stereo.ha.bridge import HaBridge
from stereo.ha.mqtt import AiomqttClient, MqttClient, MqttStateMirror
from stereo.homebridge import HomebridgeRest
from stereo.ir.fake import FakeDenonAmp
from stereo.outdoor import OutdoorController, PlugSwitch
from stereo.receivers.supervisor import ReceiverSupervisor
from stereo.serial.amp import SerialAmp
from stereo.serial.fake import FakeDenon, FakeLink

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
        self.fake_serial: FakeDenon | None = None
        """With `amp.driver = "serial"` and `amp.serial.device = "fake"`: the model amp."""

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        """Until `stop()`. Raises (an ExceptionGroup) if a task fails."""
        cfg, clock = self._cfg, self._clock
        bridge = HaBridge(cfg, self._mqtt)
        bridge.start()
        store = StateStore(self._paths.state_file, clock, MqttStateMirror(self._mqtt, clock))
        amp: Amp | None = None
        tasks: list[asyncio.Task[None]] = []
        try:
            async with asyncio.TaskGroup() as tg:
                tasks.append(self._spawn(tg, "mqtt", self._mqtt.run()))
                saved = await store.load()
                amp = make_amp(
                    cfg,
                    self._secrets,
                    clock,
                    saved.zones if saved else None,
                    AmpCallbacks(
                        on_change=lambda state: controller.on_amp_state(state),
                        on_external=lambda zone, z: controller.on_amp_external(zone, z),
                        on_job_done=lambda job, outcome: controller.on_job_done(job, outcome),
                        on_connection=bridge.on_amp_connection,
                    ),
                )
                if isinstance(amp, ButtonAmp):
                    self.fake_amp = amp.fake_amp
                elif isinstance(amp, SerialAmp) and isinstance(amp.link, FakeLink):
                    self.fake_serial = amp.link.model
                outdoor = OutdoorController(
                    cfg.targets, self._plug, clock, standby_delay_s=cfg.schedule.standby_delay_s
                )
                controller = Controller(
                    cfg,
                    amp,
                    clock,
                    amp_state=amp.state,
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
                await amp.start()
                tasks += [
                    self._spawn(tg, "amp", amp.run()),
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
            if amp is not None:
                await amp.stop()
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
