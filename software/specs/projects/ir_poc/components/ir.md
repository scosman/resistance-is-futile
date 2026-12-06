---
status: complete
---

# Component: IR (codec, code table, transport, fakes, firmware)

Package `stereo.ir`. Turns named Denon commands into raw timings, sends them through a swappable transport (the MCE USB transceiver over LIRC, or a thin ESPHome action on the ESP32; `ir.transport` picks one), and provides the fakes the rest of the system is tested against. Research: [denon-ir-codes](../research/architecture-unknowns/denon-ir-codes/summary.md), [esphome-raw-transmitter](../research/architecture-unknowns/esphome-raw-transmitter/summary.md); the LIRC side is the `irtx` package ([ir_lirc_transmitter](../../ir_lirc_transmitter/architecture.md)). The bench generator `stereo_v2/software/tools/gen_denon_ir.py` is the reference encoder; `codec.py` replaces it, and the tool is deleted once `stereo ir` exists.

## codec.py

Pure functions, no I/O.

```python
DENON_UNIT_US = 264          # 15-bit: bit0 = +264 -792, bit1 = +264 -1848, stop +264, lead-out -43560
DENON_CARRIER_HZ = 38_000
DENONK_UNIT_US = 432         # Kaseikyo: header +3456 -1728, bit0 +432 -432, bit1 +432 -1296, stop +432, lead-out -74736
DENONK_CARRIER_HZ = 37_000

@dataclass(frozen=True)
class Denon15:   device: int; obc: int          # "02-225" → Denon15(2, 225)
@dataclass(frozen=True)
class DenonK:    genre1: int; genre2: int; func: int   # "4.1.292"
Code = Denon15 | DenonK

def encode_frame15(device: int, obc: int, inverted: bool) -> list[int]
    # D:5, F:8 (or ~F), frame bits 00 (or 11), LSB first; ends with stop mark + lead-out
def encode_press(code: Code) -> list[int]
    # Denon15: N, I, N (96 durations, ≈197 ms). DenonK: one frame (100 durations).
def carrier_for(code: Code) -> int
def press_with_gap(code: Code, gap_ms: int) -> list[int]
    # encode_press, then the final lead-out becomes max(lead_out, gap_ms*1000) µs
def chunk(code: Code, presses: int, gap_ms: int) -> list[int]
    # press_with_gap repeated `presses` times, concatenated

def decode(timings: Sequence[int], tolerance: float = 0.35) -> list[Code]
    # inverse, for fakes, tests and `stereo ir decode`: splits on spaces > 20 ms, classifies
    # each frame as 15-bit or Kaseikyo by its first mark, validates the inverted frame / check
    # byte, and collapses N,I,N (and N,I,N,I,N) into one press of one Code. Raises DecodeError.
def from_pronto(pronto: str) -> list[int]  # for golden tests against the captured codes
```

Timings are signed µs (+mark, -space), the same convention as ESPHome `transmit_raw`. Durations over 32 767 µs are split by ESPHome itself; the codec doesn't need to.

## codes.py

```python
class Cmd(StrEnum):
    POWER_ON, POWER_OFF, MAIN_ON, MAIN_OFF, ZONE2_ON, ZONE2_OFF,
    MAIN_VOL_UP, MAIN_VOL_DOWN, ZONE2_VOL_UP, ZONE2_VOL_DOWN,
    MAIN_PRESET_0, MAIN_PRESET_M20, MAIN_PRESET_M40,
    ZONE2_PRESET_0, ZONE2_PRESET_M20, ZONE2_PRESET_M40, MUTE_TOGGLE

CODES: dict[Cmd, Code]            # e.g. Cmd.POWER_ON: Denon15(2, 225), Cmd.ZONE2_VOL_UP: Denon15(12, 141)
MAIN_INPUTS: dict[str, Code]      # "phono": Denon15(2,195), "cd": (2,196), "dvd": (2,227), "tv": (2,201), "aux": (2,198), ...
ZONE2_INPUTS: dict[str, Code]     # "cd": Denon15(12,144), ... from code-table.md
PRESET_CMDS: dict[ZoneId, dict[Level, Cmd]]   # Level in half-dB: {-40: MAIN_PRESET_M20, -80: MAIN_PRESET_M40, 0: ...}
```

The full table comes from [code-table.md](../research/architecture-unknowns/denon-ir-codes/code-table.md). If the bench test shows the 15-bit presets fail but Denon-K 4.1.372–374 work, only the `CODES` entries change. Quick Select codes stay out of the table (not used, per the anchor decision).

## transport.py

```python
class IrError(Exception): ...
class IrNotConnected(IrError): ...     # nothing was sent; safe to retry
class IrSendUnknown(IrError): ...      # timeout/failure after sending started; state unknown

class IrTransport(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    @property
    def connected(self) -> bool: ...
    async def send(self, timings: Sequence[int], carrier_hz: int) -> None: ...

class EsphomeTransport:
    def __init__(self, host: str, expected_name: str, noise_psk: str | None, timeout_s: float,
                 on_connection: Callable[[bool], None]) -> None
```

