# Research Plan: Denon AVR-888 serial control

## Goal

Feeds the `serial_driver` project (stereo_v2/software/specs/projects/serial_driver): a serial amp driver (5V FTDI USB-TTL into the AVR-888's CX901 header, UART1, 9600 8N1) replacing IR stepping with exact "set to X dB" on main and Zone 2, plus power and inputs. The functional spec and architecture wait on it. Context in the repo: `stereo_v2/PLAN.md`, `stereo_v2/docs/FINDINGS.md`, `stereo_v2/docs/research/prior_art_serial.md`, the current driver seam `stereo_v2/software/src/stereo/amp/driver.py`, the LIRC passthrough in `stereo_v2/software/irtx/` and `stereo_v2/software/proxmox/`.

## Run

- Model: inherit (Opus 5.5)

## Subtopics

- [ ] Denon protocol — exact command set, formats, ranges, events and timing for the AVR-888 / AVR-2308CI generation
- [ ] Prior art — how existing Denon serial integrations handle echoes, timing, events, parsing and reconnects
- [ ] Async serial in Python — library choice for Python 3.14 asyncio, and faking a port in tests
- [ ] LXC serial passthrough — FTDI USB-serial into an unprivileged Proxmox LXC container

## Focus Details

### Denon protocol

The protocol document for this generation: Denon's AVR-888 RS-232 protocol (ManualOwl hosts one) and the AVR-2308CI protocol v5.4.0 (and neighbouring 2007–2009 documents if those are what's findable). Answer precisely, quoting the document: frame format (ASCII, CR terminator, max length, command spacing such as "send the next command 50 ms or more after"), and replies. For each of `PW` (ON/STANDBY, `?`), `ZM` (main zone on/off), `MV` (absolute values, 0.5 dB encoding such as `MV455`, range, `MVUP/DOWN`, `MVMAX` reply, `?`), `MU`, `SI` (input names for this model, `?`), `Z2` (on/off, absolute volume format and step size, source select, `Z2?` reply shape), `Z2MU`, and any `SV`/`MS` that matter: syntax, value ranges, reply/event format. Does the amp send status messages on its own when the front knob or remote changes something? How fast does it reply, and what does it send after `PW ON` (and how long before it accepts other commands)? Does serial work in standby (and is there a setting gating it)? Does `MV` work for a zone that is off or in standby? Is the AVR-888 document's command set the same as the 2308CI's? List anything ambiguous. Out of scope: library code and how projects use it (Prior art).

### Prior art

Open-source code driving Denon receivers over RS-232 (or the same ASCII protocol over telnet, which shares it): the `denon-rs232` Python library and Home Assistant's `denon_rs232` integration, the openHAB Denon/Marantz binding, `denonavr` (telnet), and anything specific to 2008-era models. Extract the practical lessons: timeouts and why, command spacing they enforce, how they tell a reply from an unsolicited event, how they handle the amp echoing state after a set, reconnects when the port drops or the amp loses power, quirks reported in issues (dropped first byte after wake, garbage at power-on, lines split across reads, models that ignore commands in standby). Note licences if we'd want to borrow parsing tables. Out of scope: the protocol definition itself (Denon protocol) and serial library choice (Async serial).

### Async serial in Python

For a Python 3.14 asyncio service (uv, pytest, pytest-asyncio) talking 9600 8N1 line-based ASCII: compare `pyserial-asyncio-fast`, `pyserial-asyncio`, `aioserial`, and raw asyncio over a non-blocking fd with termios. Maintenance status, Python 3.14 support, wheels/pure Python, how each surfaces a USB unplug (exceptions, EOF), reopen patterns, and flush/drain behaviour. Testing: how to run a fake device on a pty (`os.openpty`, `pty`, socat) that the real transport opens, including in CI without hardware; any gotchas with ptys and termios settings. Recommend one. Out of scope: Denon specifics and container passthrough.

### LXC serial passthrough

Passing an FTDI USB-serial adapter (FT232R, `ftdi_sio`, `/dev/ttyUSB*`) from a Proxmox VE 9 host (kernel 6.17) into an unprivileged LXC container: a stable udev symlink (by FTDI serial number / `ID_SERIAL`), `lxc.cgroup2.devices.allow` (major 188), `lxc.mount.entry` for the device or symlink, Proxmox's `devN:` option (`pct set --dev0`, with uid/gid/mode) vs raw lxc config, ownership so a non-root user in the container (dialout group) can open it, behaviour on unplug/replug (does the device node in the container come back?), and confirming the host doesn't grab the port (ModemManager, brltty). Compare with how the repo already passes the MCE IR transceiver (`stereo_v2/software/irtx/` and `stereo_v2/software/proxmox/create-container.sh --lirc`), and propose the equivalent `--serial` steps. Out of scope: Python libraries and the Denon protocol.
