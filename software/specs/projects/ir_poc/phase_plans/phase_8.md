---
status: complete
---

# Phase 8: Backlog

## Overview

Close the one backlog item the user chose to fix and dismiss the other three. With `non_blocking: false` the ESP32 replies only after the whole chunk has played, so a fixed `execute_service` timeout turns long chunks (raised `press_gap_ms` or `chunk_presses` after L2 tuning) into false `IrSendUnknown`. The timeout becomes `timeout_s` plus the chunk's air time.

## Steps

1. `src/stereo/ir/transport.py`, `EsphomeTransport.send`: compute `timeout = self._timeout_s + sum(abs(t) for t in timings) / 1e6` and pass it to `execute_service`; the `TimeoutError` message reports that timeout.
2. `components/ir.md`: the `send` bullet says `timeout=timeout_s + air time` (the chunk's summed timings), so the spec matches the code.
3. `config/common.toml`: comment on `timeout_s` that it is the margin on top of the chunk's air time.
4. `backlog.md`: mark the send-timeout item closed and the licence, interrupted-anchor and planning-crash items dismissed, each with a short reason.

## Tests

- `test_send_payload` (updated): the timeout for `(264, -792, 264, -43560)` is `5.0 + 44880 / 1e6`.
- `test_send_timeout_covers_air_time`: a long chunk (4 presses with 1000 ms gaps) gets a timeout of `timeout_s` plus its full air time, so it exceeds `timeout_s` by more than 4 s.
