# Power Output and Impedance — Denon AVR-888 / AVR-2308CI

## Rated Power Output

All 7 amplifier channels are equal:

| Condition | Power |
|---|---|
| 8 Ω, 20 Hz–20 kHz, 0.08% THD | 100 W per channel |
| 6 Ω, 1 kHz, 0.7% THD | 135 W per channel |
| Dynamic power, 8 Ω (2ch) | 120 W per channel |
| Dynamic power, 4 Ω (2ch) | 170 W per channel |

**Important**: The 100W rating is specified per channel but NOT measured with all channels driven simultaneously. With all 7 channels driven into 8 Ω at rated THD, real-world output per channel will be lower due to power supply limitations.

Source: [ManualsLib AVR-2308CI Specifications page 73](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=73).

## Measured Power (Audioholics Review of AVR-2308CI)

| Condition | Measured Power |
|---|---|
| 1 channel driven, 8 Ω, 0.1% THD+N | ~150 W |
| 1 channel driven, 4 Ω, 0.1% THD+N | ~211 W |
| 2 channels driven, 8 Ω | ~130 W |
| 2 channels driven, 5 Ω | ~190 W |

Source: [Audioholics AVR-2308CI Review](https://www.audioholics.com/av-receiver-reviews/avr-2308ci) (could not access page directly; data from search snippet).

## Speaker Impedance

- **Standard**: 6 to 16 Ω
- **Front A+B simultaneously**: 12 to 16 Ω (because A and B are parallel, so two 12 Ω speakers = 6 Ω load)
- **Below 6 Ω**: Not supported. Manual warns that speakers with impedance lower than specified, used for extended periods at high volume, may activate the protection circuit.

## Protection Circuit

The receiver has a thermal/overcurrent protection circuit. When activated:
- Speaker output shuts off
- Power indicator flashes red
- Requires unplugging, checking connections, and allowing cooldown

**Common trigger causes:**
- Speaker impedance below 6 Ω
- Short circuits (bare wire touching rear panel, +/- wires touching)
- Poor ventilation leading to overheating
- Known design weakness: front channel output transistors (especially front left, closest to display) can overheat; Denon issued a service bulletin for bias transistor and resistor upgrades

Source: [ManualsLib AVR-2308CI Owner's Manual](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html), [Fixya reports](https://www.fixya.com/support/t24761519-power_wont_stay_denon_avr_2308ci).

## Power Budget for 6 Speakers

With the proposed layout (JBLs on Front B, kitchen on Surround L/R, outdoor on Zone 2):
- **6 amp channels in use**: Front L, Front R, Surround L, Surround R, Zone 2 L, Zone 2 R
- **1 amp channel idle**: Center (not needed for stereo music; or used if 7CH STEREO routes center)
- Sub uses pre-out only (no amp channel)

At typical listening levels (well below rated power), 6 channels should not stress the power supply. The receiver was designed for 7-channel simultaneous operation. The main risk factors:
1. Low-impedance speakers (keep all speakers at 6 Ω or above)
2. High sustained volume
3. Poor ventilation around the receiver

## Long Outdoor Speaker Runs

Long wire runs to outdoor speakers add resistance in series with the speaker, which:
- **Slightly reduces** effective power delivered to the speaker
- **Slightly raises** the impedance seen by the amplifier (beneficial for amp safety)
- **May cause** audible power loss on very long runs with thin wire

### Wire Gauge Recommendations

| Run Length | Minimum Gauge |
|---|---|
| Under 25 feet | 16 AWG |
| 25–50 feet | 14 AWG |
| 50–75 feet | 12 AWG |
| Over 75 feet | 10 AWG |

Denon's general recommendation: 12–18 AWG for all applications. For outdoor runs, **12 AWG** provides the best margin.

Conservative reference (Revel): total wire resistance should be < 0.07 Ω, which works out to < 22 feet for 12 AWG, < 34 feet for 10 AWG. This is very conservative — most listeners will not notice losses at typical distances with 12 or 14 AWG.

Source: [Denon Support](https://support-eu.denon.com/app/answers/detail/a_id/20453/~/recommended-gauge-for-speaker-wire), [AVS Forum wire gauge discussion](https://www.avsforum.com/threads/12-awg-or-14-awg-speaker-cable-for-denon.1886505/).
