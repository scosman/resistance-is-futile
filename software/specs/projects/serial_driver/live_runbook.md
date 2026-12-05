# Live runbook: serial driver

The live stage of [`implementation_plan.md`](implementation_plan.md). The user runs Claude locally, on their Mac or SSH'd into the Proxmox host `cellar` (L0) and container 120 at 192.168.1.37 (L1 onward); Claude runs the commands, the user watches the amp and says what the display shows. Results go into `../../../TEST_RESULTS.md` under a "Serial" heading as each step finishes.

## Status and handoff (2026-12-05, evening)

For the next session (Claude running locally; SSH to container 120 only, never to the host `cellar`: the user runs host commands).

- **L0, L1 done; L2 mostly done; the service runs on serial** (`amp.driver = "serial"`, the shipped default since L3; container checkout on `claude/inspiring-shannon-ls18nj`). The IR transceiver is unplugged. Results: `../../../TEST_RESULTS.md` (Serial L0, L1, L2).
- **Left in L2:** the remote check (Zone 2 off while playing stays off; an input change at the amp stays), with the user at the amp; the nightly job (read the log on 2026-12-06). The mains check is skipped (the user: a mains flip is hard on the stereo; Fix is the recovery).
- **L3:** shipped default flipped to serial (`config/common.toml`, approved by the user), `live.toml` override removed; then main merged and a PR opened.
- **Open defects and findings:** [`backlog.md`](backlog.md), the three "From L2" items (a lost first `PW?` after a replug leaves the service on "standby"; the amp answers `PW?` in standby; log the service's own power commands at INFO), plus the settle-model item from L0.

Safety for every step: levels sent stay at or below -30 dB unless the user asks; never above the zone's cap. Only CX901 ground and pins 3/4 are wired; the FTDI's VCC (red) is never connected. Pin numbers are counted as in `../../../../PLAN.md` (from the top of the p.94 foil drawing), not JST numbers.

## L0: hardware go/no-go (case open, no project code)

Runs on `cellar` or on a Mac on the bench (the amp brought up for the wiring): only bash, `stty`, `od` and `perl`, through [`../../../proxmox/serial/l0.sh`](../../../proxmox/serial/l0.sh) (on `cellar`, from where `proxmox/` was copied). Each `l0.sh` call opens and configures the port itself: Claude's commands each run in a fresh shell, so a port held open by one command (`exec 3<>…`) is gone in the next, and macOS may reset the port settings on close. It picks the one FTDI adapter (`/dev/serial/by-id/usb-FTDI_*` or `/dev/ttyUSB0` on Linux, `/dev/cu.usbserial-*` on macOS; `DEV=…` overrides), sets 9600 8N1 raw with echo off (echo would send every amp line straight back to it as a command), and refuses levels above -30 dB unless `FORCE=1`. On a Mac no driver install is needed (macOS ships one for FTDI); a USB-C port needs an A-to-C adapter. The commands below run from `proxmox/serial/` (in the repo: `stereo_v2/software/proxmox/serial/`).

Wiring and meter steps: `../../../../PLAN.md` (case-open checklist). Expected from the research: pin 3 (amp TX) ≈ 5 V with the amp on, ≈ 0 V in standby (TXD1 held low in standby).

1. Plug in the FTDI. Find it and record its USB serial number (L1's udev rule uses it):
   ```bash
   ./l0.sh find
   ```
2. **Listen** (adapter GND → pin 5, adapter RX (yellow) → pin 3; amp **on**): run, then the user turns the volume knob a few clicks and changes the input once:
   ```bash
   ./l0.sh listen 20
   ```
   Expect `M V 4 5 5 \r`-style lines. Nothing: move RX to pin 4 and repeat. Nothing on either: stop here (stay on IR; candidates: the hidden 2Way Remote default or a model strap, see the research summary).
3. **Talk, queries only** (adapter TX (orange) → 1 kΩ → the other pin, the amp's RX): sends `PW?` `ZM?` `MV?` `SI?` `Z2?` `MU?` and prints each reply:
   ```bash
   ./l0.sh query
   ```
   Record each reply verbatim (this is the real `Z2?` shape). No reply to anything: swap TX/RX once, retry; still nothing: stop.
4. **Set and echo** (replies seen): take the two digits of main's `MV` reply from step 3 as `NN` (`MV455` → 45, `MV40` → 40), set 1 dB lower, then back; Zone 2 the same with `Z2NN` if it is on. With `MV45`:
   ```bash
   ./l0.sh send MV44
   ```
   ```bash
   ./l0.sh send MV45
   ```
   Record whether the set is echoed and how fast (the user confirms the display moved).
5. **Standby and wake** (the go/no-go for "no IR fallback"):
   ```bash
   ./l0.sh send PWSTANDBY 3
   ```
   ```bash
   ./l0.sh send 'PW?' 2
   ```
   ```bash
   ./l0.sh send PWON 8
   ```
   Record: bytes at the standby transition (break/NULs?), whether `PW?` is answered in standby, whether `PWON` wakes the amp, and the wake burst. If `PWON` does not wake it: do the 2308CI ritual (amp on with the remote, `PWSTANDBY` from serial, check standby LED) and retry `PWON`. Still no wake: stop and decide (IR wake fallback becomes a follow-up project).
6. **Settle:** standby, 5 s, `PWON`, then `MV?` about every 0.5 s for 8 s, each labelled with its time since `PWON`:
   ```bash
   ./l0.sh settle
   ```
   L0 result: queries answered from +0.2 s, but sets ignored until 6.1 s (`./l0.sh wake-set MV40`, 5 runs, 6.09–6.15 s); `amp.serial.settle_s` = 6.5.
7. Pass = replies, echo behaviour recorded, wake works. Close the case with the cable routed (user's choice, outside this spec).

## L1: bring-up in the container

1. On `cellar` (repo copied as for `--lirc`), with the FTDI plugged in:
   ```bash
   ./proxmox/serial/host/install-host.sh --serial-number ABBLF71X
   ```
   ```bash
   ./proxmox/serial/lxc/serial-passthrough.sh 120 && pct reboot 120
   ```
2. In the container: update the checkout, re-run `install.sh` (dialout group, unit change), `systemctl daemon-reload`. The service keeps running on IR.
3. Checks:
   ```bash
   ls -l /dev/stereo-serial/denon-serial && runuser -u stereo -- stereo serial query
   ```
   ```bash
   runuser -u stereo -- stereo serial listen --seconds 20
   ```
   (user turns the knob, presses Zone 2 on/off on the remote)
4. Real formats: compare every line seen in L0/L1 with `protocol.parse` (the `stereo serial` tools print how each received line parses; `(not parsed)` marks the lines it ignores); any mismatch → fix the parser and its golden test, commit, re-run.
5. `runuser -u stereo -- stereo serial test-power` (from standby; it refuses if the amp answers `PWON`): record time to `PWON` and to the first answered `MV?`; the default `amp.serial.settle_s` is 6.5 from L0 (sets ignored until 6.1 s after `PWON`, queries answered at once); `test-power`'s "settle" is the first answered `MV?`, so it reads ~0.2 s on the real amp until the backlog item lands.
6. `runuser -u stereo -- stereo serial test-volume --zone both` (amp on with both zones on, e.g. `stereo serial send Z2ON`; the tool refuses otherwise): jumps -50, -40, -60, -45 dB per zone, holding 2 s after each (`--hold-s`); the user confirms each display value; record latencies.
7. Unplug/replug the FTDI on the host while `stereo serial listen` runs: expect `link down`, then `link up` within ~2 s of replug, no container restart.

## L2: the full app on serial (`config/live.toml` only)

1. Set `amp.driver = "serial"` in `config/live.toml` (plus `settle_s` if L1 measured one), `systemctl restart stereo`, `stereo doctor` clean (IR checks skipped), `journalctl -u stereo -f` in a second pane.
2. Checklist (user observes; Claude reads the log):
   - Play from standby: amp wakes, both zones on, CD, exact levels within ~0.5 s of the settle; Zone 2 = main − 11.5 dB (rounded to whole dB).
   - iPhone volume: big jump (≈30% → 80%) lands as one command per zone; the user reports how fast it feels.
   - Siri "set volume to 50": exact.
   - Knob up on the amp: HA Record Volume / state follow; no fight; next phone volume press sets an exact level again.
   - Remote: Zone 2 off while playing → stays off; input change at the amp → stays.
   - Record player on/off (HA): input phono, Record Volume slider exact; knob updates the slider.
   - Pause → 5 min → standby: resume level set, zones off, `PWSTANDBY`; plug shows low power.
   - Resume from standby: wake, settle, audio back.
   - HA Fix: re-read and reassert.
   - Unplug FTDI 10 s: "Amp connected" off in HA, back on after replug; next volume change works.
   - Amp mains off/on (smart plug): unknown → recovers without a restart.
     Expected behaviour: the cut shows within the keepalive (≤ 30 s): "Amp connected" off, state unknown. While playing (a zone desired on), the driver polls with `PWON` every 5 s, so when power returns the amp wakes and the session comes back on its own. While idle (nothing wanted on) it polls `PW?`; an amp silent in standby can't answer that, so "Amp connected" stays off and the state unknown until the next play wakes it. That is expected, not a fault. Also check here whether the amp brings back on `PWON` the zones it had on (the driver switches back off any zone that was off before its wake).
   - Nightly: next morning's log shows the nightly job done with no commands.
3. Fix anything found (through `/spec task` or a backlog item), repeat the affected checks.

## L3: switch over

1. `config/live.toml` stays on serial. Unplug the MCE IR transceiver; `stereo doctor` still clean; one more play/volume/standby round.
2. Update `TEST_RESULTS.md`, `../../../BACKLOG.md` (close "Serial (RS-232) volume control" and the IR speed items; keep the IR rollback note), `../../../../README.md`, `../../../README.md`.
3. Flipping the shipped default (`config/common.toml` `amp.driver = "serial"`) waits for the user's approval: a separate step.
