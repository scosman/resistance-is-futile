---
status: complete
---

# Phase 4: Backlog

## Overview

Close or dismiss the three open items in `backlog.md`. The user asked for the two `SerialAmp`
fixes only if they are cheap (small, local to `SerialAmp`, plus a test each); otherwise the item
is dismissed with a one-line reason. The runbook item is dismissed (the user: assume the 888
keeps input and level across a power cut).

Investigation before planning, with the backlog's repro:

- **Stale `wake_off`: not cheap, dismissed.** Clearing `wake_off` on "no reply to PWON" and on an
  unsolicited `PWON` doesn't make the repro pass. While the amp is absent with a zone wanting on,
  each poll's `_power_on` takes `settle_s + reply_timeout_s` (5 s with the defaults), as long as
  `ABSENT_POLL_S`, so the polls run back to back and there is no window "before the next poll":
  a switch-on at the amp always lands inside a poll's settle, where it is taken as the answer to
  that poll's `PWON`, and that poll's own `wake_off` then switches the zone off. A real fix has to
  tell a switch-on at the amp from the wake's answer, which the protocol doesn't give us; that is
  a design change, not a small local one.
- **`wake_off` skips the resume level: cheap, fixed.**

## Steps

1. `src/stereo/serial/amp.py`, `_zone_step`, the `wake_off` branch: when the wake brought the
   zone back on (`z.on is True`):
   - held (`w.on.want is None`): unchanged, the zone-off on a scratch field, `_standby_due`,
     return True.
   - desired off (`w.on.want is False`): set `w.on.done = w.level.done = None` and fall through
     to the normal off path, which sets the resume level (only where the amp reports a different
     one) and then switches the zone off, setting `_standby_due`.
2. `backlog.md`: mark the `wake_off` resume-level item closed; mark the stale `wake_off` item and
   the runbook item dismissed, each with a one-line reason. No change to `live_runbook.md`.

## Tests

- `tests/serial/test_amp.py::test_wake_sets_the_resume_level_before_switching_a_zone_back_off`:
  Zone 2 on at -30 dB, standby from the remote, Zone 2 desired off at -50 dB, main desired on →
  after the wake, `Z250` is sent before `Z2OFF`; the amp's Zone 2 is off at -50 dB.
- Existing `wake_off` tests (`test_pwon_turns_back_off_a_zone_desired_off`,
  `test_pwon_switches_back_off_a_held_zone_it_brought_back`) still pass unchanged.
