# Prior art: generic raw-IR ESPHome devices driven from outside

Searched 2026-11-29. The pattern "ESP exposes a generic raw-transmit endpoint, a host computes the timings" is common and now has first-class support.

## First-class: ESPHome `infrared` entity + HA `infrared` platform (2026)

- **ESPHome `ir_rf_proxy`** (introduced 2026.1.0 per [smarthomeassistant.co.uk, 2026-06](https://smarthomeassistant.co.uk/articles/home-automation/home-assistant-rf-devices); docs: [ir_rf_proxy](https://esphome.io/components/ir_rf_proxy), [infrared](https://esphome.io/components/infrared/)). Purpose, verbatim: "enables runtime signal transmission without recompiling and/or reinstalling (flashing) firmware". Still labelled EXPERIMENTAL.
- **2026.10.0** added the transmit-complete reply ("ir_rf_proxy + ir_rf_base by @bdraco ... adds a transmit-complete reply so paced clients cannot stall the main loop (#19086)", [release blog 2026-10-21](https://esphome.io/blog/2026/10/21/esphome-2026-10)).
- **Home Assistant 2026.4** added the `infrared` entity platform: "emitter integrations (like `esphome`) expose `InfraredEntity` instances, and device integrations (like `lg_infrared`) send commands through them" ([HA dev blog, 2026-03-30](https://developers.home-assistant.io/blog/2026/03/30/infrared-entity-platform)); receiver support followed in 2026.6, RF in 2026.5 (smarthomeassistant article). HA's ESPHome side calls `client.infrared_rf_transmit_raw_timings(key, carrier_frequency=command.modulation, timings=...)` ([core esphome/infrared.py](https://github.com/home-assistant/core/blob/dev/homeassistant/components/esphome/infrared.py)).
- Relevance: this is exactly the project's "thin firmware" shape, maintained upstream. HA does **not** expose a generic "send these raw timings" action for the IR proxy; a community answer says "There isn't an action, the IR Proxy is meant to be a 'target' for the Infrared integration" and recommends a user-defined action for ad-hoc raw sends ([HA community, 2026-05-12](https://community.home-assistant.io/t/esphome-ir-proxy-how-to-send-raw-ir-timings-from-home-assistant-automation/1010205)).

## Long-standing: user action with `int[]` → `transmit_raw`

- Widely used with **SmartIR** and similar HA integrations: `api: services: - service: send_raw_command, variables: {command: int[]}, then: remote_transmitter.transmit_raw: code: !lambda 'return command;'` ([ESPHome devices: Tuya IRC03](https://devices.esphome.io/devices/tuya-generic-irc03-ir-blaster/); [Gree AC thread, 2022](https://community.home-assistant.io/t/esphome-ir-blaster-for-gree-ac/492273); [humidifier RF thread](https://community.home-assistant.io/t/humidifier-automation-with-raw-rf/659280); [HA_universal_remote example YAML](https://github.com/omaramin-2000/HA_universal_remote/blob/main/examples/esphome_example.yaml)).
- **Broke in 2025.11** (`FixedVector`): see [HA community thread, 2025-11-28](https://community.home-assistant.io/t/unable-to-build-in-2025-11-using-remote-transmitter-transmit-raw-error-could-not-convert-keycode-from-const-esphome-fixedvector-int-to-std-vector-int/956168) and [SmartIR issue #1498](https://github.com/smartHomeHub/SmartIR/issues/1498). Fix: `code: !lambda 'return {keycode.begin(), keycode.end()};'` (Clyde Stubbs, ESPHome maintainer, same thread). Any example copied from pre-2025.11 posts needs this change.
- Some older posts chunk long arrays into 100-element pieces on ESP8266 ([ESP8266 TX thread](https://community.home-assistant.io/t/esp8266-tx-ir-command-issue/811618)); not needed on ESP32 with RMT (see limits doc).
- **AR Smart IR** (github.com/marsh4200/ar_smart_ir) is cited in the SmartIR issue as a successor that works with ESPHome blasters; not reviewed in depth.

## Standalone Python (no HA)

- No dedicated project found that drives an ESPHome IR blaster from standalone Python. aioesphomeapi's own autodocs show the intended calls: `api.infrared_rf_transmit_raw_timings(key=1, carrier_frequency=38000, timings=[9000, 4500, 562, 562], repeat_count=3)` and `execute_service(svc, {...}, return_response=True)` ([context7 mirror of aioesphomeapi `_autodocs`](https://context7.com/esphome/aioesphomeapi/llms.txt)). The client in [python-client.md](./python-client.md) is built from those APIs.

## Wired jack precedent (from existing notes)

- `stereo_v2/docs/research/ir_volume.md` already cites IRDenon (ESP8266 GPIO into the Denon room-to-room jack) and a Reddit thread recommending an inverted open-drain pin with 100 % duty. In current ESPHome, sending `carrier_frequency = 0` gives the same unmodulated output (see [firmware-yaml.md](./firmware-yaml.md)).
