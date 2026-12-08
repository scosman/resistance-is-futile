# Standby, power-on and zone power on the AVR-2308CI / AVR-888 generation

Research date: 2026-11-30. The protocol document says very little here, so this file pulls together the protocol document, the owner's manuals, the service manual's CPU pin table and field reports. Each claim is labelled with where it comes from. Where I infer, I say so.

## 1. What the protocol document says

Only one rule (Ver. 5.4.0, p.4, [AVR-888 copy](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=4), [AVR-2308CI copy](https://downloads.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf)):

> "K) Four seconds later, please transmit the next COMMAND after transmitting a power on COMMAND（PWON）."

It does not say:
- whether the unit answers `PW?` (or anything) in standby;
- what it sends after `PWON` (just `PWON`, or a burst of state);
- whether `MV`, `SI`, `Z2…` are accepted in standby or with the zone off;
- how `PW`, `ZM` and `Z2` power relate.

## 2. The CPU pin table: the UART in standby (service manual)

Source: [service manual](https://www.manualslib.com/manual/947822/Denon-Avr-2308ci.html) (Ver. 4), pages 58–59, "M30879FLBFP (MC: IC105) Terminal Function". The table is not visible in poppler renders (missing Japanese font) but its text layer extracts cleanly with PyMuPDF. Columns: Pin, Pin Name, Symbol, I/O, Type, Det, Op (Int.), Op (Ext.), Res, Stby, Stop, Function. The manual defines "STBY : State of port when STANDBY mode. "O/L" = Output port and "L" / "I" = Input port" and "Stop : State of port when Stop mode."

Rows extracted (verbatim cells):

| Pin | Pin name | Symbol | I/O | Type | Op (Ext.) | Res | Stby | Stop | Function |
|---|---|---|---|---|---|---|---|---|---|
| 31 | P67/TXD1 | MO232CI | O | C | - | Z | **O/L** | O/L | RS232C SIGNAL OUTPUT |
| 32 | P66/RXD1 | MI232CO | I | - | Ed | Z | **I** | O/L | RS232C SIGNAL INPUT |
| 42 | P54 | M232CPOWER | O | C | Ed | Z | O/L | O/L | RS232C POWER control pin (STANDBY:H) |
| 39 | P57 | REDLED | O | C | - | Z | **O/H** | O/L | STBY LED RED CONTROL |
| 73 | P17/INT5 | REMOCOM | I | - | Ed | Z | I | I | Remote control signal input |
| 97 | P100/AN0 | SET_OPTION | I | - | - | Z | O/L | O/L | SET OPTION SELECT |

How I read it (inference, not stated in any document):
- The "Stby" column is the product's standby (red LED on): pin 39 REDLED is "O/H" in Stby and "O/L" in Stop. So "Stby" = red-light standby, not a CPU sleep mode.
- **In standby the RS-232 receive pin stays an input (`I`), but the transmit pin becomes a plain output held low (`O/L`).** So in standby the CPU can still hear bytes on RXD1 (which is how `PWON` can wake it), but it cannot send anything: no `PWSTANDBY` reply to `PW?`, no events.
- On CX901 (TTL, no level shifter), TX held low looks like a continuous **break** to the FTDI adapter: framing errors and/or `0x00` bytes when the unit goes into standby, and a low line for as long as it stays there. Through a HIN202 on the 2308CI the same thing would appear as a constant RS-232 "space". The driver should expect junk or NUL bytes around power transitions and must not treat a silent or low line as "unplugged".
- Pin 32 has an external pull-down ("Ed"). With nothing driving it (FTDI unplugged or unpowered), RXD1 sits low, which is also a break condition on the amp's side. Probably harmless, but it means the amp sees a broken line whenever the adapter is unpowered.
- Pin 42 M232CPOWER (the switch that powers the 2308CI's HIN202 through TR103/104, absent on the 888) says "(STANDBY:H)" in the Function column but "O/L" in the Stby column. The two contradict each other. It does not matter on the 888, which has no level shifter to power.
- Pin 97 SET_OPTION is an analog "SET OPTION SELECT" input. That is the most likely place for a model/destination strap. It is the obvious lead for the "firmware disables serial on the 888" risk noted in `stereo_v2/docs/FINDINGS.md`. The protocol document being published "for AVR-888" argues against that risk. Not researched further here (hardware lane).

## 3. The 2308CI owner's manual: a setup ritual before serial control

AVR-2308CI owner's manual, "RS-232C connector" ([Denon PDF](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf), p.19):

> "RS-232C connector This connector is used for an external controller. If you wish to control the AVR-2308CI from an external controller using the RS-232C connector, perform the operation below beforehand.
> q Turn on the AVR-2308CI's power.
> w Turn off the AVR-2308CI's power from the external controller.
> e Check that the AVR-2308CI is in the standby mode."

The same instruction appears in the AVR-2808 and AVR-988 manuals of the same year ([AVR-988 manual](https://assets.denon.com/documentmaster/us/avr-988-om-e_101.pdf), [AVR-2808 manual](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_northamerica_shared/default/dw2cdf4093/downloads/archived/avr-2808-owners-manual-global.pdf)).

Interpretation (mine): the firmware keeps a flag for "standby entered via the serial port", and only in that mode does it keep listening on the serial port for `PWON`. If you turn the unit off with the remote or front panel, serial wake may not work. The manual does not explain why. **Practical consequence: once the CX901 link works, do this ritual once (turn on, send `PWSTANDBY` over serial, confirm red standby light), then test `PWON` from standby.** Also test whether it still wakes after standby from the remote, and after mains loss.

The AVR-888 owner's manual has no RS-232 section (the 888 has no port).

## 4. Is there a setting that gates serial? "2Way Remote"

- AVR-2308CI Option Setup has "k 2Way Remote Make setting for 2-way remote control unit. [Selectable items] Used : Use 2-way remote control. Not Used : Do not use 2-way remote control. When using a 2-way remote control unit (RC-7000CI and RC-7001RCI, sold separately), set this to "Used"." ([2308CI manual](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf), p.32). The default is not stated in what I could extract.
- One generation later the AVR-989 manual is explicit that this is the same port: "k 232C Port … Serial Control : Set when using an external controller. 2Way Remote : Set when using a 2-way remote control unit. … In this case, you can not use the RS-232C connector as an external controller." ([AVR-989 manual](https://assets.denon.com/DocumentMaster/us/AVR-989-OM-E_000A.pdf)).
- **The AVR-888's Option Setup has no 2Way Remote item.** Its list is "1.Amp Assign 2.Vol.Control 3.Source Delete 4.On-Screen Display 5.Quick Select Name 6.Remote ID Setup 7.Display 8.Setup Lock" ([AVR-888 manual p.33](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=33), [p.35](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=35)). Trigger Out is missing too.

Inference: on the 2308CI, "2Way Remote = Used" probably switches the RS-232 port to the RF base's protocol, as the 989 says outright. On the 888 the item is hidden, so whatever the firmware default is applies and the user cannot change it. If the default were "Used", serial control would not work, and nothing in the menu could fix it. I found no source for the default. The listening test settles it.

Other settings that change what serial commands do (from the 888 manual): main and Zone 2 "Volume Limit" (OFF/–20/–10/0 dB), "Power On Level" (Last/---/fixed level), "Mute Level", "Setup Lock" (blocks menu, restorer, night mode, parameters, room EQ, channel level, audio delay; "SETUP LOCKED!"; whether it blocks serial `PS`/`CV` commands is not documented), and "Amp Assign" ("The ZONE2 volume can be adjusted only when "ZONE2" is selected"; the 888 ships with Amp Assign = ZONE2 per its manual: "By default, the AVR-888's "Amp Assign" setting is set to "ZONE2"", [manualsonline p.12](https://audio.manualsonline.com/manuals/mfg/denon/avr888.html?p=12)).

## 5. What it sends after PWON, and how long to wait

- Document: wait 4 s after `PWON` (rule K). Later documents cut this to 1 s ("K) 1 seconds later, please transmit the next COMMAND after transmitting a power on COMMAND（PWON）", AVR-3310CI Ver. 6.4.0, 2009, [Denon PDF](http://assets.denon.com/DocumentMaster/DE/417_AVR3310CI_AVR990_AVC3310_PROTOCOL_V640.pdf)). For this generation, use 4 s.
- Field log from a real **AVR-2308** (European twin of the 2308CI, same firmware family), user sending `Z2ON` from minicom with the unit in standby, posted in [home-assistant/core#172692](https://github.com/home-assistant/core/issues/172692) (2026-06-11):

  ```
  Z2ON
  PSFRONT A
  PWON
  MUOFF
  Z2MUOFF
  MUOFF
  MSVIRTUAL
  MSVIRTUAL
  MSVIRTUAL
  ```

  Wake-up is followed by an unsolicited burst. It includes a prefix that is not in the 5.4.0 tables (`PSFRONT A`), duplicate lines (`MUOFF` twice, `MSVIRTUAL` three times, consistent with rule G), and `PWON` arriving *after* the zone event. The same user reported that `Z2OFF` "has to be sent 2 times" from minicom but works first time with `echo -ne "Z2OFF\r"`. That points to the terminal program rather than the amp (perhaps minicom sending CR LF or a stray character first), but it is unresolved.
- Crestron's driver for this family (AVR-2308CI…4308CI, 888, 988): "It is necessary to pulse the initialize once to synchronize unit's settings with the controller. This initialization takes approximately 5 seconds." ([Crestron help PDF](https://applicationmarket.crestron.com/content/Help/Denon/denon_avr-xx08_help.pdf)). It also notes "To check vendor firmware, hold status and return buttons and cycle power" and lists "Main V. 01.57 Sub V. 00.73".
- The Home Assistant library waits `POWER_ON_DELAY = 3.0` s "a receiver needs after PW ON before it answers" ([const.py](https://github.com/home-assistant-libs/denon-rs232/blob/main/src/denon_rs232/const.py)). That is shorter than the document's 4 s.

## 6. Zone power scopes (PW vs ZM vs Z2)

- The document lists `PW` ("POWER ON/STANDBY"), `ZM` ("MAIN-ZONE ON/OFF") and `Z2ON/OFF` ("MULTI ZONE-2 ON/OFF") separately but never explains how they interact.
- AVR-888 owner's manual p.60: "When using ZONE2, it is possible to turn the power for the MAIN ZONE only on or off by pressing [MAIN ON] or [MAIN OFF]."
- Field evidence (AVR-2308 and AVR-2308CI owners, [home-assistant/core#172692](https://github.com/home-assistant/core/issues/172692), [home-assistant.io#45787](https://github.com/home-assistant/home-assistant.io/issues/45787)): `Z2ON` from standby wakes the chassis (`PWON` event, as above), but `ZMOFF` + `Z2OFF` did not reliably return the unit to standby. The library author's summary in [PR #173039](https://github.com/home-assistant/core/pull/173039): "a zone-off (ZMOFF/Z2OFF/Z3OFF) only sleeps that zone and leaves the chassis awake", fixed by sending `PWSTANDBY` after the last zone goes off. The reporter's log ends `Z2OFF`, `Z2OFF`, `PWSTANDBY`, but it does not show whether those lines were sent or received, so it neither confirms nor refutes this. Treat it as reported behaviour, not documented.
- A related claim for modern units ("If Zone 2 is active when PWSTANDBY is sent, the unit will remain physically on", [alsak0de doc](https://github.com/alsak0de/marantz-denon-mqtt/blob/main/docs/telnet/MARANTZ_DENON_TELNET_PROTOCOL.md)) is for 2016+ firmware and unverified here.

## 7. Does MV work with the zone off or in standby?

Not documented anywhere I could find. Evidence:
- Service-manual pin states mean the unit cannot *reply* in standby (TX held low), so even if it accepted `MV` there would be no confirming event.
- Owner's manual: Zone 2 mute "is canceled when the zone's power is turned off", and the Power On Level settings reset volume at zone power-on, so a volume set while the zone is off may be overridden at power-on.
- The Home Assistant library comment: "How much a receiver in standby answers differs per model, and every unanswered query costs a full COMMAND_TIMEOUT" ([receiver.py](https://github.com/home-assistant-libs/denon-rs232/blob/main/src/denon_rs232/receiver.py)).

Recommendation (inference): power the zone on first (`PWON`/`ZMON`/`Z2ON`), wait for its event, wait the 4 s, then re-query (`MV?`, `Z2?`) and only then set the volume. Treat "volume while off" as unsupported until the bench test says otherwise.

## 8. Bench tests these gaps call for

1. With the CX901 link up and the unit on, send `PW?`; expect `PWON<CR>` within 200 ms.
2. Send `PWSTANDBY`; watch for a `PWSTANDBY` event, then the break/NUL condition from TX going low.
3. In standby, send `PW?`; expect silence (per the pin table). Send `PWON`; time the gap until `PWON` and the burst; record the burst.
4. Repeat 3 after a remote-control standby and after unplugging mains (tests the owner's-manual ritual).
5. With Zone 2 off, send `Z250`, then `Z2ON`, then `Z2?`; record the lines and their order.
6. Set main `Volume Limit` to –20 dB and send `MV70` (–10 dB); see whether it is clamped, ignored or obeyed.
7. Mute, then send `MV60`; see whether `MUOFF` follows.
8. Turn the front knob one click; record the `MV` event spacing and whether it sends every 0.5 dB step or only the final value.
