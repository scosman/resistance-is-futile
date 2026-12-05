# Denon AVR control protocol Ver. 5.4.0 (AVR-888 / AVR-2308CI): what it says

Research date: 2026-11-30. All quotes are verbatim from the AVR-888 document as rendered page by page on ManualOwl, cross-checked against Denon's own PDF of the AVR-2308CI document (same version, same text). Page numbers are the document's own ("- 4 -" etc.).

- AVR-888 copy: [ManualOwl, "Denon AVR 888 Serial Protocol", 35 pages](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1) (pages fetched individually, `?page=1` to `?page=35`)
- AVR-2308CI copy: [downloads.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf](https://downloads.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf)

The two are the same document. The only difference found is the title line: "Application model : AVR-888" vs "Application model : AVR-2308CI". Every table in the AVR-888 copy still says "at AVR-2308" in its notes (e.g. "MAIN-ZONE ON/OFF change at AVR-2308", "---AVR-2308 can be operated from -6 to +6"). Neither document has a revision history or a date. See [version-comparison.md](./version-comparison.md).

Notation: the document writes `<CR>` after every example; ManualOwl's text layer drops it and shows `**` for parameter placeholders. Below, examples are written with `<CR>` where the document has it.

## 1. Physical and framing (p.1)

> "DENON AVR control protocol Ver. 5.4.0 Application model : AVR-888 Application terminal: RS-232C"

> "Connector type: DB-9pin female type, slave straight connection (DCE type) ( 1pin : GND , 2pin : TxD , 3pin : RxD , 5pin : Common(GND) , 4,6,7,8,9pin : NC )"

> "Communication format: Synchronous system : Tone step synchronization / Communication system : A half duplex / Communication speed : 9600bps / Character length : 8 bits / Parity control : None / Start bit : 1 bit / Stop bit : 1 bit / Communication procedure : Non procedural / Communication data length : 135 bytes (maximum)"

Notes:
- 9600 8N1, no flow control ("Non procedural"; only TxD/RxD/GND wired).
- "Tone step synchronization" is almost certainly a literal translation of Japanese 調歩同期 (chōho dōki), which means start-stop (asynchronous) framing. That is my interpretation, not stated in the document.
- "A half duplex" conflicts with Others A) below ("COMMAND is receivable also during transmission of EVENT"). See [ambiguities.md](./ambiguities.md).
- 135 bytes is the maximum message length. Since a command is 2 characters + up to 25 parameter characters + CR (28 bytes), the 135-byte figure presumably covers long EVENTs (e.g. the iPod on-screen lines, "Character Length MAX96").

## 2. Message types and timing (p.2)

> "COMMAND : The message sent to a system(AVR) from a controller(Touch Panel etc.) A command to a system is given from a controller."

> "EVENT : The message sent to a controller (Touch Panel etc.) from a system (AVR) The result is sent, when a system is operated directly and a state changes. \*The form of EVENT presupposes that it is the same as that of COMMAND."

> "RESPONSE : The message sent to a controller (Touch Panel etc.) from a system (AVR) if the 'request command' (COMMAND+?+CR(0x0D)) has came from a controller. The RESPONSE should be sent within 200ms of receiving the COMMAND. \*The form of RESPONSE presupposes that it is the same as that of EVENT."

So:
- **Unsolicited events exist.** When the unit "is operated directly and a state changes" (front panel, remote), it sends an EVENT in the same form as the command (`MV455<CR>`, `SICD<CR>`, `PWSTANDBY<CR>`).
- A RESPONSE to `XX?` is byte-identical to the EVENT for that state. **A driver cannot tell a reply from an event by its form.** Correlation has to be by prefix and timing.
- The only timing figure for replies is "should be sent within 200ms" for request commands. Nothing is said about how fast EVENTs follow a set command, or whether a set command is echoed at all.
- **There is no inter-command spacing rule in this document.** The "send the COMMAND in 50ms or more intervals" sentence is from later documents (seen in a 2015 X-series document); it is not in Ver. 5.4.0. See [version-comparison.md](./version-comparison.md).

## 3. Character set and command structure (p.2–3)

> "Basic specification: The command by ASCII CODE, parameter expression \*ASCII CODE which can be used is from 0x20 to 0x7F: the alphabet and the number of 0-9, and space (0x20), some signs, AND carriage return (0x0D) --- It is used only as a pause sign."

> "Command structure: COMMAND + PARAMETER + CR (0x0D) COMMAND: ASCII CODE of 2 characters Ex. SI : Select Input source MS : surround Mode Setting MV : Master Volume setting PW : system PoWer setting PARAMETER : ASCII CODE ( up to 25 characters) ex. DVD : function name SUPER STADIUM : surround mode name \*Special Parameter--- ? : for request command"

