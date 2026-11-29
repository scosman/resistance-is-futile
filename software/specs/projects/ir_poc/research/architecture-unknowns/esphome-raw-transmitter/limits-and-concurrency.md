# Limits, blocking and concurrency of raw transmits (ESPHome 2026.11.1, ESP32)

All code references are to the `esphome/esphome` tree at tag `2026.11.1` (2026-11-25) unless noted. "Inference" marks conclusions drawn from reading code, not stated by a doc.

## 1. How many timings fit in one API call

**Hard cap: the native API frame size.** `esphome/components/api/api_frame_helper.h`:

```cpp
// Maximum message size limits to prevent OOM on constrained devices
static constexpr uint16_t MAX_MESSAGE_SIZE = 8192;   // 8 KiB for ESP8266
static constexpr uint16_t MAX_MESSAGE_SIZE = 32768;  // 32 KiB for ESP32 and other platforms
```

The noise helper rejects larger data frames ("Bad packet: message size %u exceeds maximum %u", `api_frame_helper_noise.cpp`).

Encoding cost per timing (inference from protobuf rules + `api.proto`):

- User action (`ExecuteServiceArgument.int_array`): `repeated sint32 int_array = 7 [packed=false, ...]` → 1 tag byte + zigzag varint per element. A timing of ±560 µs zigzags to ~1120 → 2 bytes; ±9000/±43572 µs → 3 bytes. ≈ 3–4 bytes/timing ⇒ roughly **8 000+ timings** per call on ESP32.
- Infrared entity (`InfraredRFTransmitRawTimingsRequest.timings`): `repeated sint32 timings = 5 [packed = true, (packed_buffer) = true]` → no per-element tag, ≈ 2–3 bytes/timing, and the device decodes it straight from the receive buffer ("Zero-copy from packed protobuf data", `ir_rf_base.cpp`). The `IrRfCallData` stores `packed_count_` as `uint16_t`, so ≤ 65 535 timings by type, far above the 32 KiB frame cap.

A Denon command (2 × 15-bit frames + gaps) is ~64 timings (see the Denon subtopic for exact values), i.e. < 300 bytes. **Message size is a non-issue for this project.**

Other per-timing limits:

- RMT symbol duration is 15 bits: `RMT_SYMBOL_DURATION_MAX = 0x7FFF` ticks (32 767 µs at the default 1 MHz `clock_resolution`). Longer marks/spaces are split automatically into several symbols (`while (value > 0) { duration = std::min(value, RMT_SYMBOL_DURATION_MAX); ... }`, `remote_transmitter_rmt.cpp`). A 43.5 ms Denon gap therefore costs 2 half-symbols. No user action needed.
- The base64url input path (web_server) rejects any timing > 500 ms ("500ms absolute max", `ir_rf_base.cpp`); the API packed and vector paths do not check (inference: still bounded by `int32`).
- Zero-length data is refused ("Empty data" / "No raw timings provided").

## 2. ESP32 RMT memory, `rmt_symbols`, `use_dma`

ESPHome uses the **new IDF RMT driver** (`driver/rmt_tx.h`, `rmt_new_tx_channel`, `rmt_new_simple_encoder`) and requires IDF ≥ 5.5.1 for the current encoder path ("IDF version 5.5.1 and above is required because of a bug in the RMT encoder: espressif/esp-idf#17244", `remote_transmitter.h`). 2026.11.1 builds against ESP-IDF 5.5.6 (observed in the local `esphome compile` run).