`EsphomeTransport`:
- `APIClient(host, 6053, None, noise_psk=noise_psk, expected_name=expected_name, client_info="stereo")`, wrapped in `ReconnectLogic(client=..., on_connect=..., on_disconnect=..., name=...)`.
- `on_connect`: `list_entities_services()`, finds the `UserService` named `send_raw`, then marks itself connected. If the action is missing it logs an error ("flash esphome/stereo-ir.yaml") and stays disconnected.
- `send`: if not connected, raises `IrNotConnected`. Otherwise `await cli.execute_service(svc, {"timings": list(timings), "carrier_hz": carrier_hz, "repeat": 1, "gap_us": 0}, return_response=False, timeout=timeout_s + air_time)`, where `air_time = sum(abs(t) for t in timings) / 1e6` (the device replies only after the whole chunk has played). `success=False` or a timeout raises `IrSendUnknown`; a connection error before the request is written raises `IrNotConnected`.
- One `asyncio.Lock` around `send`, so at most one request is in flight (the ESP32 serializes anyway; the lock keeps errors attributable).

Several API clients can be connected at once (HA's ESPHome integration stays connected for the legacy switches; `stereo` is a second client). That is supported by ESPHome.

## lirc.py

```python
class LircTransport(IrTransport):
    def __init__(self, settings: LircSettings, timeout_s: float,
                 on_connection: Callable[[bool], None]) -> None   # settings from [ir.lirc]
    problem: str | None          # why it isn't connected (failed health checks), for the CLI

def plan_writes(timings: Sequence[int], caps: Capabilities) -> list[Write]
    # Write(timings: positive pulse/space µs, pulse first and last; idle_after_us)
```

An adapter over irtx's `LircTransmitter` (`/dev/lirc-mce`, no `lircd`); neither package's interface changes. `stereo` depends on `irtx` as a uv path dependency (`irtx/`, editable).

- **Connected** while `LircTransmitter.health()` has no failing check (device, permissions, open, send mode, emitters; a missing `mceusb` driver is only a warning). `start()` checks once; while not connected it checks again every 5 s and calls `on_connection(True)` when the device is back, which wakes the reconciler.
- **send**: `IrNotConnected` at once if not connected. Otherwise the chunk is split with `plan_writes` against the transmitter's capabilities and each write goes out as `IrSequence.single(IrFrame(carrier_hz, write.timings))`, the `idle_after_us` slept in software after it, including the trailing press gap, so `send` returns only after the whole chunk has played, as with the ESP32.
- **Splitting**: the kernel takes at most 1023 timings and 500 ms of air time per write (`ir.lirc` can lower them, and set `max_space_us` if mceusb turns out to cap long spaces). A write ends at a mark; when the rest doesn't fit, it ends before the longest space it could include (the latest, on ties). In a chunk that is a press gap, so N-I-N frames stay hardware-timed and only press gaps are timed in software, which can only make them longer. With the defaults a 15-bit press (~153 ms of marks and spaces) is one write; two Denon-K presses fit in one.
- **Errors**: one worker thread runs every write in order, so a send whose caller is cancelled still finishes (with its gap) before the next starts. A `TransmitterError` before the first write of a send is `IrNotConnected` (nothing went out); once a write was attempted it is `IrSendUnknown`. No completion within `timeout_s` + the chunk's air time is `IrSendUnknown`. Every failure marks the transport not connected until the next health check passes.
- `stop()` cancels the checks, closes the device once any send in flight has finished, and reports disconnected.

### Press and chunk format

One `send` = one chunk = `chunk(code, n, press_gap_ms)`: n presses, each N-I-N followed by `press_gap_ms` of idle. The gap is inside the timings the ESP32 plays, so delayed or bunched Wi-Fi delivery can never put two presses closer than the gap. With `non_blocking: false` the call returns after the last idle period has elapsed on the device. At 197 ms per press + 300 ms gap, a 4-press chunk is about 2 s; one action call at 4 presses is 4 × 96 = 384 timings, far below the 32 KiB API message limit. Over LIRC the same chunk goes out as one write per press (15-bit) with the press gaps timed in software ([lirc.py](#lircpy)).

## fake.py

```python
class FakeIrTransport(IrTransport):
    """Decodes every send and forwards the presses to a FakeDenonAmp. Records sends with
    virtual timestamps for gap assertions. Can be told to fail: fail_next(kind, after_presses)."""

@dataclass
class FakeAmpConfig:
    settle_s: float
    presets_work: bool              # bench outcome under test
    floor_db: float; top_db: float  # range ends per zone
    step: dict[ZoneId, int]
    min_press_gap_ms: int           # closer presses → HeldKeyError (test failure)

class FakeDenonAmp:
    """Behavioural model of the AVR-888 as far as ir_poc relies on it."""
    zones: dict[ZoneId, ZoneState]  # ground truth
    def press(self, code: Code, t: float) -> None
```

FakeDenonAmp rules: zone ON from standby wakes the amp and starts the settle window, during which all other codes are ignored (as the real amp does); turning the last zone off is standby; volume steps clamp at the range ends (stepping below the bottom lands on `floor_db`); presets set the level only if `presets_work`; inputs set the zone's input; codes for a zone that is off are ignored; unknown codes are recorded and ignored.

Tests also use `FakeDenonAmp` for the CLI tools (`--transport fake`), so `stereo ir test-volume` can be exercised in the VM.

## Firmware

`esphome/deprecated-stereo-ir.yaml` gets one action, plus `non_blocking: false` on the existing transmitter. Everything else (legacy switches, bench buttons) stays until the Final decisions phase, when both are removed and the device holds no codes.

```yaml
api:
  # encryption: key: !secret api_encryption_key   # optional; if set, also put it in .env (ESPHOME_NOISE_PSK)
  actions:
    - action: send_raw
      variables:
        timings: int[]
        carrier_hz: int
        repeat: int
        gap_us: int
      then:
        - remote_transmitter.transmit_raw:
            code: !lambda "return {timings.begin(), timings.end()};"
            carrier_frequency: !lambda "return carrier_hz;"
            repeat:
              times: !lambda "return repeat;"
              wait_time: !lambda "return gap_us;"
        - api.respond:
            success: true

remote_transmitter:
  pin: GPIO39
  carrier_duty_percent: 50%
  non_blocking: false
```

`stereo` always sends `repeat: 1, gap_us: 0` (gaps live in the timings); the variables stay for manual use from HA. A future wired REMOTE CONTROL IN jack is a second transmitter (inverted, open-drain pin) with its own action; `stereo` would send `carrier_hz: 0` to it. Not built in this project.

## CLI tools (in cli.py, using this package)

- `stereo ir send <cmd|input> [--zone main|zone2] [--times N] [--transport esphome|lirc|fake]`: send named commands, e.g. `stereo ir send MAIN_PRESET_M40`.
- `stereo ir test-volume --gap-ms 150 [--zone main] [--pattern up|down|reverse] [--count 20]`: from a preset (or floor) start point, plays the pattern at that gap and prints the expected end level for the user to compare with the display. `reverse` is (3 up, 1 down) × count/4.
- `stereo ir decode <pronto|timings-file>`: prints decoded codes (debugging captures).
- `stereo ir test-settle [--zone main] [--presses 20] [--interval-ms 500]` (P3): preset -40, zone off, wait 10 s, zone on, then `presses` single volume-up presses at `interval-ms` starting immediately. Prints the level for each possible count of ignored presses (e.g. "-35.0 dB = first 10 ignored = ~5 s settle"); the user reads the display and picks the match.

Every tool takes `--transport esphome|lirc|fake` (default `ir.transport`); with `lirc` it stops with the failed health checks if the transceiver isn't ready. All three refuse to run while `stereo.service` is active (`systemctl is-active`), unless `--force`, because they move the amp behind the tracked state. After a forced run, `stereo` should be told to re-anchor (Fix button).

## Tests

- Golden: decode each Pronto capture in `deprecated-stereo-ir.yaml` (copied to `tests/fixtures/stereo_ir_pronto.yaml`) → expected Denon15 codes (02-225, 02-226, 02-195, 02-198, 02-123, 02-124, 02-241, 02-242).
- Round trip: `decode(encode_press(c)) == [c]` for every code in the tables; `decode(chunk(c, n, gap)) == [c] * n`.
- Denon-K bytes equal Denon's printed bytes for Quick Select (e.g. `54 32 40 41 12 13`).
- `press_with_gap`: last space ≥ gap; no other durations changed.
- `plan_writes`: a 15-bit 4-press chunk is 4 writes with the press gaps between; Denon-K keeps two presses per write; long spaces over `max_space_us` are cut out; a property test (random timings and limits) that the writes replay the timings exactly and each fits the limits.
- `LircTransport` against a fake kernel `SysIO`: writes and gaps of a chunk, carrier per send; missing device → `IrNotConnected`, nothing written, connects once the device appears; a failing ioctl before the write → `IrNotConnected`; a failing or later write → `IrSendUnknown`; a stuck send times out as `IrSendUnknown`; a cancelled send finishes its gap before the next write.
- `EsphomeTransport` with a stubbed `APIClient`: missing action → not connected; timeout → `IrSendUnknown`; not connected → `IrNotConnected`; payload shape.
- `FakeDenonAmp`: each rule above has a test.
