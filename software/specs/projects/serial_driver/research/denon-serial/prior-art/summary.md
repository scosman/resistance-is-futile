# Prior art: open-source Denon serial/telnet control

Research date: 2026-11-30. (Saved by the manager from the subtopic agent's report; the harness blocked the agent's own write of this file.)

## Bottom Line

The closest prior art is `denon-rs232` 4.3.1, which Home Assistant's `denon_rs232` integration has used since HA 2026.5. It is an MIT-licensed asyncio serial library with an explicit AVR-2308CI model, the right one for the 888. It is also new: first commit 2026-03, marked Alpha, Bronze quality in HA, and only two issues ever filed.

Its design treats replies and unsolicited events as one stream. Every incoming line updates state, and a waiting query is answered by matching the prefix. Set commands are fire-and-forget, so state changes only when the amp echoes. It is missing exactly what our driver needs:
- a hold on all sends after PWON (it waits 3 s, and only before its own re-query; the AVR-888 document asks for 4 s before the next command)
- send pacing
- confirming that a set took effect
- an idle watchdog for an amp that goes silent
- automatic reconnect (HA reloads the config entry instead)

The telnet library `denonavr` (MIT) has the missing patterns: one command in flight with a 2 s wait for an echo with the same prefix, a 30 s `PW?` keepalive, and reconnect backoff from 0.5 s to 30 s.

Field reports add three points: old Denons silently ignore unsupported commands, a receiver in standby answers only `PW?`/`ZM?`, and commands must end with a bare CR. No report was found of dropped first bytes after wake or garbage at power-on.

## Key Findings