> "The example of a command \* <CR> is the meaning of 0x0D. SIDVD<CR> : Select Input source DVD / MSSTEREO<CR> : surround Mode Set to STEREO / MVUP<CR> : Master Volume UP / PWON<CR> : system PoWer ON / PWSTANDBY<CR> : system PoWer STANDBY / SI?<CR> : Request command for now playing input source >> Return RESPONSE 'SI\*\*\*<CR>'"

So: terminator is a lone CR (0x0D), both directions. No LF anywhere. Parameters can contain spaces (`MSPURE DIRECT`, `PSTONE DEFEAT ON`, `CVFL 50`). Some parameters have a space after the sub-command (`CVFL 50`, `PSBAS 50`), others do not (`MV80`, `Z280`).

## 4. "Others" rules (p.4), verbatim

> "A) COMMAND is receivable also during transmission of EVENT.
> B) Since CHANNEL VOLUME changes simultaneously when the SURROUND MODE changes, the value of the channel volume of all channels returns as EVENT.
> C) CHANNEL VOLUME returns the data of ALL channels by the present SURROUND MODE also including an intact channel. In this case, the data of an intact channel is set to "50".
> D) Since SURROUND MODE changes simultaneously when the INPUT source changes, the SURROUND MODE (and also the value of the channel volume of all channels , It described in B) ) returns as EVENT.
> E) When SURROUND MODE is the same in between INPUT source change before and after, EVENT of SURROUND MODE and CHANNEL VOLUME does NOT return.
> F) Although EVENT of SURROUND MODE returns when the present SURROUND MODE is set up again, CHANNEL VOLUME does NOT return.
> G) When SURROUND MODE is changed, before returning SURROUND MODE after change as EVENT, the present SURROUND MODE is returned.
> H) The RESPONSE should be sent as opposed to the request command by all the commands with which an EVENT exists , not need to the another request commands(ex. SV command).
> I) The PARAMETER (with COMMAND and RESPONSE, EVENT) of minimum level of MASTER VOLUME defines "99".
> J) If the MASTER VOLUME & CHANNEL VOLUME set with 0.5dB step, the PARAMETER (with COMMAND and RESPONSE, EVENT) defines three ASCII characters as bellows. Ex. MASTER VOLUME = +1.0dB : MV81<CR> +0.5dB : MV805<CR> 0dB : MV80<CR> -0.5dB : MV795<CR> -1.0dB : MV79<CR> | | -79.5dB : MV005<CR> -80.0dB : MV00<CR> --- : MV99<CR> \* At the \*\*.0dB step, only uses two ASCII characters as PARAMETER, same as usual.
> K) Four seconds later, please transmit the next COMMAND after transmitting a power on COMMAND（PWON）."

What matters for the driver:
- An `SI` change can produce a burst: `SI…`, then (if the surround mode changes) the old `MS…`, the new `MS…`, then `CV…` lines for every channel (D, G, B, C). E says this burst is skipped when the surround mode does not change.
- G: on a surround-mode change the unit first re-sends the *current* mode, then the new one. A parser that treats the first `MS` line as the answer gets the old value.
- K: wait 4 s after `PWON` before the next command.
- J: master volume is 2 digits on whole dB, 3 digits on half dB.

## 5. Commands that matter, with replies/events

The COMMAND table is pp.5–18; the EVENT (or RESPONSE) table is pp.19–35. Both are summarised per command below.

### PW: system power (p.5, p.19)

| Command | Meaning (doc) |
|---|---|
| `PWON<CR>` | "POWER ON/STANDBY change" |
| `PWSTANDBY<CR>` | |
| `PW?<CR>` | "Return PW Status" |

Event/response: `PWON<CR>`, `PWSTANDBY<CR>` ("POWER ON/STANDBY change").

Rule K: "Four seconds later, please transmit the next COMMAND after transmitting a power on COMMAND（PWON）."

The document does not say what the unit sends after `PWON`, whether it answers `PW?` in standby, or whether anything other than `PWON` is accepted in standby. See [standby-and-power.md](./standby-and-power.md).

### ZM: main zone on/off (p.6, p.20)

| Command | Meaning (doc) |
|---|---|
| `ZMON<CR>` / `ZMOFF<CR>` | "MAIN-ZONE ON/OFF change at AVR-2308" |
| `ZM?<CR>` | "Return ZM Status" |

Event: `ZMON<CR>`, `ZMOFF<CR>` ("MAIN-ZONE ON/OFF change").

