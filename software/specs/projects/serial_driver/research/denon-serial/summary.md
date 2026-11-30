# Research: Denon AVR-888 serial control

Research date: 2026-11-30. Feeds the `serial_driver` project: a 5V FTDI FT232R USB-TTL adapter on the AVR-888's CX901 header (UART1, 9600 8N1), giving exact "set to X dB" on main and Zone 2 plus power and input, in place of IR stepping. (Saved by the manager from the summary agent's report; the harness blocked the agent's own write.)

## Bottom Line

The driver is buildable from documented facts, but five behaviours it depends on are documented nowhere and need a bench session on the real amp. Denon's protocol Ver. 5.4.0 for the AVR-888 has the same text as the AVR-2308CI edition. Commands are ASCII lines ending in a bare CR. Main volume is `MV` + (dB+80), with a trailing `5` for half steps (`MV455` = -34.5 dB). Zone 2 takes whole dB only (`Z210`–`Z298`). Replies and unsolicited events look identical, so the driver must run a single reader that updates state from every line and confirms each set by the next matching line, or by a follow-up `?`. Use `serialx` (pin `>=1.15.1,<2`) for transport. Home Assistant moved off the pyserial family to it in 2026.5, and its new `denon_rs232` integration (via the MIT-licensed `denon-rs232` library, which has an AVR-2308CI model) is the closest prior art: copy its parsing and encoding, not its timing or lifecycle. The driver has to add a 4 s hold after `PWON`, one command in flight, coalesced volume sets, an idle watchdog and automatic reconnect. On the Proxmox side, don't reuse the `--lirc` bind-mount pattern, because a bound `/dev` node dies on every unplug. Use a host-maintained `mknod` node in a bind-mounted directory, created by a udev-triggered script.

## Key Findings

- **The 888 document is the 2308CI document.** Ver. 5.4.0, same tables and typos; only the model name differs. ([Denon protocol](./denon-protocol/summary.md))
- **Simple framing; replies can't be told from events by their form.** 2-character command, up to 25 parameter characters, then CR; 135 bytes max; no LF. A RESPONSE "should" come within 200 ms and has the same form as an EVENT, so every line updates state. ([Denon protocol](./denon-protocol/summary.md), [Prior art](./prior-art/summary.md))
- **No command-spacing rule, no `MVMAX`, nothing on whether a set is echoed** in the 2007 document. The 50 ms rule first appears in 2015 documents. Prior art relies on echoes; one AVR-2308 field log suggests they happen, but nothing confirms it for `MV`/`Z2`.
- **Power on is slow and noisy.** Rule K: wait 4 s after `PWON` (later documents 1 s; denon-rs232 3 s; Crestron ~5 s). A real AVR-2308 sent an unsolicited burst on wake including an undocumented prefix (`PSFRONT A`) and duplicates. The parser must ignore unknown prefixes.
- **A zone off does not power the amp down.** `ZMOFF`/`Z2OFF` leave the chassis on; use `PWSTANDBY`.
- **Old Denons ignore bad commands without replying.** Sets need a bounded wait for the echo, then one `?` query rather than a blind resend. ([Prior art](./prior-art/summary.md))
- **Prior-art volume encoders have bugs** (`denonavr` drops half steps, reads `MV99` as +19 dB; legacy HA `denon` misreads `MV455`). denon-rs232's encoder and parser are correct and MIT.
- **serialx is the transport.** Pure Python, runs on 3.14, `OSError(EIO)` on unplug, `FileNotFoundError` reopening a vanished node, real async `tcdrain`, exclusive lock, FTDI low latency by default. The pyserial family and aioserial are frozen. ([Async serial](./async-serial-python/summary.md))
- **Tests can use an `os.openpty()` fake amp.** Closing the master takes the same kernel hangup path as a real unplug. Put the slave in raw mode (else CR arrives as LF). No baud timing: inject a clock.
- **A plain bind of `/dev/ttyUSB*` dies on unplug, and `devN:` blocks container start without the adapter.** Recommended: udev rule on the FTDI serial number; a systemd oneshot `mknod`s the node in `/var/lib/stereo-serial/` (`100000:100020`, 0660), bind-mounted at `/dev/stereo-serial/`. ([LXC passthrough](./lxc-serial-passthrough/summary.md))
- **The host must not claim the adapter.** brltty claims `0403:6001`; ModemManager is handled by `ID_MM_DEVICE_IGNORE`. The install script should check.

