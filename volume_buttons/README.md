# Volume buttons

Physical two-button remotes (up / down) that control the stereo through Home Assistant (HA). There are 5 of these remotes. One HA blueprint does the work; each remote is one automation made from it.

| Action | Result | Status |
| --- | --- | --- |
| Press "up" | Volume slider up 1/16 (6.25 %) | Done: `volume_button_blueprint.yaml` |
| Press "down" | Volume slider down 1/16 | Done: `volume_button_blueprint.yaml` |
| Hold "up" or "down" | Play/pause AirPlay | Planned (needs stereo service code, see below) |

## Files

| File | What |
| --- | --- |
| `volume_button_blueprint.yaml` | HA automation blueprint: up / down steps the volume slider |

The live copy of the blueprint is in HA. Keep the file here in sync with it.

## How the volume step works

- The blueprint changes the stereo service's volume slider (`number.stereo_volume`, device "Stereo", entity "Volume"). This slider sets the main zone's level. Zone 2 follows at its fixed offset.
- The slider has a fixed grid of 16 steps: 0, 6.25, 12.5 … 100 %. A press goes to the next grid step. If the level is between two steps (because it was set from the iPhone or the slider), the press goes to the next grid step in the direction of the press. Thus a press is never larger than one step.
- At 0 % or 100 %, a press does nothing.
- Presses: Matter remotes send "Pressed once", "Pressed twice" … (`multi_press_1`, `multi_press_2` …). The blueprint makes N steps for `multi_press_N`, so quick presses that the remote groups into one event all count. The remote sends the event after its multi-press time, so there is a short delay after each press.
- Other events (hold, release, `multi_press_ongoing`) do nothing.
- Events from separate presses run in sequence. Each one waits (max. 2 s) for the new level to come back from the service before the next one starts.
- If the stereo service is down, the slider is "unavailable" and a press does nothing.
- An iPhone volume change moves the HA slider, but a slider change does not move the iPhone volume. This is a limit of the service (the slider sets the amp level directly), not of the blueprint.

## Install the blueprint (one time)

Paths are for HA 2026.12. The repo is private, so HA's "Import blueprint" (it needs a public URL) does not work.

1. In HA, go to Settings → Apps → Install app → **File editor** → Install → Start → Open web UI.
2. In `blueprints/automation/`, make a folder `stereo`. In it, make a file `volume_button_blueprint.yaml`. Paste the content of `volume_button_blueprint.yaml` and save. (`pbcopy` does not work from the Claude Code sandbox: use `/copy` on a code block.)
3. Make sure that the `blueprint:` line is at the left edge. If HA shows "required key not provided at 'blueprint'", the file is empty or the paste is not complete.
4. Make sure that "Stereo volume button" shows in Settings → Automations & scenes → Blueprints. If it does not, restart HA (Settings → ⋮ → Restart Home Assistant).

To update it later: replace the file content and save. All automations made from the blueprint use the new version (restart HA if they do not).

## Add a remote

1. Go to Settings → Automations & scenes → Blueprints → "Stereo volume button" → Create automation.
2. Set:
   - **Up button:** the "up" event entity.
   - **Down button:** the "down" event entity.
   - **Volume slider:** keep `number.stereo_volume`. If the field is empty, select "Volume" from the device "Stereo".
   - **Steps:** keep 16.
   - **Extra press event types:** keep it empty if the remote sends "Pressed once" / "Pressed twice". Add a type (for example `short_release`) only for a remote that does not send these.
3. Save it with a name that tells which remote it is, for example "Volume button: green".
4. Do a test: press up and down, and look at the slider in HA. If a press does nothing, open the automation → ⋮ → Traces. If the run stopped at the first condition, the trace shows the `event_type` that the remote sent (trigger → `to_state` → `attributes`).

### Remotes

| Remote | Up entity | Down entity | Automation |
| --- | --- | --- | --- |
| Green | `event.green_volume_button_button_up` | `event.green_volume_button_button_down` | "Volume button: green", works (2026-12-06). Matter: `multi_press_1`, `multi_press_2`, `long_press`, `long_release`. |

## Planned: hold for play/pause

Nothing in the system can pause AirPlay now. The shairport-sync build (`software/install.sh`) has no MQTT or D-Bus remote control, and HA cannot pause a shairport-sync speaker. The old "pause the Stereo" automations used HomeKit.

Plan:

1. **Stereo service:** build shairport-sync with remote control (`--with-mqtt-client` or `--with-dbus-interface`) and turn it on in the generated config (`software/src/stereo/receivers/shairport_conf.py`). The service then shows an HA button for each AirPlay target, for example `button.stereo_play_pause`.
2. **Blueprint:** add an optional "Play/pause button" input. A hold on either button presses the play/pause button.

The green remote sends a hold: its event types are "Pressed once", "Pressed twice", "Held down", "Released after being held down" (Matter: `multi_press_1`, `multi_press_2`, `long_press`, `long_release`). Use `long_press` for play/pause.

Do this test before the work starts: the pause command goes back to the sender (iPhone or Mac) over DACP. How well this works with AirPlay 2 can change with the sender app. Also, if the AirPlay session is closed (for example, a long time after a pause), "play" has no device to send to.

Possible later change: step the AirPlay volume (shairport-sync `volumeup` / `volumedown`) and not the slider. Then the iPhone volume also moves. This needs the same remote control as play/pause.
