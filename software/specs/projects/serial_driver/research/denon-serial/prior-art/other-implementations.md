# Other implementations: telnet libraries, openHAB, and small serial projects

Research date: 2026-11-30. I read all code below from source fetched in this session: the PyPI sdist for denonavr, git clones for the rest. Telnet implementations are included because Denon's telnet interface (port 23) carries the same ASCII `CMD+PARAM+CR` protocol. Their framing, reply-matching and keepalive lessons carry over to serial. Their connection-lifecycle lessons only partly do, because a tty does not "disconnect" when the amp loses power.

## 1. `denonavr` (telnet + HTTP), the Home Assistant `denonavr` backend

Source: `denonavr-1.3.3.tar.gz` from PyPI, `denonavr/api.py`, `volume.py`, `const.py`. Licence: **MIT** ("Copyright (c) 2016 Oliver Götz"). Repo: [ol-iver/denonavr](https://github.com/ol-iver/denonavr). It targets network models (2010s onward), so it is not 2008-specific.

**Framing.** An `asyncio.Protocol`. `data_received` appends to a buffer and partitions on `b"\r"`, decoding UTF-8 and suppressing `UnicodeDecodeError` (the line is dropped). Writes are `f"{command}\r"`.

**Command spacing via confirmation.** The pattern is worth copying:

```python
async with self._send_lock:
    if not skip_confirmation:
        self._send_confirmation_command = command
        self._send_confirmation_event.clear()
    ...
    self._protocol.write(f"{command}\r")
    if not skip_confirmation:
        try:
            await asyncio.wait_for(self._send_confirmation_event.wait(), confirmation_timeout)
        except asyncio.TimeoutError:
            _LOGGER.debug("Timeout waiting for confirmation of command: %s", command)
```

- Only one command is in flight at a time (the lock). The next command waits until a line arrives whose *event prefix* equals the sent command's event prefix (`_send_confirmation_callback`), or until the timeout, which is **2.0 s by default** (`_send_confirmation_timeout`). The startup bulk query burst uses **0.2 s**.
- A timeout is only logged. The command is never retried and never raises. So the confirmation acts as a self-tuning rate limiter: it goes as fast as the amp echoes, and is bounded in the worst case.
- "Event prefix" comes from a longest-prefix map built from `TELNET_EVENTS` (`telnet_event_map_factory`, sorted by length descending), so `PSDEL` vs `PSDELAY` and `Z2MU` vs `Z2` resolve correctly.

**Reply vs event.** No distinction, same as denon-rs232. Every line is routed to callbacks by event and zone. Zone lines (`Z2…`/`Z3…`) are reclassified: a param in `TELNET_SOURCES` becomes `SI`, an all-digit param becomes `MV`, otherwise the param's own prefix is used (e.g. `Z2MUON` → `MU`).

**Ignored lines.** `MVMAX…` is dropped. The code comment says: "This seems undocumented by Denon and appears to basically be a noop that goes along with volume changes. This is here to prevent duplicate callback calls." Lines shorter than 3 chars are dropped.

**Keepalive and reconnect.**
- `_MONITOR_INTERVAL = 30`. Every 30 s, if nothing was received for >30 s it writes `PW?\r`. If nothing was received for >60 s it logs "Keep alive failed, disconnecting and reconnecting" and reconnects.
- Reconnect loop: `backoff = 0.5`, doubling to a cap of 30 s, while `_connection_enabled and not self.healthy`. After a reconnect it re-runs the full state query burst.
- Connect timeout is 2.0 s (`timeout` attr).

**Volume quirk (code observation).** `async_set_volume` rounds to 0.5 dB, but the telnet path then sends `command_set_volume="MV{volume:02d}"` formatted with `volume=int(volume + 80)`. That drops the half step: −30.5 dB becomes `MV49` (−31 dB). The HTTP path keeps the half step. The parse side (`_volume_callback`) handles 3-digit half steps (`"455"` → −34.5) but maps a 2-digit `"99"` to −80+99 = +19 dB. The `MV99` = "---" minimum on 2008-era docs is not special-cased. Both are inferences from reading the code. I found no issue filed about either.

## 2. openHAB `denonmarantz` binding

Source: sparse clone of [openhab/openhab-addons](https://github.com/openhab/openhab-addons/tree/main/bundles/org.openhab.binding.denonmarantz) `main`, 2026-11-30. Licence: **EPL-2.0** (`NOTICE`). EPL-2.0 is weak copyleft at file level. Do not copy code into our MIT/unspecified project without care. Re-deriving facts is fine.

**There is no serial transport.** README: "This binding integrates Denon & Marantz AV receivers by using either Telnet or a (undocumented) HTTP API." For RS-232, openHAB users fall back to the generic serial binding.

**Telnet client thread (`DenonMarantzTelnetClientThread.java`).**
- Uses a raw socket on purpose: "Use raw socket instead of TelnetClient here because TelnetClient sends an extra newline char after each write which causes the connection to become unresponsive." This corroborates a 2011 Vera report (see field-quirks.md). **Send exactly `CMD\r`, never `\r\n`.**
- `TIMEOUT = 60000` ms SO_TIMEOUT. On a read timeout it writes a bare `'\r'` because "Disconnects are not always detected unless you write to the socket."
- `RECONNECT_DELAY = 60000` ms, fixed (no backoff).
- Reads with `BufferedReader.readLine()`. Java treats `\r`, `\n` or `\r\n` as a terminator.

**Connector (`DenonMarantzTelnetConnector.java`).**
- On connect, `refreshState()` sends `PW?`, `MS?`, `MV?`, `ZM?`, `MU?`, `SI?`, plus `Z2?`, `Z2MU?` (and Z3) if zones are configured, with **`Thread.sleep(300)` between each**. It never waits for replies. The 300 ms pacing is the only spacing in the binding. Ordinary user commands are not paced.
- Every received line must match `^([A-Z0-9]{2})(.+)$` or it is ignored. The Javadoc says: "This method tries to parse information received over the telnet connection. It can be quite unreliable. Some chars go missing or turn into other chars. That's why each command is validated using a regex." (This is about telnet. It is the only open-source statement I found that the Denon stream itself is lossy.)
- Value checks: `PW` only `ON`/`STANDBY`; `MV` only if all digits (which filters `MVMAX 98`); `Z2` → `ON`/`OFF` power, `MUON`/`MUOFF` mute, all-digits volume, else input.
- `fromDenonValue`: "455 = 45,5 / 45 = 45 / 045 = 4,5 / 04 = 4". The rule is: divide by 10 if the value is >99 or if it is 3 chars with a leading 0. Volume is kept as raw 0 to 98 (the dB channel subtracts 80). `MV99` is not special-cased (it would show as 99).
- Send side `toDenonValue`: zero-pads below 10 and appends `5` when the remainder is exactly 0.5. Zone 2/3/4 volume uses the same encoder (`Z2` + value), so half steps go to zones too.

## 3. Home Assistant's old `denon` integration (telnet, synchronous)

Source: `homeassistant/components/denon/media_player.py` (home-assistant/core `dev`, 2026-11-30). Licence: **Apache-2.0**. Still uses the deprecated `telnetlib`.

- `telnet_request`: write `CMD\r`, then `read_until(b"\r", timeout=0.2)` repeatedly until a read returns empty. It collects lines and returns the **first** line. Fragile: an unsolicited event arriving first is taken as the answer.
- A fresh telnet connection per poll (`do_update` opens and closes).
- MV parsing: `self._volume = int(line.removeprefix("MV"))`. Inference: a 3-digit half-step reply such as `MV455` would be read as 455. `MVMAX` is parsed only for its two leading digits.
- Lesson: "read until 200 ms of silence" is the classic integrator pattern. It works because the spec promises RESPONSE within 200 ms, but it serialises everything and confuses events with replies.

## 4. Small serial projects (2008-era models)

| Project | Model tested | Last commit | Licence | Pattern |
|---|---|---|---|---|
| [scottrfrancis/DenonPy](https://github.com/scottrfrancis/DenonPy) | **AVR-2308CI** | 2021-01-03 | MIT | pyserial, `timeout=0.1`, `write_timeout=0.1`; polls `inWaiting()`; keeps the partial line in `readbuffer` across reads; `send()` joins several commands with `\r` in **one write, no spacing** |
| [aamarioneta/denon-rs232](https://github.com/aamarioneta/denon-rs232) | AVR-2308 | 2021-01-10 | GPL-3.0 | Flask web UI that opens `/dev/ttyS0` as a text file per click and writes `msg + "\r"`; never reads |
| [hajdbo/denon-rs232](https://github.com/hajdbo/denon-rs232) | AVR-3806 | 2019-04-28 | none stated | pyserial `timeout=0.2` via `TextIOWrapper.readline`; read until a silent read; `power_on()` writes `PWON\r` then `time.sleep(2)`; `full_status()` queries SI/MV/MU **only if PW is ON** |
| [bluepixel00/HomeAssistant_Denon_RS232](https://github.com/bluepixel00/HomeAssistant_Denon_RS232) | (unspecified) | 2020-09-28 | none stated | Original HA custom component, main zone only; forked by bajansen |
| [bajansen/homeassistant-denon232](https://github.com/bajansen/homeassistant-denon232) | AVR-3805 | 2024-01-29 | none stated | `serial_for_url(..., timeout=1, write_timeout=1)`; `threading.Lock`; read_until `\r` until a 1 s timeout, so every query costs ≥1 s; HA `local_polling` |
| [doucga/denon232](https://github.com/doucga/denon232) | AVR-2310CI | 2026-09-19 | README says MIT, no LICENSE file | See below |
| [jeffreymonroe/denon.serial.test](https://github.com/jeffreymonroe/denon.serial.test) | AVR-4308CI | 2024 | GPL-3.0 | C# CLI; default `--responseWaitTime 2000` ms "to allow for multiple transmissions from AVR" |

DenonPy's README (2308CI) states the event model plainly: "'EVENTS' are emitted by the receiver when all kinds of things happen -- remote control operation as well as response to serial commands. 'COMMANDS' are sent to the AVR. Thus, the two event streams (commands and events) are somewhat independent in that commands can be sent anytime and that events may be emitted in any order." It also hard-codes `self.volMax = 695  # default in case max message never comes`. That is an unverified hint that a 2308CI does not always send `MVMAX`.

jeffreymonroe's README (4308CI) says "The RS232, at least on my AVR, will transmit data when the AVR state is changed from the front panel or any other controlling device", which corroborates unsolicited events on 2008 models. It also says "When transmitting commands to the AVR, the ending carriage return '\r' is not needed." I could not verify that claim. It conflicts with the protocol document ("CR (0x0D) — It is used only as a pause sign") and with every other implementation. Treat it as unreliable: their serial library may append a terminator.

### doucga/denon232 (most recently maintained custom component)

`custom_components/denon232/denon232_receiver.py` at the 2026-09-19 commit "Enhance Denon232Receiver connection handling":

```python
DEFAULT_TIMEOUT = 0.15  # Reduced from 1s - responses should arrive within ~100ms
DEFAULT_WRITE_TIMEOUT = 0.5
COMMAND_DELAY = 0.05  # Small delay between write and read for receiver to process
RECONNECT_COOLDOWN = 10  # Seconds to wait between reconnect attempts after a failure
```

- It calls `reset_input_buffer()` before every command. **That throws away any unsolicited events** that arrived since the last poll. It is acceptable only because the integration is pure polling (`iot_class: local_polling`, batch `PW?`,`MV?`,`MU?`,`SI?` and `Z2?`,`Z2MU?`).
- Per command: write, `flush()`, sleep 50 ms, then `read_until(b"\r")` with a 150 ms timeout until empty. The author's empirical claim "responses should arrive within ~100ms" (2310CI) is consistent with the spec's 200 ms bound.
- Optimistic UI updates after set commands (`# Optimistic update for immediate UI feedback`), the opposite of denon-rs232.
- Set volume sends `f"MV{volume_int:02d}"` (whole steps only) despite the README's "Half-dB volume precision support".
- Inference from the code (not reported): after a write `OSError` (e.g. USB unplug) it sets `_available = False` but never closes `self.ser`. pyserial's `is_open` stays True, so `_ensure_connected()` returns True on the next call, and the recreate path is never reached until something closes the port. The README's FTDI advice and the HA community thread (below) suggest the author's real-world failure mode was `/dev/ttyUSB0` → `ttyUSB1` renumbering rather than this.

## 5. Crestron module (closed source, but documents 888 support)

"Denon AVR-2308CI+2808CI+3808CI+4308CI+5805CI+888+988 v1.0" help PDF ([applicationmarket.crestron.com](https://applicationmarket.crestron.com/content/Help/Denon/denon_avr-xx08_help.pdf), via Tavily extract; the host is not reachable directly from this session):

> "It should also control the following models: AVR-888, 988 AVR-2308CI, 2808CI, 3808CI, 4308CI, 5805CI The unit provides true feedback."

> "It is necessary to pulse the initialize once to synchronize unit's settings with the controller. This initialization takes approximately 5 seconds."

> "For surround mode selection, certain selections are only valid while certain sources are selected. So choosing a particular surround mode may actually cause a slightly different mode to be activated on the Denon system. However, since true feedback is provided, the actual surround mode currently active will be reflected on the output of this module."

This is a commercial integrator treating the amp's echoes as the source of truth rather than what was commanded, the same stance as denon-rs232.
