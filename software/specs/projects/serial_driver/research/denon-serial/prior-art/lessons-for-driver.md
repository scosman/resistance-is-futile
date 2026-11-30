# Lessons for our AVR-888 serial driver

Research date: 2026-11-30. This is a synthesis of [denon-rs232-library.md](./denon-rs232-library.md), [other-implementations.md](./other-implementations.md) and [field-quirks.md](./field-quirks.md). Items marked **(recommendation)** are my inference from the prior art, not something any source prescribes.

## Comparison table

| Concern | denon-rs232 4.3.1 (serial, asyncio) | denonavr 1.3.3 (telnet, asyncio) | openHAB denonmarantz (telnet) | doucga denon232 (serial, sync polling) |
|---|---|---|---|---|
| Framing | buffer, split on `\r`, ascii `errors="replace"`, strip | buffer, partition on `\r`, utf-8, drop undecodable lines | `readLine()` + regex `^([A-Z0-9]{2})(.+)$` | `read_until(b"\r")`, 150 ms timeout |
| Query timeout | 2.0 s | 2.0 s confirm (0.2 s at startup) | none (fire-and-forget) | 150 ms inter-line |
| Command spacing | none (write lock only); 0.3 s after multi-reply `?` | one in flight; wait for same-prefix echo or timeout | 300 ms only in the startup burst | 50 ms write→read, then read until silence |
| After PWON | re-query state after 3.0 s; other sends not gated | not gated | not gated | not gated |
| Reply vs event | same path; pending future resolved by prefix (+ param filter for zone power) | same path; confirmation by event prefix | same path | discards events (`reset_input_buffer`) |
| Echo after set | not optimistic: state changes only on echo | not optimistic: callbacks on echo | not optimistic | optimistic UI update |
| Standby | stop startup queries at first timeout; re-query on PWON | n/a | n/a | n/a |
| Link loss detection | EOF / read or write exception only; no watchdog | 30 s keepalive `PW?`, reconnect after 60 s silence | 60 s socket timeout + bare `\r` write | write exception (reconnect path likely broken) |
| Reconnect | none in library; HA reloads config entry | 0.5 s → 30 s exponential backoff | fixed 60 s | 10 s cooldown, retried on next poll |
| Licence | MIT | MIT | EPL-2.0 | README says MIT, no LICENSE file |

## Practical lessons

1. **Use one reader, push-first, no reply/event distinction.** Both mature async libraries run a single reader task that parses every line into state and resolves any waiting query whose prefix matches. The spec says RESPONSE has the same format as EVENT, so there is nothing to tell them apart by. Our `set(volume=X)` should send `MVxx` and then wait for the next `MV…` line, whether it is the "echo" or a coincident knob event. **(recommendation)** Treat "an MV line arrived within T after the send" as confirmation. If its value ≠ requested, the knob won, or the amp clamped or rounded.

2. **Make set commands confirmable, with bounded waits, and never retry blindly.** denon-rs232 is fire-and-forget, so callers never learn that a command was ignored, which is exactly the failure in issue #6 (3805 silently ignoring `Z1235`). denonavr waits up to 2 s for a same-prefix echo but only logs a timeout. **(recommendation)** Await the echo with roughly a 0.5 to 1 s timeout (the spec bound is 200 ms for RESPONSE; doucga observed about 100 ms on a 2310CI). On timeout, query (`MV?`) once to learn the truth, rather than re-sending, so that we cannot double-apply a relative command. Absolute commands (`MV455`, `Z245`) are idempotent, so one retry is safe for them.

3. **Pace outbound commands with a single in-flight slot.** Prior art ranges from "no spacing at all" (denon-rs232, DenonPy) through 50 ms (doucga) and 300 ms (openHAB startup) to "wait for echo" (denonavr). 2008-era integrators reported lost presses under flooding (AMX 2008) but also success with bursts (C4 2012, 3808CI). **(recommendation)** Use an asyncio queue with one command in flight, released by the echo or by a short timeout, plus a minimum gap such as 50 ms (whatever the Denon protocol subtopic confirms). Coalesce queued volume sets to the latest target, so a slider drag sends one `MVxx` rather than twenty.

4. **Gate everything for 4 s after PWON on the 888.** The AVR-888 v5.4.0 document says "Four seconds later, please transmit the next COMMAND after transmitting a power on COMMAND". denon-rs232 waits only 3 s, and only for its re-query. Nobody gates all sends. **(recommendation)** Hold the queue for ≥4 s after sending `PWON` and after seeing an unsolicited `PWON` (front-panel or IR power-on). Then re-query state.

