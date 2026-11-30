# Backlog

Enhancements and known minor issues, not scheduled. Live findings are in [`TEST_RESULTS.md`](TEST_RESULTS.md).

- [ ] **Split IR emitters: LED for the ON commands, cable for the rest.** REMOTE CONTROL IN (path A, cable on emitter 2) ignores MAIN_ON / POWER_ON in standby, so only the front-window LED (emitter 1) can wake the amp; for now everything goes through the LED (`ir.lirc.emitters = "1"`). If the LED is unreliable for volume, send wake codes on the LED and everything else on the cable, never both (one frame on both inputs may count twice). Sketch: irtx `LircTransmitter.send()` takes an optional emitter override (it sets the mask per send already); `[ir.lirc] wake_emitters`; `IrTransport.send(..., wake=False)` set by `IrAmpDriver` for MAIN_ON / ZONE2_ON / POWER_ON (ESPHome and fake ignore it). About 50–80 lines with tests.
- [ ] `LircConfig.max_send_duration_us` accepts 0 and values above 500000 (the kernel rejects writes over 500 ms).
- [ ] The lirc transport isn't rechecked while idle: an unplugged transceiver shows as connected until the next send fails.
- [ ] `stereo ir test-volume`'s cap check assumes a held key at most doubles the climb; at a 75 ms gap the amp went 3.15× (20 ups from -40 dB ended at -8.5 dB, cap -7.5). Allow for more (e.g. 4×) or cap `up`/`reverse` runs harder.
