# Latency and Sync: Optical Main Zone vs Analog Zone 2

Research date: 2026-12-06.

## The problem

If "Stereo" (optical, main zone, 7CH STEREO) and "Outdoor Speakers" (analog, Zone 2) are in one AirPlay 2 group, both shairport-sync instances receive audio with identical PTP timestamps. But the two signal paths through the Denon have different processing latencies. If the difference is audible, listeners near the boundary (e.g., open door between indoor and outdoor) would hear a double-image or echo.

## Measured latency data for Denon/Marantz receivers

The best available measurements come from Allen Pestaluky's AV latency testing using calibrated oscilloscope methods ([A Cheap & Easy Method for Measuring Optical S/PDIF Audio DAC Latency, 2021/2022](https://allenwp.com/blog/2021/06/22/a-cheap-easy-method-for-measuring-optical-s-pdif-audio-dac-latency/)):

**Marantz NR1711** (2020 platform, Denon/Marantz shared architecture):

| Input | Surround Mode | Audio Latency |
|-------|---------------|---------------|
| Analog RCA Stereo | Direct | **0.0 ms** |
| Analog RCA Stereo | Stereo | **0.0 ms** |
| Optical S/PDIF | Direct | **4.9 ms** |
| Optical S/PDIF | Stereo | **7.9 ms** |
| HDMI 1080p 2.0 Stereo | Direct | 6.0 ms |
| HDMI 1080p 2.0 Stereo | Stereo | 6.0 ms |
| HDMI 1080p 5.1 Surround | Multi Ch | 6.2 ms |

**Sony STR-DH540** (for contrast -- much worse):

| Input | Mode | Audio Latency |
|-------|------|---------------|
| Optical S/PDIF | Pure Direct | 55.8 ms |
| Analog RCA | Pure Direct | 13.0 ms |

Key observations:

1. **Analog input on Denon/Marantz: ~0 ms latency.** The analog path bypasses digital processing entirely in Direct and Stereo modes. This confirms that Zone 2's analog path adds negligible latency.

2. **Optical S/PDIF on Denon/Marantz: ~5-8 ms latency.** The digital path goes through S/PDIF receiver, DIR (Digital Interface Receiver), DSP (decode, surround processing, bass management), and DAC. Even in "Direct" mode, the S/PDIF lock-on and buffering add ~5 ms.

3. **7CH STEREO mode was not measured** in the available data. It is a DSP surround mode (not Direct), so it likely adds processing similar to "Stereo" mode (~8 ms) or "Multi Ch" (~6 ms). **Estimate: 5-10 ms.**

The AVR-888 is from 2007 (ADSP-21366 DSP), two generations older than the NR1711 (2020). The DSP pipeline may differ, but the fundamental S/PDIF → DAC path is architecturally similar across Denon/Marantz generations. The 5-10 ms estimate is reasonable. I could not find measurements specific to the AVR-888/2308CI.

## Expected latency difference in the proposed setup

| Path | Signal chain | Estimated latency |
|------|-------------|-------------------|
| Main zone (optical) | X-Fi DEV=1 -> optical cable -> Denon S/PDIF in -> DSP (7CH STEREO) -> DSD1608 DAC -> amp | **5-10 ms** |
| Zone 2 (analog) | X-Fi DEV=0 -> RCA cable -> Denon CD analog in -> Zone 2 analog bypass -> amp | **~0 ms** |

**Expected difference: 5-10 ms.** The outdoor speakers play 5-10 ms ahead of the indoor speakers.

## Is this audible?

Context for perceiving timing differences:

- **Sound travels ~1 foot per millisecond** in air. A 5-10 ms offset is equivalent to being 5-10 feet closer to one set of speakers.
- **Human perception threshold for audio sync**: ~20-30 ms for most listeners to notice a "double image" or echo in a single room. Some trained listeners notice ~10 ms.
- **Multi-room context**: listeners in the kitchen (indoor, 7CH STEREO) and listeners outdoors (Zone 2) are physically separated. They hear only their local speakers plus possibly faint bleed from the other zone. The bleed arrives with the room's acoustic delay (distance / speed-of-sound) on top of the electrical delay.

**Assessment: 5-10 ms is below audibility for multi-room use.** Even in a worst case (standing at an open door equidistant from indoor and outdoor speakers), 5-10 ms produces a comb-filtering effect at very high frequencies only, not an audible echo. It is equivalent to a ~6 foot distance difference between speaker pairs.

