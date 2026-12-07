# Kitchen Speakers switch: mapping to serial commands

Research date: 2026-12-06. This proposes how the Kitchen Speakers switch (HA / HomeKit) could work in the new design where kitchen speakers are on the surround L/R outputs instead of Zone 2.

## Context

Today the Kitchen Speakers switch works by toggling Zone 2 on/off:
- Kitchen ON: `Z2ON<CR>`, then set Z2 source and volume
- Kitchen OFF: `Z2OFF<CR>`

The code lives in `stereo_v2/software/src/stereo/control/controller.py` (`_kitchen_start`, `_kitchen_off`, `_kitchen_reset`). The switch controls whether Zone 2 participates in the current AirPlay or record-player session.

In the proposed new design, kitchen speakers move to the surround L/R amp outputs, and Zone 2 is freed for the outdoor speakers. The Kitchen Speakers switch must now control whether the surround channels play (7CH STEREO mode) or not (STEREO mode).

## Option A: mode switch (recommended)

### Kitchen ON

```
MS7CH STEREO<CR>
```

This sets the surround mode to 7CH STEREO, which outputs the stereo source to all speakers including surround L/R (the kitchen speakers). The amp responds with the old mode, the new mode, then CV events for all channels.

### Kitchen OFF

```
MSSTEREO<CR>
```

This sets the surround mode to STEREO, which outputs only to front L/R and subwoofer. The surround outputs go silent. The kitchen speakers receive no signal.

### Advantages

- **Clean silence**: STEREO mode genuinely does not route audio to surround outputs. No signal leaks to the kitchen speakers.
- **Instant**: One command per switch action. No need to adjust multiple channel levels.
- **Independent channel levels**: The user can set CVSL/CVSR lower in 7CH STEREO mode (stored per mode), so the kitchen speakers play quieter than the JBLs. This trim survives standby and is independent of the STEREO mode's levels.
- **No relay concern for the switch action itself**: The mode change may cause a brief click as the DSP reconfigures, but it does not toggle the full-mute relay.

### Risks and mitigations

1. **Audio gap during mode change**: There will be a brief (~0.5-1.5s, needs bench test) interruption as the DSP reconfigures. For a "kitchen speakers on/off" toggle this is acceptable (the user is explicitly choosing to change the audio setup). The main zone's front speakers also experience this gap.

2. **Mode stored per input (Personal Memory Plus)**: The amp stores surround mode per input. If the input changes (e.g. from CD to Phono for the record player), the amp recalls the last mode used on that input, which may differ from the Kitchen switch state. **Mitigation:** After any input change (`SI` event), the service must re-send the correct `MS` command to match the Kitchen switch state:
   ```
   # On SI change event:
   if kitchen_on:
       send("MS7CH STEREO\r")
   else:
       send("MSSTEREO\r")
   ```

