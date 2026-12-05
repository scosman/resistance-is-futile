# Denon protocol (AVR-888 / AVR-2308CI, Ver. 5.4.0)

(Saved by the manager from the subtopic agent's report; the harness blocked the agent's own write of this file.)

## Bottom Line

Denon's "DENON AVR control protocol Ver. 5.4.0" exists in an AVR-888 edition (ManualOwl) and an AVR-2308CI edition (Denon's own PDF). The two have the same text apart from the model name on page 1, so the command set is the same.

Framing is 9600 8N1 ASCII: a 2-character command, up to 25 parameter characters, and a lone CR (0x0D). Maximum message length is 135 bytes. Requests (`XX?`) "should" be answered within 200 ms, and the amp sends EVENTs on its own when the knob or remote changes something. Those events look exactly like replies.

This generation has no command-spacing rule; the 50 ms rule comes from 2015-era documents. It also has no `MVMAX`. Document rule K says to wait four seconds after `PWON` before the next command.

Main volume is `MV` + (dB + 80): two digits on whole dB, three with a trailing `5` on half dB (e.g. `MV455` = -34.5 dB). Range is -80.0 to +18.0, with `MV99` = "---". Zone 2 is `Z2` + two digits only: whole dB, `10` = -70 dB to `98` = +18 dB, `99` = "---".

The document says nothing about standby. The service manual's CPU pin table shows that in standby the UART receive pin stays an input but the transmit pin is driven low. So the amp should hear `PWON` in standby but cannot reply until it wakes. On the CX901 TTL link, expect a break or NUL bytes when it goes to standby.

## Key Findings

