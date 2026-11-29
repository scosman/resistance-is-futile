---
status: complete
---

# Phase 2: IR package

## Overview

Builds `stereo.ir`: the Denon codec (15-bit and Denon-K encode/decode, Pronto import), the named code table, the `IrTransport` protocol with the real `EsphomeTransport` (tested against a stubbed `aioesphomeapi` client), and the two fakes every later phase is tested against: `FakeIrTransport` (decodes each send back to Denon codes, models air time in virtual time, injects failures) and `FakeDenonAmp` (the behavioural oracle). No firmware changes (Phase 7) and no CLI (Phase 6).

## Steps

1. **Dependency**: `uv add "aioesphomeapi>=46.32"`. Its `cryptography>=50` has no Intel-macOS wheels, so add `[tool.uv] environments = ["sys_platform == 'linux'", "sys_platform == 'darwin' and platform_machine == 'arm64'"]` (the service runs in a Linux container).

2. **`src/stereo/ir/__init__.py`**: empty package marker.

3. **`src/stereo/ir/codec.py`** (pure, no I/O):
   ```python
   DENON_UNIT_US = 264; DENON_CARRIER_HZ = 38_000; DENON_LEAD_OUT_US = 165 * 264
   DENONK_UNIT_US = 432; DENONK_CARRIER_HZ = 37_000; DENONK_LEAD_OUT_US = 173 * 432
   FRAME_SPLIT_US = 20_000

   class DecodeError(ValueError): ...

   @dataclass(frozen=True)
   class Denon15:  device: int; obc: int            # 0..31, 0..255; str() -> "02-225"
   @dataclass(frozen=True)
   class DenonK:   genre1: int; genre2: int; func: int   # 0..15, 0..15, 0..4095; str() -> "4.1.292"
   type Code = Denon15 | DenonK

   @dataclass(frozen=True)
   class Press:    code: Code; start_us: int; end_us: int   # end = end of the last stop mark

   def encode_frame15(device, obc, inverted) -> list[int]       # 32 durations
   def denonk_bytes(code: DenonK) -> bytes                      # 54 32 (D<<4) ((F&15)<<4|S) (F>>4) check
   def encode_press(code) -> list[int]                          # Denon15 N,I,N (96); DenonK one frame (100)
   def carrier_for(code) -> int
   def press_with_gap(code, gap_ms) -> list[int]                # last lead-out -> -max(lead_out, gap)
   def chunk(code, presses, gap_ms) -> list[int]                # presses >= 1
   def decode_presses(timings, tolerance=0.35, *, strict=True) -> list[Press]
   def decode(timings, tolerance=0.35, *, strict=True) -> list[Code]
   def from_pronto(pronto: str) -> list[int]                    # learned (0000) format only
   ```
   Decoding: normalise (drop zeros, merge same-sign neighbours), split into frames on spaces > 20 ms, classify by first mark (≥ 65% of the 3456 µs Kaseikyo header → Denon-K, else 15-bit). Bits are classified by mark+space period (nearest nominal, within `tolerance`); marks may be short (receiver AGC in captures) but not longer than `(1 + tolerance)` units. 15-bit: 31 durations, frame bits 00 (normal) or 11 (inverted, F is complemented); 01/10 (Sharp) rejected. Denon-K: 99 durations, vendor bytes 0x54 0x32, zero parity nibble, check byte. Grouping: every Denon-K frame is a press; consecutive 15-bit frames of the same code that alternate N/I form one press, which must contain both an N and an I. `strict=True` raises `DecodeError` on any bad frame or incomplete press; `strict=False` drops them (learned captures contain glitched frames).

4. **`src/stereo/ir/codes.py`**: `Cmd` (StrEnum, value = member name) with the 17 commands from ir.md; `CODES: dict[Cmd, Code]`; `MAIN_INPUTS`, `ZONE2_INPUTS` (every discrete 15-bit source from code-table.md: phono, cd, tuner, aux, sat, tv, hdp, vaux, vcr, dvr, tape, dvd); `INPUTS: dict[ZoneId, dict[str, Code]]`; `PRESET_CMDS: dict[ZoneId, dict[Level, Cmd]]` (0, -40, -80 half-dB); `ZoneCmds(on, off, vol_up, vol_down)` and `ZONE_CMDS: dict[ZoneId, ZoneCmds]` for the driver and the fake.

5. **`src/stereo/ir/transport.py`**: `IrError`, `IrNotConnected`, `IrSendUnknown`; `IrTransport` Protocol (`start`, `stop`, `connected`, `send`); `EsphomeTransport(host, expected_name, noise_psk, timeout_s, on_connection, *, client_factory=APIClient, reconnect_factory=ReconnectLogic)`. `start()` builds `ReconnectLogic(client=..., on_connect=..., on_disconnect=..., on_connect_error=..., name=expected_name)` and starts it. `on_connect` lists services, accepts `send_raw` only with exactly the args `timings, carrier_hz, repeat, gap_us`; missing → error log ("flash esphome/stereo-ir.yaml"), stays disconnected. `send` under one `asyncio.Lock`: not connected or `ConnectionNotEstablishedAPIError` → `IrNotConnected`; timeout, other `APIConnectionError`, `None` response or `success=False` → `IrSendUnknown`. `on_connection(bool)` called on each connected-state change. Logger `stereo.ir`.

