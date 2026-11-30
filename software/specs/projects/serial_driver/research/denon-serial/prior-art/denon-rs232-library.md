# `denon-rs232` library and Home Assistant `denon_rs232` integration

Research date: 2026-11-30. Code read from the PyPI wheel `denon_rs232-4.3.1-py3-none-any.whl` and a clone of [home-assistant-libs/denon-rs232](https://github.com/home-assistant-libs/denon-rs232). The last commit is `ee58668`, 2026-10-17. The HA integration was read from a sparse clone of [home-assistant/core](https://github.com/home-assistant/core/tree/dev/homeassistant/components/denon_rs232) `dev` on 2026-11-30, which pins `denon-rs232==4.3.1`.

This is the closest prior art for our driver. It is asyncio, Python 3.12 to 3.14, serial (not telnet), and it has an explicit AVR-2308CI model. It is also young. The first commit is 2026-03-05, the PyPI classifier is "Development Status :: 3 - Alpha", the HA integration (added in 2026.5) is Bronze quality, and the repo has only two issues ever filed (#6, #10). Its design choices are sensible, but treat them as recent and lightly field-tested.

## Licence

- Library: MIT, "Copyright (c) 2026 Paulus Schoutsen" (`LICENSE`; `License-Expression: MIT` in the wheel METADATA). We can borrow the parsing tables (`const.py` `InputSource`, `models.py` source sets, `protocol.py` volume codecs) with the notice kept.
- HA integration: Apache-2.0 (home-assistant/core `LICENSE.md`).
- The repo has an `AI_POLICY.md`. Several commits are co-authored by Claude models. That is not relevant to licensing, but it explains the verbose commit messages quoted below.

## Shape

| File | Lines | Role |
|---|---|---|
| `receiver.py` | 665 | `DenonReceiver`: connect, read loop, query/pending-future matching, message parser, teardown |
| `players.py` | 292 | `MainPlayer` / `ZonePlayer`: per-zone command builders (`ZM`/`MV`/`SI` vs `Z2…`) |
| `protocol.py` | 61 | volume ↔ parameter codecs, `PendingQuery` dataclass |
| `const.py` | 151 | timing constants, enums for sources, digital modes, etc. |
| `models.py` | 506 | `ReceiverModel` table (sources, zone-3 prefix, half-dB zone support, unsupported startup queries) |

Transport is [serialx](https://github.com/puddly/serialx) (`serialx[esphome]>=1.9.0`). The library only uses `serialx.open_serial_connection(port, baudrate=9600)`, which returns an asyncio `StreamReader` plus a writer. The transport choice belongs to the Async serial subtopic. The point here is that the library's logic only needs a reader/writer pair, so it ports to any stream transport.

## Timing constants (`const.py`)

```python
BAUD_RATE = 9600
COMMAND_TIMEOUT = 2.0  # seconds to wait for a response
MULTI_RESPONSE_DELAY = 0.3  # seconds to wait for multi-response query results
PROBE_TIMEOUT = 0.8  # seconds to wait for each probe attempt
POWER_ON_DELAY = 3.0  # seconds a receiver needs after PW ON before it answers
```

Notes:
- **2.0 s query timeout.** The protocol documents say a RESPONSE "should be sent within 200ms" (AVR-888 protocol v5.4.0, [assets.denon.com](https://assets.denon.com/documentmaster/us/avr-888serialprotocol_ver540.pdf)). The library allows 10× that. The cost shows up in standby, where every unanswered query burns the full 2 s (see issue #10 below).
- **`POWER_ON_DELAY = 3.0` is shorter than the AVR-888 document asks for.** The 888 v5.4.0 document says: "K) Four seconds later, please transmit the next COMMAND after transmitting a power on COMMAND（PWON）." Later documents (AVR-2312CI v7.5.0, AVR-3312CI v7.6.0, AVR-3313CI) say "1 seconds later" ([2312CI PDF](https://assets.denon.com/documentmaster/master/avr2312ci_avr2312_protocol_v750.pdf)). The library also uses this delay only to schedule a re-query after it sees `PWON`. It does not gate other outgoing commands: nothing stops a caller sending `MV45` 100 ms after `PWON`. For the 888 we should use ≥4 s and gate all sends. Whether the amp really needs it is for the Denon protocol subtopic and bench testing.
- **No inter-command spacing.** `_send_command` holds an `asyncio.Lock` around `write()` + `drain()` and nothing else. Back-to-back commands go out as fast as the UART drains. The only spacing anywhere is the 0.3 s `asyncio.sleep` after each multi-response `?` query in `query_state()`. Startup queries are effectively spaced by awaiting each reply, because `query_state` awaits `_query(prefix)` one at a time.

## Reading and framing

`_read_loop` (receiver.py):

```python
data = await reader.read(256)
...
buf += data
while CR in buf:
    line, buf = buf.split(CR, 1)
    if not line:
        continue
    message = line.decode("ascii", errors="replace").strip()
    if message:
        self._process_message(message)
```

- Lines split across reads are handled by the rolling `buf`, split on `b"\r"` only. There is no test that feeds a line in two chunks: the mock's `inject_response` always feeds whole `MSG\r` frames (`tests/conftest.py`).
- `errors="replace"` + `.strip()` means a stray non-ASCII byte becomes U+FFFD instead of crashing. Inference from the code: a leading NUL or other control byte (as might appear at power-up) is not whitespace, so `.strip()` leaves it in place. The two-char prefix then fails to match and the line is silently dropped. There is no resync logic beyond "next CR". I found no issue reporting such garbage.
- `read()` returning `b""` (EOF) → log "Serial connection closed" → teardown. An exception from `read()` → teardown.

## How a reply is told apart from an event: it isn't

Every inbound line goes through the same `_process_message`. It updates state from the line, whatever caused it, and then resolves any waiting query whose prefix matches:

```python
for pending in list(self._pending_queries):
    if (
        pending.prefix == prefix
        and (pending.params is None or param in pending.params)
        and not pending.future.done()
    ):
        pending.future.set_result(param)
```

- Matching is by the 2-char prefix. `MVMAX`/`MVMIN` are special-cased into pseudo-prefixes so that `MVMAX 98` does not satisfy an `MV?` query.
- An unsolicited event with the same prefix that arrives while a query is pending satisfies the query. This is harmless, because it is current state either way, and it is the right model for this protocol: RESPONSE and EVENT have the same format by spec ("The form of RESPONSE presupposes that it is the same as that of EVENT").
- **Zone pitfall fixed in PR #15 (2026-10-09):** "A zone answers Z2? with its power, source and volume, all under the same prefix. The first of these answered the power query, so a source or volume reply made query_power() return False for a zone that is on. A query can now limit the parameters it accepts, and the power query accepts only ON and the standby parameter." ([commit e230632](https://github.com/home-assistant-libs/denon-rs232/commit/e230632)). For our driver this means `Z2?` returns several lines (`Z2ON`, `Z2CD`, `Z255`, in some order). Match on parameter shape, not just prefix.
- Zone message classification (`_process_zone_param`): `ON`/`OFF` → power; `UP`/`DOWN` ignored; `^\d{2,3}$` → volume via the same codec as `MV`; `SLP…` ignored; `SOURCE` → None; else try `InputSource(param)`, warning "Unknown zone source". Inference: a `Z2MUON` line has the param `MUON` and would log a spurious "Unknown zone source" warning. The library has no zone-mute support.

## Echo after a set (no optimistic state)

Set commands are fire-and-forget. `set_volume` → `_send_command("MV", volume_to_param(db))` returns as soon as the bytes drain. State changes **only** when the amp sends back the `MV…` event. The HA entity (`media_player.py`) reads state only from subscriber callbacks and never writes optimistic values. So if the amp ignores a command (e.g. a half-step zone volume on the AVR-3805, issue #6, or a command in standby), HA keeps showing the old value. That is correct, but the caller gets no error.

Subscriber notifications fire only when a value actually changed (`_set_attr_value` compares first). So a repeated identical echo is a no-op.

## Volume codec (`protocol.py`)

```python
def volume_to_param(db: float, half_step: bool = True) -> str:
    if db <= -80:
        return "99"
    raw = db + 80
    whole = int(raw)
    if not half_step:
        return f"{whole:02d}"
    if raw - whole >= 0.5:
        return f"{whole:02d}5"
    return f"{whole:02d}"
```

- Encodes −80 dB and below as `99` ("---"/minimum). Note the 888 doc lists `MV00` = −80.0 dB and `MV99` = "---". The library treats both as −80 on parse (`"99"` → −80.0; `"00"` → −80).
- Rounds toward −∞ to the half step: −30.3 dB becomes `495` (−30.5).
- `zone_half_db_volume_step` (per model; added in PR #7, 2026-07-04) strips the trailing `5` for zones. It defaults to True, and the `AVR_2308CI` model does not override it, so the library sends `Z2455`-style half steps to a 2308CI. Whether the 888/2308CI Zone 2 accepts half steps is for the Denon protocol subtopic. Issue #6 shows that the AVR-3805 **silently ignores** them.

## Standby handling (PR #11, 2026-08-22)

Commit `ee72cbd` message, verbatim excerpts:

> "A receiver in standby only answers PW? and ZM?. Every other startup query waits out the full COMMAND_TIMEOUT, which made query_state() take about 20 seconds and return nothing."

> "Which queries a receiver in standby still answers was taken from a single AVR-3310CI log and may well differ per model. Rather than keeping a list of prefixes, stop the queries at the first one that goes unanswered while in standby. A receiver that keeps answering is still queried in full."

> "The multi-response queries are not waited on, so they are always sent. That keeps zone detection working on models that do answer them while in standby."

The mechanism (`query_state`):
1. `PW?` first ("The known power state can be stale").
2. Single-response prefixes in order `ZM, MV, MU, SI, MS, SD, SV, SR, TF, TP`. If in standby, break at the first `TimeoutError`.
3. Multi-response prefixes `CV, PS, TM, Z2, Z1/Z3` are sent unconditionally, each followed by a 0.3 s sleep and never awaited.
4. On a later `PWON` event (standby → on, and not during a batch), `_schedule_power_on_query()` sleeps `POWER_ON_DELAY` (3 s) and then reruns `query_state()`.

Trigger: issue [#10](https://github.com/home-assistant-libs/denon-rs232/issues/10) (2026-07-25, AVR-4310CI configured as AVR-3310CI). Zones 2 and 3 showed "unavailable" when HA loaded with the receiver in standby. The log showed standby queries "about two seconds apart" (each timing out) and no `Z2`/`Z3` reply. With the receiver on, `Z2CD`, `Z2OFF`, `Z3CD`, `Z3OFF` came back.

Lesson for us: on a 2008-era Denon in standby, assume only `PW?` (and maybe `ZM?`) is answered until proven otherwise on the bench. Design the state model so "unknown because in standby" is a first-class value.

## Connection lifecycle and reconnect (PRs #13, #15, #17, 2026-10)

From commit `155f0eb` ("Harden the connection lifecycle"):

> "A broken transport could fail in wait_closed() during teardown. The writer then stayed set, and each later command wrote to the dead stream and logged a traceback. Teardown now drops the reader, writer and read task before it awaits, and ignores close errors."

> "Teardown fails waiting queries with it [DenonConnectionError], so they do not run into their timeout."

> "Require serialx 1.9.0. Older versions do not report a lost ESPHome link, so the read loop waits forever."

The behaviour:
- `connect()` opens the port, starts the read task, and sends `PW?`. On timeout it disconnects and raises `ConnectionError("No response from receiver on …")`. **So connect fails if the amp is unpowered at the wall.** The library treats "port opens, amp silent" as not connected.
- Teardown triggers: an exception or EOF from `read()`, an exception from `write()`/`drain()`, or the read task dying (`_on_read_task_done`).
- Teardown notifies subscribers with `None`. It does not reconnect by itself.
- **The HA integration reconnects by reloading the config entry.** `__init__.py` subscribes `_on_disconnect`; on `state is None` it calls `hass.config_entries.async_schedule_reload(entry.entry_id)`. Setup failures raise `ConfigEntryNotReady`, which HA's config-entry machinery retries. I did not research the retry intervals.
- **No idle watchdog or keepalive.** Inference from the code: if the FTDI stays plugged in but the amp loses mains power, the tty never reports EOF, so the library stays "connected" with stale state until a caller's query times out. Only `query_*` calls time out, and they raise `TimeoutError` without tearing down. The sibling library [anthem-rs232](https://github.com/home-assistant-libs/anthem-rs232) (same org, MIT, modelled on denon-rs232) added exactly this watchdog: "An idle watchdog probes the link (`Z1POW?`, answered even in standby) after 60 s without RX and tears the connection down if repeated probes go unanswered — covering transports (e.g. serial-over-network proxies) that can die without delivering EOF. The probe retries up to 3 times because a unit in ECO standby consumes the first frame as its wake-up." (`const.py`: `WATCHDOG_INTERVAL = 60.0`, `WATCHDOG_PROBE_ATTEMPTS = 3`, `PROBE_TIMEOUT = 0.8`). That ECO-standby wake quirk is Anthem's, not Denon's.

## AVR-2308CI model entry (use for the 888)

```python
AVR_2308CI = ReceiverModel(
    name="AVR-2308CI / AVC-2308",
    input_sources=_LEGACY_SOURCES | frozenset({InputSource.HDP, InputSource.DVR, InputSource.TV_CBL}),
    digital_inputs=_GEN1_DIGITAL,
    surround_modes=_TRANSITION_SURROUND,
)
```

- `_LEGACY_SOURCES` = PHONO, CD, TUNER, DVD, VDP, TV, DBS/SAT, VCR-1, VCR-2, V.AUX, CDR/TAPE1. Plus HDP, DVR, TV/CBL. Whether that matches the 888's `SI` list is for the protocol subtopic. The table is a starting point, not authoritative.
- `zone3_prefix` = None (no Zone 3), so `Z1`/`Z3` startup queries are skipped. `zone_half_db_volume_step` = True (default).
- There is no AVR-888 entry. The 888 shares the 2308CI protocol document number family (v5.4.0), so the 2308CI entry is the nearest.

## Other details worth knowing

- `probe_sources()` actually switches `SI` through every `InputSource` (0.8 s each) and then restores the original. On a live system that is audible switching. Do not copy it into an always-on service.
- The CLI `python -m denon_rs232 /dev/ttyUSB0 [--probe]` prints the full state. It is useful for first bench bring-up on CX901, separately from our code.
- Test approach (`tests/conftest.py`): a `MockSerialConnection` with a real `asyncio.StreamReader` fed by `feed_data`, and a `MagicMock` writer whose `write` side effect auto-answers `?` queries from a dict. The tests monkeypatch timing constants to 0.01 to 0.1 s. There are 185 tests. This is a cheap pattern for our tests if we want one without a pty (the pty approach belongs to the Async serial subtopic).