3. **Mode change produces events (rules B, G)**: After sending `MS7CH STEREO`, the amp sends the old mode, then the new mode, then CV for all channels. The driver must:
   - Treat the **last** `MS` line as the current mode (rule G)
   - Parse and store the CV values (they represent the mode's channel levels)
   - Wait for the event burst to complete before sending the next command (~500ms)

4. **Quick Select buttons on the remote**: If the user pressed a Quick Select button that stores a different surround mode, the mode would change without the service knowing. The service must handle `MS` events from any source (remote, front panel, serial) and update the Kitchen switch state accordingly. If the amp reports `MSSTEREO` and the Kitchen switch says ON, either:
   - Re-send `MS7CH STEREO` to override the user (aggressive)
   - Update the switch state to OFF to match reality (passive, recommended)

5. **5CH vs 7CH**: If Amp Assign is set to something other than "7.1ch" (e.g. Zone 2 for the outdoor speakers), the amp may downgrade to 5CH STEREO. The event would be `MS5CH STEREO` instead of `MS7CH STEREO`. The service must accept both as "kitchen on" state.

## Option B: channel volume to minimum

### Kitchen ON

```
CVSL 50<CR>     (or the user's preferred level)
CVSR 50<CR>
```

### Kitchen OFF

```
CVSL 38<CR>     (-12dB, the minimum)
CVSR 38<CR>
```

### Advantages

- No mode change, so no DSP reconfiguration gap
- Surround channels continue to be "active" in the DSP at minimum level

### Disadvantages

- **Not silent**: -12dB is not silent. The kitchen speakers would still produce audible sound at any reasonable main volume. There is no way to set CV to OFF for surround channels (00=OFF is documented only for subwoofer in DIRECT mode).
- **Two commands**: Need to set both SL and SR
- **Stored per surround mode**: The CV levels would be tied to the current mode. If the mode changes, the CV levels change too.
- **Not clean enough for a "kitchen off" state**: The user would still hear some sound in the kitchen.

**Verdict: Option B is not suitable.** The minimum CV of -12dB is too loud for a "kitchen off" state.

## Option C: Zone 2 for indoor, mode switch for kitchen (hybrid)

If Zone 2 is NOT needed for outdoor speakers (e.g. the outdoor speakers use the external vintage amp as before), the existing Z2ON/Z2OFF approach could be kept. This is the simplest option but it means the outdoor-speakers-on-the-Denon plan is off.

**Not recommended if the goal is to drop the outdoor vintage amp.**

## Option D: Mute surround channels

There is no per-channel mute command in the Denon protocol. `MUON` mutes the entire main zone. `Z2MUON` mutes Zone 2. Neither is usable for muting only the surround channels.

**Not an option.**

## Recommended approach: Option A with safeguards

1. **On Kitchen ON**: Send `MS7CH STEREO<CR>`. Wait for the MS event confirming the new mode.
2. **On Kitchen OFF**: Send `MSSTEREO<CR>`. Wait for the MS event confirming the new mode.
3. **On SI change (input switched)**: Re-send the MS command matching the Kitchen switch state.
4. **On unsolicited MS event**: If the mode changed without the service initiating it, update the Kitchen switch state to match:
   - `MS7CH STEREO` or `MS5CH STEREO` → Kitchen ON
   - `MSSTEREO` → Kitchen OFF
   - Any other mode → Kitchen OFF (conservative)
5. **On power-on (PWON)**: Wait 4s (rule K), query `MS?`, update Kitchen switch state from the response.
6. **Channel level setup (one-time)**: After the first successful `MS7CH STEREO`, set `CVSL` and `CVSR` to the desired kitchen level (e.g. `CVSL 44<CR>` for -6dB). These values are stored in the amp's memory per surround mode and survive standby.

### Command sequence example (kitchen ON)

```
→ MS7CH STEREO\r
← MS<current_mode>          (rule G: old mode first)
← MS7CH STEREO              (new mode)
← CVFL 50                   (channel levels for 7CH STEREO)
← CVFR 50
← CVC 50
← CVSW 50
← CVSL 44                   (kitchen level, previously set)
← CVSR 44
← CVSBL 50                  (or absent if SB amps assigned elsewhere)
← CVSBR 50
```

### Command sequence example (kitchen OFF)

```
→ MSSTEREO\r
← MS7CH STEREO              (rule G: old mode first)
← MSSTEREO                  (new mode)
← CVFL 50                   (channel levels for STEREO)
← CVFR 50
← CVC 50                    (or absent in STEREO?)
← CVSW 50
← CVSL 50                   (rule C: inactive channels report 50)
← CVSR 50
← CVSBL 50
← CVSBR 50
```

## Open questions for bench testing

1. **Audio gap duration**: How long is the audio interruption when switching between STEREO and 7CH STEREO? Is it a brief click, a full second of silence, or something else?
2. **Relay click**: Does the mode change cause an audible relay click from the amp?
3. **CV behavior**: Does STEREO mode report all 8 channels in the CV burst, or only the active ones (FL/FR/SW)?
4. **5CH STEREO**: If Amp Assign is set to Zone 2 (SB amps go to Zone 2), does sending `MS7CH STEREO` result in `MS5CH STEREO`? Or is the command rejected?
5. **PSFRONT interaction**: Does the mode change affect the Front A/B selection? If JBLs are on Speaker B, does switching to STEREO disable Speaker B?
6. **Input-change race**: If the service sends `SICD` followed by `MS7CH STEREO`, and the amp recalls STEREO for CD (from Personal Memory Plus), does the MS command arrive in time, or does the user hear STEREO briefly before 7CH STEREO kicks in?

## Sources

- Protocol rules B, C, D, E, F, G: [AVR-888 v5.4.0 p.4](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=4)
- Personal Memory Plus: [AVR-788 manual](https://downloads.denon.com/documentmaster/us/avr-788-om-e_108.pdf), [AVR-888 manual TOC](https://www.manualslib.com/manual/38391/Denon-Avr-888.html)
- Channel levels per mode: [AVR-2803 manual](http://assets.denon.com/DocumentMaster/us/avr2803_ownersmanual.pdf), [AVR-3803 manual](https://assets.denon.com/documentmaster/us/avr3803_ownersmanual.pdf)
- Timing: [alsak0de telnet doc](https://github.com/alsak0de/marantz-denon-mqtt/blob/main/docs/telnet/MARANTZ_DENON_TELNET_PROTOCOL.md)
- Existing service code: `stereo_v2/software/src/stereo/control/controller.py`
