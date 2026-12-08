---
status: complete
---

# Phase 3: Deploy and clean up

## Overview

Remove the outdoor plug code (OutdoorController, HomebridgeRest, `kind = "outdoor"`, the
Homebridge config and token), remove the rollback configs (`option1.toml`, `live.toml`) and the
Zone 2 Kitchen mechanism (the controller code path where `self._surround is None` gates Zone 2),
update AGENTS.md for the new live config (`all_denon.toml`), update docs and tests, and close the
backlog item.

## Steps

1. Delete source files: `src/stereo/outdoor.py`, `src/stereo/homebridge.py`
2. Delete test files: `tests/test_homebridge.py`, `tests/control/test_outdoor.py`
3. Delete config files: `config/option1.toml`, `config/live.toml`
4. `config/common.toml`: remove `[homebridge]` section
5. `src/stereo/config.py`:
   - Remove `HomebridgeConfig` and the `homebridge` field on `Config`
   - Remove `kind = "outdoor"` from `TargetConfig.kind` (only `"denon"` remains)
   - Remove outdoor-only fields: `plug_accessory`, `volume_max_db`, `volume_range_db`
   - Remove outdoor-specific validation in `_check_kind`
   - Remove `Secrets.homebridge_token`
   - Change `DEFAULT_CONFIG` to `Path("config/all_denon.toml")`
6. `src/stereo/doctor.py`: remove `HOMEBRIDGE_TOKEN` from `REQUIRED_ENV`, remove
   `check_homebridge` parameter from `run_checks`
7. `src/stereo/cli.py`: remove `HomebridgeRest` import and `_check_homebridge`, remove
   `check_homebridge` kwarg from the doctor call
8. `src/stereo/app.py`: remove `HomebridgeRest`, `OutdoorController`, `PlugSwitch` imports
   and all usage; remove the outdoor task; remove the `plug` parameter from `App.__init__`
9. `src/stereo/control/controller.py`:
   - Remove `OutdoorController` import and parameter
   - Remove the Zone 2 Kitchen mechanism: when `self._surround is None`, the Kitchen switch
     has no effect (log once at startup that the switch has no effect without `[amp.surround]`)
   - Remove `_kitchen_gates`, simplify `_kitchen_zone` (always MAIN)
   - Remove the `outdoor` routing in `_on_receiver`
   - Clean up `_nightly_blocker` (all targets are denon now)
10. `.env.example`: remove `HOMEBRIDGE_TOKEN`, change `STEREO_CONFIG` default
11. Update test infrastructure:
    - `tests/amp/rig.py`: `per_zone_config_data` no longer strips surround (it already removes
      it); `shipped_config_data("option1.toml")` calls change to `"all_denon.toml"`
    - `tests/conftest.py`: `option1_data` loads from `all_denon.toml` with driver set to IR and
      surround removed
    - `tests/serial/serial_rig.py`: default base changes to `all_denon.toml`
    - `tests/control/conftest.py` and `tests/control/rig.py`: remove FakePlug, OutdoorController
12. Update individual test files:
    - `tests/test_config.py`: remove option1-specific tests, update shipped config lists, remove
      outdoor-kind validation rules
    - `tests/test_doctor.py`: remove `HOMEBRIDGE_TOKEN` from env, remove `check_homebridge`
    - `tests/test_app.py`: remove plug/outdoor references, simplify AppRig
    - `tests/test_cli.py`: update config path references, remove homebridge from doctor checks
    - `tests/control/test_controller.py`: remove outdoor plug tests, remove option1 zone2 offset
      tests, update kitchen mechanism tests (Zone 2 mechanism gone)
    - `tests/ha/test_bridge.py`: update golden references if needed
    - Others that reference option1 or outdoor
13. Update docs:
    - `AGENTS.md`: Config row to `all_denon.toml`, remove `live.toml` reference
    - `README.md` (software): remove Homebridge section, update config list
    - `../README.md`: update "Current direction"
    - `BACKLOG.md`: close the "All speakers on the Denon" item

## Tests

- All existing tests pass on the new config base (`all_denon.toml` shaped)
- Config validation: `all_denon.toml` loads; outdoor-kind rules removed; surround with IR
  still rejected; both-zones target still works
- Doctor: `HOMEBRIDGE_TOKEN` no longer required; `check_homebridge` parameter gone
- Controller: Kitchen switch with no `[amp.surround]` logs and does nothing; all surround
  tests pass as before
- App end-to-end: no outdoor task, no plug wiring
