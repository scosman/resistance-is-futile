# aioesphomeapi client for the thin IR transmitter

Versions checked 2026-11-29: **aioesphomeapi 46.32.0** is the newest on PyPI (`pip index versions aioesphomeapi`); 46.33.0 was tagged on GitHub the same day. Signatures below were read from the `esphome/aioesphomeapi` source and re-checked by introspecting an installed 46.32.0 (`inspect.signature`). Note: `esphome==2026.11.1` itself pins `aioesphomeapi==46.25.1`, so install the client in the `stereo` venv independently of any ESPHome CLI install.

## Connecting with an encryption key (Noise PSK)

`APIClient.__init__` (`aioesphomeapi/client_base.py`):

```python
def __init__(self, address: str, port: int, password: str | None = None, *,
             client_info: str = "aioesphomeapi", keepalive: float = KEEP_ALIVE_FREQUENCY,  # 20.0 s
             zeroconf_instance=None, noise_psk: str | None = None, expected_name: str | None = None,
             addresses: list[str] | None = None, expected_mac: str | None = None,
             timezone: str | None = None, provide_time: bool = True,
             outgoing_connection_target: bool = False) -> None:
```

- `noise_psk`: "Encryption preshared key for noise transport encrypted sessions" — the same base64 string as the device's `api: encryption: key:` ("A 32-byte base64-encoded string", [ESPHome api docs](https://esphome.io/components/api/); README: "Generate an encryption key with `openssl rand -base64 32`").
- `expected_name`: "Require the devices name to match ... Can be used to prevent accidentally connecting to a different device if IP passed as address but DHCP reassigned IP." Use it.
- Password auth "was removed in ESPHome 2026.1.0" (aioesphomeapi README); `login=` on `connect()` is only for that legacy path.
- One-shot connect: `await cli.connect(login=False)` = `start_resolve_host` + `start_connection` + `finish_connection`. A client holds one connection; connecting twice raises `APIConnectionError("Already connected ...")`.
- Errors to handle: `InvalidEncryptionKeyAPIError`, `RequiresEncryptionAPIError` (device expects/doesn't expect Noise), `BadNameAPIError`, `TimeoutAPIError`, `SocketClosedAPIError`, all subclasses of `APIConnectionError` (`core.py`).

## Reconnect: `ReconnectLogic`

`aioesphomeapi/reconnect_logic.py`:

```python
ReconnectLogic(*, client: APIClient,
               on_connect: Callable[[], Awaitable[None]],
               on_disconnect: Callable[[bool], Awaitable[None]],   # arg: expected_disconnect
               zeroconf_instance=None, name: str | None = None,
               on_connect_error: Callable[[Exception], Awaitable[None]] | None = None,
               allow_plaintext_fallback: bool = False, zeroconf_wake: bool = True,
               probe_on_announce: bool | None = None)
await rl.start();  await rl.stop()   # rl.stop_callback() for sync contexts
```

- Two strategies (class docstring): "Connect with increasing time between connection attempts" and "Listen to zeroconf mDNS records, if any records are found for this device, try reconnecting immediately."
- Backoff: `wait_time = round(min(1.8**tries, MAXIMUM_BACKOFF))`, `MAXIMUM_BACKOFF = 60.0`, `EXPECTED_DISCONNECT_COOLDOWN = 5.0` (e.g. after the device reboots/OTA).
- Auth failures (`RequiresEncryptionAPIError`, `InvalidEncryptionKeyAPIError`, `InvalidAuthAPIError`) are grouped as `AUTH_EXCEPTIONS`; surface them via `on_connect_error` rather than retrying silently.
- Keepalive ping every 20 s; a missing pong closes the connection and triggers reconnect.
- Re-list entities in `on_connect` every time. Keys are stable across reboots (action key = `fnv1_hash(action name)`, see `api/__init__.py`; entity key = object_id hash), but listing is cheap and also tells you the firmware still has the action.
- If the ESP is a Wi-Fi device on a static DHCP lease, pass the IP as `address` and `expected_name`; set `zeroconf_wake=False` if the container has no mDNS (inference).

## Listing actions / infrared entities

```python
entities, services = await cli.list_entities_services()   # tuple[list[EntityInfo], list[UserService]]
```

- `UserService(name, key, args: list[UserServiceArg], supports_response, description)`; arg types `UserServiceArgType.BOOL/INT/FLOAT/STRING/BOOL_ARRAY/INT_ARRAY/FLOAT_ARRAY/STRING_ARRAY` (`model.py`).
- Infrared entities appear as `InfraredInfo(object_id, key, name, disabled_by_default, icon, entity_category, device_id, capabilities, receiver_frequency)`. Since API 1.14 the device "may omit object_id" (`MIN_VERSION_OBJECT_ID_OPTIONAL`), so match on `name` (or compute object_id with `aioesphomeapi.object_id`).

## Calling the user action with array args (option B)

```python
async def execute_service(self, service: UserService, data: ExecuteServiceDataType, *,
                          return_response: bool | None = None,
                          timeout: float = DEFAULT_EXECUTE_SERVICE_TIMEOUT  # 30.0
                          ) -> ExecuteServiceResponseModel | None
# ExecuteServiceDataType = dict[str, bool | int | float | str | list[bool] | list[int] | list[float] | list[str]]
```

- Arrays are passed as plain Python lists; the client fills `int_array` for `INT_ARRAY` args (`attr.extend(val)`).
- **Completion:** with `return_response=None` (default) the call is fire-and-forget (`connection.send_message(req)`; returns `None`). With `return_response=False` or `True` the client generates a `call_id`, registers a callback for `ExecuteServiceResponse` and `await asyncio.wait_for(...)` for it (raises `asyncio.TimeoutError` after `timeout`). The device only answers when the action has `api.respond` (mode `status`), and only for requests with a non-zero `call_id` (`api_connection.cpp`: `if (msg.call_id != 0) action_call_id = register_active_action_call(...)`). The response model carries `success`, `error_message`, `response_data`.
- With `non_blocking: false` on the transmitter, `api.respond` runs after `rmt_tx_wait_all_done`, so the awaited response means "the last repeat has left the LED" (inference from the synchronous action chain, see [limits-and-concurrency.md](./limits-and-concurrency.md)).

## Calling the infrared entity (option A)

```python
def infrared_rf_transmit_raw_timings(self, key: int, carrier_frequency: int, timings: list[int],
                                     repeat_count: int = 1, device_id: int = 0) -> None
```

- Synchronous, returns `None`: "Frames to one device go out one at a time; the next is sent once the device reports that the previous one has finished." Internally `IrRfTransmitPacing` (`ir_rf_pacing.py`) keeps a per-connection deque, sends `pending[0]`, and advances on `InfraredRFTransmitCompleteResponse` or after `duration + 35 s` (`IR_RF_TRANSMIT_REPLY_TIMEOUT = 35.0`). Against firmware older than API 1.18 (ESPHome < 2026.10.0) it logs a warning and spaces frames by computed duration + 50 ms.
- **There is no public way to await completion** or read `success` in 46.32.0: the reply is consumed by the pacer (grep of the package finds no public subscribe for `InfraredRFTransmitCompleteResponse`). Workarounds would use private `cli._get_connection().add_message_callback(...)`; not recommended. This is the main reason to prefer option B for the `stereo` service.
- Home Assistant's ESPHome integration uses exactly this call for its `InfraredEmitterEntity.async_send_command` ([HA core esphome/infrared.py](https://github.com/home-assistant/core/blob/dev/homeassistant/components/esphome/infrared.py)).

## How long a call takes

- Not measured (no hardware here). Components (inference): Noise-encrypted TCP send on LAN Wi-Fi (single-digit to tens of ms typical) + device loop pickup + air time + reply. For a Denon command air time is ~130 ms (2 frames + 2 gaps of ~43.5 ms; exact values in the Denon subtopic). Expect roughly 150–250 ms end to end per command with option B. Measure in the manual-validation phase.
- The device answers completion replies via direct `send_message`, not the 100 ms batched state path (see limits doc).

## Minimal client sketch (constructed and import-checked against 46.32.0; not run against hardware)

```python
import asyncio
from aioesphomeapi import APIClient, APIConnectionError, InfraredInfo, ReconnectLogic, UserService

class IrBlaster:
    def __init__(self, host: str, noise_psk: str, expected_name: str) -> None:
        self.cli = APIClient(host, 6053, None, noise_psk=noise_psk,
                             expected_name=expected_name, client_info="stereo")
        self.send_raw: UserService | None = None
        self.ir_keys: dict[str, int] = {}
        self.connected = asyncio.Event()
        self.lock = asyncio.Lock()          # one transmit in flight per ESP
        self.rl = ReconnectLogic(client=self.cli, on_connect=self._on_connect,
                                 on_disconnect=self._on_disconnect, name=expected_name)

    async def start(self) -> None:
        await self.rl.start()

    async def stop(self) -> None:
        await self.rl.stop()
        await self.cli.disconnect()

    async def _on_connect(self) -> None:
        entities, services = await self.cli.list_entities_services()
        self.send_raw = next((s for s in services if s.name == "send_raw"), None)
        self.ir_keys = {e.name: e.key for e in entities if isinstance(e, InfraredInfo)}
        self.connected.set()

    async def _on_disconnect(self, expected: bool) -> None:
        self.connected.clear()

    async def transmit(self, timings: list[int], carrier_hz: int = 38000,
                       repeat: int = 1, gap_us: int = 0, timeout: float = 5.0) -> None:
        """Option B: returns only after the device reports the frame is on the air."""
        async with self.lock:
            await asyncio.wait_for(self.connected.wait(), timeout)
            assert self.send_raw is not None
            resp = await self.cli.execute_service(
                self.send_raw,
                {"timings": timings, "carrier_hz": carrier_hz, "repeat": repeat, "gap_us": gap_us},
                return_response=False,   # status-only reply
                timeout=timeout,
            )
            if resp is None or not resp.success:
                raise APIConnectionError(f"transmit failed: {resp}")

    def transmit_infrared(self, name: str, timings: list[int], carrier_hz: int = 38000) -> None:
        """Option A: fire-and-forget; aioesphomeapi paces on the device's completion reply."""
        self.cli.infrared_rf_transmit_raw_timings(self.ir_keys[name], carrier_hz, timings, repeat_count=1)
```

Caveat on the sketch: a timeout during `execute_service` does not cancel the transmit on the device; the frame may still go out. Treat a timeout as "state unknown, re-anchor" in the IR/policy logic (inference).

## Coexistence with Home Assistant

The ESP will also be adopted by HA's ESPHome integration. Default `max_connections: 5` on ESP32 (`api/__init__.py`), so HA + `stereo` (+ the ESPHome dashboard log viewer) fit. Each connection is paced independently by its own client; the device serializes transmits per transmitter (see limits doc).
