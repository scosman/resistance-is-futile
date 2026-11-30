# Live runbook: serial driver

The live stage of [`implementation_plan.md`](implementation_plan.md). The user runs Claude locally, SSH'd into the Proxmox host `cellar` (L0) and container 120 at 192.168.1.37 (L1 onward); Claude runs the commands, the user watches the amp and says what the display shows. Results go into `../../../TEST_RESULTS.md` under a "Serial" heading as each step finishes.

Safety for every step: levels sent stay at or below -30 dB unless the user asks; never above the zone's cap. Only CX901 ground and pins 3/4 are wired; the FTDI's VCC (red) is never connected. Pin numbers are counted as in `../../../../PLAN.md` (from the top of the p.94 foil drawing), not JST numbers.

## L0: hardware go/no-go (case open, on the host, no project code)

Wiring and meter steps: `../../../../PLAN.md` (case-open checklist). Expected from the research: pin 3 (amp TX) ≈ 5 V with the amp on, ≈ 0 V in standby (TXD1 held low in standby).

1. FTDI into `cellar`. Find it and hold it open with the right settings:
   ```bash
   lsusb -d 0403:6001; dmesg | tail -5; ls -l /dev/serial/by-id/
   ```
   ```bash
   dev=/dev/ttyUSB0; stty -F $dev 9600 cs8 -cstopb -parenb raw -echo -ixon -ixoff -crtscts -hupcl && exec 3<>$dev
   ```
2. **Listen** (adapter GND → pin 5, adapter RX (yellow) → pin 3; amp **on**): run, then the user turns the volume knob a few clicks and changes the input once:
   ```bash
   timeout 20 cat <&3 | od -An -c
   ```
   Expect `M V 4 5 5 \r`-style lines. Nothing: move RX to pin 4 and repeat. Nothing on either: stop here (stay on IR; candidates: the hidden 2Way Remote default or a model strap, see the research summary).
3. **Talk, queries only** (adapter TX (orange) → 1 kΩ → the other pin, the amp's RX):
   ```bash
   for q in 'PW?' 'ZM?' 'MV?' 'SI?' 'Z2?' 'MU?'; do printf '%s\r' "$q" >&3; timeout 1 cat <&3 | od -An -c; done
   ```
   Record each reply verbatim (this is the real `Z2?` shape). No reply to anything: swap TX/RX once, retry; still nothing: stop.
4. **Set and echo** (replies seen): take the two digits of main's `MV` reply from step 3 as `NN` (`MV455` → 45, `MV40` → 40), set 1 dB lower, then back (`NN`); Zone 2 the same with `Z2` if it is on:
   ```bash
   NN=45; printf 'MV%02d\r' $((NN-1)) >&3; timeout 1 cat <&3 | od -An -c
   ```
   Record whether the set is echoed and how fast (the user confirms the display moved).
5. **Standby and wake** (the go/no-go for "no IR fallback"):
   ```bash
   printf 'PWSTANDBY\r' >&3; timeout 3 cat <&3 | od -An -c
   ```
   ```bash
   printf 'PW?\r' >&3; timeout 2 cat <&3 | od -An -c
   ```
   ```bash
   printf 'PWON\r' >&3; timeout 8 cat <&3 | od -An -c
   ```
   Record: bytes at the standby transition (break/NULs?), whether `PW?` is answered in standby, whether `PWON` wakes the amp, and the wake burst. If `PWON` does not wake it: do the 2308CI ritual (amp on with the remote, `PWSTANDBY` from serial, check standby LED) and retry `PWON`. Still no wake: stop and decide (IR wake fallback becomes a follow-up project).
6. **Settle:** right after a wake, send `MV?` every 0.5 s until answered:
   ```bash
   printf 'PWSTANDBY\r' >&3; sleep 5; printf 'PWON\r' >&3; for i in $(seq 1 16); do sleep 0.5; printf 'MV?\r' >&3; timeout 0.3 cat <&3 | od -An -c; done
   ```
   The first answer's time sets `amp.serial.settle_s` (default 4.0).
7. `exec 3>&-`. Pass = replies, echo behaviour recorded, wake works. Close the case with the cable routed (user's choice, outside this spec).

## L1: bring-up in the container

1. On `cellar` (repo copied as for `--lirc`):
   ```bash
   ./proxmox/serial/host/install-host.sh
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
5. `runuser -u stereo -- stereo serial test-power` (from standby; it refuses if the amp answers `PWON`): record time to `PWON` and to the first answered `MV?`; set `amp.serial.settle_s` in `config/common.toml` if it differs from 4.0.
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
