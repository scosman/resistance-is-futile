# Alternatives if the X-Fi HD Cannot Do Dual Output

Research date: 2026-12-06.

## The X-Fi HD *can* do it

The existing research and this round both confirm: the X-Fi HD supports two independent simultaneous streams (optical DEV=1 + analog DEV=0). See `xfi-dual-output.md`. This file covers what to do if, despite the research, the real unit misbehaves, or if a future change requires a different card.

## Alternative 1: Second USB DAC for one of the outputs

Add a cheap USB DAC for the outdoor/analog path and keep the X-Fi HD for optical only (or vice versa).

**Cheap USB DAC options for the analog Zone 2 feed:**

- **Generic CM108-based USB dongles** ("3D Sound" dongles, ~$5-10). Class-compliant UAC1, driverless on Linux, 48 kHz/16-bit stereo. shairport-sync confirms these work: "a cheapo USB '3D Sound' dongle" ([shairport-sync README](https://github.com/mikebrady/shairport-sync/blob/5.6.3/README.md)). Quality is low but adequate for outdoor speakers at a distance.
- **CM6631A-based USB DACs** (~$20-50). Support up to 24-bit/192kHz, usually with TOSLINK out as well. Examples: Signstek, FiiO D03K, Topping D10. Class-compliant on Linux.
- **Any USB sound card with RCA or 3.5mm out** that shows up as `snd-usb-audio` in ALSA. The specific model matters less than it being class-compliant (no proprietary driver needed).

**Considerations:**
- Two USB audio devices on the same host need stable ALSA card IDs. Use udev rules or `snd-usb-audio` module options to pin card names (`index`, `vid`, `pid`).
- Two independent USB DACs have independent clocks. For two shairport-sync instances, this is fine -- each instance tracks its own DAC's clock with frame stuffing/deletion.
- Full-speed (12 Mb/s) USB devices through a single-TT hub can cause bandwidth issues. If both the X-Fi HD and a second DAC are full-speed, they need separate hub ports or a multi-TT hub.

## Alternative 2: USB to optical (TOSLINK) adapter

If the goal is two *optical* outputs (e.g., main zone on one, a future device on another), or if the X-Fi HD's S/PDIF port fails:

- **CM108/CM6631A USB DACs with TOSLINK out** ($15-30). These contain a DAC chip + TOSLINK emitter. On Linux, they appear as a standard ALSA device. The TOSLINK output carries S/PDIF from the USB audio stream. Many models on Amazon are described as "USB DAC with optical output" or "USB to TOSLINK adapter."
- **Limitations**: Most cheap adapters max out at 48 kHz/16-bit on TOSLINK. This matches the X-Fi HD's limitation, so no quality loss. Some CM6631A-based models support 96 kHz.
- A [Hardware Recommendations Stack Exchange thread](https://hardwarerecs.stackexchange.com/questions/13562/usb-a-or-c-to-toslink-adapter-for-linux) confirms these adapters work on Linux without drivers.

## Alternative 3: Keep the existing vintage amp for outdoor

If the X-Fi HD causes problems (the known quirks from `xfi-hd-linux.md` -- intermittent detection, hang bug), or if Zone 2 on the Denon is needed for another purpose:

- Keep the outdoor vintage amp on its smart plug.
- Feed it from a cheap USB DAC (Alternative 1 above) via shairport-sync.
- This was the original plan before the "all speakers on the Denon" proposal.
- Downside: the vintage amp, smart plug, and separate DAC remain in the system.

## Alternative 4: Eliminate the 16-bit S/PDIF limitation

If 24-bit optical output matters (it probably doesn't for AirPlay -- see `dac-comparison.md`):

- Replace the X-Fi HD with a USB DAC that supports 24-bit S/PDIF output. Most CM6631A-based USB DACs with TOSLINK out support 24-bit.
- Or use the X-Fi HD's analog out for the main zone (into Denon's CD analog input) and skip optical entirely. The Denon would then need to ADC the signal for DSP processing, which adds its own quality loss.
- Not recommended unless a specific hi-res source justifies it.

## Recommendation

The X-Fi HD is the best option already in the system. Use it as designed in `option2.toml`:
- DEV=1 (optical) for the main zone
- DEV=0 (analog) for Zone 2

Keep a $10 CM108 USB dongle as a spare. If the X-Fi HD fails or one of its outputs misbehaves, the dongle can replace either output path with minimal reconfiguration (change the `output` line in one target's config).