## Implications

- **Four link states, not two:** connected; adapter unplugged (EIO, then `FileNotFoundError` or an open error on a node with no device behind it); amp unpowered or silent (only a reply timeout or watchdog can tell); amp in standby. Treat any open error as "unplugged" and back off.
- **Standby needs its own model.** Expect a break or NUL bytes when the amp enters standby; a silent or low line is not an unplug. In standby send only `PWON` (perhaps `PW?`/`ZM?`); no startup queries until the amp has woken and the 4 s hold has passed.
- **Sending rules.** One command in flight, released by the matching line or ~0.5–1 s timeout; a small minimum gap (50 ms, cautious); coalesce volume sets to the latest target; never send `MV`/`Z2` volume to a zone that is off; clamp Zone 2 to whole dB, -70 to +18 dB.
- **Borrowing code.** denon-rs232 (MIT) tables, encoder and parser; openHAB is EPL-2.0 (re-derive facts); avoid GPL/unlicensed small projects.
- **Repo changes.** `--serial` in `create-container.sh` and `install.sh` alongside `--lirc`; `SupplementaryGroups=dialout` in `stereo.service`.

## Conflicts and Uncertainty

- **What a standby amp answers.** An AVR-3310CI/4310CI answered `PW?`/`ZM?` in standby; the 888's pin table shows TX held low in standby (hear `PWON`, can't reply). Different models, and the pin-table reading is an inference partly contradicted by another row. Leans "silent in standby"; unresolved.
- **Wait after `PWON`:** 4 s (888 doc), 3 s, ~5 s, 1 s. Use 4 s; confirm on the bench.
- **Echo of set commands:** prior art depends on it; the document never promises it; one `Z2ON` echo log.
- **Flooding:** AMX 2008 (most of 20/s dropped) vs C4 2012 (~11 back-to-back `MVUP` fine). Pacing is cheap insurance.
- **Unplug error with a persistent node:** with the recommended LXC setup the node stays, so reopening probably fails with `ENXIO`, not `FileNotFoundError` (kernel source, untested). Reconnect must accept both.
- **`MVMAX`:** in no 2007–2009 document; DenonPy's fallback hints some unit sent one. Don't depend on it.
- **"Half duplex" vs "COMMAND is receivable also during transmission of EVENT":** contradictory; one command in flight sidesteps it.

## Gaps

Nothing was tested on the real amp, the FT232R or the Proxmox host. A bench session closes most gaps:

- **Serial in standby:** does `PWON` wake the 888 over CX901? Does anything reply in standby? What appears on the line at the standby transition? The 2308CI setup ritual and the 888's missing "2Way Remote" item bear on this; the firmware default and a possible SET_OPTION strap are unknown.
- **Undocumented reply behaviour:** echo of `MV`/`Z2` sets; `Z2?` reply shape; `MVUP` step; event latency; whether each knob step sends an event; volume accepted for a zone that is off; Volume Limit and mute interaction.
- **Field quirks:** no Denon report of a dropped first byte after wake, garbage at power on, or split-line bugs; watch the capture.
- **Host and container:** `ftdi_sio` present, brltty/ModemManager absent, oneshot re-runs on every replug, the error for a node with no device, whether the cgroup allow line is needed.
- **Unplug on a real adapter:** verified only via pty hangup; a five-minute pull test confirms it, plus the latency timer and `tcdrain` timing.
- **Sources not opened:** downloads.denon.com, manualowl.com, forum.proxmox.com, groups.io and the Crestron site were blocked or partial; text came through search-tool extracts. GitHub PR discussions not read.

## Subtopics

- [Denon protocol](./denon-protocol/summary.md): Ver. 5.4.0 for the 888/2308CI quoted: framing, `PW`/`ZM`/`MV`/`MU`/`SI`/`Z2` syntax and ranges, the 4 s rule, standby from the service manual, 24 ambiguities.
- [Prior art](./prior-art/summary.md): denon-rs232 and the HA integration, denonavr, openHAB, small 2008-era projects, field quirks, licences.
- [Async serial in Python](./async-serial-python/summary.md): serialx vs the pyserial family, aioserial and raw termios; unplug; drain vs `tcdrain`; pty tests.
- [LXC serial passthrough](./lxc-serial-passthrough/summary.md): udev symlink, `devN:` vs raw bind vs host-maintained node, ownership, ModemManager/brltty, the proposed `--serial`.
