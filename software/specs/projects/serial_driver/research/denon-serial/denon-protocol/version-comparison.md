# AVR-888 document vs AVR-2308CI document, and neighbouring versions

Research date: 2026-11-30.

## AVR-888 vs AVR-2308CI (both "Ver. 5.4.0")

I compared the two page by page: the AVR-888 copy on [ManualOwl](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1), 35 pages fetched individually, and Denon's [avr-2308ciserialprotocol_ver540.pdf](https://downloads.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf).

- Same version string ("Ver. 5.4.0"), same connector and framing text, same "Protocol specification", same "Others" A–K, same command and event tables, same typos (`DTS SUROUND`, `PSLEE UP`, `OSCEI ?`, `SRAUXIPOD`).
- Only difference found: "Application model : AVR-888" vs "Application model : AVR-2308CI".
- Both copies still annotate rows "at AVR-2308" and "Invalid at AVC-2308 for JAPAN". So this is one document for the whole 2308 family (AVR-2308CI, AVR-2308, AVC-2308, AVR-888), re-titled per model.
- The 888 copy keeps commands for hardware the 888 lacks in its menus (e.g. `IPA`/`IPE` iPod display lines, `VS` scaler settings; the 888 does have HDMI and an iPod dock input, so most still apply). The document does not mark any row as "not on AVR-888".

**Conclusion: the command set is the same.** Any difference in behaviour between an 888 and a 2308CI would come from firmware or hardware (no level shifter, no 2Way Remote menu item, a SET_OPTION strap), not from the protocol.

Caveat: I only compared the text layer. ManualOwl also hosts page images (`…/denon-avr-888-serial-protocol-d605042/N.png`). I did not compare them pixel by pixel.

## Neighbouring Denon documents (same template)

| Document | Version | Date | What differs from 5.4.0 (as far as checked) |
|---|---|---|---|
| [AVR-3805 RS-232](https://assets.denon.com/documentmaster/uk/139_avr-3805_rs232.pdf) | 4.0 | c. 2004 | Same framing and wording. Zones are `Z1` (zone 3 on legacy units). MV event range "00 to 98". Different input names (`VDP`, `DBS/SAT`, `VCR-1`…). No `?` request rows for several commands. |
| [AVR-4308CI](https://downloads.denon.com/documentmaster/us/avr-4308ciserialprotocol_ver510a.pdf) | 5.1.0_a | "5.1.0 06.Jul.'07 Original / 5.1.0_a 23.Jan.'08" | Adds Ethernet (port 23) and a "Network Setup > Other > Power Saving" setting: "OFF --- Use this setting when using the AVR-4308 connected in a network … ON --- … reducing the power consumption in the standby mode." Same rule K (4 s). |
| [AVR-3808CI](https://www.manualowl.com/m/Denon/AVR-3808CI/Manual/170227) | 5.2.0_a | "5.2.0 06.Jul.'07 Original / 5.2.0_a 23.Jan.'08 1.Added NSE,NSB,NSC for iRadio Control." | RS-232 + Ethernet. Inputs add `HDP`, `SAT`, `NET`. |
| [AVR-2808CI](https://downloads.denon.com/documentmaster/us/avr-2808ciserialprotocol_ver530.pdf) | 5.3.0 | none given | RS-232 only. Same rule K "Four seconds later". Inputs add `HDP`, `SAT`. Zone 2 adds `Z2CS` (stereo/mono), `Z2HPF`, `Z2PS BAS/TRE`. Zone 2 volume still "\*\*:10 to 99 … two ASCII characters". |
| **AVR-2308CI / AVR-888** | **5.4.0** | none given | This document. |
| [AVR-3310CI / AVR-990](http://assets.denon.com/DocumentMaster/DE/417_AVR3310CI_AVR990_AVC3310_PROTOCOL_V640.pdf) | 6.4.0 | 2009 | Rule K becomes "1 seconds later". MV adds "-80.5dB : MV995". Network Power Saving note. Inputs `HDP`, `TV`, `SAT/CBL`. |
| [AVR-1713/1613](https://assets.denon.com/documentmaster/uk/avr1713_avr1613_protocol_v860.pdf) | 8.6.0 | 2012 | MV "00 to 98 … 00=-0(--dB)(MIN)", i.e. `MV00` becomes "---" instead of `MV99`. Rule K "1 seconds". |
| [AVR-X1200W…X4200W](https://assets.denon.com/DocumentMaster/DE/Steuerungsprotokoll_IP_RS232C_AVR-X1200W_AVR-X2200W_AVR-X3200W_AVR-X4200W.pdf) | Ver.02 | "Last Update: Jun. 30. 2015" | First place I found **"Send the COMMAND in 50ms or more intervals."** and "The EVENT should be sent within 5 seconds after the state of the system (AVR) is changed." |

What this means for the 888 driver:
- **Command spacing.** Ver. 5.4.0 has no spacing rule. The often-quoted 50 ms comes from 2015-era documents. Using it (or more) costs nothing and is a sensible default, but it is not a documented requirement for this unit.
- **Power-on delay.** Use the 4 s from 5.4.0, not the 1 s of later documents.
- **Minimum volume.** `MV99` = "---" for this generation. Later firmware moved "---" to `MV00` and added `MV995` (-80.5 dB). Code tables copied from modern libraries can get this wrong.
- **`MVMAX`.** Not in any document of this generation. It appears in modern telnet behaviour (e.g. [alsak0de/marantz-denon-mqtt](https://github.com/alsak0de/marantz-denon-mqtt/blob/main/docs/telnet/MARANTZ_DENON_TELNET_PROTOCOL.md): "a Cinema 70s probe returned `MVMAX 695` … not the 98 stated in the 2012 Denon protocol PDF"). Parse and ignore if seen.
- **Input names.** `HDP`, `SAT`, `NET` belong to neighbouring models, not 5.4.0. The Home Assistant library's `AVR-2308CI / AVC-2308` profile includes `InputSource.HDP` ([models.py](https://github.com/home-assistant-libs/denon-rs232/blob/main/src/denon_rs232/models.py)), which the 5.4.0 tables do not list.

## The family the 888 belongs to

- The service manual covers "AVR-2308CI / AVR-888 / AVR-2308 / AVC-2308" (models JP, E3, E2, EK, E2A, E1C, EUT) in one book ([manualslib](https://www.manualslib.com/manual/947822/Denon-Avr-2308ci.html), and [eserviceinfo preview of Ver. 3](https://www.eserviceinfo.com/preview_html.php?fileid=231254&previewid=201492)).
- Crestron's driver "Denon AVR-2308CI+2808CI+3808CI+4308CI+5805CI+888+988 v1.0" claims the 888 and 988 among its supported models ([Crestron help PDF](https://applicationmarket.crestron.com/content/Help/Denon/denon_avr-xx08_help.pdf)). That is a claim of compatibility, not evidence that anyone tested an 888 (which has no port).
- Field reports for the **AVR-2308** (non-CI, European) running the same protocol over RS-232 with the Home Assistant library: power, volume, input and mute all work ([home-assistant/core#172692](https://github.com/home-assistant/core/issues/172692)).
