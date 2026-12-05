# Async serial in Python

(Saved by the manager from the subtopic agent's report; the harness blocked the agent's own write of this file.)

## Bottom Line

Use **`serialx`**, pinned `>=1.15.1,<2`, a library the brief didn't name. Home Assistant built it, and in 2026.5 moved every core integration onto it, off `pyserial`, `pyserial-asyncio` and `pyserial-asyncio-fast`. Those three, plus `aioserial`, are effectively frozen: pyserial 3.5 dates from 2020, pyserial-asyncio from 2021, aioserial from 2022 and pyserial-asyncio-fast from March 2025.

serialx is pure Python on Linux and runs cleanly on 3.14. It keeps all blocking I/O off the event loop. When the USB adapter is pulled, readers and writers get an immediate `OSError(EIO)`, and a reopen of the missing node raises `FileNotFoundError`. It also has a real async `tcdrain` (`await transport.flush()`), an exclusive lock by default, and it puts the FTDI into low-latency mode by default. Its weak point is youth: 40 releases in 11 months, and a disconnect bug in May 2026 that hung HA, since fixed. So pin it and keep it behind the driver seam.

For tests, open a real `os.openpty()` pair in a pytest-asyncio fixture. Closing the master is a faithful USB-unplug stand-in because it goes through the same kernel `tty_vhangup` path and the node vanishes. Nothing outside Python is needed, so it works in CI. The pty does not emulate baud timing, so timing logic needs an injected clock.

## Key Findings

