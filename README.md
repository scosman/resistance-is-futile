# Claude and I rewired a 20 year old amp, and made the best AirPlay amp available

I just had a ton of fun building a custom multi-zone, 945 W smart amp… from a 20 year old receiver in my basement that was never designed to connect to anything.

> [!NOTE]
> **This isn't maintained.** I'm sharing it because it's a good source of information, but it's hardcoded to my home: my amp, my speakers, my network and my server. Use it as a starting point, not a library to extend.

---

## Step 1: Turn my amp into the more expensive model… with a 2 mm wire

I have a Denon AVR-888, a basic receiver from 2007. No serial port, no Wi-Fi, no smart controls. The same year Denon sold the AVR-2308CI, a nearly identical model that added a serial port for fancy home automation, for more money. My cheap 22 year old self went for the discount model, obviously.

Claude dug in, and sure enough, it's on page 198 of the service manual: both models run the same CPU with the same firmware. **One resistor tells the CPU which model it is.** On the 888, that resistor turns the serial port off.

After some high-stress soldering of a 2 mm wire across a tiny resistor, my amp thinks it's the higher end model. All of the 2308CI features are unlocked.

<a href="https://scosman.net/images/rewired_amp/r118_bridge.jpg"><img src="https://scosman.net/images/rewired_amp/r118_bridge.jpg" alt="The bridged R118 resistor on the real board, next to the CPU" width="400"></a>

*I had to solder across this tiny resistor: less than 1 mm from its neighbour, and right next to the CPU.*

<a href="https://scosman.net/images/rewired_amp/r116_r118_strap_map.png"><img src="https://scosman.net/images/rewired_amp/r116_r118_strap_map.png" alt="Claude's map of the same spot, from the service manual" width="400"></a>

*Claude's map of the same spot, from the service manual.*

## Step 2: Add the missing data port

The CPU can now talk serial, but there's still no port on the back. The 888 skips the serial chip and the DB-9 connector.

I don't really want a serial port anyway. I want USB. So I had Claude trace where the 2308CI's serial port connects, back to the CPU pins. I had to help out here: my eyes are still better than Claude's, for now. It took several rounds of higher resolution scans of the board drawings, and tracing wire jumpers on the other side of the board.

In the process we found an empty 10-pin JST header wired to the same CPU pins. Jackpot: an easy place to connect, no soldering to CPU pins.

<a href="https://scosman.net/images/rewired_amp/cpu_pins_31_32_trace.png"><img src="https://scosman.net/images/rewired_amp/cpu_pins_31_32_trace.png" alt="CPU pins 31 (TX, red) and 32 (RX, blue), traced through the jumpers and resistors to the empty header" width="400"></a>

*CPU pins 31 (TX, red) and 32 (RX, blue), traced through the jumpers and resistors to the empty header.*

Claude picked a parts list from Amazon: a USB cable with an FT232RL serial-to-USB chip, and a pack of JST connectors. They showed up the next day.

<a href="https://scosman.net/images/rewired_amp/wiring.jpg"><img src="https://scosman.net/images/rewired_amp/wiring.jpg" alt="The USB serial harness, spliced and wired into the amp" width="400"></a>

*Wiring the harness. Yes, on the first pass I connected the USB cable's red wire (5 V) where its orange wire (TX) should go. Luckily nothing fried.*

Three wires (ground, TX, RX), I turn the volume knob, and the amp starts talking.

## Step 3: Build the software stack, and add more hardware

Would I write 20k lines of code to make my home stereo slightly more usable? No. Will I make Claude do it? Absolutely. And with ridiculous overkill.

- **AirPlay 2** via shairport-sync, through a USB DAC. When music starts, the amp turns on and switches to the right input. When I'm done, it goes to standby. I can play from Siri, my Mac or my iPhone.
- **Real volume control.** The AirPlay volume sets the amp's own volume over serial, to the half dB. The iPhone's volume buttons control the stereo instantly.
- **A smart plug that watches the turntable.** When the turntable powers on, a smart plug detects the power draw, then the amp turns on and switches to Phono. Turn it off and it goes back to AirPlay.
- **Matter volume buttons** next to my favourite chairs.
- **Coming soon:** a way to play Apple Music's lossless and hi-res audio, for better than CD quality.

Claude wrote a mock amp for offline testing, and a test plan that involved me standing at the amp for 15 minutes confirming it did what the logs said. Then it deployed everything to my home server, in its own container on Proxmox.

I got impatient and had Claude build a whole first version on an IR blaster while we waited for the parts. It worked, but slowly (about 1 dB per second). Serial made it instant.

Voila: a 945 W, multi-room, multi-zone, hi-fi AirPlay receiver. Volume changes land in about 40 ms. I can tune and upgrade it any time. Total cost: $25.

| Amp power | Volume response | Total cost |
| :---: | :---: | :---: |
| **945 W** | **~40 ms** | **$25** |

## It's better than anything on the market

My first instinct was to buy, not build. I demoed some amps. Nothing was great.

Every option means getting your software from a company that isn't known for software quality, and rarely ships updates. A new Denon doesn't make Zone 2 its own AirPlay target. On a Yamaha, the iPhone volume buttons don't work in Zone 2. Three Sonos Amps would have cost over $3,000 and their software quality is slipping.

I trust the open source community to keep AirPlay on Linux working much more than I trust an OTA update from Yamaha, Marantz or Denon.

## I used AI, and I learned an insane amount

A common refrain is that AI makes folks dumber. That may be true if you farm out all your thinking and never try anything new. But on this project I learned a ton:

- Reading circuit diagrams, and tracing jumper wires on two-sided boards
- Multimeter usage: I was an amateur before, now I'm an avid amateur
- Reading pinout tables and diagrams
- Serial programming: I hadn't touched it since university
- The risks of working on mains powered hardware, and how to stay safe
- How to solder teeny tiny things
- Passing USB devices into Linux LXC containers
- Some MQTT and Home Assistant lessons
- Tuning an AV receiver's sound settings for music

I simply couldn't have done this without AI, from both a time and a knowledge point of view. With AI, it was an afternoon project (once the wires showed up).

**Use AI for something ridiculous. It's fun.**

---

## The code

- **[OVERVIEW.md](OVERVIEW.md)**: the project map. Current design, what's legacy, and where everything lives.
- **[software/README.md](software/README.md)**: the `stereo` service (Python): AirPlay receivers, the Denon serial driver, Home Assistant integration, install and bring-up.
- **[PLAN.md](PLAN.md)** and **[docs/FINDINGS.md](docs/FINDINGS.md)**: the hardware mod (the R118 strap, the CX901 UART header, wiring) and the evidence behind it.
- **[software/specs/](software/specs/)**: the specs, research and phase plans Claude and I worked from.
- **Manuals**: the [AVR-2308CI/AVR-888 service manual](https://www.manualslib.com/manual/947822/Denon-Avr-2308ci.html) and the [AVR-888 owner's manual](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_apac_shared/default/dwcf23f0ee/downloads/archived/avr-888-owners-manual-global.pdf).