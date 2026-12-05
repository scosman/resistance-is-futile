---
status: complete
---

# Functional Spec: Serial driver

Control the AVR-888 over its UART (CX901, 9600 8N1, the Denon ASCII protocol) instead of IR, behind a setting. Overview: [`project_overview.md`](project_overview.md). Protocol facts: [`research/denon-serial/summary.md`](research/denon-serial/summary.md).

## Goals

1. **Speed:** a volume change lands on the amp as one exact command, on main and Zone 2. Target: the amp's display shows the new level within 0.5 s of the AirPlay volume event, for any size of change (IR today: ~1 dB/s, 10–20 s for big moves).
2. **Full switch:** volume, zone power, standby and inputs all go over serial, so the IR transceiver can be unplugged.
3. **Two-way sync:** what the amp reports is the state. Changes made at the amp (knob, remote, front panel) are adopted, never fought.
4. **Safe rollout:** shipped with `amp.driver = "ir"`; switching is one setting; IR stays as the rollback.

## Non-goals

- No IR wake fallback (only if live testing shows serial can't wake the amp; then a follow-up).
- No ramps: jumps are instant.
- No volume policy changes: the curve, the cap, the Option 1 Zone 2 offset and ownership rules stay in the Controller as they are.
- P2, not in this project: HA sensors for the amp's real state; pushing knob changes back to the iPhone's slider; Zone 2 volume slider.

## The driver setting

- `amp.driver = "ir" | "serial"`, default `"ir"` (shipped default stays `"ir"` until the user approves the flip, a later phase).
- `"ir"`: behaviour identical to today (the IR logic moves below the new amp interface; see the architecture).
- `"serial"`: the serial driver. The `[ir]` section is then optional and the IR transceiver need not be present (`stereo doctor` doesn't check it).

## Behaviour under `amp.driver = "serial"`

### Startup

- Open the port and read the amp's full state: power, main zone on/off, main level, main input, Zone 2 on/off, Zone 2 level, Zone 2 input.
- No reply to `PW?` at startup means standby (it can't answer then) or no power; either way the driver treats the amp as in standby with zone levels and inputs unknown, and reads them after the next wake. The link counts as connected while the port is open; "Amp connected" goes off only when a wake gets no reply (below).
- Nothing is sent until the Controller asks (same as today: zones are held until something takes or releases them). Because the state is read, the slow "state unknown" path is gone: a held zone always starts with desired = what the amp reports.
- Saved amp state from `.state/` is ignored under serial (the amp is the source of truth). Policy state (last levels, AirPlay volumes, record player) still restores.

### Volume

- Each desired level change for a zone sends one absolute set (`MV` for main, `Z2` level for Zone 2). Latest wins: while one command is in flight, newer targets replace older ones; at most one command is outstanding at a time, with the protocol's minimum spacing between commands.
- No debounce beyond that: a slider drag produces a stream of sets at the protocol's pace, each one the latest target.
- Levels are the zone's own granularity: main 0.5 dB (`MV455` = -34.5 dB), Zone 2 whole dB only (`Z2` takes two digits, -70 to +18 dB); config `step` already says so (main 1, Zone 2 2 half-dB) and the Controller quantizes to it.
- The amp's own reports confirm each set; a set the amp silently ignores (old Denons don't reply to bad commands) is caught by a follow-up query (see Link and amp failures).
- Defense in depth: the driver refuses (SafetyError, fail-stop) any level above the zone's `cap_db`, as the IR driver does.

### Zone power and standby

- Zone on: main and Zone 2 independently, from standby or with the other zone on. From standby the driver sends `PWON` first, then waits the settle before any other command (the protocol document asks for 4 s after `PWON`; `amp.serial.settle_s`, default 5.5: on the bench the amp ignored sets until 4.2–5.2 s after `PWON`). With the amp already on, a zone on is immediate.
- Zone off: per zone (`ZMOFF`, `Z2OFF`). When the last zone goes off the driver sends `PWSTANDBY` (a zone off alone leaves the chassis on, per field reports on the 2308), unless the amp already reports standby.
- In standby the amp's transmit line is held low (service manual pin table), so it can hear `PWON` but can't answer until it wakes. Under serial, "no replies while the amp reports standby" is normal, not a link failure: the driver knows the amp is in standby from the last `PWSTANDBY` it saw or sent.
- Before a zone goes off, the driver sets it to its desired (resume) level, so the next power-on (Power On Level = Last) never starts loud. One command, invisible to the user. This replaces the IR "standby repair".

### Inputs

- Main and Zone 2 inputs set by name (`SI…` for main, Zone 2's source command), mapped from the config's input names (`cd`, `dvd`, `phono`, …). The record player switch works the same way it does today.

### Changes made at the amp (two-way sync)

- The amp's reports (its own messages when something changes, or polling where it doesn't report; see the architecture) update the state: level, zone power, input.
- The driver never re-sends to undo a change made at the amp. It only sends when the Controller's desired state changes, plus the resync cases below.
- The Controller adopts an external level change into its level target for that zone, clamped to the curve (at most 100%, i.e. `cap_db`; at least 0%), so the HA Record Volume slider shows it and it is saved. Adopting never sends anything: an amp above the cap stays where the knob put it. The next AirPlay volume change sets an exact level from the AirPlay volume again (also how a level above the curve's 100% recovers).
- In Option 1, a knob change on main doesn't move Zone 2 (Zone 2 follows on the next AirPlay change).
- A zone switched off at the amp stays off until the Controller next turns it on (e.g. the next play after it went to standby). A zone switched on at the amp is left alone (as today).

### HA Fix button and nightly reset

- **Fix:** re-read the amp, then set every zone that is on to its desired level and input (the one time the driver deliberately overrides the amp's state; it's the user's explicit request).
- **Nightly reset:** nothing to do under serial (no drift). The job completes at once and is recorded as done. Disabling the nightly schedule stays possible in config (`schedule.nightly_reset = ""`) for either driver.

### Link and amp failures

- **Port missing or unplugged:** "Amp connected" goes off in HA; the driver retries opening every 2 s; on reconnect it re-reads the full state, then sends whatever the Controller wants that differs from what it last confirmed.
- **Amp not answering while it should be on** (no reply within 10 s of a `PWON`, or a query unanswered while the amp is on: mains off, cable off the board): after the reply timeout the driver marks the state unknown and the link "not connected", keeps polling `PW?` every 5 s, and on the first reply re-reads everything. While idle and on, the driver sends `PW?` after 30 s of silence as a keepalive.
- **A command not confirmed** (no reply within the timeout): retried up to 2 more times, then logged; the state stays what the amp last reported, and the next desired change or a Fix tries again.
- **Garbage or unknown lines:** logged at debug and ignored.

## Probe and test tools (`stereo serial …`)

All refuse to run while `stereo.service` is active unless `--force` (the port is exclusive), like the IR tools.

| Command | Does |
| --- | --- |
| `stereo serial listen [--seconds N]` | Opens the port, prints every received line with a timestamp (ms) and the raw bytes. Sends nothing. For the go/no-go: turn the knob, watch. |
| `stereo serial send <cmd> [--wait-ms N]` | Sends one raw command (CR appended), prints what comes back for `--wait-ms` (default 500). A volume set above the zone's cap is refused. |
| `stereo serial query` | Reads and prints the full parsed state (the startup read). |
| `stereo serial set <zone> <dB>` | One exact level (cap checked), prints time to the amp's confirmation. |
| `stereo serial test-volume` | Jump pattern per zone (e.g. -50 → -40 → -60 → -45 dB, all below -30 dB), prints per-jump confirmation latency; the user checks the display. |
| `stereo serial test-power` | From standby: power on, measure until the amp accepts and confirms a volume set; then off. Prints the settle. |

## Install and doctor

- `create-container.sh --serial`: host udev symlink `/dev/denon-serial` for the FTDI adapter, passed into the container (the `--lirc` pattern); a script does the same for an existing container.
- `install.sh`: the `stereo` user can open the port.
- `stereo doctor` under serial: device present, opens, the amp answers `PW?` (warn, not fail, if the amp is unplugged); IR checks skipped.
- HA: the "IR connected" entity becomes "Amp connected" (the active driver's link).
- `stereo run --dev` with `amp.serial.device = "fake"` runs against an in-process fake amp.

## Live stage (with the user)

The user runs Claude locally, SSH'd into container 120; Claude runs the commands, the user watches the amp. Every step's commands are written in the implementation plan before the stage starts.

- **L0 hardware go/no-go** (case open, no project code needed): meter checks (pin 5 to chassis, pins 3/4 not shorted to ground, DC volts on all pins in standby and on); FTDI on the host; listen on pin 3 while turning the knob; then queries only (`PW?`, `MV?`, `Z2?`, `SI?`) through 1 kΩ on pin 4. No reply after trying both pins: stop, stay on IR.
- **L1 bring-up:** passthrough into container 120, `stereo doctor`, `stereo serial listen/query`; standby behaviour (does the amp answer and wake over serial from standby?), real reply formats and timing recorded in `TEST_RESULTS.md`, fixes to parsing if the real formats differ.
- **L2 full app on serial** (`live.toml` only): power on from standby, exact volume both zones, inputs, record player, standby, Fix, knob/remote adoption, link unplug/replug, amp mains off/on, and the speed the user sees.
- **L3 switch-over:** `live.toml` stays on serial, IR transceiver unplugged, docs and backlog updated. Flipping the shipped default is a separate step after the user approves.

## Safety during live tests

- Every level a tool or test sends is at or below -30 dB unless the user asks otherwise, and never above the zone's cap.
- L0 sends only queries until replies are seen.
