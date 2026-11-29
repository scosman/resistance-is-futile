# Prior art: serial control on a non-CI Denon

Research date: 2026-11-28 (web search by a research agent). Bottom line: no published account found of anyone adding serial control to an AVR-888 or any other non-CI 2007–08 Denon (by fitting the HIN202 or via CX901). This appears to be a first. Prior art de-risks it.

## Q1. Adding RS-232 to a model without the port

- None found for AVR-888, 2308 (non-CI), 1908, 788, 688, 988, 1907 (HA community, AVS, Audioholics, diyAudio, Hackaday, GitHub, German KNX forums). Confidence: medium-high (absence of evidence).
- Closest prior art: kfigiela's DRA-F109 work, 5V TTL serial at 115.2 kbps via the 3.5 mm "Remote Connector", with a binary-framed protocol wrapping Denon ASCII commands. Warning from that work: malformed short packets could hang the unit until power-cycled.
  - https://kfigiela.github.io/2014/06/15/denon-remote-connector
  - https://kfigiela.github.io/2015/10/12/complete-guide-to-denon-dra-f109-control-protocol
- Hackaday: an AVR-2308 controlled by ESP8266 via the rear IR-in jack (IR codes, not serial). https://hackaday.com/2020/03/06/esp8266-adds-web-control-to-old-home-theater
- Other serial projects use a factory DB-9: https://hackaday.io/project/1496-in-wall-zone2-controls , https://community.home-assistant.io/t/older-denon-avr-with-rs232/211985

## Q2. CX901 / service headers / firmware

- No public mention of CX901.
- AVR-1908/788 (no RS-232) service manual lists jig 00DSPK-581 "Writing Unit": "RS232C to internal connector conversion adapter with 8P cable kit", i.e. Denon flashes non-RS232 models through an internal logic-level UART header. Same jig in the AVR-2310 manual. 888 pin count unconfirmed (CX901 is 10-pin; the jig cable is 8P).
  - https://manualmachine.com/denon/avr1908/5057619-service-manual
  - https://www.manualslib.com/manual/968601/Denon-Avr-2310.html?page=19
- Firmware flashing runs at 115,200 bps; 2307-era tool has a recovery mode (SPEAKER A + ZONE2 at power-on). https://masterelectronicsrepair.blogspot.com/2019/03/denon-av-receiver-firmware-update-denon.html
- Protocol v5.4.0 is filed under AVR-888; Crestron's xx08 module lists AVR-888/988 as supported.
  - https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1
  - https://applicationmarket.crestron.com/content/Help/Denon/denon_avr-xx08_help.pdf
- Not found: any report that an 888 answers on the TTL pins without the HIN202 fitted.

## Q3. Home Assistant

- Core `denon_rs232` integration (HA 2026.5): Bronze quality, ~22 installs, separate Zone 2/Zone 3 entities, ESPHome serial proxy support. https://www.home-assistant.io/integrations/denon_rs232/
- Library `denon-rs232==4.3.1` (code inspected): explicit "AVR-2308CI / AVC-2308" model (use it for the 888), 9600 baud, 2.0 s command timeout, 3.0 s wait after PW ON before re-querying, 0.3 s between multi-response queries; in standby stops at the first unanswered query. Master volume absolute: MV = dB + 80, "xx5" for half-steps, "99" = -80 dB/min. Zone 2 via `Z2` with optional half-step. https://pypi.org/project/denon-rs232/
- Older custom components: bluepixel00/HomeAssistant_Denon_RS232 (no zones), doucga/denon232 (per-zone power/volume, FTDI). Use `/dev/serial/by-id/` paths.
- Crestron notes the xx08 family needs ~5 s to sync state after initialisation.

## Q5. Zone 2 cannot play digital sources (confirmed)

AVR-888 owner's manual, multi-zone section: digital audio from the COAXIAL or OPTICAL inputs cannot be played in multi-zone. The Zone 2 source also goes to REC OUT. Same wording in the 2308/2308CI manuals. A Zone 2 AirPlay feed must use an analog input.
- https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=60
- https://www.manualsdir.com/manuals/75845/denon-avr-2308ci.html?page=60
