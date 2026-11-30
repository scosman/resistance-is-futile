# ESPHome thin raw-IR firmware: YAML and lambda syntax

Researched 2026-11-29 against **ESPHome 2026.11.1** (current stable on PyPI; tag `2026.11.1`, commit `3f5bf1b`, 2026-11-25). Source was read directly from a clone of `esphome/esphome` at that tag; file paths below are relative to that tree. The YAML in this doc passed `esphome config` on 2026.11.1 (see "Validation" at the end).

There are now **two ways** to get "Python sends arbitrary timings, ESP blasts them":

| | A. `infrared:` entity (`ir_rf_proxy`) | B. `api: actions:` user action |
|---|---|---|
| Exists since | 2026.1.0 (entity); completion reply 2026.10.0 | years (`services:` renamed `actions:`) |
| Stability | Marked **EXPERIMENTAL**: "The API may change at any time without following the normal breaking changes policy" ([docs](https://esphome.io/components/ir_rf_proxy)) | Stable, documented API |
| Wire message | `InfraredRFTransmitRawTimingsRequest` (packed `sint32`, zero-copy on device) | `ExecuteServiceRequest` with `int_array` (unpacked `sint32`) |
| Per-call carrier | Yes (`carrier_frequency` field, Hz) | Yes (lambda) |
| Per-call repeat | `repeat_count` only, **no gap between repeats** | `repeat.times` + `repeat.wait_time` (µs, lambda) |
| Completion signal | Device sends `InfraredRFTransmitCompleteResponse` after the last repeat leaves the LED (API ≥ 1.18). aioesphomeapi uses it internally for pacing but exposes **no public awaitable** | `api.respond` in the action. With `non_blocking: false` the response goes out after the transmit; `execute_service(..., return_response=False)` awaits it |
| Also usable by HA's `infrared` integrations | Yes (HA 2026.4+) | Only as `esphome.<device>_<action>` actions |

Recommendation (inference, see summary): define **both** on the same transmitter. Use B from the `stereo` service because it gives an awaitable, stable, per-call-confirmed transmit; keep A for Home Assistant and as the forward path once it leaves experimental.

## Full example (validated with `esphome config`, 2026.11.1)

```yaml
api:
  encryption:
    key: !secret api_encryption_key        # 32 random bytes, base64 (openssl rand -base64 32)
  actions:
    - action: send_raw
      variables:
        timings: int[]       # +mark / -space, microseconds
        carrier_hz: int      # e.g. 38000; 0 = no carrier (wired jack)
        repeat: int          # total sends (1 = once)
        gap_us: int          # space between repeats, microseconds
      then:
        - remote_transmitter.transmit_raw:
            transmitter_id: ir_tx
            code: !lambda "return {timings.begin(), timings.end()};"
            carrier_frequency: !lambda "return carrier_hz;"
            repeat:
              times: !lambda "return repeat;"
              wait_time: !lambda "return gap_us;"
        - api.respond:
            success: true    # makes supports_response auto-detect to "status"

remote_transmitter:
  - id: ir_tx
    pin: GPIO4
    carrier_duty_percent: 50%
    non_blocking: false      # so api.respond fires only after the frame is on the air
    rmt_symbols: 64
  - id: jack_tx              # future wired REMOTE CONTROL IN jack
    pin:
      number: GPIO5
      inverted: true
      mode:
        output: true
        open_drain: true
    carrier_duty_percent: 50%   # must not be 100% if an infrared entity uses it; send carrier_hz=0 instead
    non_blocking: false
    rmt_symbols: 64

infrared:
  - platform: ir_rf_proxy
    name: IR LED
    id: ir_led
    remote_transmitter_id: ir_tx
  - platform: ir_rf_proxy
    name: IR Jack
    id: ir_jack
    remote_transmitter_id: jack_tx
```

`esphome config` echoed the action back with `supports_response: status` (auto-detected from `api.respond` without `data:`).

## The `int[]` lambda: `{timings.begin(), timings.end()}`

- Since 2025.11 array action variables are **not** `std::vector`. The api codegen maps `int[]` to `const FixedVector<int32_t>&`, a non-owning view into the receive buffer (`esphome/components/api/__init__.py`, `SERVICE_ARG_NATIVE_TYPES`: "Arrays are passed as non-owning const references into rx_buf_"). `transmit_raw`'s `code:` template must return `std::vector<int32_t>` (`remote_base/__init__.py` `raw_action`: `cg.templatable(code_, args, cg.std_vector.template(cg.int32))`).
- The old idiom `code: !lambda 'return command;'` therefore fails to compile on 2025.11+ ("could not convert 'keycode' from 'const esphome::FixedVector<int>' to 'std::vector<int>'"). ESPHome maintainer Clyde Stubbs' fix: `code: !lambda 'return {keycode.begin(), keycode.end()};'` ([HA community, 2025-11-29](https://community.home-assistant.io/t/unable-to-build-in-2025-11-using-remote-transmitter-transmit-raw-error-could-not-convert-keycode-from-const-esphome-fixedvector-int-to-std-vector-int/956168)); the same form is suggested in a [2026-05 thread](https://community.home-assistant.io/t/esphome-ir-proxy-how-to-send-raw-ir-timings-from-home-assistant-automation/1010205). `FixedVector` has `begin()`/`end()` (`esphome/core/helpers.h`).
- If the action chain contains anything non-synchronous (`delay`, `wait_until`, `script.wait`), codegen silently switches `int[]` to an owning `std::vector<int32_t>` copy ("SERVICE_ARG_FALLBACK_TYPES ... the default non-owning types reference storage in the receive buffer, which is reused once the synchronous portion of the chain returns"). Keep the chain synchronous to avoid the copy; the `{begin, end}` form compiles either way.
- Arrays cannot be optional or have defaults: "Array variables cannot be optional" (`_validate_variable_optionality`).
- Scalars: `int` → `int32_t`, `bool`, `float`, `string` (→ `StringRef`). Old `services:`/`service:` keys are auto-renamed to `actions:`/`action:` (`cv.rename_key(CONF_SERVICES, CONF_ACTIONS)`).

## Repeat and wait_time for raw transmits

Schema (`remote_base/__init__.py` `validate_repeat`):

```python
cv.Required(CONF_TIMES): cv.templatable(cv.positive_int),
cv.Optional(CONF_WAIT_TIME, default="25ms"): cv.templatable(cv.positive_time_period_microseconds),
```

- `times` is the **total** number of sends (the docs: "The number of times to repeat the code"; code: `call.set_send_times(this->send_times_.value_or(x..., 1))`, loop `for i < send_times`). `times: 1` = sent once.
- `wait_time` is the space between sends, **in microseconds when returned from a lambda** (docs: "in µs as a result of a lambda", [remote_transmitter docs](https://esphome.io/components/remote_transmitter/)). Default 25 ms only applies when `repeat:` is given as a mapping without `wait_time`; without `repeat:` at all, `send_wait` defaults to 0.
- On ESP32 RMT with IDF ≥ 5.5.1 (all current builds), repeats are generated inside the RMT encoder callback, not by re-calling `rmt_transmit`; the wait is encoded as leading idle symbols "skipped the first time around" (`remote_transmitter_rmt.cpp` `send_internal` / `encoder_callback`). Result: gaps are hardware-timed, not subject to loop jitter. No wait is appended after the last repeat.
- Practical alternative: put the inter-frame gap(s) in `timings` as trailing negative values and use `repeat=1`. A trailing space is encoded and held like any other symbol, and the transmit (and therefore a blocking `api.respond`) only finishes after it. This is the only way to get gaps with the infrared entity (option A), whose `repeat_count` repeats back-to-back (`IrRfEntity::transmit_raw_` calls `transmit_call.set_send_times(...)` but never `set_send_wait`).

## Carrier settings

- `carrier_duty_percent` (required, 1–100 %): "Set this to `50%` if you're using IR LEDs and `100%` for RF" ([docs](https://esphome.io/components/remote_transmitter/)). The ir_rf_proxy infrared platform **rejects 0 % or 100 %** at validation ("must have 'carrier_duty_percent' configured with an intermediate value (typically 30-50%)", `ir_rf_proxy/infrared.py`). It is fixed at compile time: there is no runtime setter exposed to actions.
- Carrier frequency is per call: `transmit_raw.carrier_frequency` is templatable (default `0Hz`); the infrared request carries `carrier_frequency` in Hz. On ESP32, `send_internal` compares the requested frequency to the current one and calls `configure_rmt_()` → `rmt_apply_carrier()` only when it changes (`remote_transmitter_rmt.cpp`). Changing carrier per call is cheap and supported.
- **Carrier 0 or duty 100 % ⇒ no carrier**: `if (this->current_carrier_frequency_ == 0 || this->carrier_duty_percent_ == 100) rmt_apply_carrier(channel, nullptr)`. So the wired jack (which wants the demodulated envelope) can be driven by sending `carrier_hz = 0` even with `carrier_duty_percent: 50%` configured, which keeps the ir_rf_proxy validator happy.
- Prior note in `ir_volume.md` (from a Reddit thread) says the jack needs "inverted open-drain pin, 100% carrier duty"; carrier 0 per call achieves the same waveform (inference from the code above; not bench-tested).

## Inverted / open-drain pin (future wired jack)

- `pin: {number, inverted: true, mode: {output: true, open_drain: true}}` validated on 2026.11.1.
- ESP32 RMT handling (`remote_transmitter_rmt.cpp`): open drain sets `io_od_mode`/`io_loop_back` on IDF < 6 or `gpio_od_enable()` on IDF ≥ 6; inversion is done by XOR-ing each symbol level with `inverted_` and setting the carrier's `polarity_active_low`; the idle/end-of-transmit level `eot_level` defaults to `open_drain || inverted` (`__init__.py` `to_code`), so the line idles released/high. A separate `eot_level:` option overrides it.
- Use a **second `remote_transmitter`** on its own GPIO for the jack (`MULTI_CONF = True`); pick it per call with `transmitter_id:` (action) or a second infrared entity (A). Each transmitter takes one RMT TX channel.

## Other `remote_transmitter` options relevant here

From `remote_transmitter/__init__.py` (2026.11.1):

- `non_blocking` (ESP32 RMT, RTL8720C, BK7238 only). **Default became `true` in 2025.11.0**; omitting it logs: "'non_blocking' is not set ... will default to 'true'. The default behavior changed in 2025.11.0; previously blocking mode was used." Docs: "transmissions return immediately and complete in the background; the `on_complete` automation triggers once the transmission finishes."
- `rmt_symbols`: default 64 on ESP32/ESP32-S2, 48 on C3/C5/C6/H2/P4/S3 (min 2). `use_dma` only on ESP32-S3/P4. `clock_resolution` default 1 MHz. `eot_level`. See [limits-and-concurrency.md](./limits-and-concurrency.md).
- `on_transmit` / `on_complete` automations (e.g. drive an indicator LED).

## Option A details: the `infrared` entity

- Config: `infrared: - platform: ir_rf_proxy, name, remote_transmitter_id` ([docs](https://esphome.io/components/ir_rf_proxy)); exactly one of `remote_transmitter_id`/`remote_receiver_id` per entity.
- API message (`api/api.proto`):

```proto
message InfraredRFTransmitRawTimingsRequest {
  option (id) = 136;
  uint32 device_id = 1;
  fixed32 key = 2;              // Key identifying the transmitter instance
  uint32 carrier_frequency = 3; // Carrier frequency in Hz
  uint32 repeat_count = 4;      // Number of times to transmit (1 = once, 2 = twice, etc.)
  repeated sint32 timings = 5 [packed = true, (packed_buffer) = true];
  uint32 modulation = 6;        // ignored for IR entities
}
```

- Device handler (`api_connection.cpp` `on_infrared_rf_transmit_raw_timings_request`): `call.set_carrier_frequency(msg.carrier_frequency); call.set_raw_timings_packed(...); call.set_repeat_count(msg.repeat_count); call.set_api_connection(want_reply ? this : nullptr)`, where `want_reply = client_supports_api_version(1, 18)`.
- Completion reply semantics, verbatim from `api.proto`: "Sent only to the client that issued an InfraredRFTransmitRawTimingsRequest, once the transmitter reports that the transmission (all repeats) has finished, or immediately with success=false if it was refused ... success=false also answers a request superseded by a newer request on the same entity, from any client, and a transmit that reported nothing within 30 s past its expected air time, so a client should not retry on it blindly. The device serializes transmits per transmitter ... a client should keep at most one transmit outstanding per device". Added in 2026.10.0 ("[api] Reply when an infrared/RF raw timings transmit has completed esphome#19086", [changelog](https://esphome.io/changelog/2026.10.0)).
- Note: `success=false` for a *superseded* request does not mean the frame was not sent; the earlier frame was already handed to the RMT (inference from `IrRfEntity::expect_api_reply_`, which only re-answers the reply slot).

## Validation

- `esphome config ir-blaster.yaml` on ESPHome 2026.11.1 (pip) → "INFO Configuration is valid!" for exactly the YAML above (esp32dev, esp-idf).
- `esphome compile` could not finish in this sandbox: the ESP-IDF toolchain download from `dl.espressif.com` is blocked by the network proxy. The lambda's C++ is therefore not compiler-verified here; it matches the maintainer-confirmed fix linked above and the codegen types read from source.
