# X-Fi HD Dual Independent Output on Linux/ALSA

Research date: 2026-12-06. Builds on existing research at `specs/projects/ir_poc/research/architecture-unknowns/proxmox-lxc-usb-audio/xfi-hd-linux.md` (2026-11-29).

## Answer: Yes, two independent simultaneous streams

The X-Fi HD exposes optical and analog as **separate ALSA PCM devices** that two processes can open at the same time, at different sample rates. This is confirmed by multiple sources:

> "The analog and the SPDIF parts are separated, they show up as different devices -- just like under MS Windows. The analog part offers 48 kHz and 96 kHz as output frequency, while the SPDIF output is capable of 44.1 kHz and 48 kHz. Both outputs can handle 24 bit mode (though on SPDIF the X-Fi will emit only 16 bits). They are independent of each other, you can e.g. play a sound in 44.1 kHz/16 bit mode on the SPDIF output while playing a different, 48 kHz/24 bit sound on the analog output."
> -- [ALSA wiki Usb-audio page](https://alsa.opensrc.org/Usb-audio/)

A 2012 user confirmed independently: "it presents the IEC958 as a distinctly different device that needs to be accessed independently", playing to it with `device=hw:0,1` ([alsa-user mailing list, 2012-01-19](https://www.spinics.net/linux/fedora/alsa-user/msg10669.html)).

### PCM device layout

| Device | Output | Rates | Format |
|--------|--------|-------|--------|
| `hw:CARD=HD,DEV=0` | Analog (RCA line out) | 48 kHz, 96 kHz only | 16/24-bit |
| `hw:CARD=HD,DEV=1` | S/PDIF optical (TOSLINK) | 44.1, 48 kHz | **16-bit only on the wire** |
| `hw:CARD=HD,DEV=2` | Unknown (reported in `aplay -l`) | Unknown | Unknown |

Sources: [ALSA wiki](https://alsa.opensrc.org/Usb-audio/), [marlene-d teardown review 2012](http://marlene-d.blogspot.com/2012/01/creative-labs-soundblaster-x-fi-hd-usb.html), [RPi forum 2021](https://forums.raspberrypi.com/viewtopic.php?t=326190), [Zorin forum 2026](https://forum.zorin.com/t/usb-soundcard-creative-sound-blaster-hd-not-always-recognized-after-boot/66177).

### Key constraints

1. **Analog cannot do 44.1 kHz.** Only 48 and 96 kHz. AirPlay native (44.1 kHz) must be resampled. shairport-sync can do this internally with `output_rate = 48000`, or ALSA `plughw:` can resample. Use shairport's internal resampling (via soxr) for quality control.

2. **Optical emits only 16 bits.** Despite accepting 24-bit input data, the S/PDIF output truncates to 16 bits ([ALSA wiki](https://alsa.opensrc.org/Usb-audio/)). This limits the optical path's dynamic range to the theoretical 16-bit ceiling of ~96 dB. See `dac-comparison.md` for the quality implications.

3. **No mixer link between outputs.** The card has only 3 mixer controls: `PCM` (playback volume, likely analog path only), `PCM Capture Source`, and nothing for S/PDIF enable/mute. No switch routes or enables the S/PDIF; it is always active when DEV=1 is opened.

4. **USB bandwidth.** The card is USB Full Speed (12 Mb/s). Two simultaneous stereo streams (one at 48kHz/24-bit analog, one at 44.1kHz/16-bit optical) use roughly 48000x2x3 + 44100x2x2 = 288000 + 176400 = ~465 KB/s = ~3.7 Mb/s, well within the 12 Mb/s budget. Only a problem at 96 kHz or through a shared single-TT hub.

### Two shairport-sync instances on one card

This is the `option2.toml` design and it works:

- Instance "Front Room" (or "Stereo"): `output_device = "hw:CARD=HD,DEV=1"` (optical to Denon main)
- Instance "Outdoor Speakers": `output_device = "hw:CARD=HD,DEV=0"` (analog to Denon CD input / Zone 2)

Each instance opens its own exclusive `hw:` device. shairport-sync 5.6.3 supports this per [RunningMultipleInstances.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/RunningMultipleInstances.md) and confirmed in the existing research at `shairport-sync-integration/multi-instance.md`.

No `dshare` or ALSA plugin layer is needed because the outputs are physically separate PCM devices, not channels on the same device.

### Verification on the real unit

```sh
# Confirm device layout
aplay -l | grep HD
cat /proc/asound/HD/stream0 /proc/asound/HD/stream1

# Test simultaneous playback
speaker-test -D hw:CARD=HD,DEV=1 -c 2 -r 44100 -F S16_LE -t sine &
speaker-test -D hw:CARD=HD,DEV=0 -c 2 -r 48000 -F S16_LE -t sine
# Both should play at the same time
```
