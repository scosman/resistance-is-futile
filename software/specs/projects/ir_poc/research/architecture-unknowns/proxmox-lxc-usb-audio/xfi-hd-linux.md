# Creative Sound Blaster X-Fi HD (USB) on Linux

Researched 2026-11-29. Sources are linked inline. Many first-hand reports are old (2011–2016), because the device dates from 2010. Where a claim rests only on an old source, it says so.

## Identity

- **Model SB1240.** It was sold as "USB Sound Blaster X-Fi HD" and, in Asia-Pacific, as "Sound Blaster Digital Music Premium HD" ([Creative press release, 2010-01-07](https://sg.creative.com/corporate/pressroom?id=13137)). A later SBX-branded revision with the same model number is also "SB1240" ([Zorin forum, 2026-07](https://forum.zorin.com/t/usb-soundcard-creative-sound-blaster-hd-not-always-recognized-after-boot/66177)).
- **Two USB IDs exist:**
  - `041e:30d7` "USB Sound Blaster HD" (the original X-Fi HD) ([linux-hardware.org](https://linux-hardware.org/?id=usb:041e-30d7); [Ubuntu bug 1036979](https://bugs.launchpad.net/ubuntu/+source/alsa-driver/+bug/1036979)).
  - `041e:3232` "Sound Blaster Premium HD [SBX]", whose product string is still "USB Sound Blaster HD" ([linux-hardware.org](https://linux-hardware.org/?id=usb:041e-3232); [pulseaudio-discuss 2016](https://lists.freedesktop.org/archives/pulseaudio-discuss/2016-October/027001.html)).
  - Run `lsusb` to see which one you have. Everything below applies to both unless stated.
- **Chips** (from a 2012 teardown review, not verified elsewhere): Creative CA0189 USB controller, AKM AK4396 DAC, Cirrus CS5351 ADC ([marlene-d review, 2012, updated 2013](http://marlene-d.blogspot.com/2012/01/creative-labs-soundblaster-x-fi-hd-usb.html)).
- **Ports:** RCA line out, RCA line/phono in, TOSLINK optical in and out, 1/4" headphone, 1/4" mic. It is USB bus powered ([Vortez review](https://www.vortez.net/creative_sound_blaster_x_fi_hd_review); [Creative press release](https://sg.creative.com/corporate/pressroom?id=13137)).

## Class compliant? Yes: plain UAC1 via `snd-usb-audio`, no quirks

- linux-hardware.org lists both IDs with class `01-01-00` (Audio / Control / protocol 0 = **USB Audio Class 1**), handled by `sound/usb/card.c` (`snd-usb-audio`) from kernel 2.6.35 through 7.1 ([30d7](https://linux-hardware.org/?id=usb:041e-30d7), [3232](https://linux-hardware.org/?id=usb:041e-3232)).
- **The current kernel has no device-specific code for it.** I grepped `torvalds/linux` master `sound/usb/{quirks-table.h,quirks.c,mixer_quirks.c,mixer_maps.c,format.c,card.c,...}` (fetched 2026-11-29) for `30d7` and `3232`: no matches. The only Creative X-Fi USB entries are for the X-Fi Surround 5.1 / S51 (`0x3042`, `0x30df`, `0x3237`, `0x3263`). The X-Fi HD runs on the generic class driver.
- **alsa-lib knows about it.** `src/conf/cards/USB-Audio.conf` (alsa-lib master) contains:
  ```
  # If a device does not use the first PCM device for digital data, the device
  # number for the iec958 device can be changed here.
  USB-Audio.pcm.iec958_device {
  	...
  	"USB Sound Blaster HD" 1
  ```
  So `iec958:CARD=HD` resolves to PCM device 1. Before this entry was added, PulseAudio's "Digital Output" profile played into device 0 and stayed silent. That was a 2012–2014 bug report ([alsa-user 2012](https://www.spinics.net/linux/fedora/alsa-user/msg10669.html); [pulseaudio-discuss 2014](https://lists.freedesktop.org/archives/pulseaudio-discuss/2014-January/019912.html), where a PulseAudio developer replied "alsa should map the iec958:0 device ... to hw:0,1. This appears to be an alsa bug" ([reply](https://lists.freedesktop.org/archives/pulseaudio-discuss/2014-February/019973.html))). The OpenELEC fix of 2015-01 also patched alsa-lib for this device ([OpenELEC PR 3769](https://github.com/OpenELEC/OpenELEC.tv/pull/3769)).
- The ALSA card ID is **`HD`**. In `/proc/asound/cards` it shows as `1 [HD ]: USB-Audio - USB Sound Blaster HD` ([Zorin 2026](https://forum.zorin.com/t/usb-soundcard-creative-sound-blaster-hd-not-always-recognized-after-boot/66177)).
- **It enumerates at full speed (12 Mb/s)** despite the "USB 2.0" marketing. The long card name ends in "full speed" ([pulseaudio-discuss 2016](https://lists.freedesktop.org/archives/pulseaudio-discuss/2016-October/027001.html); [Zorin 2026](https://forum.zorin.com/t/usb-soundcard-creative-sound-blaster-hd-not-always-recognized-after-boot/66177)), and dmesg shows "new full-speed USB device" ([RPi forum 2021](https://forums.raspberrypi.com/viewtopic.php?t=326190)). This matters for hub bandwidth (see [macbook-host-usb.md](./macbook-host-usb.md)).

## Optical and line out at the same time? Yes: separate, independent PCM devices

- The ALSA wiki is undated, but its text matches the 2012-era reports:
  > "The analog and the SPDIF parts are separated, they show up as different devices - just like under MS Windows. The analog part offers 48 kHz and 96 kHz as output frequency, while the SPDIF output is capable of 44.1 kHz and 48 kHz. Both outputs can handle 24 bit mode (though on SPDIF the X-Fi will emit only 16 bits). They are independent of each other, you can e.g. play a sound in 44.1 kHz/16 bit mode on the SPDIF output while playing a different, 48 kHz/24 bit sound on the analog output." ([alsa.opensrc.org Usb-audio](https://alsa.opensrc.org/Usb-audio/); same text in the [markc/alsa mirror](https://github.com/markc/alsa/blob/master/lib/md/Usb-audio.md))
- A 2012 user found the same thing independently: "it presents the IEC958 as a distinctly different device that needs to be accessed independently", and played to it with `device=hw:0,1` ([alsa-user, 2012-01-19](https://www.spinics.net/linux/fedora/alsa-user/msg10669.html)).
- **No mixer switch routes or enables S/PDIF.** The mixer is tiny. `amixer info` reports "Controls : 3" ([Ubuntu bug 1036979](https://bugs.launchpad.net/ubuntu/+source/alsa-driver/+bug/1036979)), and alsamixer shows only "PCM" plus "PCM Capture Source" (Mic/Line/Phono) ([Arch forum 2011](https://bbs.archlinux.org/viewtopic.php?id=124945)). There is no IEC958 playback switch ([alsa-user 2012 thread title](https://www.spinics.net/linux/fedora/alsa-user/msg10669.html)).
- **Expected PCM layout** (to verify on the real unit):
  - `hw:CARD=HD,DEV=0`: analog (RCA line out, and probably the headphone jack)
  - `hw:CARD=HD,DEV=1`: S/PDIF optical out
- Recent `aplay -l` output on both IDs shows **three** playback devices: `device 0: USB Audio`, `device 1: USB Audio #1`, `device 2: USB Audio #2`. This appears for `30d7` ([RPi forum 2021](https://forums.raspberrypi.com/viewtopic.php?t=326190)) and `3232` ([Zorin 2026](https://forum.zorin.com/t/usb-soundcard-creative-sound-blaster-hd-not-always-recognized-after-boot/66177)). **I could not find out what device 2 is.** Before you hard-code device numbers, check `cat /proc/asound/HD/stream0 stream1 stream2` (or `aplay -l`) on the real unit.
- So the planned use works: one AirPlay target feeds the Denon main zone via optical (`DEV=1`), and another feeds Zone 2 or the outdoor amp via RCA (`DEV=0`). These are two independent ALSA PCMs that two processes can open at the same time, even at different rates. Inference: the PulseAudio profile list on one Raspberry Pi did not offer "Digital + Analog Output" together ([RPi forum 2021](https://forums.raspberrypi.com/viewtopic.php?t=326190)). That limit was in PulseAudio and USB bandwidth on that host. Raw ALSA (what shairport-sync uses) has no profile concept.

## Supported sample rates and formats

| Output | Rates | Bits | Source |
|---|---|---|---|
| Analog (RCA / headphone) | **48 kHz and 96 kHz only**, no 44.1 kHz | 16/24 | [ALSA wiki](https://alsa.opensrc.org/Usb-audio/); 2012 review: "The analogue in-/outputs only offer 48 / 96 kHz sampling rates. This card lacks a seperate crystal needed for 44.1 kHz-based samplerates" ([marlene-d](http://marlene-d.blogspot.com/2012/01/creative-labs-soundblaster-x-fi-hd-usb.html)); a JRiver user: "the 44100 Hz sample rate is not supported" ([JRiver forum 2016](https://yabb.jriver.com/interact/index.php?topic=108433.0)) |
| S/PDIF optical out | 44.1 and 48 kHz (ALSA wiki); 44.1, 48 and 96 kHz, no 88.2 (2012 review) | accepts 24-bit, **emits 16 bits** on S/PDIF (ALSA wiki) | as above |

Implications (the shairport-sync side belongs to the other subtopic):
- **Optical out can be bit-perfect at 44.1 kHz/16-bit**, the AirPlay native format. Use `hw:CARD=HD,DEV=1` with `S16_LE`, 44100 Hz, and no softvol or plug conversion.
- **Analog out cannot take 44.1 kHz.** Something must resample 44.1 to 48 kHz: shairport-sync's own output-rate setting (other subtopic) or ALSA `plughw:CARD=HD,DEV=0`. Opening `hw:CARD=HD,DEV=0` at 44100 Hz will fail.
- **Clock: asynchronous USB.** The 2012 review says "this soundcard employs the asynchronous USB transfer: ... the interface itself demands the data only when needed" ([marlene-d](http://marlene-d.blogspot.com/2012/01/creative-labs-soundblaster-x-fi-hd-usb.html)). I did not confirm this from a descriptor dump (`lsusb -v`, endpoint "Synch Type" Asynchronous). If true, the DAC's crystal is the clock master and the host's USB timing does not set the output rate.
- **USB bandwidth:** at full speed, 2 ch × 24-bit × 96 kHz ≈ 576 kB/s ≈ 4.6 Mb/s per stream, about 38% of the 12 Mb/s bus (my arithmetic). Running analog and optical at once at high rates through one single-TT hub port is where "Not enough bandwidth" errors come from (see below).

## `amixer` controls to set

- `PCM` is a playback volume. **Inference:** it likely acts on the analog path. Whether it also scales S/PDIF is unverified. For a fixed-level outdoor amp, set `PCM` to 100%/0 dB once and save it with `alsactl store`. Do the same for the analog Zone 2 feed if volume is handled by the Denon via IR.
- `PCM Capture Source` (Mic/Line/Phono) affects recording only. Ignore it.
- There is no IEC958 enable or mute switch to set.
- **The front volume knob is a USB HID device, not a mixer control.** "The X-Fi HD's volume knob is just a knob that does not do anything directly with the volume - by default it does not do anything in Linux. It shows up as a USB HID device" ([ALSA wiki](https://alsa.opensrc.org/Usb-audio/)). On a desktop, PulseAudio picked up its key events and changed volume ([pulseaudio-discuss 2014](https://lists.freedesktop.org/archives/pulseaudio-discuss/2014-January/019912.html)). In a headless container nothing listens, so the knob is harmless. Inference: it may still affect the headphone amp in hardware; untested.

## Known quirks and failure reports

1. **"Not enough bandwidth for new device state"** on a Raspberry Pi 4 (VL805 xHCI, device behind the internal hub). The X-Fi HD has many alt settings and failed `usb_set_interface (-28)` ([RPi forum 2021](https://forums.raspberrypi.com/viewtopic.php?t=326190)). It is a bandwidth-reservation problem on that topology. On other hosts the risk depends on the hub and TT (see [macbook-host-usb.md](./macbook-host-usb.md)).
2. **Playback freezes into a loud beep** with endless `usb_set_interface failed (-32)`, recovered only by replug ([Ubuntu bug 1036979](https://bugs.launchpad.net/ubuntu/+source/alsa-driver/+bug/1036979), kernels 3.0–3.5, 2012; "Playing sound from multiple sources appears to trigger the problem faster"). It expired in 2020 with no fix recorded. **Status on modern kernels is unknown.** I found no recent report of this exact symptom.
3. **Fails after warm reboot / hangs if unbound while in use** ([Ubuntu bug 1191898](https://bugs.launchpad.net/ubuntu/+source/alsa-driver/+bug/1191898), 2013–2014). The reporter's analysis: "the device preserves its zombie state across warm reboots (unfortunately few PCs and laptops cycle USB power during a warm reboot)" and "even physical replugging does not always help. I had to power down the laptop completely." The workaround was to unload `snd_usb_audio` and unbind before shutdown ([comment](https://www.mail-archive.com/ubuntu-bugs@lists.ubuntu.com/msg4411394.html)). That was the 2014 PulseAudio era, so treat it as a hint, not current fact.
4. **Not always detected after boot** (2026, Zorin OS 18, PipeWire, `041e:3232`). About 1 in 3–5 boots the card is missing as an output until replugged. dmesg shows `2:0: cannot get min/max values for control 2 (id 2)`. It was unresolved when the thread ended ([Zorin forum, July 2026](https://forum.zorin.com/t/usb-soundcard-creative-sound-blaster-hd-not-always-recognized-after-boot/66177), [page 2](https://forum.zorin.com/t/usb-soundcard-creative-sound-blaster-hd-not-always-recognized-after-boot/66177?page=2)). In that report ALSA did list the card (`aplay -l` showed it), and PipeWire set its profile to "off". So this may be a PipeWire/ACP probe failure on the mixer control rather than a kernel one. Inference: shairport-sync opening ALSA directly (no PipeWire) would sidestep it, but that is untested.
5. "Unable to install hw params" in a bad state, cleared by detach + module reload + reattach ([alsa-user 2012](https://www.spinics.net/linux/fedora/alsa-user/msg10669.html)).
6. Digital input recorded zeros through PulseAudio but worked through raw ALSA `hw:2,1` ([pulseaudio-discuss 2016](https://lists.freedesktop.org/archives/pulseaudio-discuss/2016-October/027001.html)). It is input only, so not relevant here, but it again points to the sound server rather than the kernel.

**Takeaway:** use raw ALSA with no PulseAudio/PipeWire in the container, address PCMs by card ID, and have `stereo doctor` check the card and `/proc/asound/HD/stream*`. The functional spec's fallback, a separate analog DAC for Zone 2 / outdoor, stays sensible because the analog side has the 48/96-only limit and an old hang bug of unknown status.

## Verification checklist for the real unit (5 minutes on the host)

```sh
lsusb | grep 041e                       # 30d7 or 3232
cat /proc/asound/cards                  # card id "HD"
aplay -l | grep HD                      # how many playback devices
cat /proc/asound/HD/stream0 /proc/asound/HD/stream1 /proc/asound/HD/stream2  # rates, formats, sync type per interface
lsusb -v -d 041e: | grep -E "tSamFreq|Synch Type|bInterfaceNumber|bAlternateSetting"
amixer -c HD                            # controls
speaker-test -D hw:CARD=HD,DEV=1 -c 2 -r 44100 -F S16_LE -t sine   # optical at 44.1k
speaker-test -D hw:CARD=HD,DEV=0 -c 2 -r 48000 -F S16_LE -t sine   # analog at 48k, run both at once
```
