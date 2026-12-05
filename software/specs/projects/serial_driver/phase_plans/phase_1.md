---
status: complete
---

# Phase 1: Amp interface refactor

## Overview

Put a goal-level `Amp` interface between the Controller and the amp, and move today's IR stack (transport, `IrAmpDriver`, `AmpReconciler`) under it as `ButtonAmp`. The standby-repair trigger moves from `Controller._release` into `ButtonAmp.set_desired`, and the Controller's nightly blocker reads `amp.maintaining`. The Controller gains `on_amp_external` (the adopt path for Phase 2; never called under IR). No IR behaviour change: every existing test passes with rig and constructor edits only.

## Steps

1. `src/stereo/amp/amp.py` (new): `FixJob`, `NightlyJob` (moved from `reconciler.py`), `type AmpJob = FixJob | NightlyJob`, `type JobOutcome = Literal["done", "dropped"]`, `AmpCallbacks` (frozen dataclass: `on_change`, `on_external`, `on_job_done`, `on_connection`), and `class Amp(Protocol)` with `state`, `connected`, `inputs(zone)`, `desired(zone)`, `set_desired(zone, d, *, playing)`, `adopt(zone, d, *, playing)`, `request(job)`, `maintaining`, `idle`, `wait_idle()`, `start()`, `stop()`, `run()`. Imports only `stereo.amp.model`.
2. `src/stereo/amp/reconciler.py`: import `FixJob`, `NightlyJob`, `JobOutcome` from `amp.py` (names still importable from `reconciler`); `RepairJob` and `Job = FixJob | RepairJob | NightlyJob` stay here. Docstring: the repair contract is now ButtonAmp's.
3. `src/stereo/amp/button.py` (new):
   - `type TransportFactory = Callable[[Callable[[bool], None]], IrTransport]`.
   - `ir_transport(cfg, esphome_psk, clock, believed) -> TransportFactory`: today's `App._transport` (ESPHome, LIRC, or fake with a `FakeDenonAmp` started from the believed state, `_fake_zones` moved too).
   - `class ButtonAmp` (satisfies `Amp`): `__init__(cfg, clock, initial: AmpState, callbacks, *, esphome_psk=None, make_transport=None)` builds transport → `IrAmpDriver` (`on_change` = `callbacks.on_change`) → `AmpReconciler` (`on_job_done` = `self._job_done`). Transport connection → `reconciler.on_connection` then `callbacks.on_connection`.
   - `set_desired`: forward, then request `RepairJob(zone)` when `not d.on and not playing`, the previous desired was `None` or on, and the believed `on is not False`.
   - `adopt`: forward without the repair trigger.
   - `request`: forward; Repair/Nightly jobs it requested tracked for `maintaining`; `_job_done` drops them from the tracked set, swallows RepairJob outcomes, forwards Fix/Nightly to `callbacks.on_job_done`.
   - `state`, `connected`, `inputs`, `desired`, `idle`, `wait_idle`, `run` delegate; `start()` = `transport.start()`; `stop()` = `transport.stop()` with errors suppressed.
   - `fake_amp` (the `FakeDenonAmp` when the transport is `FakeIrTransport`), and `driver` / `reconciler` properties for the test rigs.
4. `src/stereo/amp/factory.py` (new): `make_amp(cfg, secrets, clock, saved_zones, callbacks) -> Amp`: `ButtonAmp(cfg, clock, initial_state(cfg.amp, saved_zones), callbacks, esphome_psk=secrets.esphome_noise_psk)` (IR only this phase).
5. `src/stereo/control/controller.py`: constructor takes `amp: Amp` (`self._amp_ctl`); imports only `stereo.amp.amp` and `stereo.amp.model` from the amp package; `_release` no longer requests a repair (keeps `_sync()`); `_nightly_blocker` uses `self._amp_ctl.maintaining`; `_jobs: list[AmpJob]`; Fix uses `self._amp_ctl.desired`; docstrings updated; new `on_amp_external(zone, z)` per the component doc (clamp exact level into an owned zone's `_last_level`, recompute desired, record in `_pushed`, `amp.adopt(...)`, `_changed()`).
6. `src/stereo/app.py`: `make_amp(...)` with `AmpCallbacks` (on_change → `controller.on_amp_state`, on_external → `controller.on_amp_external`, on_job_done → `controller.on_job_done`, on_connection → `bridge.on_ir_connection`); `App.fake_amp` from `ButtonAmp.fake_amp`; `await amp.start()`; task `"amp"` = `amp.run()`; `amp.stop()` in `finally`; module docstring updated.
7. `tests/amp/rig.py`: `Rig(..., button=False)`; one `_make_transport(on_connection)` that builds the wrapped `FakeIrTransport`. `button=True` builds a `ButtonAmp` with it (`rig.button`; `driver` / `rec` from the ButtonAmp; Fix/Nightly outcomes into `rig.jobs`; connections recorded), starts it with `button.start()` and runs `button.run()`. Reconciler mode unchanged.
8. `tests/control/rig.py`: the amp rig in button mode; `Controller(cfg, amp_rig.button, ...)`; `pushed` recorded by wrapping `button.set_desired`.
9. `tests/test_app.py`: `test_transport_chosen_by_config` calls `ir_transport(...)` instead of `App._transport`.

## Tests

- `tests/amp/test_button.py`:
  - `test_release_requests_repair`: desired on (playing) → off (not playing), believed on → the repair runs (anchor, restore, off) and no job outcome reaches the callbacks.
  - `test_off_when_known_off_no_repair`: believed off → nothing sent, no repair.
  - `test_held_zone_first_desired_off_repairs`: no previous desired, believed on → repair.
  - `test_playing_off_never_repairs`: desired off while playing → plain off, no repair.
  - `test_off_to_off_does_not_repair_again`: a second off push (new level) after a repair sends only the step, no second anchor.
  - `test_adopt_never_repairs`: adopt off from on records the desired state with no repair.
  - `test_maintaining_tracks_repair_and_nightly`: true while each runs, false after.
  - `test_fix_and_nightly_forwarded_with_outcomes`: Fix "done", Nightly "done" / "dropped" (preempted by playing) reach `on_job_done`.
  - `test_connection_forwarded`: transport connect/disconnect reach `on_connection` and the reconciler resumes.
  - `test_delegates_state_inputs_and_stop_is_idempotent`: `state`, `connected`, `inputs`, `desired`; `stop()` twice is fine.
  - `test_fake_amp_exposed_only_for_the_fake_transport`.
- `tests/control/test_controller.py`:
  - `test_external_level_is_adopted_clamped` (calls `on_amp_external` directly): an owned zone's level target and Record Volume follow, above-cap clamps to the cap, nothing is sent; Option 1 Zone 2 does not move.
  - `test_external_change_on_an_unowned_or_inexact_zone_is_ignored`.
- `tests/test_import_boundaries.py`: `test_policy_does_not_import_amp_internals`: an `ast` scan of `stereo/control/*.py` and `stereo/ha/*.py` finds no import of `stereo.amp.reconciler`, `stereo.amp.ir_driver`, `stereo.amp.driver`, `stereo.amp.button` or `stereo.ir`.
- All existing tests (including the hypothesis property tests) pass unchanged in their assertions.
