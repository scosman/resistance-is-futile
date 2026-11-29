# ESPHome thin raw transmitter

## Bottom Line

ESPHome 2026.11.1 (current stable) supports the thin-firmware design directly, in two ways that can share one `remote_transmitter`.

- **(A) `infrared:` entity (`platform: ir_rf_proxy`).** The native API accepts raw timings, carrier Hz and a repeat count. Since 2026.10.0 the device sends a "transmit complete" reply per request. It is still marked EXPERIMENTAL, and aioesphomeapi uses the reply only for internal pacing, so callers can't await it.
- **(B) Stable `api: actions:` user action.** It takes `int[]` timings plus `int` carrier, repeat and gap. The lambda must be `return {timings.begin(), timings.end()};` on 2025.11 and later. With `api.respond` and `non_blocking: false`, `aioesphomeapi.execute_service(..., return_response=False)` returns only after the frame has left the LED.

Recommendation: use B from the `stereo` service, because it is awaitable and confirmed. Also define A so Home Assistant's infrared platform can use the same blaster.

Limits are not a concern for Denon-sized commands:
- API frames can be up to 32 KiB on ESP32.
- RMT streams frames longer than `rmt_symbols` using ping-pong refill.
- Concurrent requests are serialized per transmitter. A second request waits for the current frame to finish and is never dropped.

## Key Findings

- **Action YAML (validated with `esphome config` on 2026.11.1).**
  - Variables: `timings: int[]`, `carrier_hz: int`, `repeat: int`, `gap_us: int`.
  - `transmit_raw` takes `code: !lambda "return {timings.begin(), timings.end()};"`, `carrier_frequency: !lambda "return carrier_hz;"` and `repeat: {times: !lambda "return repeat;", wait_time: !lambda "return gap_us;"}`.
  - Then `api.respond: {success: true}`; ESPHome auto-detects `supports_response: status`.
  - `int[]` arrives as `const FixedVector<int32_t>&`, so the old `return command;` no longer compiles. The fix comes from an ESPHome maintainer: https://community.home-assistant.io/t/unable-to-build-in-2025-11-using-remote-transmitter-transmit-raw-error-could-not-convert-keycode-from-const-esphome-fixedvector-int-to-std-vector-int/956168 → firmware-yaml.md
- **Repeat semantics.**
  - `times` is the total number of sends.
  - `wait_time` is in µs when it comes from a lambda. The 25 ms default applies only when `repeat:` is given without a `wait_time`.
  - On ESP32, repeats and gaps are generated in the RMT encoder, so they are hardware-timed. No wait follows the last repeat.
  - The infrared entity's `repeat_count` has no gap between repeats, so gaps must be trailing negative timings.
  - Sources: `remote_base/__init__.py`, `remote_transmitter_rmt.cpp`, https://esphome.io/components/remote_transmitter/
- **Carrier.**
  - `carrier_duty_percent` (1–100 %) is fixed at compile time. `ir_rf_proxy` rejects 0 % and 100 %.
  - Carrier frequency can change on every call. The RMT carrier is reapplied only when the value changes.
  - Carrier 0 Hz, or 100 % duty, means no carrier (`rmt_apply_carrier(nullptr)`).
  - So a future wired jack can be driven with `carrier_hz=0` on a second transmitter whose pin is `inverted: true` + `open_drain: true`. `eot_level` then defaults to idle-high. → firmware-yaml.md
- **Infrared API messages.**
  - `InfraredRFTransmitRawTimingsRequest {key, carrier_frequency, repeat_count, packed sint32 timings}`.
  - `InfraredRFTransmitCompleteResponse {key, success}` is sent "once the transmitter reports that the transmission (all repeats) has finished".
  - It is also sent with `success=false` when a request was superseded or refused, or got no report within 30 s.
  - Sources: `api.proto`; 2026.10.0 changelog #19086, https://esphome.io/changelog/2026.10.0
- **Size and memory limits.**
  - `MAX_MESSAGE_SIZE` is 32768 bytes on ESP32 and 8 KiB on ESP8266. That is about 3–4 bytes per timing for actions and 2–3 for infrared, so a Denon command is under 300 bytes.
  - Durations over 32 767 µs are split automatically.
  - `rmt_symbols` defaults to 64 on ESP32/S2 and 48 on C3/S3/C6. It sizes the memory block, not the frame; the IDF driver refills ping-pong style: https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/peripherals/rmt.html
  - `use_dma` exists only on S3 and P4. Avoid C2 and C61, which have no RMT and fall back to bit-bang. → limits-and-concurrency.md
- **Blocking and queueing.**
  - `non_blocking` has defaulted to `true` since 2025.11.0.
  - With `false`, the main loop blocks for the air time, about 130 ms per Denon command (inferred, not measured).
  - A second request mid-frame runs `flush_pending_completion()`, which waits out the current frame, then sends. RMT queue depth is 1.
  - The infrared entity has one reply slot; a newer request supersedes the older reply. → limits-and-concurrency.md