- `rmt_symbols` default (`remote_transmitter/__init__.py`): ESP32 = 64, ESP32-S2 = 64, C3/C5/C6/H2/P4/S3 = 48; must be ≥ 2. It is passed as `mem_block_symbols` with `trans_queue_depth = 1`.
- ESPHome docs: "RMT memory is shared across all components and should be allocated in multiples of the block size. On the ESP32 and ESP32-S2 variants, RMT memory is shared between RX and TX components ... on an ESP32-C3 one LED strip or transmitter can use all 192 symbols when it is the only RMT component." Config fails if "without `use_dma`, `rmt_symbols` is larger than one channel can use" ([remote_transmitter docs](https://esphome.io/components/remote_transmitter/)).
- `use_dma`: only ESP32-S3 and ESP32-P4 (`esp32.only_on_variant(supported=[VARIANT_ESP32P4, VARIANT_ESP32S3])`); "If enabled `rmt_symbols` controls the DMA buffer size and can be set to a large value, up to 2046" (docs). Only one TX component may use DMA.
- ESP32-C2 and ESP32-C61 have no RMT; they fall back to GPIO bit-bang with interrupts locked for the whole frame (`remote_transmitter.cpp`, "the whole frame stays locked"). Avoid those chips.

**rmt_symbols does not cap frame length.** IDF docs: "During a single transaction, the encoding function may be called multiple times. This is necessary because the target RMT memory block cannot hold all the artifacts at once. To overcome this limitation, the driver utilizes a ping-pong approach" ([ESP-IDF RMT guide v6.1](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/peripherals/rmt.html)); `rmt_tx.c` sets `ping_pong_symbols = mem_block_num * SOC_RMT_MEM_WORDS_PER_CHANNEL / 2` and refills from the threshold ISR ([esp-idf master rmt_tx.c](https://github.com/espressif/esp-idf/blob/master/components/esp_driver_rmt/src/rmt_tx.c)). The only IDF size limit is for hardware `loop_count`, which ESPHome does not use (it repeats in its own encoder callback).

Caveat from the IDF FAQ: if the refill ISR is delayed (Wi-Fi, logging), "the hardware transmitter might read from the memory before the encoder has written to it" and sends stale data; mitigations include "Increase the `mem_block_symbols`, in steps of 64" and DMA. ESPHome's encoder callback is `IRAM_ATTR HOT` (inference: good mitigation already). Each 32-bit RMT word holds two durations, so with ESPHome's half-symbol encoding a 64-word block holds 128 timings: a whole Denon command (~64 timings + split gaps) fits in the default block with no refill at all (inference). Setting `rmt_symbols: 128` on a classic ESP32 with no receiver is cheap insurance.

## 3. Does a transmit block the main loop?

Two modes (ESP32 with RMT), from `remote_transmitter_rmt.cpp`:

- `non_blocking: false`: after `rmt_transmit()` it calls `rmt_tx_wait_all_done(channel, -1)` → **the main loop (API, Wi-Fi handling in loop, other components) is blocked for the full air time** of all repeats. Then `on_complete` fires. A two-frame Denon command is ~130 ms (inference from timings), which is acceptable but will trigger ESPHome's "took a long time" log warnings for long frames (not verified).
- `non_blocking: true` (**default since 2025.11.0**): returns right after `rmt_transmit()` and schedules `set_timeout(COMPLETE_TIMEOUT_ID, total_duration / 1000, ...)` to call `wait_for_rmt_()` and fire completion. The loop keeps running.

Inside a user action (option B), the action chain is synchronous, so with `non_blocking: false` the next action step (`api.respond`) runs only after the frame is on the air; with `non_blocking: true` it runs immediately after hand-off (inference from `RemoteTransmitterActionBase::play` → `call.perform()`).

## 4. A second request mid-transmit

What the code does (2026.11.1):

- Every send goes through `RemoteTransmitterBase::send_()`, which first calls `flush_pending_completion()`: "Platforms that report completion later wait out the previous frame here, before send_() assigns the next seq" (`remote_base.h`). The RMT implementation: "a frame still on the wire is waited out, and its completion reported, before the next one" — it cancels the pending completion timeout and calls the blocking `wait_for_rmt_()` (`remote_transmitter_rmt.cpp`).
- RMT channel created with `trans_queue_depth = 1`.
- Net effect (inference): **frames are never dropped or interleaved**; a second request arriving mid-frame blocks the main loop until the first frame ends, then sends. Back-to-back frames have no guaranteed idle gap between them beyond what is in the timings, so always end a command with its own trailing space (or use `wait_time`) so the receiver sees separate commands.
- Shared `temp_` buffer: `transmit()` resets `temp_` before the wait, but the in-flight frame uses the separate `rmt_temp_` buffer that is only cleared after the wait (inference: safe).

Infrared entity (option A) on top of that:

- One reply slot per entity: "a pacing client has at most one transmit outstanding, and a second request from an unpaced client displaces the first" (`ir_rf_base.h`); the displaced request is answered `success=false` (though its frame was already queued to the transmitter).
- 30 s safety net: a transmit that never reports is answered `success=false` 30 s after its expected air time (`API_REPLY_TIMEOUT_MS = 30000`).
- aioesphomeapi paces per connection (one in flight, queue behind it; see [python-client.md](./python-client.md)). Home Assistant and the `stereo` service are separate connections, so they are not paced against each other; the device still serializes them per transmitter.

Recommended client discipline (inference): the `stereo` service should own one asyncio lock/queue per ESP and await each transmit's completion before sending the next. That also gives a natural place to insert the "fastest reliable gap" between commands that the functional spec wants to measure.

## 5. API connection limits that matter

From `api/__init__.py` (ESP32 defaults): `max_connections: 5`, `max_send_queue: 8`, `listen_backlog: 4`, `batch_delay: 100ms`. `InfraredRFTransmitCompleteResponse` is written with a direct `this->send_message(resp)` (`api_connection.cpp` `send_infrared_rf_transmit_complete`), not through the batched entity-state path that `batch_delay` governs; both it and `ExecuteServiceResponse` are also tagged `option (no_delay) = true` in `api.proto`. So completion replies are not held by the 100 ms batch delay (inference from the send path; latency not measured). User-action calls with a response are tracked for `USE_API_ACTION_CALL_TIMEOUT_MS 30000` ("matches aioesphomeapi client timeout (default 30s)", `api_server.cpp`).