- **denon-rs232 timing: 2.0 s query timeout, 0.3 s pause after multi-reply queries, 0.8 s probe timeout, 3.0 s wait before re-querying after PWON.** Nothing else spaces commands; only a write lock serialises sends. ([repo](https://github.com/home-assistant-libs/denon-rs232); [deep](./denon-rs232-library.md))
- **The AVR-888 v5.4.0 document says: "Four seconds later, please transmit the next COMMAND after transmitting a power on COMMAND".** No implementation holds all sends for this. Later Denon documents say 1 s. ([888 PDF](https://assets.denon.com/documentmaster/us/avr-888serialprotocol_ver540.pdf))
- **Replies and events are not told apart; matching the prefix plus a parameter filter is enough.** `Z2?` returns power, source and volume lines under one prefix, and the first line once answered the power query wrongly. Fixed in PR #15, 2026-10. ([commit e230632](https://github.com/home-assistant-libs/denon-rs232/commit/e230632))
- **State is never set optimistically; it comes from the amp's echo.** This is denon-rs232's model, and also Crestron's xx08 module, which lists the 888 and says it provides "true feedback". The catch: callers never learn when a command was ignored.
- **Old Denons ignore bad commands without replying.** An AVR-3805 gave no reply to the half-step zone volume `Z1235` ([issue #6](https://github.com/home-assistant-libs/denon-rs232/issues/6)). Confirmation has to come from the echo or a follow-up query.
- **In standby the receiver answered only `PW?`/`ZM?`.** Every other query used up the full 2 s timeout, so startup took about 20 s and the zones showed "unavailable". The fix stops startup queries at the first timeout and re-queries on PWON. Seen on an AVR-3310CI/4310CI; the author warns it "may well differ per model" ([issue #10](https://github.com/home-assistant-libs/denon-rs232/issues/10), PR #11).
- **denon-rs232 only notices a lost link on EOF or an I/O error.** From the code, an unpowered amp on a live FTDI port would stay "connected" with stale state. The sibling library anthem-rs232 added a 60 s idle watchdog with 3 probe attempts. `denonavr` sends a keepalive after 30 s of silence and reconnects after 60 s.
- **End commands with a bare CR only.** openHAB uses a raw socket because a telnet client that "sends an extra newline char after each write … causes the connection to become unresponsive". A 2011 report on an AVR-3808CI says the same.
- **Flooding reports conflict.** AMX forum, 2008: with Denons, "only a few of those commands will be responded to" if 20 arrive in a second. C4 forums, 2012: a user ramped volume on an AVR-3808CI by sending about 11 `MVUP\r` back-to-back. Takeaway: pace sends and coalesce volume sets.
- **Volume encoding bugs in prior art.** `denonavr`'s telnet path drops half steps (`MV{int(v+80):02d}`) and would read `MV99` as +19 dB. The legacy HA `denon` integration would misread `MV455`. denon-rs232's encoder and parser are the ones to copy.
- **Licences.** MIT, fine to borrow: denon-rs232, anthem-rs232, denonavr, DenonPy. Apache-2.0: HA core. EPL-2.0: openHAB (re-derive facts rather than paste code). GPL-3.0: aamarioneta, jeffreymonroe. No licence stated: hajdbo, bluepixel00, bajansen. doucga claims MIT only in its README.
- **Other 2008-era serial projects are thin.** DenonPy (AVR-2308CI, MIT): handles lines split across reads, but writes several commands in one burst. hajdbo (AVR-3806): sleeps 2 s after PWON and only queries when the amp is on. doucga (AVR-2310CI, 2026): polls, discards incoming events with `reset_input_buffer()`, and says replies arrive in about 100 ms.

## Details

- [denon-rs232-library.md](./denon-rs232-library.md): a line-by-line read of denon-rs232 and the HA integration: constants, line framing, prefix matching, the zone-power fix, volume encoding, standby handling, connection lifecycle and teardown, the AVR-2308CI model entry and the test mock.
- [other-implementations.md](./other-implementations.md): denonavr telnet (pacing by confirmation, keepalive, backoff, the volume bugs); openHAB (no serial; regex line validation; startup queries 300 ms apart); legacy HA `denon`; a table of the small serial projects with licences, doucga in detail; Crestron xx08 notes.
- [field-quirks.md](./field-quirks.md): dated forum and issue reports grouped by quirk: silently ignored commands, standby, flooding, settling after power-on, lockups, CR-only endings and host tty traps; ends with what was searched for and not found.
- [lessons-for-driver.md](./lessons-for-driver.md): a comparison table of four implementations, 12 recommendations (confirm sets by echo, one command in flight with coalesced volume sets, a 4 s hold after PWON, modelling standby, an idle watchdog, reconnect) and a licence table.

## Open Questions / Gaps

- No Denon-specific report of a dropped first byte after wake, garbage at power-on, or bugs from lines split across reads (searched issue trackers; HA, openHAB, AMX, C4, Vera, RPi and Arduino forums; Tavily, Exa and WebSearch). The only "first frame eaten on wake" report is for Anthem. Needs bench testing on the CX901 UART.
- A Crestron groups.io thread about the "RS232 port locking up and requiring the Denon receiver to be hard power cycle" could not be opened (search snippet only, no model or date).
- No GitHub API access: PR discussions not read. HA's retry intervals after a failed setup (`ConfigEntryNotReady`) not researched.
- Left for the Denon protocol subtopic: whether 2008 units send `MVMAX`, whether the 888's Zone 2 accepts half steps, and the 50 ms command spacing. DenonPy includes a default maximum volume "in case max message never comes", a hint the 2308CI may not always send `MVMAX`.
- The jeffreymonroe project (AVR-4308CI) claims "the ending carriage return '\r' is not needed": unverified, contradicts the spec.

## Sources

- [home-assistant-libs/denon-rs232](https://github.com/home-assistant-libs/denon-rs232): v4.3.1, commit ee58668 (2026-10-17), MIT; issues [#6](https://github.com/home-assistant-libs/denon-rs232/issues/6) and [#10](https://github.com/home-assistant-libs/denon-rs232/issues/10).
- [HA denon_rs232 docs](https://www.home-assistant.io/integrations/denon_rs232/) and [source](https://github.com/home-assistant/core/tree/dev/homeassistant/components/denon_rs232) (Apache-2.0).
- [anthem-rs232](https://github.com/home-assistant-libs/anthem-rs232) (MIT, 2026).
- [ol-iver/denonavr](https://github.com/ol-iver/denonavr) (1.3.3 sdist, MIT).
- [openHAB denonmarantz](https://github.com/openhab/openhab-addons/tree/main/bundles/org.openhab.binding.denonmarantz) (EPL-2.0).
- [HA legacy denon](https://github.com/home-assistant/core/tree/dev/homeassistant/components/denon).
- Small serial projects: [DenonPy](https://github.com/scottrfrancis/DenonPy) (AVR-2308CI, 2021, MIT); [hajdbo](https://github.com/hajdbo/denon-rs232) (AVR-3806, 2019); [aamarioneta](https://github.com/aamarioneta/denon-rs232) (AVR-2308, GPL-3.0); [bajansen](https://github.com/bajansen/homeassistant-denon232) (AVR-3805, 2024); [bluepixel00](https://github.com/bluepixel00/HomeAssistant_Denon_RS232) (2020); [doucga](https://github.com/doucga/denon232) (AVR-2310CI, 2026-09); [jeffreymonroe](https://github.com/jeffreymonroe/denon.serial.test) (AVR-4308CI, 2024, GPL-3.0).
- Protocol documents: [AVR-888 protocol v5.4.0](https://assets.denon.com/documentmaster/us/avr-888serialprotocol_ver540.pdf) and [AVR-2312CI v7.5.0](https://assets.denon.com/documentmaster/master/avr2312ci_avr2312_protocol_v750.pdf).
- [Crestron xx08 module help](https://applicationmarket.crestron.com/content/Help/Denon/denon_avr-xx08_help.pdf) (read via Tavily).
- Forums: [AMX 2008](https://proforums.harman.com/amx/discussion/4824/denon-2309-via-rs232-for-newbie); [C4 2012](https://www.c4forums.com/forums/topic/11608-denon-av-receiver-rs-232/); [Vera 2011](https://community.ezlo.com/t/vera-luup-control-of-denon-a-v-receiver-over-serial-ethernet/167791); [openHAB 2015](https://community.openhab.org/t/denon-avr4308-and-oh-1-7-can-get-status-but-commands-are-ignored/5486); [RPi 2013](https://forums.raspberrypi.com/viewtopic.php?t=48484); [HA community](https://community.home-assistant.io/t/older-denon-avr-with-rs232/211985?page=2).
- [alsak0de telnet notes](https://github.com/alsak0de/marantz-denon-mqtt/blob/main/docs/telnet/MARANTZ_DENON_TELNET_PROTOCOL.md) (modern units).
- Blocked hosts in this session's network: `groups.io`, `applicationmarket.crestron.com`.