- **aioesphomeapi 46.32.0 client.**
  - Connect: `APIClient(host, 6053, None, noise_psk=<base64 key>, expected_name=..., client_info=...)`.
  - Reconnect: `ReconnectLogic(client=, on_connect=, on_disconnect=, name=, on_connect_error=)`, then `await rl.start()`. It backs off 1.8^n up to 60 s, wakes on mDNS, and pings every 20 s.
  - `list_entities_services()` returns `(entities, services)`. Match `InfraredInfo` by `name`, because API ≥ 1.14 may omit object_id.
  - `execute_service(svc, {...}, return_response=False)` awaits the status reply, with a 30 s default timeout.
  - `infrared_rf_transmit_raw_timings(key, carrier_frequency, timings, repeat_count)` is fire-and-forget and paced internally. → python-client.md
- **Prior art.**
  - The `send_raw_command` + `int[]` + `transmit_raw` pattern is widespread (SmartIR, Tuya IRC03 configs).
  - HA 2026.4 added an `infrared` entity platform that uses ESPHome IR proxies.
  - No standalone-Python project doing this was found. → prior-art.md
- **For the Denon subtopic:** ESPHome `dev` (2026.12.0-dev) adds a native `denon` protocol in `remote_base/denon_protocol.cpp`.
  - Timings: 38 kHz carrier, 263 µs mark, 789/1841 µs spaces, 43 572 µs frame gap.
  - Format: 5-bit address + 8-bit command, "Sharp-format 15-bit".
  - It is not in 2026.11.1.

## Details

- [firmware-yaml.md](./firmware-yaml.md): validated YAML for both options, lambda types, repeat/wait_time, carrier and pin settings, infrared API message.
- [limits-and-concurrency.md](./limits-and-concurrency.md): API frame cap, RMT memory and DMA per chip variant, blocking vs non-blocking paths, concurrent requests and multiple clients.
- [python-client.md](./python-client.md): aioesphomeapi signatures, connect and reconnect, completion semantics, client sketch, coexistence with HA.
- [prior-art.md](./prior-art.md): existing projects and the 2025.11 FixedVector breakage.

## Open Questions / Gaps

- **Not compiled to firmware.** `esphome config` passed and `--only-generate` produced the expected C++ types. A full `esphome compile` was blocked because the sandbox proxy refuses `dl.espressif.com`. The `{begin, end}` lambda was host-compiled with g++ against a stand-in and is maintainer-confirmed.
- **No hardware measurements.** Call latency, long-loop warnings and Wi-Fi-induced RMT refill glitches are unmeasured. Measure them in manual validation.
- **Chip variant unknown.** It sets the `rmt_symbols` default and DMA availability, though neither matters at Denon frame sizes.
- **Option A is experimental.** No public aioesphomeapi way to await its completion reply was found.
- **Wired jack with `carrier_hz=0` not bench-tested.**

## Sources

- **esphome/esphome @ 2026.11.1** (released 2026-11-25), https://github.com/esphome/esphome/tree/2026.11.1. Primary source for remote_transmitter, remote_base, api, infrared, ir_rf_base and ir_rf_proxy.
- **esphome/aioesphomeapi @ v46.32.0/v46.33.0**, https://github.com/esphome/aioesphomeapi. Read `client.py`, `client_base.py`, `reconnect_logic.py`, `ir_rf_pacing.py`, `model.py`. PyPI latest is 46.32.0.
- **ESPHome docs:**
  - https://esphome.io/components/remote_transmitter/
  - https://esphome.io/components/ir_rf_proxy
  - https://esphome.io/components/infrared/
  - https://esphome.io/components/api/
- **ESPHome 2026.10.0 release:** https://esphome.io/blog/2026/10/21/esphome-2026-10 and https://esphome.io/changelog/2026.10.0
- **ESP-IDF RMT guide and driver source:**
  - https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/peripherals/rmt.html
  - https://github.com/espressif/esp-idf/blob/master/components/esp_driver_rmt/src/rmt_tx.c
- **HA community threads:**
  - FixedVector fix, 2025-11: https://community.home-assistant.io/t/unable-to-build-in-2025-11-using-remote-transmitter-transmit-raw-error-could-not-convert-keycode-from-const-esphome-fixedvector-int-to-std-vector-int/956168
  - IR proxy raw timings, 2026-05: https://community.home-assistant.io/t/esphome-ir-proxy-how-to-send-raw-ir-timings-from-home-assistant-automation/1010205
- **Home Assistant infrared platform:**
  - https://developers.home-assistant.io/blog/2026/03/30/infrared-entity-platform
  - https://github.com/home-assistant/core/blob/dev/homeassistant/components/esphome/infrared.py
- **Prior art:**
  - https://github.com/smartHomeHub/SmartIR/issues/1498
  - https://devices.esphome.io/devices/tuya-generic-irc03-ir-blaster/
