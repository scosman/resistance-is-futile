# Audio Path: X-Fi HD and DAC Comparison

## Bottom Line

The X-Fi HD supports two independent simultaneous streams on Linux/ALSA -- optical (DEV=1) and analog (DEV=0) -- at different sample rates. Two shairport-sync instances can each own one output with no ALSA plugin layer needed. The Denon's internal DAC (TI DSD1608, 108 dB SNR) is adequate for the main zone, and the X-Fi HD's S/PDIF 16-bit truncation does not matter for AirPlay content (which is AAC 256kbps or 16-bit ALAC). The latency difference between the optical main zone path (~5-10 ms through DSP) and the analog Zone 2 path (~0 ms) is below audibility for multi-room use and can be compensated with shairport-sync's `audio_backend_latency_offset_in_seconds` if needed.

## Key Findings

- **X-Fi HD dual output works.** Optical and analog are separate ALSA PCM devices. Both can be opened simultaneously by two processes at different sample rates. Confirmed by the [ALSA wiki](https://alsa.opensrc.org/Usb-audio/), a [2012 user report](https://www.spinics.net/linux/fedora/alsa-user/msg10669.html), and the existing repo research. No `dshare` or ALSA plugin needed.

- **Optical S/PDIF emits only 16 bits.** Despite accepting 24-bit input, the X-Fi HD truncates S/PDIF to 16 bits ([ALSA wiki](https://alsa.opensrc.org/Usb-audio/)). This limits the optical path's dynamic range to ~96 dB. For AirPlay (AAC 256kbps from iPhone, or ALAC 16/44.1), this is not a quality loss. The 16-bit limit would matter only for 24-bit lossless sources from HomePod/Apple TV, which are rare in this setup.

- **Analog output is 48/96 kHz only.** The X-Fi HD analog path cannot do 44.1 kHz. shairport-sync must resample AirPlay's 44.1 kHz realtime streams to 48 kHz for the analog/Zone 2 output. Use `output_rate = 48000` or soxr interpolation. The optical path supports 44.1 kHz natively.

- **Denon AVR-888 DAC: TI DSD1608 (108 dB SNR).** X-Fi HD DAC: AKM AK4396 (120 dB SNR). On paper the AK4396 is 12 dB better. In practice, the 16-bit S/PDIF truncation, the Denon's system-level 100 dB SNR (line input, per [HiFi Engine](https://www.hifiengine.com/manual_library/denon/avr-888.shtml)), and the lossy AirPlay source material make the difference academic. Optical to the Denon is the right choice for the main zone because it avoids the ADC round-trip needed for DSP modes and provides galvanic isolation.

- **Latency difference: ~5-10 ms, inaudible for multi-room.** Measured data from a Marantz NR1711 (Denon/Marantz shared architecture): optical S/PDIF in Stereo mode = 7.9 ms, analog RCA in Direct = 0.0 ms ([Allen Pestaluky, 2021/2022](https://allenwp.com/blog/2021/06/22/a-cheap-easy-method-for-measuring-optical-s-pdif-audio-dac-latency/)). The AVR-888 with 7CH STEREO likely falls in the 5-10 ms range. Sound travels 1 ft/ms, so this equals a ~5-10 foot distance difference -- below the ~20-30 ms human perception threshold for echo, and irrelevant for listeners in separate indoor/outdoor areas.

- **shairport-sync offset compensation.** Set `audio_backend_latency_offset_in_seconds = -0.007` (adjust to measured value) on the indoor/optical shairport-sync instance. This delivers audio to the ALSA device early, compensating for the Denon's DSP processing delay. Sync accuracy is +/- 2 ms per the [maintainer](https://github.com/mikebrady/shairport-sync/issues/494). The two instances share the same NQPTP/PTP clock on the same host, so there is no network clock drift -- the only offset is the fixed downstream processing difference.

- **Alternatives exist but are not needed.** If the X-Fi HD fails or misbehaves (known quirks: intermittent detection after boot, old hang bug), a ~$10 CM108 USB dongle can replace either output path. A second USB DAC for the analog Zone 2 feed is the simplest fallback. See `alternatives.md`.

## Details

- [xfi-dual-output.md](./xfi-dual-output.md) -- Confirmation that optical + analog are independent ALSA devices, PCM layout, constraints (48kHz-only analog, 16-bit-only S/PDIF), USB bandwidth, two shairport-sync instances on one card.
- [dac-comparison.md](./dac-comparison.md) -- TI DSD1608 (Denon) vs AKM AK4396 (X-Fi HD) specs from datasheets, the 16-bit S/PDIF truncation's effect on quality, why optical is still the right choice for the main zone, Denon measured performance from Audioholics.
- [latency-and-sync.md](./latency-and-sync.md) -- Measured latency data for Denon/Marantz receivers (optical vs analog), expected 5-10 ms offset in the proposed setup, audibility assessment, shairport-sync `audio_backend_latency_offset_in_seconds` usage and precision, measurement procedure.
- [alternatives.md](./alternatives.md) -- Second USB DAC, USB-to-TOSLINK adapters, keeping the vintage amp, 24-bit optical options. What to do if the X-Fi HD does not work.

## Open Questions / Gaps

- **X-Fi HD S/PDIF actual bit depth: unverified on the real unit.** The "16 bits only on S/PDIF" claim comes from the ALSA wiki (undated). The [Creative product page](https://en.creative.com/creative-sound-cards) lists "Up to 24-bit/96kHz" for the X-Fi HD without distinguishing analog from S/PDIF. Verify by checking `cat /proc/asound/HD/stream1` on the real unit for the reported format descriptors. If the S/PDIF actually accepts and emits 24-bit, the DAC comparison changes in favor of optical.
- **AVR-888 DSP latency: not measured.** The 5-10 ms estimate is based on a 2020 Marantz model. The AVR-888's ADSP-21366 DSP (2007) may be slower. Measure on the real unit using the method in `latency-and-sync.md`.
- **DEV=2 on the X-Fi HD: unknown.** Recent `aplay -l` output shows three playback devices. What DEV=2 does is unknown. Check on the real unit.
- **X-Fi HD mixer control `PCM`: scope unverified.** Whether the `PCM` mixer control affects the S/PDIF output level or only analog is unknown. Test by setting PCM to 0 and checking if optical output is muted.
- **AL24 Processing effect on 16-bit input: unmeasured.** Denon claims AL24 Processing improves perceived resolution by interpolation. Whether this measurably or audibly improves the 16-bit S/PDIF signal is not verified. It is marketing territory.

## Sources

- [ALSA wiki Usb-audio page](https://alsa.opensrc.org/Usb-audio/) -- X-Fi HD dual output, 16-bit S/PDIF, rate limitations. Undated, matches 2012-era reports.
- [marlene-d X-Fi HD teardown review, 2012](http://marlene-d.blogspot.com/2012/01/creative-labs-soundblaster-x-fi-hd-usb.html) -- AK4396 DAC identification, rate support, async USB.
- [AKM AK4396 datasheet (PDF)](https://sesguatemala.com/wp-content/uploads/2023/09/AK4396.pdf) -- DAC specifications. 2004.
- [TI DSD1608 product page and datasheet](https://www.ti.com/product/DSD1608) -- Denon's DAC specifications.
- [AVS Forum: Denon AVR-2308CI specifications](https://www.avsforum.com/threads/denon-avr-2308ci-specifications.881190/) -- DSD1608 DAC identification. Jul 2007.
- [Audioholics: Denon AVR-2308CI review](https://www.audioholics.com/av-receiver-reviews/avr-2308ci) -- Measured amplifier performance (SNR, THD, frequency response).
- [HiFi Engine: Denon AVR-888](https://www.hifiengine.com/manual_library/denon/avr-888.shtml) -- Published specs (THD 0.08%, SNR 100 dB line).
- [Allen Pestaluky: Measuring Optical S/PDIF Audio DAC Latency, 2021/2022](https://allenwp.com/blog/2021/06/22/a-cheap-easy-method-for-measuring-optical-s-pdif-audio-dac-latency/) -- Marantz NR1711 latency measurements (optical 4.9-7.9 ms, analog 0.0 ms).
- [shairport-sync 5.6.3 sample config](https://github.com/mikebrady/shairport-sync/blob/5.6.3/scripts/shairport-sync.conf) -- `audio_backend_latency_offset_in_seconds` documentation.
- [shairport-sync Issue #494](https://github.com/mikebrady/shairport-sync/issues/494) -- Latency offset precision (+/- 2 ms).
- [Sonos community: Denon AVR delay](https://en.community.sonos.com/components-and-architectural-228996/delay-in-sound-using-2-zones-1-with-amp-denon-avrx3700h-6863484) -- Confirms AVR DSP processing adds latency to grouped speakers.
- [Creative product comparison](https://en.creative.com/creative-sound-cards) -- X-Fi HD SNR 114 dB published spec.
- Existing repo research: `xfi-hd-linux.md` (2026-11-29) and `shairport-sync-integration/` (2026-11-29) -- foundational research on the X-Fi HD and shairport-sync multi-instance.
