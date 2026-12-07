# Feasible Speaker Layouts on the Denon AVR-888

Analysis of which combinations of JBLs (Front B), kitchen (Surround L/R), and outdoor (Zone 2) are possible at the same time.

## The Proposed Layout — WORKS

| Speaker Pair | Terminal | Amp Channels | Notes |
|---|---|---|---|
| JBLs | Front B | Front L + Front R | Same amps as Front A (parallel) |
| Kitchen | Surround L/R | Surround L + Surround R | Dedicated surround amps |
| Outdoor | SURR BACK / AMP ASSIGN | Surround Back L + R (reassigned) | Amp Assign = ZONE2 |

**Amp Assign setting**: ZONE2 (default on AVR-2308CI)
**Main zone**: 5.1 channels (no surround back — which is fine for stereo music)
**Zone 2**: Independent stereo, different source from main
**Speaker selection**: Front B (via front panel SPEAKERS button)
**Amp channels in use**: 6 of 7 (center is optional)

This layout has **no conflicts**:
- Front B uses Front L/R amps (independent of Amp Assign)
- Surround L/R use their own dedicated amps (independent of Amp Assign)
- Zone 2 uses SB amps (via Amp Assign = ZONE2)

## Alternative Layout A — JBLs on Front A Instead of Front B

| Speaker Pair | Terminal | Amp Channels |
|---|---|---|
| JBLs | Front A | Front L + Front R |
| Kitchen | Surround L/R | Surround L + Surround R |
| Outdoor | SURR BACK / AMP ASSIGN | Surround Back L + R |

**Identical electrically** to the proposed layout. Front A and Front B use the same amp channels. The only difference is which set of binding posts the JBL wires connect to, and whether you select "Speaker A" or "Speaker B" on the front panel.

If nothing else is connected to Front A, using Front A is simpler (default selection, one fewer variable).

## Alternative Layout B — Zone 2 Pre-Out + Vintage Amp (Keep It)

| Speaker Pair | Terminal | Amp Channels |
|---|---|---|
| JBLs | Front A or B | Front L + Front R |
| Kitchen | Surround L/R | Surround L + Surround R |
| Outdoor | Zone 2 OUT (pre-out) → vintage amp | None (external amp) |

**Amp Assign setting**: 7.1ch (or any setting — Zone 2 pre-out is always available)
**Advantage**: Keeps full 7.1 capability in main zone (not needed for stereo music but available)
**Disadvantage**: Keeps the vintage amp and its smart plug in the system (the user wants to drop these)
**Volume note**: Zone 2 volume control via serial may require Amp Assign = ZONE2. If using the vintage amp's own volume control, this is not an issue. But if the service needs to control Zone 2 volume via serial commands, Amp Assign should be ZONE2.

## Alternative Layout C — Kitchen on Front A, JBLs on Front B, No Surround

| Speaker Pair | Terminal | Amp Channels |
|---|---|---|
| Kitchen | Front A | Front L + Front R |
| JBLs | Front B | Front L + Front R (parallel with A) |
| Outdoor | SURR BACK / AMP ASSIGN | Surround Back L + R |

**Problem**: Kitchen and JBLs share the same amp channels (parallel). Cannot control them independently. Both always play the same content at the same volume (minus small differences from speaker sensitivity). **Not recommended.**

Also requires 12–16 Ω speakers for A+B simultaneous operation.

## Layouts That Do NOT Work

### JBLs on Front B + Kitchen on Zone 2 + Outdoor on Surround Back
- Surround back speakers only work in surround modes with surround back content
- In 7CH STEREO, surround back channels play — but outdoor speakers would always play when the main zone plays
- No independent on/off control for outdoor; they would just be "more surround channels"
- **Not useful for the outdoor use case** (outdoor needs independent on/off and source)

### Anything requiring SB amps for two purposes simultaneously
- SB amps can only be assigned to ONE function: Zone 2, surround back, or bi-amp
- Cannot simultaneously drive Zone 2 AND surround back speakers
- Cannot simultaneously drive Zone 2 AND bi-amp front speakers

## Recommendation

The proposed layout (JBLs on Front B, kitchen on Surround L/R, outdoor on Zone 2 powered) is the cleanest solution that eliminates the vintage amp. The main zone is limited to 5.1, but that is immaterial for stereo music playback.

Whether JBLs should be on Front A or Front B is a minor wiring detail — electrically identical.