- **serialx replaced the pyserial family in Home Assistant.** HA's dev blog (2026-04-27): "Existing integrations and libraries communicating with serial ports should migrate from `pyserial`, `pyserial-asyncio`, and `pyserial-asyncio-fast` to `serialx` … includes critical fixes for asyncio event loop stability"; "neither `pyserial` nor `pyserial-asyncio` have had PyPI releases in almost five years" ([blog](https://developers.home-assistant.io/blog/2026/04/27/pyserial-to-serialx); [2026.5 release](https://www.home-assistant.io/blog/2026/05/06/release-20265)). HA's new Denon RS-232 integration uses it.
- **Maintenance and packaging** (PyPI): serialx 1.15.1 (2026-10-27), Apache-2.0, `py3-none-any` on Linux. pyserial-asyncio-fast 0.16 (2025-03-27), classifiers stop at 3.13. pyserial-asyncio 0.6 (2021), HA blocks its install from 2026.7. aioserial 1.3.1 (2022), sdist only, MPL-2.0. All worked on CPython 3.14.6 in testing ([library-comparison.md](./library-comparison.md)).
- **aioserial is a thread wrapper**: every `*_async` call is a blocking pyserial call in a one-worker `ThreadPoolExecutor`. pyserial-asyncio runs open, `tcdrain` and close on the event loop.
- **How an unplug surfaces.** usb-serial calls `tty_port_tty_vhangup`; the hung-up tty reads `0`, writes `-EIO` and polls as always readable. serialx: `OSError(EIO, "device disconnected or in use by another process")`; pyserial-based: `SerialException("device reports readiness to read but returned no data …")` (an `OSError` subclass); raw asyncio pipes: a clean EOF (treat EOF as disconnect). In every library `wait_closed()` re-raises; reconnecting is the application's job ([disconnect-and-flush.md](./disconnect-and-flush.md)).
- **An unplug is not the amp switched off.** With the amp off, the FTDI stays enumerated and the transport sees nothing. Only an app-level reply timeout catches it.
- **"drain" and "flush" differ per library.** `writer.drain()` returns once bytes are in the kernel buffer. `tcdrain` (serialx `await transport.flush()`) waits for the FT232R transmitter-empty bit, with no kernel timeout. In pyserial-asyncio and -fast, `transport.flush()` *discards* the write buffer. pyserial-asyncio-fast has an open report of a `tcdrain` hang on close leaving ZHA in a "zombie state" ([#33](https://github.com/home-assistant-libs/pyserial-asyncio-fast/issues/33)).
- **FTDI latency.** ftdi_sio's latency timer defaults to 16 ms; `ASYNC_LOW_LATENCY` drops it to 1 ms (allowed for unprivileged users). serialx sets it by default and, since 1.15.x, only logs `EPERM` ([serialx#141](https://github.com/puddly/serialx/issues/141)).
- **Raw asyncio with termios is viable but rebuilds serialx's transport**: `cfmakeraw` (else ICRNL turns CR into LF), dup'd fds or own `add_reader`, EOF-as-unplug, exclusivity, tcdrain in an executor, a protocol with a close waiter. A naive `FlowControlMixin` writer's `wait_closed()` raises `NotImplementedError`.
- **pty fake device.** Hold a slave fd in the fixture, `add_reader` on the master, treat closing the master as the unplug (kernel `pty_close` removes the `/dev/pts/N` node, then `tty_vhangup`s the slave). A re-pointed symlink models the by-id path across a replug. socat pairs also work (serialx's own CI uses them). Each tested ([testing-with-ptys.md](./testing-with-ptys.md)).
- **pty gotchas** (observed): a fresh slave is cooked, so CR arrives as LF and is echoed to the master; bytes sent before the client opens are flushed; a master read with no slave open returns EIO, which busy-loops an `add_reader` callback; baud and `tcdrain` timing are not simulated; `TIOCMGET` returns `ENOTTY`; `flock` exclusivity works.

## Details

- [library-comparison.md](./library-comparison.md): table and per-library notes, the raw-asyncio recipe and pitfalls, the recommendation and its risks.
- [disconnect-and-flush.md](./disconnect-and-flush.md): kernel unplug semantics, the exception each library raises, a reopen/backoff supervisor sketch, drain vs tcdrain vs reply and Denon command spacing, the FTDI latency timer, DTR/RTS/HUPCL.
- [testing-with-ptys.md](./testing-with-ptys.md): a working `FakeAmp` pytest-asyncio fixture, socat and socket alternatives, ten pty/termios gotchas, CI and macOS notes.
- [experiments.md](./experiments.md): raw output of every local experiment.

## Open Questions / Gaps

- **No real hardware**: unplug verified only through a pty hangup (same kernel `tty_vhangup` path). A real FT232R pull, the ftdi_sio latency change and `tcdrain` timing on the adapter are worth a five-minute check on the Proxmox host.
- **macOS pty behaviour untested**: gate Linux-specific unplug tests with `skipif`.
- **Repo activity**: GitHub API and Atom feeds blocked; maintenance status rests on PyPI dates, HA posts and issue pages.
- **The "blocking sleep" HA cites in pyserial-asyncio** was not found in the POSIX path (blocking open and `tcdrain` on the loop are confirmed).
- **Which serialx release first fixed EPERM**: present in 1.15.1; first release inferred.
- **Design choice, not research**: StreamReader API vs a `Protocol` for unsolicited events; both work with serialx.

## Sources

- [serialx on PyPI](https://pypi.org/project/serialx/) and the 1.15.1 sdist source; [repo](https://github.com/puddly/serialx), [migration guide](https://puddly.github.io/serialx/how-to/pyserial-migration.html), [async how-to](https://puddly.github.io/serialx/how-to/async-serial.html).
- [HA blog: pyserial to serialx](https://developers.home-assistant.io/blog/2026/04/27/pyserial-to-serialx), [HA blog: pyserial-asyncio blocking](https://contributors.home-assistant.io/blog/2026/01/05/pyserial-asyncio-fast), [HA 2026.5 release](https://www.home-assistant.io/blog/2026/05/06/release-20265), [2026.5](https://www.home-assistant.io/changelogs/core-2026.5) and [2026.11](https://www.home-assistant.io/changelogs/core-2026.11) changelogs.
- [home-assistant/core#170257](https://github.com/home-assistant/core/issues/170257), [#170368](https://github.com/home-assistant/core/pull/170368): the serialx unplug hang and its fix in 1.7.3.
- [pyserial-asyncio-fast](https://github.com/home-assistant-libs/pyserial-asyncio-fast) and [issue #33](https://github.com/home-assistant-libs/pyserial-asyncio-fast/issues/33); [pyserial-asyncio](https://pypi.org/project/pyserial-asyncio/); [pyserial](https://pypi.org/project/pyserial/); [aioserial](https://github.com/changyuheng/aioserial.py).
- [serialx#141](https://github.com/puddly/serialx/issues/141).
- Linux v6.17 tty, pty, usb-serial and ftdi_sio sources.
- Python 3.14 asyncio docs and `unix_events.py`.
- Local experiments, 2026-11-30 ([experiments.md](./experiments.md)).
