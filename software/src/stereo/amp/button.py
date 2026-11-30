"""`ButtonAmp`: the AVR-888 over IR, behind the `Amp` interface.

Owns the IR transport, `IrAmpDriver` (believed state from confirmed sends) and
`AmpReconciler` (presses, chunking, anchors, settle, repair, nightly reset).

Standby repair: a zone that goes from desired on (or no desired state yet) to desired off while
not playing is repaired (anchored, restored to its desired level and input, then switched off),
unless it is already known to be off: with Power On Level = Last the next power-on then starts
at the resume level, and the believed level is exact again. While a repair runs the zone's
desired state holds what it restores; the repair is dropped when the zone starts playing
(reconciler.py).
"""

import logging
from collections.abc import Callable, Mapping
from contextlib import suppress

from stereo.amp.amp import AmpCallbacks, AmpJob
from stereo.amp.ir_driver import IrAmpDriver
from stereo.amp.model import AmpState, ZoneDesired, ZoneId
from stereo.amp.reconciler import AmpReconciler, Job, JobOutcome, NightlyJob, RepairJob
from stereo.clock import Clock
from stereo.config import Config
from stereo.ir.fake import FakeAmpConfig, FakeDenonAmp, FakeIrTransport, FakeZoneState
from stereo.ir.lirc import LircTransport
from stereo.ir.transport import EsphomeTransport, IrTransport

log = logging.getLogger("stereo.amp")

type TransportFactory = Callable[[Callable[[bool], None]], IrTransport]
"""Builds the transport, given its connection callback."""


def ir_transport(
    cfg: Config, esphome_psk: str | None, clock: Clock, believed: AmpState
) -> TransportFactory:
    """The transport `ir.transport` names. The fake one plays into a `FakeDenonAmp` started
    from the believed state."""

    ir = cfg.require_ir()

    def make(on_connection: Callable[[bool], None]) -> IrTransport:
        if ir.transport == "esphome":
            return EsphomeTransport(
                ir.host, ir.expected_name, esphome_psk, ir.timeout_s, on_connection
            )
        if ir.transport == "lirc":
            return LircTransport(ir.lirc.settings(), ir.timeout_s, on_connection)
        amp = FakeDenonAmp(FakeAmpConfig.from_amp_config(cfg.amp), _fake_zones(believed))
        log.warning("IR transport is fake: no IR is sent")
        return FakeIrTransport(amp, clock, on_connection=on_connection)

    return make


def _fake_zones(believed: AmpState) -> Mapping[ZoneId, FakeZoneState]:
    """The model amp starts inside what is believed (the quietest believed level), so a
    `--dev` restart carries on consistently."""
    return {
        zone: FakeZoneState(on=z.on is True, input=z.input, level=z.level.lo)
        for zone, z in believed.zones.items()
    }


class ButtonAmp:
    def __init__(
        self,
        cfg: Config,
        clock: Clock,
        initial: AmpState,
        callbacks: AmpCallbacks,
        *,
        esphome_psk: str | None = None,
        make_transport: TransportFactory | None = None,
    ) -> None:
        # Takes the believed state rather than the saved zones (make_amp builds it with
        # `initial_state`), so test rigs can start from any believed state.
        self._callbacks = callbacks
        make_transport = make_transport or ir_transport(cfg, esphome_psk, clock, initial)
        self._transport = make_transport(self._on_transport_connection)
        self._driver = IrAmpDriver(
            self._transport,
            cfg.amp,
            cfg.require_ir(),
            clock,
            initial,
            on_change=callbacks.on_change,
        )
        self._rec = AmpReconciler(
            self._driver,
            clock,
            debounce_s=cfg.schedule.debounce_ms / 1000,
            on_job_done=self._job_done,
        )
        self._maintenance: list[RepairJob | NightlyJob] = []
        """Requested repairs and nightly resets not yet finished."""

    # --- Amp -----------------------------------------------------------------------------

    @property
    def state(self) -> AmpState:
        return self._driver.state

    @property
    def connected(self) -> bool:
        return self._driver.connected

    def inputs(self, zone: ZoneId) -> frozenset[str]:
        return self._driver.caps(zone).inputs

    def desired(self, zone: ZoneId) -> ZoneDesired | None:
        return self._rec.desired(zone)

    def set_desired(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        previous = self._rec.desired(zone)
        self._rec.set_desired(zone, d, playing=playing)
        leaving_on = previous is None or previous.on
        if not d.on and not playing and leaving_on and self.state.zones[zone].on is not False:
            self._request(RepairJob(zone))

    def adopt(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        self._rec.set_desired(zone, d, playing=playing)

    def request(self, job: AmpJob) -> None:
        self._request(job)

    @property
    def maintaining(self) -> bool:
        return bool(self._maintenance)

    @property
    def idle(self) -> bool:
        return self._rec.idle

    async def wait_idle(self) -> None:
        await self._rec.wait_idle()

    async def start(self) -> None:
        await self._transport.start()

    async def stop(self) -> None:
        with suppress(Exception):
            await self._transport.stop()

    async def run(self) -> None:
        await self._rec.run()

    # --- for the app and the test rigs ---------------------------------------------------

    @property
    def fake_amp(self) -> FakeDenonAmp | None:
        """With `ir.transport = "fake"`: the model amp the fake transport plays into."""
        return self._transport.amp if isinstance(self._transport, FakeIrTransport) else None

    @property
    def driver(self) -> IrAmpDriver:
        return self._driver

    @property
    def reconciler(self) -> AmpReconciler:
        return self._rec

    # --- internals -----------------------------------------------------------------------

    def _request(self, job: Job) -> None:
        self._rec.request(job)
        if isinstance(job, RepairJob | NightlyJob):
            self._maintenance.append(job)

    def _job_done(self, job: Job, outcome: JobOutcome) -> None:
        self._maintenance = [j for j in self._maintenance if j is not job]
        if isinstance(job, RepairJob):
            return  # internal to the standby repair
        self._callbacks.on_job_done(job, outcome)

    def _on_transport_connection(self, connected: bool) -> None:
        self._rec.on_connection(connected)
        self._callbacks.on_connection(connected)