5. **Expect standby to answer almost nothing.** Per denon-rs232 #10/#11, a standby receiver answered only `PW?`/`ZM?` (AVR-3310CI/4310CI), and each other query burned the full timeout. Model "unknown (standby)" explicitly. Do not mark Zone 2 unavailable just because `Z2?` went unanswered in standby. Re-query on `PWON`. Whether `Z2ON` from standby works on the 888 is for the protocol subtopic and the bench.

6. **Multi-line replies: match on parameter shape.** `Z2?` returns power, source and volume lines under one prefix (denon-rs232 PR #15). `MV?` may also emit `MVMAX …` (and some units `MVMIN`). Classify by grammar: `ON|OFF` → power; `\d{2,3}` → volume; known source names → source; `MU…` → mute. Drop anything that does not fit (openHAB's regex approach), and log it.

7. **Volume codec edge cases to copy or avoid.** Use denon-rs232's `parse_volume_param`/`volume_to_param` as the base (MIT): `MV80` = 0 dB, `MV805` = +0.5, `MV005` = −79.5, `MV00` = −80, `MV99` = "---"/min. Avoid denonavr's telnet `int(volume+80)` truncation (it drops half steps) and its `"99"` → +19 dB parse. Zone half-step support is per model (3805: none). Bench-test it on the 888 before relying on `Z2xx5`.

8. **Terminate with bare CR. Keep one long-lived open.** Two independent sources (openHAB code comment; Vera 2011, 3808CI) report lockups when anything other than `\r` follows a command. The RPi 2807 report shows per-command `echo > /dev/ttyUSB0` failing where a held-open `screen` session worked. Open once, set termios, and keep it open (details in the Async serial subtopic).

9. **Detect a silent amp, not just a dead port.** On a direct FTDI link, amp mains loss or a CX901 fault produces no EOF. denon-rs232 would sit "connected" with stale state. **(recommendation)** Add an idle watchdog in the style of denonavr (30 s `PW?` keepalive) or anthem-rs232 (probe after 60 s of RX silence, 3 attempts at 0.8 s). Report "amp not responding" separately from "serial port gone". On port errors (USB unplug: read/write exception or EOF), tear down cleanly: fail pending futures immediately, drop the reader and writer before awaiting close (denon-rs232 PR #13's lesson), then reopen with backoff (denonavr: 0.5 s doubling to 30 s) on the stable `/dev/serial/by-id/` path.

10. **Do not flush away events.** doucga's `reset_input_buffer()` before each command is fine for pure polling but destroys the push model we want (front-panel knob changes arriving as `MV…` events).

11. **Do not run source probing in production.** denon-rs232's `probe_sources()` cycles inputs on the live amp. Use a static per-model table instead (denon-rs232's `AVR_2308CI` set is a starting point; the protocol subtopic should confirm the 888 list).

12. **Testing pattern available for free.** denon-rs232's `MockSerialConnection` uses a real `asyncio.StreamReader` (`feed_data`), a mock writer whose `write` auto-replies to `?` queries from a dict, and monkeypatched timing constants. It is good for unit-level logic. A pty-based fake belongs to the Async serial subtopic.

## Borrowing code: licence summary

| Source | Licence | Borrowable into our repo? |
|---|---|---|
| [denon-rs232](https://github.com/home-assistant-libs/denon-rs232) (`const.py` enums, `models.py` tables, `protocol.py` codecs) | MIT | Yes, keep the copyright notice |
| [anthem-rs232](https://github.com/home-assistant-libs/anthem-rs232) watchdog pattern | MIT | Yes (pattern only; Anthem protocol) |
| [denonavr](https://github.com/ol-iver/denonavr) (`TELNET_EVENTS`, event map) | MIT | Yes, keep the notice (avoid its volume bugs) |
| [DenonPy](https://github.com/scottrfrancis/DenonPy) | MIT | Yes, but there is little worth taking |
| HA core `denon_rs232` / `denon` | Apache-2.0 | Yes with NOTICE/attribution; little logic lives there |
| [openHAB denonmarantz](https://github.com/openhab/openhab-addons/tree/main/bundles/org.openhab.binding.denonmarantz) | EPL-2.0 | Re-derive facts; do not paste code |
| [aamarioneta/denon-rs232](https://github.com/aamarioneta/denon-rs232), [jeffreymonroe/denon.serial.test](https://github.com/jeffreymonroe/denon.serial.test) | GPL-3.0 | No |
| hajdbo, bluepixel00, bajansen | none stated | No (all rights reserved by default) |
| doucga/denon232 | "MIT" in README only | Ambiguous; avoid or ask |

The pragmatic option: depend on `denon-rs232` directly (it supports Python 3.14 and is MIT), or vendor its parsing tables and codecs and write our own command queue, pacing and watchdog around them. Its missing pieces (PWON gating, send pacing, confirmation, watchdog, auto-reconnect) are exactly the ones this driver needs. So **(recommendation)** vendor the tables and codecs and own the connection and queue logic.
