---
status: complete
---

# Component: `stereo.serial`

## Purpose and scope

Drive the AVR-888 over its UART: encode commands, parse lines, keep the port open across unplugs, turn the Controller's desired state into the fewest commands, and report what the amp says. Plus a fake amp and the `stereo serial` tools.

Not in scope: policy (Controller), the `Amp` interface itself (components/amp_interface.md), container setup (architecture.md, Deploy).

Protocol facts: [`../research/denon-serial/denon-protocol/protocol-document.md`](../research/denon-serial/denon-protocol/protocol-document.md), [`ambiguities.md`](../research/denon-serial/denon-protocol/ambiguities.md). Prior-art lessons: [`../research/denon-serial/prior-art/lessons-for-driver.md`](../research/denon-serial/prior-art/lessons-for-driver.md). Link and tests: [`../research/denon-serial/async-serial-python/`](../research/denon-serial/async-serial-python/summary.md).

## `protocol.py` (pure, no I/O)

```python
INPUTS: dict[ZoneId, dict[str, str]]   # config name -> protocol code
#   main:  phono PHONO, cd CD, tuner TUNER, dvd DVD, tv TV/CBL, vcr VCR, dvr DVR, vaux V.AUX, aux AUX
#   zone2: the same minus none known (Zone 2 sources are analog; the doc lists the same SI names;
#          keep dvd/tv/vcr/dvr/vaux/aux/cd/tuner/phono). No serial code for the IR names hdp, sat, tape.
CODE_TO_INPUT: dict[str, str]           # reverse (one code per name; "DVD" -> "dvd")

def encode_power(on: bool) -> str                       # "PWON" | "PWSTANDBY"
def encode_zone_power(zone: ZoneId, on: bool) -> str    # "ZMON"/"ZMOFF" | "Z2ON"/"Z2OFF"
def encode_input(zone: ZoneId, name: str) -> str        # "SICD" | "Z2CD"
def encode_level(zone: ZoneId, level: Level) -> str     # see below; ValueError out of range/granularity
def encode_query(what: Literal["PW", "ZM", "MV", "SI", "Z2", "MU"]) -> str   # "PW?" etc.

@dataclass(frozen=True) class Power:      on: bool                    # PWON / PWSTANDBY
@dataclass(frozen=True) class ZonePower:  zone: ZoneId; on: bool      # ZMON/ZMOFF, Z2ON/Z2OFF
@dataclass(frozen=True) class Volume:     zone: ZoneId; level: Level | None   # None = "---"
@dataclass(frozen=True) class Input:      zone: ZoneId; name: str | None      # None = code we don't map
@dataclass(frozen=True) class Mute:       zone: ZoneId; on: bool
@dataclass(frozen=True) class Unknown:    raw: str
type Message = Power | ZonePower | Volume | Input | Mute | Unknown

def parse(line: str) -> Message
```

- **Main level encoding** (half-dB `Level`, -80.0 dB = -160): `v = level + 160` (half-dB above -80). `v % 2 == 0` → `f"MV{v // 2:02d}"`; else `f"MV{v // 2:02d}5"`. Valid -80.0..+18.0 dB. Examples: -34.5 dB → `MV455`, 0 dB → `MV80`, +0.5 → `MV805`, -79.5 → `MV005`, -80.0 → `MV00`.
- **Zone 2 encoding:** whole dB only (`level % 2 == 0`, else ValueError), -70..+18 dB → `f"Z2{db + 80:02d}"` (`Z210`..`Z298`).
- **Parsing:** strip `\x00` and `\n` anywhere, then whitespace at the ends; empty → `Unknown("")`. Grammar first match wins:
  - `PWON`, `PWSTANDBY` → `Power`.
  - `ZMON`, `ZMOFF` → `ZonePower(main)`.
  - `MVMAX…` → `Unknown` (ignored, ambiguity 12). `MV` + `99` → `Volume(main, None)`; `MV` + 2 digits `nn` → `(nn - 80)` dB; + 3 digits `nn5` → `nn - 80 + 0.5` dB. Anything else after `MV` → `Unknown`.
  - `MUON`/`MUOFF` → `Mute(main)`; `Z2MUON`/`Z2MUOFF` → `Mute(zone2)`.
  - `SI` + code → `Input(main, CODE_TO_INPUT.get(code))`.
  - `Z2ON`/`Z2OFF` → `ZonePower(zone2)`; `Z2` + `99` → `Volume(zone2, None)`; `Z2` + 2 digits in 10..98 → level; `Z2` + 3 digits ending in 5 → parse defensively as the half step (ambiguity 8); `Z2` + known code → `Input(zone2, name)`; `Z2` + other letters → `Input(zone2, None)` (e.g. `Z2SOURCE`).
  - Everything else (`MS…`, `CV…`, `PS…`, `SV…`) → `Unknown`.
