# IR-only alternative: can the ESP32 IR blaster set exact volume? (research 2026-11-28)

Bottom line: mostly yes, if the discrete volume-preset IR codes work on the 888 (bench test needed). ~80% of the UX, no case opening, but no feedback and drift if the knob/remote is used. The RS-232 mod remains better (instant, verified absolute volume + state).

## Discrete IR codes (AVR-3808CI, same 2007 xx08 family; Denon protocol, device-OBC)
Source: https://hifi-remote.com/forums/viewtopic.php?p=68246
- POWER ON 02-225, POWER OFF 02-226; MAIN ZONE ON/OFF 02-121/122; MULTI ZONE2 ON/OFF 02-123/124
- Discrete inputs: DVD 02-227, CD 02-196, VCR 02-205
- MASTER VOL. PRESET1 (0 dB) 12-131, PRESET2 (-20 dB) 12-133, PRESET3 (-40 dB) 12-134; Zone 2 volume presets 12-135/136/137
- MUTING toggle only (02-240)
- Denon has separate "IR Codes" and "Zone2 IR Codes" docs for the AVR-2308CI: https://manualsnet.com/denon/avr-2308ci

## AVR-888 settings that help
- Power On Level: -80..+18 dB or Last; Volume Limit (-20/-10/0 dB/off); Mute Level. https://www.manualowl.com/m/Denon/AVR-888/Manual/170516?page=34
- Quick Select stores input, modes, room EQ and volume (3 memories), but appears front-panel only. https://www.manualslib.com/manual/38391/Denon-Avr-888.html
- Muting cancels when master volume is adjusted.

## Stepping
- 0.5 dB per press; holding accelerates unpredictably, so send gapped single frames. https://www.hifi-remote.com/forums/viewtopic.php?p=94195
- HA "slam to min then step up" patterns are slow and drift-prone. https://community.home-assistant.io/t/volume-slider-with-broadlink/32369
- Recommended: nearest anchor preset (-40 or -20 dB) + N gapped 0.5 dB steps. Map Siri 0–100 to ~-60..-20 dB → ≤ ~20 presses, ~2–4 s.

## Wired REMOTE CONTROL IN jack
- Proven on the sibling AVR-2308: IRDenon drives the room-to-room jack from an ESP8266 GPIO (mono jack, ground + signal). https://github.com/aamarioneta/IRDenon
- ESPHome: inverted open-drain pin, 100% carrier duty (demodulated signal). https://redlib.astrial.org/r/Esphome/comments/1km2f9a/connecting_directly_to_ir_extender_plug
- Marantz precedent: front IR stopped until a diode was added. https://gist.github.com/samm-git/a76058a03fe28aa2f5407f6826c93b6a

## Feedback
- No volume feedback over IR. Power state: power-metering smart plug on the amp's mains cord, or sense the switched AC outlet.
- DOCK CONTROL: no protocol docs; dead end (see dock_port.md).

## Recommended IR design (if pursued)
1. Wired jack. 2. Discrete POWER ON/OFF, ZONE2 ON/OFF, discrete input. 3. Power On Level fixed at -40 dB. 4. Every volume set = anchor preset + gapped steps; HA treats the anchor as ground truth. 5. Power-metering plug for on/standby feedback.
