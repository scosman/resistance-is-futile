# AVR-888 settings that affect IR control

Research date: 2026-11-29. Primary source: AVR-888 Owner's Manual (https://assets.denon.com/documentmaster/us/avr-888-om-e_004.pdf), with the near-identical AVR-2308CI manual (https://assets.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf) where noted.

## Zone 2 has its own Power On Level: yes

The 888's setup map lists "Zone2 Setup (page 30): Lch Level, Rch Level, **Volume Limit, Power On Level, Mute Level**". Main zone has the same three under "Option Setup → Volume Control".

| Setting | Main zone | Zone 2 |
|---|---|---|
| Power On Level | "Last", "– – –" (mute), or "**–80dB ~ +18dB** … in units of 1 dB" | "Last", "– – –", or "**–70dB ~ +18dB** … in units of 1 dB" |
| Volume Limit | OFF / –20 dB / –10 dB / 0 dB | OFF / –20 dB / –10 dB / 0 dB |
| Mute Level | Full / –40 dB / –20 dB | Full / –40 dB / –20 dB |

(The 2308CI manual shows the Zone 2 defaults as `Vol.Limit : OFF  Power On Lev.: Last  Mute Lev. : Full`.)

What this means for ir_poc:

- Set **both** zones' Power On Level to a fixed value (e.g. −40 dB) instead of "Last". Every power-on then lands on a known level: a free anchor that needs no preset codes. Power On Level is 1 dB granular. For the main zone, pick a value that is an exact multiple of 0.5 dB on the planned volume curve (any integer works).
- **Main-zone power-on anchoring depends on what "power on" means.** The manual says the setting "sets the volume set when the main zone's power is turned on". The text does not say whether it also applies on MAIN ZONE ON (02-121) from Zone-2-only operation, or only on POWER ON from standby. Bench test.
- Set **Volume Limit** as a hardware safety cap below the software cap. Zone 2 manual text: "The volume can be increased up to the value set at menu 'Manual Setup' – 'Zone2 Setup' – 'Volume Limit'" (2308CI manual, p. 60). A 3806 manual states the rule more strongly: "–20 dB, –10 dB, 0 dB: The volume cannot be increased above the selected levels" (https://www.denon.com/on/demandware.static/-/Library-Sites-denon_apac_shared/default/dwd8318111/downloads/archived/avr-3806-owners-manual-en.pdf).

## How volume presets interact with Volume Limit: not documented

No Denon document found says what happens when MASTER VOL. PRESET1 (0 dB) is received while Volume Limit is below 0 dB. The likely behaviour, given "cannot be increased above", is a clamp to the limit; refusing the command is also possible. That is an inference. Consequence for the design: **don't use the 0 dB preset as an anchor when a limit is set.** Use −20 dB or −40 dB, which sit at or under any limit setting. Bench test: set Volume Limit −20 dB, send 12-131, read the display.

Also note Mute Level: if the amp is muted (toggle 02-240), any volume change cancels mute: "To cancel, either adjust the volume or press [MUTING] again" (2308CI manual, Zone 2 section). The setting is also "canceled when the zone's power is turned off".

## Quick Select stores volume and has IR codes

888 manual: "With this function, the currently playing input source, input mode, surround mode, room EQ settings and volume can be stored in the memory … Press and hold the desired <QUICK SELECT> until 'Memory' appears on the display." Defaults: Quick Select 1 = DVD, −40 dB; 2 = TV/CBL, −40 dB; 3 = VCR, −40 dB.

Storing is front-panel (press-and-hold). **Recall has documented 888 IR codes:** Denon-K 4.1.292 / 293 / 294 (code-table.md, section C). The 2308CI serial protocol also lists `MSQUICK1..3` and `MSQUICK1 MEMORY` (https://assets.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf), which confirms the feature on this platform. A Quick Select set up as "optical source, stereo/direct mode, −40 dB" gives a documented, one-command, absolute anchor for the main zone that also selects the input. If the undocumented 12-131/133/134 presets fail, this is the fallback anchor. It is main zone only.

## Zone 2 prerequisites

- "The ZONE2 volume can be adjusted only when 'ZONE2' is selected at menu 'Manual Setup' – 'Option Setup' – 'Amp Assign'" (2308CI manual, p. 60). If the Dali Oberons are on the Zone 2 **pre-outs** with Amp Assign set to something else, Zone 2 volume IR codes may do nothing; whether the pre-out is then fixed-level is not stated for the 888. Confirm Amp Assign = ZONE2 (the functional spec already flags "confirm").
- Zone 2 can't play digital inputs: "Digital audio signals input from the COAXIAL or OPTICAL connectors cannot be played in multi-zone." Zone 2 must use an analog source (CD = 12-144 is fine).
- Zone 2 volume range on the display: "– – –, –70dB … –40dB … +18dB". The serial protocol gives Zone 2 levels as 2-digit values (80 = 0 dB, 10 = −70 dB, 99 = min). Inferred: 1 dB per IR step in Zone 2, versus 0.5 dB in main.

## Power-on settle time (pointer only)

The 2308CI serial protocol says: "Four seconds later, please transmit the next COMMAND after transmitting a power on COMMAND (PWON)". That is a reasonable starting value for the IR settle delay too. It is not stated for IR; measure it.
