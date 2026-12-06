---
status: complete
---

# Component: Amp interface and the ButtonAmp refactor

## Purpose and scope

A goal-level interface between policy (Controller) and the amp, so the Controller says *what* each zone should be and never *how* (presses, anchors, repairs). Today's IR logic moves under it unchanged as `ButtonAmp`. This is Phase 1: a pure refactor, **no behaviour change on IR**; the existing tests are the guard.

Not in scope: anything serial (components/serial.md); changing IR behaviour, timings or config.

## Public interface (`stereo/amp/amp.py`)

```python
type AmpJob = FixJob | NightlyJob          # moved here from reconciler.py (RepairJob becomes private to ButtonAmp)
type JobOutcome = Literal["done", "dropped"]

@dataclass(frozen=True)
class AmpCallbacks:
    on_change: Callable[[AmpState], None]                # any state change (believed or reported)
    on_external: Callable[[ZoneId, ZoneState], None]     # a change made at the amp (serial only; ButtonAmp never calls it)
    on_job_done: Callable[[AmpJob, JobOutcome], None]
    on_connection: Callable[[bool], None]                # transmitter (IR) / amp link (serial)

class Amp(Protocol):
    @property
    def state(self) -> AmpState: ...
    @property
    def connected(self) -> bool: ...
    def inputs(self, zone: ZoneId) -> frozenset[str]: ...
    def desired(self, zone: ZoneId) -> ZoneDesired | None: ...
    def set_desired(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        """Synchronous; records and wakes the loop. ValueError for an input the zone lacks."""
    def adopt(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        """Like set_desired, but `d` already reflects the amp: record it, send nothing."""
    def request(self, job: AmpJob) -> None: ...
    @property
    def maintaining(self) -> bool:
        """A standby repair or nightly reset is running (the Controller's nightly blocker)."""
    @property
    def idle(self) -> bool: ...
    async def wait_idle(self) -> None: ...
    async def start(self) -> None:       # open transmitter / port
    async def stop(self) -> None:        # close; idempotent
    async def run(self) -> None:         # the amp task; raises on a bug (fail-stop)
```

`FixJob(zones)` and `NightlyJob(zones)` keep their meaning at the policy level: Fix = "realign every listed zone that is on with its desired state"; Nightly = "the daily maintenance; the amp ends in standby". Each implementation decides how.

## ButtonAmp (`stereo/amp/button.py`)

Owns what `app.py` builds today: `IrTransport` (`_transport` factory moves here), `IrAmpDriver`, `AmpReconciler`. `AmpDriver`, `IrAmpDriver`, `AmpReconciler`, `ZoneCaps`, `LevelRange` logic stay where they are (`amp/driver.py`, `amp/ir_driver.py`, `amp/reconciler.py`); they are now ButtonAmp internals (no import from `control/` or `ha/` may reach them; enforce with a test that greps imports, as the repo does elsewhere if it does, else a simple `ast` import check).

- `state`, `connected`, `inputs`, `desired`, `idle`, `wait_idle`, `run` delegate to the driver/reconciler.
- `set_desired(zone, d, playing)`: **the repair trigger moves here from `Controller._release`.** Rule: if `d.on is False` and not `playing`, and the previous desired for the zone was `None` or had `on=True`, and `state.zones[zone].on is not False`, then after forwarding `set_desired` to the reconciler, call `reconciler.request(RepairJob(zone))`. This is exactly when `_release` requested one today (it ran `_sync()` first, then requested if the zone was not known off). `_release` is the only place the Controller pushes a zone from owned to unowned; verify by reading the Controller's call sites (`_release` at the record-player-off and standby-expiry paths) and keep the existing controller tests' expectations, moved to ButtonAmp tests.
- `adopt`: same as `set_desired` without the repair trigger (never called under IR in practice; implemented for the protocol).
- `request(FixJob | NightlyJob)`: forwarded. `on_job_done` from the reconciler: RepairJob outcomes are swallowed (internal); Fix/Nightly forwarded to `callbacks.on_job_done`.
- `maintaining`: true while a RepairJob or NightlyJob it requested is open (tracked from requests and `on_job_done`), replacing the Controller's `isinstance(job, RepairJob | NightlyJob)` scan.
- `start()`/`stop()`: `transport.start()`/`transport.stop()` (suppress errors on stop, as app.py does).
- Construction: `ButtonAmp(cfg, clock, saved_zones, callbacks)`; builds `initial_state(cfg.amp, saved_zones)` as app.py does now. `fake_amp` property exposes the `FakeDenonAmp` when `ir.transport = "fake"` (App re-exports it).