A Sonos community thread confirmed this pattern with Denon AVRs: "Switching off the internal AVR sound processing got all back in sync" ([Sonos community, Dec 2021](https://en.community.sonos.com/components-and-architectural-228996/delay-in-sound-using-2-zones-1-with-amp-denon-avrx3700h-6863484)). The Sonos system is more sensitive because it groups speakers in the same room; the stereo_v2 design puts each zone in a different area.

## shairport-sync latency offset compensation

If the offset needs correction (e.g., if measured delay is larger than expected, or if there is a listening position where both zones are audible):

### The setting

```
// In the main zone (optical/indoor) shairport-sync config:
alsa = {
    audio_backend_latency_offset_in_seconds = -0.007;
    // Negative = deliver audio earlier to compensate for downstream device delay
    // Adjust by ear or measurement; 0.007 = 7ms
};
```

From the [shairport-sync sample config](https://github.com/mikebrady/shairport-sync/blob/5.6.3/scripts/shairport-sync.conf):

> "if the output device, e.g. a soundbar, takes 100 ms to process audio, set this to -0.1 to deliver the audio to the output device 100 ms early, allowing it time to process the audio and output it perfectly in sync."

Also from the [5.6.3 config](https://github.com/mikebrady/shairport-sync/blob/5.6.3/scripts/shairport-sync.conf):

> `audio_backend_latency_offset_in_seconds` -- "This is added to the latency requested by the player to delay or advance the output by a fixed amount."

### Precision

The maintainer stated: "the accuracy of synchronisation is no better than 0.002 seconds at present, and unlikely to get better than 0.0002 in the future" ([Issue #494, 2017](https://github.com/mikebrady/shairport-sync/issues/494)). That is +/- 2 ms. So a 5-10 ms offset can be compensated to within +/- 2 ms, which is well below audibility.

A user in [Discussion #1224](https://github.com/mikebrady/shairport-sync/discussions/1224) noted: "sound travels about one foot per millisecond, so a 30ms lag would occur if you were 30 ft closer to one set of speakers. Probably can't aim for anything much better than this."

### How to measure the actual offset

1. Play a track with sharp transients (clicks, metronome) to both instances simultaneously (AirPlay 2 group).
2. Place a recording device (phone) equidistant from one indoor and one outdoor speaker.
3. Record the double-clicks and measure the time difference in Audacity.
4. Set `audio_backend_latency_offset_in_seconds` on the indoor instance to `-<measured_delay_in_seconds>`.
5. Repeat until the clicks align (or the difference is under 2 ms).

A user in [Discussion #1461](https://github.com/mikebrady/shairport-sync/discussions/1461) successfully used this technique: "I recorded an audio track by tapping on the iPad with a pen in semi-regular intervals of about 6 seconds... Computing the differences (0.3628 sec) gave me the delay." Their result showed shairport-sync can produce tight sync between independent instances.

### Which instance gets the offset?

Apply the offset to the **indoor/optical** instance (`audio_backend_latency_offset_in_seconds = -0.007` or similar). This tells shairport to deliver audio to the ALSA device earlier, compensating for the Denon's DSP processing time. The outdoor/analog instance keeps `0.0` because the analog Zone 2 path adds ~0 ms.

Alternatively, apply a **positive** offset to the outdoor instance to delay its output. The effect is the same. Putting the negative offset on the indoor instance is conceptually cleaner (compensating for a known downstream delay).

## AirPlay 2 group sync mechanism

When two shairport-sync instances are in one AirPlay 2 group:

- Both share the PTP clock from NQPTP. Each audio frame carries a timestamp saying "play this at time T."
- Each instance independently tries to play the frame at exactly time T, adjusted by its own `audio_backend_latency_offset`.
- The instances do not communicate with each other. Sync comes from the shared PTP clock, not from inter-instance coordination.
- The PTP clock precision between two instances on the same host is sub-microsecond (same NQPTP daemon, same system clock). Network and clock drift are not factors here.

This means the only source of offset between indoor and outdoor is the **downstream analog path difference** in the Denon. The offset is constant and can be compensated once.

## Potential issue: Zone 2 volume change latency

Zone 2's volume is set by the Denon (serial command `Z2xx`). The main zone's volume is also set by the Denon (`MVxx`). Both are serial commands with ~0.02-6 second response times depending on power state (from AGENTS.md). This is not an audio latency issue -- it is a control latency issue and belongs to the serial-control subtopic.
