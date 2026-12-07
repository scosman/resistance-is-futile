---
status: complete
---

# All speakers on the Denon

Today the outdoor speakers are on a separate vintage amp, and the AirPlay setup and smart plug for it are still pending. The Denon AVR-888 has 7 × 100 W amps, so it can power all three speaker pairs. Use it for all of them and drop the vintage amp.

Research: [`../../research/all-speakers-on-denon/summary.md`](../../research/all-speakers-on-denon/summary.md) (the layout works, no amp-channel conflicts; serial codes checked in the v5.4.0 protocol PDF). Backlog item: "All speakers on the Denon" in [`../../../BACKLOG.md`](../../../BACKLOG.md).

## Design (from the user)

- **JBLs:** stay on Front L/R, Speaker B.
- **Kitchen speakers:** move to Surround L/R. They play in **7CH STEREO** mode (with the SB amps on Zone 2 the amp runs it as 5CH STEREO).
- **Outdoor speakers:** wired to Zone 2 (the SB amps, Amp Assign = ZONE2).
- **Optical** out of the Sound Blaster to the Denon for the indoor audio (Zone 2 doesn't take digital signals; the Denon's DAC is good).
- The Sound Blaster **analog** out keeps going to CD, assigned to Zone 2 (outside). A new shairport-sync AirPlay receiver called **"Outdoor Speakers"**. When it plays, the service turns Zone 2 on; when it stops, off. All outdoor control is through AirPlay.
- **Kitchen trim:** the kitchen speakers (Surround L/R) play quieter than the JBLs, from the amp's per-mode channel levels.
- **The "Kitchen Speakers" switch keeps working:** it toggles the surround mode between 7CH STEREO (kitchen on) and STEREO (kitchen off).
- Speaker A/B and Amp Assign are set once at the amp; the service needs no serial command for them.