## Controller changes (`control/controller.py`)

- Constructor takes `amp: Amp` instead of `reconciler: AmpReconciler`; `self._rec` → `self._amp_ctl` (or similar; avoid clashing with `self._amp` state).
- `_release`: drop the `RepairJob` request (ButtonAmp does it); keep the `_sync()`.
- `_nightly_blocker`: `"a repair is running"` when `amp.maintaining`.
- `_jobs` keeps only Fix/Nightly; `on_job_done` unchanged otherwise.
- Docstring: the repair contract text moves to `button.py`; the Controller docstring says "a zone without an owner is desired off at its resume level; the amp implementation decides how to get there".
- New `on_amp_external(zone, z: ZoneState)` (wired in Phase 2, harmless under IR since never called): if `z.level.exact` and the zone has an owner, `self._last_level[zone] = curve.clamp(z.level.lo)` (clamp: 0%..100%, i.e. `min_level..cap`); recompute `(desired, playing) = self._desired(zone)`; set `self._pushed[zone] = (desired, playing)` and call `amp.adopt(zone, desired, playing=playing)`; then `_changed()`. Power and input changes are not adopted (the amp's edge-triggered model handles them; functional spec).
  - Option 1: `_desired` for Zone 2 is computed from its own `_last_level`, so adopting main does not move Zone 2 (functional spec).
  - Record player: main's `_last_level` is the Volume slider level, so the HA slider follows the knob.
- Fix (`fix_volume`): zones on with `amp.desired(zone) is not None` (as today via the new interface).

## App and tools

- `app.py`: `make_amp(...)` (Phase 2 adds the serial branch; Phase 1 has only `ButtonAmp`), `amp.start()`, task `"amp"` = `amp.run()`, `stop()` in `finally`.
- `ir/tools.py`, `cli.py` IR tools: unchanged (they use the IR pieces directly, below `Amp`).
- Tests' rigs (`tests/amp/rig.py`, `tests/control/rig.py`): the control rig builds a `ButtonAmp` on the fake IR transport (or wraps the existing fake driver/reconciler) so controller tests run through the interface.

## Test plan

- All existing tests pass unchanged in assertions (rig and constructor edits only), including the hypothesis property tests.
- `tests/amp/test_button.py`:
  - `test_release_requests_repair`: desired on (playing) → off (not playing) with the zone believed on → a RepairJob runs (anchor, restore, off), and no `on_job_done` reaches the callbacks for it.
  - `test_off_when_known_off_no_repair`: zone believed off → no repair.
  - `test_held_zone_first_desired_off_repairs`: previous desired None, believed on → repair (matches `_release` on a held zone).
  - `test_playing_off_never_repairs`.
  - `test_maintaining_tracks_repair_and_nightly`.
  - `test_fix_and_nightly_forwarded_with_outcomes`.
- `tests/control/test_controller.py`: the repair assertions now observe the amp's behaviour through the rig (the repair still happens), not a RepairJob request from the Controller.
- `test_import_boundaries`: `stereo.control` and `stereo.ha` import nothing from `stereo.amp.reconciler`, `stereo.amp.ir_driver`, `stereo.amp.driver` or `stereo.ir`.
