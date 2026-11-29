---
status: complete
---

# Phase 4: Policy

## Overview

Builds `stereo.control` and `stereo.outdoor`: the volume curve, persisted state (atomic JSON file with an MQTT mirror behind an interface), keyed timers and the nightly schedule, the `Controller` (the single owner of policy state: zone ownership, record player, standby with repair, nightly reset, Fix, startup), and the `OutdoorController` (smart plug from the outdoor receiver's activity). The Controller drives the Phase 3 `AmpReconciler` through `set_desired` / `request` and follows its repair contract (controller.md, RepairJob). Tested in virtual time down to `FakeDenonAmp`: the scenarios listed in controller.md, plus a hypothesis state machine over random events. No HA bridge, receivers or app wiring (Phases 5 and 6): HA state goes out through a status callback, the plug through a `PlugSwitch` protocol, the MQTT mirror through a `StateMirror` protocol.

## Steps

1. **`src/stereo/config.py`**: two validation rules the Controller relies on (else `set_desired` raises at the first event): each zone's `airplay_input` is an input that zone accepts (`stereo.ir.codes.INPUTS`), and `record_player.input` is accepted by every record zone.

2. **`src/stereo/control/curve.py`**:
   ```python
   class VolumeCurve:
       def __init__(self, min_level: Level, cap_level: Level, step: int) -> None
       @classmethod
       def for_zone(cls, z: ZoneConfig) -> VolumeCurve
       min_level, cap_level
       def from_airplay(self, airplay_db: float) -> Level   # -144 / < -30 → min; > 0 → cap; NaN → ValueError
       def from_pct(self, pct: float) -> Level              # airplay_db = pct / 100 * 30 - 30
       def to_pct(self, level: Level) -> float              # inverse, clamped 0..100
       def offset(self, level: Level, offset_db: float) -> Level   # level + offset on this curve
       def clamp(self, level: Level) -> Level               # quantize + clamp to [min, cap]
   ```
   Linear in dB; quantized to the zone step (nearest, ties toward quieter), clamped to `[min, cap]`. `offset` is called on the Zone 2 curve (the spec's `other` argument is dropped: the receiving curve is the one that quantizes and clamps).

3. **`src/stereo/control/scheduler.py`**:
   ```python
   class Timers:                                    # keyed one-shot timers on a Clock
       def __init__(self, clock: Clock) -> None
       def start(self, key, delay_s, callback, *, restart=True) -> None   # restart=False keeps an armed timer
       def cancel(self, key) -> None
       def armed(self, key) -> bool
       def take(self, key) -> bool                  # True once per firing not cancelled/re-armed since
   def next_daily(now: datetime, at: time) -> datetime   # next local `at` strictly after now
   ```
   `take` lets the Controller drop a stale `TimerEvent` (fired and queued, then cancelled before it was handled).

4. **`src/stereo/control/store.py`**:
   ```python
   @dataclass(frozen=True)
   class SavedState:
       zones: Mapping[ZoneId, ZoneState]
       last_level: Mapping[ZoneId, Level]
       airplay_db: Mapping[str, float]
       record_on: bool = False
       record_since: datetime | None = None
       last_nightly: date | None = None

   class StateMirror(Protocol):                     # MQTT `stereo/state`, retained (Phase 6)
       def publish(self, payload: str) -> None
       async def retained(self, timeout_s: float) -> str | None

   class StateStore:
       def __init__(self, path: Path, clock: Clock, mirror: StateMirror | None = None,
                    *, min_interval_s: float = 0.5, retained_timeout_s: float = 3.0) -> None
       async def load(self) -> SavedState | None    # file, else retained mirror, else None
       def save(self, state: SavedState) -> None    # sync; writes at most every min_interval_s
       def flush(self) -> None                      # write anything pending now (shutdown)
   def to_json(state, updated: datetime) -> str; def from_json(text) -> SavedState  # ValueError
   ```
   JSON schema version 1 as in the architecture, except the believed level is stored as `"level": [lo, hi]` (the believed state is a range since Phase 3) and each zone also stores `"last_level"` (the resume level the repair restores; the record slider changes it without changing any `airplay_db`). Atomic write: temp file in the same directory, fsync, `os.replace`; each write is also published to the mirror. Corrupt file → logged, renamed to `state.json.bad`, `None` (start unknown). Write errors are logged, not raised. Unchanged state is not rewritten.

5. **`src/stereo/amp/ir_driver.py`**: `initial_state(cfg, saved: Mapping[ZoneId, ZoneState] | None = None)`: a saved zone is used if its level range is within `[floor, top]` and its input is one the zone accepts; anything else is fully unknown.

6. **`src/stereo/control/controller.py`**:
   ```python
   @dataclass
   class TargetState: active: bool = False; paused: bool = False; airplay_db: float | None = None
       playing -> active and not paused

   @dataclass(frozen=True)
   class ControllerStatus:                         # what HA shows (Phase 6 bridge)
       amp: AmpState; record_on: bool; record_volume_pct: float; playing: Mapping[str, bool]

   class Controller:
       def __init__(self, cfg: Config, reconciler: AmpReconciler, clock: Clock, *,
                    amp_state: AmpState, saved: SavedState | None, store: StateStore | None = None,
                    outdoor: OutdoorController | None = None,
                    on_status: Callable[[ControllerStatus], None] | None = None) -> None
       def post(self, event: Event) -> None        # queue.put_nowait
       async def run(self) -> None                 # start(), then handle events forever
       def start(self) -> None                     # startup steps (below); idempotent
       def handle(self, event: Event) -> None      # synchronous, atomic
       def on_amp_state(self, state: AmpState) -> None          # driver on_change
       def on_job_done(self, job: Job, outcome: JobOutcome) -> None   # reconciler callback
       def airplay_db(self, target: str) -> float | None        # for the supervisor (Phase 5)
       status -> ControllerStatus
   ```
   Behaviour (controller.md, functional spec):
   - State: `targets` (every target), `owner[zone]` (`"airplay:<key>"` | `"record"` | None), `last_level[zone]`, `record_on/since`, pending jobs, and a startup **hold** set.
   - Desired per zone: airplay owner T → `(on, airplay_input, last_level)`, `playing = T.playing`; record → `(on, record input, last_level)`, playing; no owner → `(off, airplay_input, last_level)`, not playing (what the repair restores). Pushed to the reconciler only when it changes; held zones are never pushed.
   - `last_level[zone]`: on an AirPlay volume event for the owner, and when a target takes a zone it didn't own, = the curve of `T.airplay_db` (Option 1 Zone 2: `zone2_curve.offset(main_curve.from_airplay(db), zone2_offset_db)`); `record_volume` sets main's. So the slider moves main immediately whoever owns it, until the next AirPlay volume.
   - Receiver events (denon targets): `active_start`/`resume` → active, unpaused; if the record player holds one of T's zones it is switched off (its other zones re-owned by their playing target or repaired); T takes every zone in `T.zones` (standby timers cancelled). `pause` → paused; `active_end`/`process_exited` → inactive; both arm standby timers (not restarted if armed) for the zones T owns. `volume` → validated (finite, -144 or within [-30, 0], else dropped with a warning), stored, applied to T's zones. Outdoor targets: tracked for status and forwarded to `OutdoorController`. Unknown targets: warning.
   - Standby fire (stale → ignored): if the zone's owner is the record player or a playing target, nothing; else release: owner None, push desired, `RepairJob(zone)`.
   - Record: on → `record_on`, `since = now`, takes `record_player.zones` (preempting AirPlay), auto-off timer at `since + auto_off_h`. Off / auto-off → each record zone is re-owned by its driving target if that one is playing, else released to a repair at once. Repeated on/off ignored.
   - `fix_volume` → `FixJob` over the zones believed on that have a desired state. `zone2_volume` → logged, ignored (P2).
   - Nightly fire: runs (all zones desired off, `NightlyJob(all zones)`) only if no zone has an owner, no zone is believed on, no denon target is active, the record player is off, no repair/nightly job is pending, and it hasn't run today; else logged "skipped". Re-armed for the next night either way. `last_nightly` set when the job reports `done`.
   - Startup (`start`): every zone held; a zone whose believed state is fully known (power, input, exact level) gets desired = believed (sends nothing); zones believed on that the record player doesn't hold get standby timers; record player restored with its `since` (auto-off continues, firing at once if overdue); nightly armed; outdoor controller started. `last_level` from saved state (clamped to the curve), else the exact believed level, else the zone minimum. A held zone is released from the hold when anything takes, releases or repairs it, or the record slider moves it while owned.
   - Every handler, amp-state change and job result: `store.save(snapshot)`, and `on_status` if the status changed.

7. **`src/stereo/outdoor.py`**:
   ```python
   class PlugError(Exception): ...                 # what a PlugSwitch raises on failure
   class PlugSwitch(Protocol):
       async def switch(self, entity_id: str, on: bool) -> None
   class OutdoorController:
       def __init__(self, targets: Sequence[TargetConfig], plug: PlugSwitch, clock: Clock, *,
                    standby_delay_s: float, retries: int = 3, backoff_s: float = 1.0) -> None
       def start(self) -> None                     # standby timer per target: a plug left on
                                                   # by a restart mid-session ends up off
       def handle(self, event: ReceiverEvent) -> None
       async def run(self) -> None                 # worker: sends each transition
   ```
   `active_start`/`resume` → plug on (timer cancelled); `pause`/`active_end`/`process_exited` → standby timer (not restarted if armed); fire → plug off; `volume` → DEBUG log. The worker sends the latest wanted state per target after each transition, retrying `PlugError` `retries` times with backoff (1, 2, 4 s), then logs an error and waits for the next transition.

8. **`tests/amp/rig.py`**: optional `amp_listener` / `job_listener` hooks so a Controller can sit on top of the Phase 3 rig.

## Tests

- `tests/control/test_curve.py`: endpoints (-30 → min, 0 → cap), mute and below -30 → min, above 0 → cap, NaN → `ValueError`; quantized to the step (Zone 2 whole dB), ties toward quieter; `from_pct` / `to_pct` endpoints and round trip on every level; Option 1 offset (main cap → Zone 2 cap, main min → Zone 2 min); hypothesis: monotonic and always within [min, cap].
- `tests/control/test_scheduler.py`: `Timers` fire, cancel, restart vs keep, `take` once per firing and false after cancel/re-arm; `next_daily` today/tomorrow/exactly-at.
- `tests/control/test_store.py`: round trip (ranges, unknown power/input, record `since`, `last_nightly`); missing file → retained mirror → seeded; neither → None; mirror times out → None; corrupt file → `.bad` + None; bad version/levels → corrupt; atomic write (no temp left, mirror gets each write); throttle (two saves within 0.5 s → one write now, one at +0.5 s); unchanged state not rewritten; `flush`; write error logged, not raised.
- `tests/test_config.py` (extend): airplay input not accepted by the zone, record input not accepted by a record zone.
- `tests/amp/test_ir_driver.py` (extend): `initial_state` with saved zones; out-of-range level or unknown input → unknown.
- `tests/control/test_controller.py` (virtual time, full stack to `FakeDenonAmp`, assert final true state and IR sent):
  - fast start (only MAIN_ON; Option 1: MAIN_ON + ZONE2_ON); slow start (ON, settle, input, steps; volume burst during settle → last target only); volume before `active_start` is the starting level; burst of 20 volume events in 300 ms → one sequence; target change mid-sequence reverses.
  - pause 5 min → repair (preset and floor method, presets-ignored fake amp with floor anchors) → airplay input → off; resume at 4 min → nothing sent; repeated pause doesn't extend; `process_exited` behaves like `active_end`; stale standby event ignored.
  - Option 1: both zones on together, Zone 2 follows main with the offset, standby repairs both; Option 2: targets independent.
  - record player: on from standby (on, phono, tracked level); Record Volume moves main (also while AirPlay plays main, until the next AirPlay volume); off → airplay input, repair, off; off while its AirPlay target plays → re-owned, no repair; auto-off after 4 h (virtual); AirPlay start preempts → input switches, status shows record off; record on preempts a playing AirPlay main; Option 1 record on main keeps Zone 2 on AirPlay.
  - volume while playing with a partly known range → steps from `hi`, no anchor; same while silent → anchor then back; fully unknown while playing → -40 dB preset then the target; transmit failure mid-chunk → steps from `hi`, standby repair anchors; never above cap.
  - Fix while playing: preset as a drop then back; below every preset → floor anchor; floor method → floor anchor; off zones skipped.
  - nightly: runs when idle (zones on, repair, POWER_OFF, `last_nightly` saved); skipped when anything is on or active and runs the next night; disabled with `""`; preempted by AirPlay start.
  - restart: saved state reloads, no IR at startup, standby timers for zones believed on (ending in repair and off), record player restored with auto-off continuing; no saved state → nothing sent, first AirPlay start anchors at -40 dB.
  - bad volume (NaN, +5, -50) dropped; unknown target ignored; `zone2_volume` ignored; status published on change; state saved and reloaded.
- `tests/control/test_outdoor.py`: start → plug on; pause → off after the standby delay; resume within the delay cancels; failures retried 3× with backoff then given up until the next transition; startup timer turns a leftover plug off; volume ignored.
- `tests/control/test_controller_properties.py`: hypothesis `RuleBasedStateMachine` (own event loop, virtual time) over receiver events (incl. bad volumes), HA commands, time steps (seconds to a day), transport failures and disconnects, from a random saved state consistent with the amp. Invariants after every step: real level within the believed range and never above the cap, no anchor jump above min(-40 dB, cap) (rig press hook), every pushed desired level within [min, cap], reconciler and controller tasks alive. At teardown (reconnected, quiescent): exact zones at their desired level and power as desired.