- Mute is parsed and logged only; not part of `ZoneState` (out of scope; functional spec non-goals).

## `link.py`: `DenonLink`

```python
class LinkDown(Exception): ...

class Link(Protocol):                     # also implemented by FakeLink
    @property
    def connected(self) -> bool: ...
    async def start(self) -> None: ...    # spawn the supervisor; returns at once
    async def stop(self) -> None: ...
    async def send(self, cmd: str) -> None: ...      # writes cmd + "\r"; LinkDown if not connected
    def subscribe(self, on_line: Callable[[str], None], on_state: Callable[[bool], None]) -> None: ...

class DenonLink:
    def __init__(self, device: str, clock: Clock, *, reopen_s: float, open_port=serialx_open) -> None
```

- Supervisor task: loop { open `device` with serialx (9600 8N1, exclusive, no flow control, raw); `on_state(True)`; read chunks, split on `\r`, buffer partial lines (max 256 bytes, then drop with a warning), call `on_line` per line; on `OSError`/EOF: close (drop reader/writer before awaiting close, the denon-rs232 #13 lesson), `on_state(False)`, wait `reopen_s`, retry }. Any open error (`FileNotFoundError`, `ENXIO`, `EACCES`, `EBUSY`) is "not connected"; log it at info once per distinct error, not every retry.
- `send` writes and awaits drain (bytes in the kernel), not `tcdrain`.
- `open_port` is injectable (tests pass a pty opener; default wraps serialx).

## `SerialAmp` (`amp.py`), implements `Amp`

### State

- `self._state: AmpState`: built from what the amp reports. Initially every zone `ZoneState(on=None, input=None, level=unknown_range)` and `standby` unknown; `ready_at = -inf`.
- `self._amp_power: bool | None` (PW), plus per zone a `_Want` record:

```python
@dataclass
class _Field[T]:
    want: T | None = None      # latest desired value
    done: T | None = None      # last value we acted on (sent and confirmed, adopted, or found already true)
@dataclass
class _ZoneWant:
    on: _Field[bool]; input: _Field[str]; level: _Field[Level]; playing: bool = False
```

A field is **pending** when `want is not None and want != done`.

### Inputs (synchronous)

- `set_desired(zone, d, playing)`: validate input (`inputs(zone)`), set `want` for on/input/level, `playing`; if `on.want` changes False→True, set `input.done = level.done = None` (a power-on re-asserts input and level; functional spec). Wake the loop.
- `adopt(zone, d, playing)`: set `want = done = value` for all three fields; no wake needed.
- `request(FixJob(zones))`: queue a full read, then for each zone that is on: `input.done = level.done = None`. Report `done` once those fields are not pending (or `dropped` if the link is down for longer than 10 s meanwhile). `request(NightlyJob)`: `on_job_done(job, "done")` from the loop on its next pass (never synchronously inside `request`). `maintaining` is always False.

### The loop (`run`)

One command in flight; at least `min_gap_ms` between sends; nothing but `PWON`/`PW?` before `ready_at`.

Each pass, in order:
1. Link down → sleep until it's up (`on_connection(False)` already sent by the link callback).
2. Pending full read → `_read_all()`.
3. A zone with `on.want True` pending and amp power not True → send `PWON`; set `ready_at = now + settle_s`; on the `PWON` line (or after `reply_timeout_s`) keep going; sleep until `ready_at`; then `_read_all()`. If no line at all has arrived by `ready_at + reply_timeout_s` → amp not answering (below).
4. For each zone (main first, then Zone 2), the first pending field in the order **on, input, level**; except when `on.want` is False: **level** (only if the zone is on; this is the "set before off" step), then **on**. If the amp already reports the wanted value, mark done without sending.
5. After a zone goes off: if no zone wants on and amp power is True → `PWSTANDBY` (then expect `PWSTANDBY`, and from then on silence is normal).
6. Nothing pending → idle; sleep until woken, or until `keepalive_s` of RX silence while amp power is True → send `PW?`.

**Sending a set and confirming it** (`_set(cmd, matches)`): send; wait up to `reply_timeout_s` for any parsed message that `matches` (same zone and kind: `ZonePower`, `Input`, `Volume`). The message updates state (every message does, through the reader). If it came: done (`field.done = field.want` as sent, even if the value differs: the knob or the amp's Volume Limit won, and the state shows the truth). If not: send the matching query (`ZM?`, `MV?`, `SI?`, `Z2?`) once; if the state now equals the sent value → done; else resend, up to `retries` extra times; then log a warning and mark done. A new `want` arriving while waiting doesn't cancel the wait (bounded by the timeouts); the next pass picks it up, so a slider drag coalesces to the latest target.

**`_read_all()`**: `PW?` (wait for `Power`). `PWSTANDBY` → zones on=False, levels/inputs unknown, done. No reply → treat as standby (functional spec: can't answer in standby), `on_connection` stays True. `PWON` → `ZM?`, `MV?`, `SI?` (each awaited for its kind), then `Z2?` and collect `Z2…` lines for `z2_collect_ms`; any missing piece stays unknown and is logged.

**Amp not answering** (no line by `ready_at + reply_timeout_s` after `PWON`, or a query unanswered while amp power is True): state → unknown (`on=None`, ranges unknown), `on_connection(False)`; then `PW?` every 5 s; on the first line: `on_connection(True)` and `_read_all()`.

**Reader** (link `on_line`): `parse`, log at debug; update `self._state` (`Power` → amp power, and on `PWSTANDBY` all zones off; `ZonePower`/`Volume`/`Input` → that zone). An unsolicited `PWON` (front panel or remote) → `ready_at = now + settle_s` and a full read once ready. Then classify: a message is **ours** if it matches the set or query currently awaited; otherwise **external**, and `on_external(zone, new ZoneState)` fires for `ZonePower`/`Volume`/`Input` changes. `on_change(state)` fires on every change.

**Safety:** `_set` for a level checks `level <= cfg.amp.zones[zone].cap_level` (and the encoder's range) before sending; else `SafetyError`.

Startup: `saved_zones` ignored. `start()` starts the link. The first link-up triggers `_read_all()` before anything is sent.

## `fake.py`: `FakeDenon` and its links

```python
class FakeDenon:
    """Model AVR-888 over serial: state, protocol replies and events, standby silence, settle."""
    def __init__(self, clock: Clock, *, settle_s: float = 4.0, echo_sets: bool = True,
                 standby_silent: bool = True, ignore: Callable[[str], bool] = lambda c: False) -> None
    power: bool; zones: dict[ZoneId, FakeZone]  # on, input code, level
    received: list[str]                          # every command, for assertions
    def feed(self, cmd: str) -> list[str]        # lines to send back (after settle/standby rules)
    def knob(self, zone: ZoneId, level: Level) -> None          # external change → emits the event
    def remote_power(self, zone: ZoneId | None, on: bool) -> None
    def mains(self, on: bool) -> None            # power loss: silent, state reset

class FakeLink(Link): ...          # in-process: feed() replies delivered via clock.call_soon (virtual time)
async def serve_pty(model: FakeDenon) -> PtyFake    # master side of os.openpty(), raw mode; .path, .unplug(), .replug()
```

Behaviour: queries answer with the current value (`Z2?` → `Z2ON|OFF`, `Z2<code>`, `Z2<nn>` in that order); sets apply and echo when `echo_sets`; `PWON` from standby wakes, emits `PWON` then a burst (`ZMON`, `MUOFF`, `PSFRONT A`), and ignores all other commands for `settle_s`; in standby with `standby_silent` nothing is sent back (but `PWON` is heard); `ignore(cmd)` drops chosen commands (silent ignore fault); levels above the protocol range are ignored, as the amp would.

`--dev` / `device = "fake"`: `make_amp` builds a `FakeDenon` + `FakeLink` on the app clock.

## `tools.py` and `stereo serial` (cli.py)

Each command: `--config`, `--device` (overrides config; `fake` allowed), `--force`. The tools read `[amp.serial]` whatever `amp.driver` says (so they work in L1 while the service still runs on IR). They refuse to run only when `stereo.service` is active **and** the config's `amp.driver` is `"serial"` (the service holds the port), unless `--force` (`_guard`, generalised with a `when` predicate). Output is plain text, one line per event, timestamps as `+12.345s` from start.

| Command | Implementation |
| --- | --- |
| `listen [--seconds N]` (default: until Ctrl-C) | `DenonLink` only; print `rx  <line>  <hex>` for each line and `link up/down`. Sends nothing. |
| `send CMD [--wait-ms 500]` | Rejects CR/LF inside CMD. If `parse(CMD)` is a `Volume` set above the zone's cap → refuse. Send, print every line for `--wait-ms`. |
| `query` | `_read_all()` on a `SerialAmp` that never sends sets; print the parsed state per zone and amp power. |
| `set ZONE DB` | Cap-checked; `SerialAmp`-style `_set`; prints confirmation latency or "not confirmed (queried: …)". |
| `test-volume [--zone main\|zone2\|both] [--pattern "-50,-40,-60,-45"]` | Every level ≤ -30 dB unless `--allow-above` (still ≤ cap); for each jump print latency to the confirming line; then `query`. |
| `test-power` | Requires amp standby (else exits telling the user). `PWON`; prints time to the `PWON` line, then tries `MV?` every 250 ms and prints when the first answer comes (the real settle); `MV` set to the current level (no change) to show sets are accepted; `PWSTANDBY`. |

## Test plan

`tests/serial/test_protocol.py`
- `test_encode_main_levels` table: -80.0→`MV00`, -79.5→`MV005`, -34.5→`MV455`, -40.0→`MV40`, 0→`MV80`, +0.5→`MV805`, +18.0→`MV98`; out of range raises.
- `test_encode_zone2_levels`: -70→`Z210`, -40→`Z240`, +18→`Z298`; half step and -71 raise.
- `test_parse_table`: every grammar row above, including `MV99`→None, `MVMAX 98`→Unknown, `Z2SOURCE`→Input(None), `SITV/CBL`→tv, `SIV.AUX`→vaux, NUL/LF stripped, `PSFRONT A`→Unknown, empty.
- `test_roundtrip_levels` (hypothesis): every valid main level and whole-dB Zone 2 level parses back to itself.
- `test_inputs_cover_config`: the inputs used in `config/*.toml` exist in `INPUTS`.

`tests/serial/test_link.py` (Linux pty; `skipif` elsewhere)
- `test_lines_split_across_reads`, `test_lf_and_nul_tolerated`, `test_overlong_line_dropped`.
- `test_unplug_reconnects`: close the pty master → `on_state(False)`, send raises `LinkDown`; new pty behind a re-pointed symlink → `on_state(True)`.
- `test_missing_device_retries_quietly`: no path → one info log, retries every `reopen_s`.
- `test_exclusive_open`: a second open of the same pty fails.

`tests/serial/test_amp.py` (FakeDenon + FakeLink + FakeClock)
- `test_startup_reads_state_sends_nothing_else`.
- `test_startup_in_standby_no_reply_is_standby_and_connected`.
- `test_power_on_from_standby_waits_settle_then_on_input_level` (asserts `received` order and that nothing but `PWON` precedes `ready_at`).
- `test_volume_jump_is_one_command` (main -60 → -20 dB: exactly one `MV40`).
- `test_slider_drag_coalesces` (20 targets inside one round trip → ≤ 2 sends, last one wins).
- `test_zone2_whole_db`.
- `test_knob_change_not_fought_and_reported_external` (FakeDenon.knob → `on_external`, no command sent).
- `test_remote_power_off_not_fought`; `test_remote_input_change_not_fought`.
- `test_power_on_edge_reasserts_input_and_level` (input changed at the amp while idle; next session sets it back).
- `test_off_sets_resume_level_then_off_then_standby` (`MV…`, `ZMOFF`, then `PWSTANDBY` only when the last zone is off).
- `test_unconfirmed_set_queries_then_retries_then_gives_up` (FakeDenon `ignore`).
- `test_value_differs_in_echo_accepted` (Volume Limit / knob race).
- `test_fix_reads_and_reasserts`; `test_nightly_done_immediately`.
- `test_link_down_then_up_rereads_and_sends_pending`.
- `test_amp_mains_off_marks_unknown_and_polls`; recovery on mains on.
- `test_unsolicited_pwon_holds_and_rereads`.
- `test_above_cap_raises_safety_error`.
- `test_stateful` (hypothesis `RuleBasedStateMachine`: rules set_desired, adopt, knob, remote power, link drop/restore, advance time; invariants: no `MV`/`Z2` level above cap ever in `received`; nothing but `PWON`/`PW?` sent within `settle_s` of a `PWON`; at most one command between replies or timeouts; after quiescence with no external events since the last `set_desired`, the fake's state equals the latest desired; no command is sent in response to an external event alone).

`tests/serial/test_tools.py`
- `listen` prints lines and sends nothing; `send` refuses an above-cap volume and embedded CR; `set` cap check; `test-volume` refuses above -30 dB without `--allow-above`; `query` output on the fake; `_guard` honoured.
