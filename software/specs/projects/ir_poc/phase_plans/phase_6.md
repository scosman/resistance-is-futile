---
status: complete
---

# Phase 6: HA, app wiring and CLI

## Overview

Connects everything built so far into the running service. `stereo.ha` adds the MQTT client (aiomqtt with reconnect, LWT and an in-memory fake broker), the retained `stereo/state` mirror the Phase 4 `StateStore` takes, the HA bridge (discovery, retained state from `ControllerStatus`, commands to the Controller, retained commands ignored) and the HA REST client that implements the Phase 4 `PlugSwitch`. `app.py` builds the components from config in dependency order and runs them as watched tasks: any task that crashes or returns is logged with its name and stops the service non-zero (systemd restarts it), which also surfaces a reconciler fail-stop (backlog). `cli.py` adds the `stereo` console script: `run [--dev]`, `status`, `doctor`, `ir send`, `ir test-volume`, `ir test-settle`, `ir decode`. The IR bench tools live in `ir/tools.py` so they run in virtual time in tests. An end-to-end test runs the whole app with the fake IR transport, `fake_shairport.py` children, the fake MQTT broker and a mocked HA REST API. `tools/gen_denon_ir.py` is deleted.

## Steps

1. **Dependencies** (`pyproject.toml`): `aiomqtt`, `httpx`, `typer`; console script `stereo = "stereo.cli:app"`. Drop the `tools/` note from the ruff comment.

2. **`src/stereo/ha/mqtt.py`**:
   ```python
   STATUS_TOPIC = "stereo/status"; STATE_TOPIC = "stereo/state"
   @dataclass(frozen=True)
   class MqttMessage: topic: str; payload: str; retain: bool

   class MqttClient(Protocol):
       @property
       def connected(self) -> bool
       def publish(self, topic: str, payload: str, *, retain: bool = False) -> None  # dropped while down
       def subscribe(self, topic: str, handler: Callable[[MqttMessage], None]) -> None  # kept across reconnects
       def unsubscribe(self, topic: str) -> None
       def add_on_connect(self, callback: Callable[[], None]) -> None
       async def run(self) -> None              # connect loop, forever
       async def close(self) -> None            # publish "offline" (clean disconnects skip the LWT)

   class AiomqttClient:                         # LWT stereo/status "offline" retained; "online" on connect;
       def __init__(self, host, port, *, username, password, clock, client_factory=aiomqtt.Client)
                                                # reconnect backoff 1 s → 60 s; one ordered op queue
   class FakeBroker: retained: dict[str, str]; published: list[MqttMessage]; def publish(...)  # tests, exact topics
   class FakeMqttClient(broker): same protocol, in memory; set_connected(bool)

   class MqttStateMirror:                       # StateMirror for the StateStore
       def __init__(self, client: MqttClient, clock: Clock, topic: str = STATE_TOPIC)
       def publish(self, payload: str) -> None  # retained; latest re-published on reconnect
       async def retained(self, timeout_s: float) -> str | None   # subscribe, first retained msg or None, unsubscribe
   ```

