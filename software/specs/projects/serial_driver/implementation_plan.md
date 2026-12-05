---
status: complete
---

# Implementation Plan: Serial driver

Specs: [`functional_spec.md`](functional_spec.md), [`architecture.md`](architecture.md), [`components/amp_interface.md`](components/amp_interface.md), [`components/serial.md`](components/serial.md).

## Phases

- [x] Phase 1: **Amp interface refactor.** `amp/amp.py` (`Amp`, `AmpCallbacks`, `FixJob`/`NightlyJob` moved), `amp/button.py` (`ButtonAmp`: transport + `IrAmpDriver` + `AmpReconciler`, the repair trigger moved out of the Controller, `maintaining`), `amp/factory.py` (IR only), Controller on `Amp` (no `RepairJob`, nightly blocker via `maintaining`, `on_amp_external` + `adopt` path), app wiring, rigs, import-boundary test. No IR behaviour change: all existing tests pass.
- [x] Phase 2: **Serial core.** `serialx` dependency; `serial/protocol.py`, `serial/fake.py` (`FakeDenon`, `FakeLink`, pty server), `serial/link.py` (`DenonLink`), `serial/amp.py` (`SerialAmp`); config (`amp.driver = "serial"`, `[amp.serial]`, `[ir]` optional, driver input and step validation); `make_amp` serial branch (`device = "fake"` for `--dev`); HA "Amp connected" (old entity removed) and device model; app end-to-end test on the serial fake. Shipped default stays `"ir"`.
- [x] Phase 3: **Tools and deploy.** `stereo serial listen/send/query/set/test-volume/test-power`; `doctor` serial checks; `proxmox/serial/` (udev rule, node script and unit, `install-host.sh`, `serial-passthrough.sh`) and `create-container.sh --serial`; `install.sh` dialout, `stereo.service` `SupplementaryGroups=audio dialout`; README bring-up (including the L0 host commands); check [`live_runbook.md`](live_runbook.md) against the built tools.
- [x] **Phase 4: Backlog.** Review open backlog items with the user, then close or dismiss each through the standard phase flow.

## Live stage (with the user; not run by `/spec implement all`)

Commands and checklists: [`live_runbook.md`](live_runbook.md).

- [x] L0. Hardware go/no-go on the host when the cable arrives (needs no project code, can run before Phase 1–3 finish): meter, listen, queries, set echo, standby and wake, settle. Gate: no replies, or `PWON` can't wake the amp → stop and decide. **Done 2026-12-05**: passed after the SET_OPTION strap fix (R118 bridged, `../../../../docs/FINDINGS.md` items 12–15); results in `../../../TEST_RESULTS.md`. R118 bridge soldered, cable wired permanently, case closed; next is L1 (see the runbook's "Status and handoff").
- [x] L1. Bring-up in container 120: passthrough, `stereo serial` tools, real formats vs the parser, settle and latency, unplug/replug. **Done 2026-12-05**: all checks passed (`../../../TEST_RESULTS.md`, Serial L1).
- [ ] L2. Full app on serial in `config/live.toml`: the runbook checklist. **Mostly done 2026-12-05** (`../../../TEST_RESULTS.md`, Serial L2): all checks passed except the remote check (Zone 2 off while playing, input change: needs the user at the amp) and the nightly (check 2026-12-06); the mains check skipped by the user. Defects and findings in [`backlog.md`](backlog.md).
- [ ] L3. Switch over: IR transceiver unplugged, docs and backlog updated. Flipping the shipped default waits for the user's approval. **2026-12-05:** transceiver unplugged, `stereo doctor` clean on serial, docs and backlog updated; shipped default flipped to serial (`config/common.toml`, the user's approval), `live.toml` override removed.