6. **`src/stereo/ir/fake.py`**:
   - `FakeAmpConfig` (dataclass, defaults from `common.toml`): `settle_s=7.0`, `presets_work=True`, `floor_db`/`top_db`/`step` per zone, `min_press_gap_ms=150`; `from_amp_config(amp, *, presets_work=True, min_press_gap_ms=150, top_db=18.0)`.
   - `FakeZoneState(on, input, level: Level, muted)`; `Received(t, code, outcome)`; `HeldKeyError(AssertionError)`.
   - `FakeDenonAmp(cfg, zones=None)`: `zones`, `ready_at`, `received`, `standby`, `press(code, t, duration=0.0)`. Rules: held-key check against the previous press's end; settle window ignores everything; zone ON from standby wakes + settle; zone ON with the amp up → no settle; last zone OFF = standby; POWER_ON from standby wakes main; POWER_OFF turns every zone off; volume clamps to `[floor, top]`; presets only if `presets_work`; inputs; mute toggles main; codes for an off zone ignored; unknown codes recorded. Outcomes: `applied`, `ignored_settle`, `ignored_off`, `ignored_preset`, `unknown`.
   - `FakeIrTransport(amp, clock, *, on_connection=None)`: disconnected until `start()`; `set_connected(on)`; `fail_next(kind: "not_connected" | "unknown", after_presses=0)` (queued); `send` under a lock: strict-decodes, checks the carrier matches each code, delivers each press to the amp at its virtual time while sleeping through the air time, records `SendRecord(t, timings, carrier_hz, codes, delivered, error)` in `sends`. An `unknown` failure delivers `after_presses` presses, waits out the air time, then raises `IrSendUnknown`.

7. **`tests/fixtures/stereo_ir_pronto.yaml`**: the `switch:` section of `esphome/stereo-ir.yaml` copied verbatim (the eight Pronto captures).

## Tests

- `tests/ir/test_codec.py`
  - `test_frame15_matches_worked_example`: 02-225 frame 1 equals the durations in protocol-encoding.md.
  - `test_research_pronto_decodes`: the generated N+I Pronto for 02-225 in protocol-encoding.md decodes to 02-225.
  - `test_pronto_captures_decode` (parametrized): each capture in the fixture decodes (lenient) to 02-225, 02-226, 02-195, 02-198, 02-123, 02-124, 02-241, 02-242.
  - `test_pronto_captures_have_glitched_frames`: strict decode of the power-on capture raises.
  - `test_denonk_bytes_match_denon_doc`: Quick Select 1–3 bytes.
  - Press shapes: Denon15 press is 96 durations, N/I/N inversion; DenonK press is 100 durations with header; carriers.
  - Round trips: every code in `CODES`/`INPUTS` and hypothesis-generated codes; `decode(chunk(c, n, gap)) == [c] * n` (hypothesis, including gaps below the lead-out); mixed 15-bit/Denon-K sequences.
  - `press_with_gap`: last space is `-max(lead_out, gap)`, everything else unchanged; `chunk` rejects `presses < 1`.
  - Jitter: ±25% per duration still decodes (hypothesis).
  - `decode_presses` offsets: start/end of each press in a chunk.
  - N,I,N,I,N collapses to one press; N,I,N,N,I,N is two.
  - Strict rejections: Sharp frame bits, N without I, mismatched N/I codes, truncated frame, bad Denon-K check byte, wrong vendor, long marks; lenient drops them.
  - Normalisation: zeros dropped, same-sign merged, leading space ignored.
  - `from_pronto` rejects non-learned format, odd/short word counts, bad hex.
  - Code validation: out-of-range device/OBC/genre/func raise; `str()` formats.
- `tests/ir/test_codes.py`: all codes distinct across commands and inputs; preset table levels; `ZONE_CMDS` covers both zones; values from code-table.md spot-checked.
- `tests/ir/test_transport.py` (stub client and reconnect logic): start wires callbacks and name; on_connect with `send_raw` → connected and `on_connection(True)`; missing action → not connected, error logged; wrong args → not connected; send payload shape (`timings` list, `carrier_hz`, `repeat=1`, `gap_us=0`, `return_response=False`, `timeout`); not connected → `IrNotConnected`; `ConnectionNotEstablishedAPIError` → `IrNotConnected`; timeout → `IrSendUnknown`; `success=False` → `IrSendUnknown`; other `APIConnectionError` → `IrSendUnknown`; disconnect → not connected and `on_connection(False)`; sends are serialized by the lock; stop stops the logic and disconnects; connect error is logged.
- `tests/ir/test_fake.py` (with `FakeClock`): one test per FakeDenonAmp rule (wake + settle, ignore during settle, second zone no settle, last zone off = standby, POWER_ON/OFF, clamp at top, step below bottom lands on floor, presets with/without `presets_work`, inputs, mute, off-zone ignored, unknown recorded, held key raises, gap exactly at minimum ok); `from_amp_config`; FakeIrTransport: delivers presses at their virtual times and takes the air time, records sends, not connected raises, `fail_next("not_connected")` sends nothing, `fail_next("unknown", 2)` delivers two then raises, failures are queued in order, carrier mismatch raises, empty send raises, `on_connection` on start/stop/set_connected, back-to-back chunks keep gaps (no held key).