3. **`src/stereo/ha/bridge.py`**:
   ```python
   class HaBridge:
       def __init__(self, cfg: Config, mqtt: MqttClient) -> None
       def attach(self, post: Callable[[HaCommand], None]) -> None   # Controller exists after the state load
       def start(self) -> None                  # subscribe commands, on (re)connect: discovery + all state
       def on_status(self, status: ControllerStatus) -> None
       def on_ir_connection(self, connected: bool) -> None
   def discovery(cfg: Config, prefix: str) -> dict[str, dict]   # topic → config payload
   def state_payloads(status: ControllerStatus | None, ir_connected: bool, cfg) -> dict[str, str]
   ```
   Entities per controller.md (one device "Stereo", availability `stereo/status`): Fix button (`stereo/cmd/fix`), Record Player switch (`stereo/cmd/record`, state `stereo/record`), Record Volume number slider 0–100 (`stereo/cmd/record_volume`, state `stereo/main/pct`), per zone volume sensor (`stereo/<zone>/db`: JSON `{"db", "exact", "lo_db", "hi_db"}`, `db` null unless exact, so HA shows unknown rather than a guess), power binary_sensor (`stereo/<zone>/on`), input sensor (`stereo/<zone>/input`), per target playing binary_sensor, IR connected diagnostic binary_sensor. Unknown values publish `None` (HA's unknown). State published retained, only changed topics, all of them on (re)connect. Commands: retained messages ignored; `ON`/`OFF` for the record switch; Record Volume payload must parse as a finite number within 0..100, anything else dropped with a warning; commands before `attach` dropped.

4. **`src/stereo/ha/rest.py`**:
   ```python
   class HaRest:                                # implements outdoor.PlugSwitch
       def __init__(self, url: str, token: str | None, *, timeout_s: float = 10.0,
                    transport: httpx.AsyncBaseTransport | None = None) -> None
       async def switch(self, entity_id: str, on: bool) -> None   # POST /api/services/<domain>/turn_on|off; PlugError
       async def check(self, entity_ids: Sequence[str]) -> str | None  # doctor: token + entities; problem or None
       async def aclose(self) -> None
   ```

5. **`src/stereo/app.py`**:
   ```python
   @dataclass(frozen=True)
   class Paths: state_dir: Path; run_dir: Path
       @classmethod
       def for_mode(cls, dev: bool, env: Mapping[str, str]) -> Paths   # dev: software/.state, .run;
                                                # else $STATE_DIRECTORY / $RUNTIME_DIRECTORY (systemd), else /var/lib/stereo, /run/stereo
   class TaskExited(RuntimeError)
   class App:
       def __init__(self, cfg, secrets, paths, *, dev=False, clock=None, mqtt=None, plug=None) -> None
       fake_amp: FakeDenonAmp | None           # ir.transport = "fake": the model amp, seeded from exact saved zones
       async def run(self) -> None             # until stop(); raises if a task crashes or exits
       def stop(self) -> None                  # signal handler
   async def serve(app: App) -> int            # SIGTERM/SIGINT → stop; 0 clean, 1 crash
   ```
   Order: bridge subscriptions → MQTT task → `StateStore.load()` (file, else retained, 3 s) → `initial_state` → transport (connection → reconciler + bridge) → driver → reconciler → outdoor → Controller (status → bridge) → `bridge.attach` → supervisor (`controller.post`, `controller.airplay_db`) → `transport.start()` → reconciler, controller, outdoor, supervisor tasks. Each task runs under a watcher that logs a crash (`task crashed`, task name, traceback) or an unexpected return and re-raises, so the TaskGroup stops everything. Stop: supervisor stopped first (no events from the deliberate stop), state flushed, MQTT `offline`, transport stopped, tasks cancelled. The state is also flushed when a task crashed.

6. **`src/stereo/ir/tools.py`** (bench tools, transport + clock injected):
   ```python
   class ToolError(Exception)
   def resolve(name: str, zone: ZoneId) -> tuple[str, Code]          # Cmd name (any case) or input name
   async def send(transport, ir: IrConfig, code, times: int) -> None # chunks of chunk_presses at press_gap_ms
   async def test_volume(transport, clock, cfg, *, zone, gap_ms, pattern, count, out) -> Level
   async def test_settle(transport, clock, cfg, *, zone, presses, interval_ms, out) -> dict[int, Level]
   def decode_text(text: str) -> list[str]                           # Pronto or signed µs list → code names
   ```
   `test_volume`: zone ON, settle, start at the -40 dB preset (preset zones) or the floor (step down `range_presses` + margin), then the pattern (`up`, `down`, `reverse` = (3 up, 1 down) × count/4) at `gap_ms`; prints and returns the expected end level. Refuses a pattern that could pass the cap if a too-short gap doubled the climb (held-key acceleration). `test_settle`: zone ON, settle, -40 preset, zone OFF, 10 s, zone ON, then `presses` single ups at `interval_ms`; prints the level for each count of ignored presses. Refuses if all presses landing would pass the cap.

7. **`src/stereo/doctor.py`**:
   ```python
   @dataclass(frozen=True)
   class CheckResult: name: str; status: Literal["ok", "fail", "skip"]; detail: str = ""
   type Runner = Callable[[Sequence[str]], Awaitable[tuple[int, str]]]
   async def run_command(args) -> tuple[int, str]
   async def run_checks(cfg, env, *, runner, check_ir, check_mqtt, check_ha) -> list[CheckResult]
   ```
   Checks: `.env` keys; `shairport-sync -V` (5.6.3, AirPlay2, smi11); `nqptp -V` (1.2.9, smi11); nqptp and avahi-daemon active; each target's ALSA card in `aplay -L`; ESP32 connects with `send_raw`; MQTT login; HA token and every `plug_entity`; with `stereo` running, `avahi-browse -rtp _airplay._tcp` shows each target's name on its port, and NQPTP did not start after `stereo`. Exit non-zero if any check fails. Prints the effective config.

8. **`src/stereo/cli.py`** (typer): `run [--dev] [--config]`; `status [--dev]` (saved state, service state); `doctor`; `ir send NAME [--zone] [--times] [--transport] [--force]`; `ir test-volume --gap-ms [--zone] [--pattern] [--count] [--transport] [--force]`; `ir test-settle [--zone] [--presses] [--interval-ms] [--transport] [--force]`; `ir decode PRONTO|FILE`. The three sending tools refuse while `systemctl is-active stereo` says active unless `--force`, and then remind to press Fix. `--transport fake` uses `FakeIrTransport` + `FakeDenonAmp` and prints the fake amp's resulting level.

9. Delete `tools/gen_denon_ir.py`; point its mentions (`esphome/stereo-ir.yaml` comment, `stereo_v2/docs/bench_ir_presets.md`) at `stereo ir`.

## Tests

- `tests/ha/test_mqtt.py`: fake broker retained/subscribe semantics; `MqttStateMirror` returns the retained payload, None on timeout (virtual time), unsubscribes, re-publishes the latest on reconnect; `AiomqttClient` against a stub aiomqtt client: subscribes on connect, publishes `online`, LWT configured, ordered publishes, drops while down, reconnects with backoff after `MqttError`, `close()` publishes `offline`.
- `tests/ha/test_bridge.py`: discovery payloads golden (Option 1); state payloads (exact/unknown level, unknown power/input, playing, IR connected); publishes only changes, everything on reconnect; commands → `HaCommand` (fix, record ON/OFF, record volume); retained commands ignored; bad payloads dropped; commands before `attach` dropped.
- `tests/ha/test_rest.py` (httpx `MockTransport`): turn_on/turn_off URL, body and bearer token; HTTP error, connect error and missing token → `PlugError`; `check` reports a bad token and a missing entity.
- `tests/test_app.py` (end to end, virtual time, real `fake_shairport.py` children): AirPlay start → amp on at the curve level, HA entities and states published, outdoor plug on through HA REST; Record Player ON from MQTT → phono, retained command ignored; pause → standby repair → off after 5 min; stop → no events, state flushed, `offline` published; restart with `state.json` removed seeds from the retained MQTT state; a crashing task stops `run()` with the crash logged under the task's name; `Paths.for_mode`.
- `tests/ir/test_tools.py` (fake transport, virtual time): `resolve` names/inputs/unknown; `send` chunks at the gap; `test_volume` up/down/reverse expected end equals the fake amp, floor start for a floor zone, cap refusal; `test_settle` table and the fake amp's end level matches the row for its settle; `decode_text` on a Pronto capture and a timings list.
- `tests/test_doctor.py`: each command check passing and failing with a scripted runner; missing binaries; avahi parsing (escaped names); NQPTP start order; overall result.
- `tests/test_cli.py` (typer `CliRunner`): `ir decode`, `ir send --transport fake`, refusal while the service is active, `status` from a state file, `run` with an invalid config exits 2.