The document does not explain how `ZM` relates to `PW` (e.g. whether `ZMOFF` with Zone 2 off puts the chassis in standby). Reports from an AVR-2308 owner suggest it does not; see [standby-and-power.md](./standby-and-power.md).

### MV: master (main zone) volume (p.4, p.5, p.19)

| Command | Meaning (doc) |
|---|---|
| `MVUP<CR>` / `MVDOWN<CR>` | "MASTER VOLUME UP/DOWN , direct change to \*\*dB" |
| `MV**<CR>` | "\*\*:00 to 99 by ASCII , 80=0dB, 99=---(MIN)", example `MV80` |
| `MV?<CR>` | "Return MV Status" |
| note | "MV, CV COMMAND : "\*" parameter uses two or three ASCII characters. (see page4 J) section)" |

Event/response (p.19): "MASTER VOLUME change , \*\*:00 to 99 by ASCII … 98 = +18dB(MAX) 80 = 0dB 00 = -80dB 99 = ---(MIN)", plus "The PARAMETER of MV, CV EVENT : Uses two or three ASCII characters."

Encoding (derived from J and the p.19 table):
- Whole dB: two digits, value = dB + 80, zero-padded. `MV80` = 0 dB, `MV98` = +18 dB (max), `MV00` = -80 dB, `MV05` = -75 dB.
- Half dB: three digits, the first two are the whole part of (dB + 80) and the third is `5`. `MV805` = +0.5 dB, `MV795` = -0.5 dB, `MV455` = 45.5 - 80 = -34.5 dB, `MV005` = -79.5 dB.
- `MV99` = "---" (volume fully off, "MIN"). Rule I: "The PARAMETER … of minimum level of MASTER VOLUME defines "99"." So `99` is not +19 dB. A parser must special-case it before doing dB + 80 arithmetic.
- Range: `---`, then -80.0 to +18.0 dB in 0.5 dB steps. `MV99` and `MV00` are both at the bottom: `00` is -80.0 dB, `99` is "---".
- The step size of `MVUP`/`MVDOWN` is not stated. The owner's manual and IR behaviour suggest 0.5 dB, but this document does not say.
- **No `MVMAX`.** The string `MVMAX` does not appear anywhere in Ver. 5.4.0 (command or event tables). Later firmware sends `MVMAX nn` after `MV` lines (reported for modern units, e.g. "MV{level}\r → MV{level} MVMAX 98" in [alsak0de/marantz-denon-mqtt](https://github.com/alsak0de/marantz-denon-mqtt/blob/main/docs/telnet/MARANTZ_DENON_TELNET_PROTOCOL.md)). Not documented for this generation; a driver should ignore it if it ever appears.

Owner's-manual settings that affect `MV` (AVR-888 manual p.34, [ManualsLib](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=34)):
- "Volume Limit Make a setting for maximum volume. OFF / –20dB / –10dB / 0dB". Whether a serial `MV` above the limit is clamped, refused or obeyed is not documented.
- "Power On Level This sets the volume set when the main zone's power is turned on. Last / – – – / –80dB ~ +18dB : Set the volume level when the power is turned on in units of 1 dB." So the volume after power-on may differ from the last value the driver set.
- "Mute Level … Full / –40dB / –20dB".

### MU: main-zone mute (p.6, p.19)

| Command | Meaning (doc) |
|---|---|
| `MUON<CR>` / `MUOFF<CR>` | "OUTPUT MUTE ON/OFF change" |
| `MU?<CR>` | "Return MU Status" |

Event: `MUON<CR>`, `MUOFF<CR>`.

The AVR-888 owner's manual says, for Zone 2 (p.60), "To cancel, either adjust the volume or press [MUTING] again. The setting is canceled when the zone's power is turned off." If the main zone behaves the same way (not stated), an `MV` set while muted would also unmute and send `MUOFF`. Unverified.

### SI: main-zone input (p.6, p.19–20)

Command parameters, verbatim order: `PHONO`, `CD`, `TUNER`, `DVD`, `TV/CBL`, `VCR`, `DVR`, `V.AUX`, `XM` "(North America model Only)", `IPOD`, `AUX`, `?` "Return SI Status". Examples: `SIPHONO`, `SICD`, `SITUNER`, `SIDVD`, `SITV/CBL`, `SIVCR`, `SIDVR`, `SIV.AUX`, `SIXM`, `SIIPOD`, `SIAUX`, `SI?`.

Event table (pp.19–20): `SIPHONO`, `SICD`, `SITUNER`, `SIDVD`, `SITV/CBL`, `SIVCR`, `SIDVR`, `SIAUX`, `SIV.AUX`, `SIXM`, `SIIPOD`. Same set, different order.

Against the AVR-888 owner's manual input list (p.37, [ManualsLib](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=37)): TUNER, PHONO, XM, CD, AUX, DVD/HDP, TV/CBL, V.AUX, VCR, DVR, plus the iPod dock. The front-panel name "DVD/HDP" has no `HDP` parameter in the protocol; it is presumably `SIDVD` (inference). The Home Assistant library's 2308CI profile also lists `HDP`, which comes from neighbouring documents (the 2808CI document has `SIHDP`), not from Ver. 5.4.0.

The manual also lets the user "Rename" a source (8 characters). The protocol says nothing about whether renamed sources change the `SI` parameter. In other Denon documents the parameters are fixed codes; assume the same here (unverified).

Side effects: rules D, E and G above (an `SI` change may trigger `MS` and `CV` events).

### SV: video select (p.7, p.20)

`SVDVD`, `SVTV/CBL`, `SVVCR`, `SVDVR`, `SVV.AUX` ("VIDEO SELECT mode set , and select source"), `SVSOURCE` ("VIDEO SELECT mode cancel"), `SV?`. Event table has the same values. It only matters to the driver as an event prefix to ignore. Rule H uses SV as its example of something that does "not need" a request command, so whether `SV?` is answered is unclear.

### SD / DC: input mode and decode (p.7, p.20)

`SDAUTO` "set AUTO mode (Priority:HDMI>>DIGITAL>>ANALOG)", `SDHDMI`, `SDDIGITAL` "set force DIGITAL INPUT (Optical,Coaxial)mode", `SDANALOG`, `SDEXT.IN-1`, `SD?`. `DCAUTO`, `DCPCM`, `DCDTS`, `DC?`. Relevant only if the driver needs to force the optical input to digital; otherwise these are event prefixes to ignore.

### MS: surround mode (pp.7–8, pp.21–22)

Command parameters include `DIRECT`, `PURE DIRECT`, `STEREO`, `STANDARD`, `DOLBY DIGITAL`, `DTS SUROUND` [sic], `NEURAL` "(North America Model Only)", `7CH STEREO`, `ROCK ARENA`, `JAZZ CLUB`, `MONO MOVIE`, `MATRIX`, `VIDEO GAME`, `VIRTUAL`, `?`, `QUICK1`–`QUICK3`, `QUICK1 MEMORY`–`QUICK3 MEMORY`, `QUICK ?`. The event table has many more decoded-state values (e.g. `MSDOLBY PL2X C`, `MSDTS NEO:6 M`, `MSMULTI CH IN 7.1`, `MS5CH STEREO`, `MSQUICK0`). For a stereo AirPlay feed, `MSSTEREO`, `MSDIRECT` and `MSPURE DIRECT` are the useful ones. The driver should treat any `MS…` line as data, never as a reply to something else.

### Z2: Zone 2 (p.13, p.26)

Command table, verbatim:

| Parameter | Function | Example |
|---|---|---|
| `PHONO` … `IPOD` | "MULTI ZONE-2 mode set , and select source at AVR-2308 ---The name of PARAMETER is the same as that of the time of SI COMMAND." | `Z2PHONO` … `Z2IPOD` |
| `SOURCE` | "MULTI ZONE-2 mode cancel at AVR-2308" | `Z2SOURCE` |
| `UP` / `DOWN` | "MULTI ZONE-2 VOLUME UP/DOWN , direct change to \*\*dB at AVR-2308" | `Z2UP`, `Z2DOWN` |
| `**` | "\*\*:10 to 99 by ASCII , 80=0dB, 99=---(MIN)" | `Z280` |
| `ON` / `OFF` | "MULTI ZONE-2 ON/OFF change at AVR-2308" | `Z2ON`, `Z2OFF` |
| `?` | "Return Z2 Status" | `Z2?` |

Footnotes on p.13: "Z2 COMMAND : "\*" parameter uses two ASCII characters. (see page4 J) section)" and "Z2 COMMAND : Invalid at AVC-2308 for JAPAN".

Event table (p.26): `Z2PHONO` … `Z2IPOD` "MULTI ZONE-2 source change", `Z2SOURCE` "MULTI ZONE-2 mode cancel", `Z2**` "MULTI ZONE-2 VOLUME change , \*\*:10 to 99 by ASCII 98 = +18dB(MAX) 80 = 0dB 10 = -70dB 99 = ---(MIN)", `Z2ON`/`Z2OFF` "MULTI ZONE-2 ON/OFF change", and the note "The PARAMETER of Z2 EVENT : Uses two ASCII characters."

So:
- **Zone 2 volume is whole-dB only**: two characters, `10` (-70 dB) to `98` (+18 dB), `99` = "---". The 3-character half-dB form is explicitly *not* used for Z2 ("uses two ASCII characters"). This matches the owner's manual: "[Variable range] – – – –70dB ~ –40dB ~ +18dB" ([AVR-888 manual p.60](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=60)).
- One prefix, `Z2`, carries four kinds of value: source name, `SOURCE`, a 2-digit volume, `ON`/`OFF`. A parser must tell a 2-digit number from a source name, and `ON`/`OFF` from both. Two-digit numeric sources do not exist in the SI list, so `^\d\d$` is a safe volume test.
- `Z2?` reply shape is **not documented**. Given rule H ("The RESPONSE should be sent … by all the commands with which an EVENT exists") and the event table, the reply is presumably several lines (power, source, volume) in some order. The Home Assistant library treats `Z2` as a "multi response" query and just waits 0.3 s ([const.py](https://github.com/home-assistant-libs/denon-rs232/blob/main/src/denon_rs232/const.py)). Number and order of lines are unverified.
- `Z2SOURCE` is described as "MULTI ZONE-2 mode cancel". In later Denon documents `SOURCE` means "Zone 2 follows the main-zone source". Whether 5.4.0's "mode cancel" means "follow main" or "Zone 2 off" is not stated.
- Owner's-manual constraints (AVR-888 manual p.60 and p.33): "The volume can be increased up to the value set at menu "Manual Setup" – "Zone2 Setup" – "Volume Limit"", "The ZONE2 volume can be adjusted only when "ZONE2" is selected at menu "Manual Setup" – "Option Setup" – "Amp Assign"", Zone 2 "Power On Level … Last / – – – / –70dB ~ +18dB", and "Digital audio signals input from the COAXIAL or OPTICAL connectors cannot be played in multi-zone."

### Z2MU: Zone 2 mute (p.13, p.26)

`Z2MUON`, `Z2MUOFF` ("ZONE2 OUTPUT MUTE ON/OFF change"), `Z2MU?` ("Return Z2MU Status"). Event: `Z2MUON`, `Z2MUOFF`. Note that `Z2MU…` starts with `Z2`, so a parser must test for `Z2MU` (and `Z2CV`) before treating the rest of a `Z2` line as a source name.

### Z2CV: Zone 2 channel level (p.13, p.26)

`Z2CVFL UP/DOWN/**`, `Z2CVFR UP/DOWN/**` ("\*\*:38 to 62 by ASCII , 50=0dB"), `Z2CV?`. Event `Z2CVFL 50`, `Z2CVFR 50`. Ignore unless trimming L/R.

### Other prefixes that can arrive unsolicited

From the event tables: `CV` (channel volume, 38–62, 50 = 0 dB; `00` = OFF for SW in DIRECT), `SR` (REC select), `SD`, `DC`, `SV`, `MS`, `VS` (aspect/scaler), `PS` (tone, Cinema EQ, room EQ, bass/treble `PSBAS **`/`PSTRE **`, `PSDCO`, `PSLFE`, `PSDELAY`, `PSNIGHT`, `PSRSTR`, …), `TF`/`TP`/`TM` (tuner, XM), `IPA`/`IPE` (iPod on-screen lines, up to 96 bytes), `SY` (remote/panel lock). A real AVR-2308 has also been seen to send `PSFRONT A`, which is **not** in the 5.4.0 tables (log in [home-assistant/core#172692](https://github.com/home-assistant/core/issues/172692)). So the event set in the document is incomplete.

### SY: remote and panel lock (p.18, p.35)

`SYREMOTE LOCK ON/OFF`, `SYPANEL LOCK ON` ("PANEL BUTTON(Except MASTER VOL.)CONTROL LOCK ON"), `SYPANEL+V LOCK ON` ("PANEL BUTTON & MASTER VOL. CONTROL LOCK ON"), `SYPANEL LOCK OFF`. Not needed, but note the driver could lock the front knob if it ever wanted to be the only source of truth.

## 6. Typos and internal inconsistencies in the document

Useful for knowing how literally to read it:
- `MSDTS SUROUND` (command table) vs `MSDTS SURROUND` (event table).
- `PSLEE UP` for `PSLFE UP`; `OSCEI ?` for `PSCEI ?`.
- `SRAUXIPOD` in the SR event examples.
- PS MODE event examples omit the `PS` prefix (`MODE:PL2X C`).
- "PV COMMAND" footnote under a PS table (p.12) with no PV commands listed.
- MV command row says "00 to 99", event row says "98 = +18dB(MAX)" and "99 = ---(MIN)".
