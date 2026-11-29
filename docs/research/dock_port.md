# DOCK CONTROL port on the AVR-888 (research 2026-11-28)

Bottom line: not viable for exact volume, power or Zone 2 control or state feedback (~85–90% confidence). The AVR is the master and drives the iPod dock; no documented receiver-control path.

## From the service manual (p.58 CPU pin table)
- Pin 35 P63/TXD0 "MOIPI" (main out → iPod in); pin 36 P62/RXD0 "MIIPO" (main in ← iPod out), "iPod control pin"; pin 37 P61/CLK0 "iPod control pin".
- Pin 60: "MINI JACK connected detection pin for DOCK connection".
- Dock circuit on the REMOTE/IPOD UNIT board (1U-3843-9 on the AVR-888).
- This is UART0; the RS-232 control protocol is on UART1 (pins 31/32 → CX901).

## Research findings
- Connector: 3.5 mm stereo mini jack; ASD-1R "CONTROL terminal (stereo mini plug)". https://assets.denon.com/documentmaster/us/asd-1r-om-e.pdf ; Audioholics calls it "a proprietary connection" via the 1/8" control port. https://www.audioholics.com/trade-shows/2006-consumer-electronics-show-ces/denon-intros-external-ipod-dock
- One-way control: Denon's dock/AVR compatibility chart lists only metadata display and browse mode; "Remote mode" N/A for every pair. https://www.manualowl.com/m/Denon/ASD-3N/Manual/169796
- ASD-51N: operated from an amplifier with a DOCK CONTROL jack; once connected the dock no longer accepts remote commands; non-compatible equipment causes malfunction. https://www.manualsdir.com/manuals/77200/denon-asd-51n.html?page=13
- Same jack across dock generations (ASD-1R, 3N, 3W, 11R, 51N). AVR-888 manual describes only iPod browse/play. https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=49
- No Denon document mentions RS-232C, power linkage or receiver commands over the dock link. No public pinout, baud rate or reverse engineering found. ASD-1R service manual (image-only): https://elektrotanya.com/denon_asd-1r.pdf/download.html

## Inference
Likely TRS carrying UART0 TX/RX + ground, 5V or 3.3V CMOS, unknown baud; proprietary AVR→dock protocol. An ESP32 emulating a dock might reveal indirect state (AVR powered/polling, iPod input selected) but not volume or Zone 2 control.
