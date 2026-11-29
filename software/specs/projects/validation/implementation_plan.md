---
status: complete
---

> **PARKED (2026-11-29):** superseded by `../ir_poc/` (IR-based proof of concept). Kept for the RS-232 path later. Do not implement unless the user asks.

# Implementation Plan: Validation (proof of concept)

## Phases

- [ ] Phase 1: Research R1–R7 (web, agentic). Write `research/` docs and a first `RESULTS.md` with verdicts; flag anything that changes the architecture.
- [ ] Phase 2: Repo scaffold (uv, pytest) + `fake_denon` with unit tests covering the protocol subset from R4.
- [ ] Phase 3: Volume curve/cap and policy as HA config (`ha_config/`, `shairport/`), with unit tests for the curve math.
- [ ] Phase 4: Docker harness (Mosquitto, shairport-sync, HA, fake_denon, pyatv sender) and scenario tests: start → power on + input + volume; volume changes → exact MV; pause 5+ min (shortened in tests) → standby; resume cancels; Zone 2 on/off; restarts of each service recover; cap never exceeded.
- [ ] Phase 5: Update `RESULTS.md` with automated evidence; write the manual test checklist (iPhone Music app, Siri "play on the stereo", "set volume to 80", "turn it up", Home app listing, USB DAC optical output, received format P2/P3).
- [ ] Phase 6 (manual, last, non-blocking): run the checklist on real devices; record results.