- **888 doc = 2308CI doc.** Identical Ver. 5.4.0 text, tables and typos. Only "Application model" differs, and the 888 copy still says "at AVR-2308" throughout. [ManualOwl AVR-888](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1), [Denon AVR-2308CI PDF](https://downloads.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf). Details: [version-comparison.md](./version-comparison.md).
- **Framing.** "Communication speed : 9600bps Character length : 8 bits Parity control : None … Stop bit : 1 bit Communication procedure : Non procedural Communication data length : 135 bytes (maximum)"; "COMMAND + PARAMETER + CR (0x0D)", "PARAMETER : ASCII CODE ( up to 25 characters)". Characters are 0x20–0x7F, and CR is "used only as a pause sign". No LF.
- **Three message types.** COMMAND: controller to AVR. EVENT: "sent, when a system is operated directly and a state changes", same form as COMMAND. RESPONSE: the answer to `COMMAND+?+CR`, which "should be sent within 200ms" and has the same form as an EVENT. A driver must update state from every line and cannot tell replies from events by their form.
- **No spacing or echo rules.** No "50ms" rule (first seen in the 2015 X-series document); nothing on whether a set command is echoed. "COMMAND is receivable also during transmission of EVENT" contradicts "A half duplex".
- **Power.** `PWON`, `PWSTANDBY`, `PW?` → `PWON`/`PWSTANDBY`. "K) Four seconds later, please transmit the next COMMAND after transmitting a power on COMMAND（PWON）." Later documents say 1 s.
- **Main zone.** `ZMON`, `ZMOFF`, `ZM?` → `ZMON`/`ZMOFF`. Interaction with `PW` undocumented. Field reports say a zone-off leaves the chassis on, so send `PWSTANDBY` to actually power down ([HA PR #173039](https://github.com/home-assistant/core/pull/173039)).
- **Master volume.** `MVUP`, `MVDOWN`, `MV**`, `MV?`. Rule J: "+0.5dB : MV805 0dB : MV80 -0.5dB : MV795 … -79.5dB : MV005 -80.0dB : MV00 --- : MV99". Event table: "98 = +18dB(MAX) 80 = 0dB 00 = -80dB 99 = ---(MIN)". UP/DOWN step size not stated. No `MVMAX` anywhere.
- **Mute.** `MUON`, `MUOFF`, `MU?`; Zone 2: `Z2MUON`, `Z2MUOFF`, `Z2MU?`.
- **Inputs for this model.** `SI` + `PHONO`, `CD`, `TUNER`, `DVD`, `TV/CBL`, `VCR`, `DVR`, `V.AUX`, `XM` (North America only), `IPOD`, `AUX`. `SI?` → `SI<name>`. The panel's "DVD/HDP" has no `HDP` code (that belongs to 2808CI/3808CI). Changing input can trigger `MS` and `CV` event bursts (rules B–G), with the old surround mode sent before the new one (rule G).
- **Zone 2.** `Z2<SI name>` selects the source, `Z2SOURCE` = "MULTI ZONE-2 mode cancel", `Z2UP`/`Z2DOWN`, `Z2**` "10 to 99 … 80=0dB, 99=---(MIN)", `Z2ON`/`Z2OFF`, `Z2?`. "Z2 COMMAND : "\*" parameter uses two ASCII characters": whole dB only, -70 to +18 dB (matches the 888 manual's Zone 2 range "– – – –70dB ~ +18dB", [manual p.60](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=60)). The `Z2?` reply shape is undocumented. Zone 2 volume works only with Amp Assign = ZONE2 (the 888 default).
- **Standby, from the service manual pin table** (local manual pp.58–59): pin 31 "P67/TXD1 … Stby O/L … RS232C SIGNAL OUTPUT"; pin 32 "P66/RXD1 … Ed … Stby I … RS232C SIGNAL INPUT"; pin 39 REDLED "Stby O/H" (confirms the Stby column is the red-LED standby); pin 97 "P100/AN0 SET_OPTION … SET OPTION SELECT", a likely model strap. Inference: the amp can receive but not transmit in standby. See [standby-and-power.md](./standby-and-power.md).
- **Setup ritual and gating setting.** The 2308CI owner's manual: "If you wish to control the AVR-2308CI from an external controller using the RS-232C connector, perform the operation below beforehand. q Turn on the AVR-2308CI's power. w Turn off the AVR-2308CI's power from the external controller. e Check that the AVR-2308CI is in the standby mode." ([PDF](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf)). The 2308CI has an Option Setup "2Way Remote Used/Not Used" item (on the AVR-989 the equivalent setting takes the port away from serial control). **The 888's menu has no 2Way Remote item** ([888 manual p.33](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=33)), so its unknown firmware default applies.
- **What it sends after a wake.** A real AVR-2308 woken by `Z2ON` sent `Z2ON, PSFRONT A, PWON, MUOFF, Z2MUOFF, MUOFF, MSVIRTUAL ×3`, including a prefix not in the tables ([core#172692](https://github.com/home-assistant/core/issues/172692)). Crestron says this family needs "approximately 5 seconds" to sync after initialise.

## Details

- [protocol-document.md](./protocol-document.md): the 5.4.0 document quoted section by section: framing, message types, all "Others" rules A–K verbatim, then PW, ZM, MV, MU, SI, SV, SD/DC, MS, Z2, Z2MU, Z2CV and SY with their event forms, plus the document's typos. Read this when writing the parser and command encoder.
- [standby-and-power.md](./standby-and-power.md): standby and power from the pin table, the owner's manuals, the 2Way Remote setting, the post-wake burst, zone power scopes, whether MV works with the zone off, and a bench-test list. Read this when designing power handling and reconnect logic.
- [version-comparison.md](./version-comparison.md): 888 vs 2308CI, and how 5.4.0 differs from neighbouring documents (3805 v4.0, 4308CI 5.1.0_a, 3808CI 5.2.0_a, 2808CI 5.3.0, 3310CI 6.4.0, 1713 8.6.0, X-series 2015). Read before borrowing tables from modern libraries.
- [ambiguities.md](./ambiguities.md): 24 ambiguities and gaps, each with a safe handling rule.

## Open Questions / Gaps

- **Serial in standby, and wake.** No document says. The pin table says RX stays live and TX is held low. The 2308CI manual implies the wake path depends on standby having been entered from the serial port. Bench test.
- **2Way Remote default on the 888** (hidden menu item), and whether the SET_OPTION strap disables serial on the 888. The listening test settles both.
- **Undocumented reply behaviour:** the `Z2?` reply shape, whether set commands are echoed, the `MVUP` step size, event latency, and whether knob turns send each step.
- **Whether `MV`/`Z2**` is accepted with the zone off or in standby:** undocumented. Treat as unsupported.
- **Volume Limit and mute interaction** with serial sets: undocumented.
- **`MVMAX`:** in no 2007–2009 document found; absence on this firmware inferred, not observed.
- **Access:** manualowl.com and downloads.denon.com were blocked (403) by the sandbox proxy; all document text came through Tavily/Exa (text layer only, page images not compared).
- **Pin-table reading:** treating the Stby column as product standby is an inference from the REDLED row. M232CPOWER's "(STANDBY:H)" text contradicts its own "O/L" Stby cell.

## Sources

- [DENON AVR control protocol Ver. 5.4.0, AVR-888 (ManualOwl, 35 pages)](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1): primary source; undated (c. 2007).
- [DENON AVR control protocol Ver. 5.4.0, AVR-2308CI (Denon PDF)](https://downloads.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf).
- [AVR-2308CI owner's manual](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf): RS-232 setup ritual, 2Way Remote, Volume Limit, Power On Level.
- [AVR-888 owner's manual (ManualsLib)](https://www.manualslib.com/manual/38391/Denon-Avr-888.html): menus (no 2Way Remote), input names, Zone 2 range; 2007.
- Service manual AVR-2308CI/888/2308/AVC-2308 Ver. 4 (local `stereo_v2/docs/reference/denon_avr-2308_2308ci_888_ver-4_service_manual.pdf`, pp.58–59): IC105 pin states in standby.
- [AVR-989 owner's manual](https://assets.denon.com/DocumentMaster/us/AVR-989-OM-E_000A.pdf): the "232C Port" setting; 2009.
- Neighbouring documents: [AVR-2808CI 5.3.0](https://downloads.denon.com/documentmaster/us/avr-2808ciserialprotocol_ver530.pdf), [AVR-4308CI 5.1.0_a](https://downloads.denon.com/documentmaster/us/avr-4308ciserialprotocol_ver510a.pdf), [AVR-3808CI 5.2.0_a](https://www.manualowl.com/m/Denon/AVR-3808CI/Manual/170227), [AVR-3310CI 6.4.0](http://assets.denon.com/DocumentMaster/DE/417_AVR3310CI_AVR990_AVC3310_PROTOCOL_V640.pdf), [AVR-1713 8.6.0](https://assets.denon.com/documentmaster/uk/avr1713_avr1613_protocol_v860.pdf), [AVR-X1200W–X4200W Ver.02 (2015)](https://assets.denon.com/DocumentMaster/DE/Steuerungsprotokoll_IP_RS232C_AVR-X1200W_AVR-X2200W_AVR-X3200W_AVR-X4200W.pdf).
- [home-assistant/core#172692](https://github.com/home-assistant/core/issues/172692), [home-assistant.io#45787](https://github.com/home-assistant/home-assistant.io/issues/45787), [core PR #173039](https://github.com/home-assistant/core/pull/173039): AVR-2308/2308CI field behaviour over RS-232 (zone power, post-wake burst); June 2026.
- [Crestron Denon xx08 module help](https://applicationmarket.crestron.com/content/Help/Denon/denon_avr-xx08_help.pdf): family compatibility incl. the 888; 5 s sync.
- [home-assistant-libs/denon-rs232](https://github.com/home-assistant-libs/denon-rs232) (commit ee58668): timing constants and `Z2?` as multi-response only.
