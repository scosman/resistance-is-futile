# Async serial libraries for Python 3.14: comparison

Researched 2026-11-30. Candidates: `pyserial-asyncio-fast`, `pyserial-asyncio`, `aioserial`, raw asyncio over a termios fd, plus **`serialx`**, which the brief did not name. It turned up in the survey and is now what Home Assistant uses in place of all three pyserial wrappers.

Method: PyPI JSON metadata for versions, dates, wheels and classifiers. I read each library's sdist source (pyserial 3.5, pyserial-asyncio 0.6, pyserial-asyncio-fast 0.16, aioserial 1.3.1, serialx 1.15.1). I read Home Assistant's developer blog and changelogs. Then I ran each library on CPython 3.14.6 against a pty fake device (results in [experiments.md](./experiments.md)). Anything not tested or read in source is marked as inferred.

## At a glance

| | serialx | pyserial-asyncio-fast | pyserial-asyncio | aioserial | raw asyncio + termios |
|---|---|---|---|---|---|
| Latest release | 1.15.1, 2026-10-27 | 0.16, 2025-03-27 | 0.6, 2021-09-30 | 1.3.1, 2022-07-25 | n/a (stdlib) |
| Release cadence | 40 releases, Nov 2025 to Oct 2026 | 6 releases 2023–2025, then none | none since 2021 | none since 2022 | n/a |
| Underlying lib | its own (no pyserial) | pyserial 3.5 (2020-11-23) | pyserial 3.5 | pyserial 3.5 (sync, in threads) | `os`, `termios`, `asyncio` |
| Python 3.14 | `requires_python >=3.10`, no version classifiers; works on 3.14.6 (tested) | classifiers stop at 3.13; works on 3.14.6 (tested) | classifiers stop at 3.8; works on 3.14.6 (tested) | classifiers stop at 3.10; works on 3.14.6 (tested) | yes |
| Linux wheel | `py3-none-any` (native wheels only for macOS/Windows) | `py3-none-any` | `py3-none-any` | **sdist only** for 1.3.1 (uv builds it) | n/a |
| Licence | Apache-2.0 | BSD-3-Clause | BSD | MPL-2.0 | PSF |
| asyncio model | native `add_reader`/`add_writer` on the fd; open, termios, tcdrain and close run in the executor | `add_reader`/`add_writer` on the fd; open, flush and close run in the executor | `add_reader`; **open, tcdrain and close run on the event loop** | every read/write is a blocking pyserial call in a 1-thread `ThreadPoolExecutor` | whatever you build |
| USB unplug surfaces as | `OSError(EIO, "device disconnected or in use by another process")` on read, write and `wait_closed` | `serial.SerialException("device reports readiness to read but returned no data …")` (an `OSError` subclass) | same as -fast | `SerialException` on read; `SerialException("write failed: [Errno 5] …")` on write | `IncompleteReadError` (clean EOF, *not* an error) on read; `ConnectionResetError` on the next write |
| Missing device on open | `FileNotFoundError` | `SerialException(errno=2)` | `SerialException(errno=2)` | `SerialException` | `FileNotFoundError` |
| Exclusive open | **on by default** (`flock`) | off by default; `exclusive=True` uses `flock` | same as -fast | same (pyserial kwarg) | DIY |
| Wait for bytes on the wire | `await transport.flush()` (empties the buffer, then `tcdrain` in the executor, 10 s timeout) | none async; `transport.flush()` **discards** the buffer; call `run_in_executor(None, transport.serial.flush)` for tcdrain | same as -fast | `run_in_executor(None, s.flush)` | `run_in_executor(None, termios.tcdrain, fd)` |
| Home Assistant status | all core integrations migrated in 2026.5 | superseded by serialx | install blocked from HA 2026.7 | not used | n/a |

## serialx

- **What it is.** "a no-compromise serial communication library for Python targeting common platforms such as Linux (POSIX), macOS, and Windows. It provides both synchronous and native asynchronous APIs for all platforms." The author is puddly (zigpy/ZHA), and it is Apache-2.0 ([README in sdist](https://pypi.org/project/serialx/); [repo](https://github.com/puddly/serialx)).
- **Adoption.** The Home Assistant developer blog (2026-04-27): "Existing integrations and libraries communicating with serial ports should migrate from `pyserial`, `pyserial-asyncio`, and `pyserial-asyncio-fast` to `serialx` … includes critical fixes for asyncio event loop stability." It also says "neither `pyserial` nor `pyserial-asyncio` have had PyPI releases in almost five years" ([blog](https://developers.home-assistant.io/blog/2026/04/27/pyserial-to-serialx)). The HA 2026.5 release notes say "All of Home Assistant has been migrated to a modern, async-first serial driver called serialx" ([2026.5 release](https://www.home-assistant.io/blog/2026/05/06/release-20265)). The [2026.5 changelog](https://www.home-assistant.io/changelogs/core-2026.5) lists "Migrate remaining Core integrations from pyserial to serialx (#168325)". HA 2026.11 bumps to 1.15.1 ([2026.11 changelog](https://www.home-assistant.io/changelogs/core-2026.11)).
- **Release history** (PyPI): 0.1.0 on 2025-11-24, 1.0.0 on 2026-03-18, then 1.15.1 on 2026-10-27. That is 40 releases in about 11 months. It is clearly maintained, but it is still young and moving fast.
- **Young-library bugs seen in the wild.** HA issue [#170257](https://github.com/home-assistant/core/issues/170257), "`serial` integration stops working/hangs HA core on 2026.5.x": with an early serialx, unplugging a USB serial device spiked CPU and hung HA core. It was fixed by serialx 1.7.3 ([PR #170368](https://github.com/home-assistant/core/pull/170368)): "This fixes a bug with detecting unplugged serial ports. Earlier versions allowed `.read()` to return `b""`, which caused some integrations to get into parsing loops." Issue [#141](https://github.com/puddly/serialx/issues/141), "Opening a Raspberry Pi UART fails with PermissionError from the low latency ioctl", was closed 2026-10-22. The 1.15.1 source now treats `EPERM` from that ioctl as debug-only (`serial_linux.py` `_after_configure_port`). That matters in an unprivileged container. I read it in the 1.15.1 source; which exact release first had the fix is my inference (1.15.0, released the same day).
- **API.** Three layers ([README](https://github.com/puddly/serialx), [migration guide](https://puddly.github.io/serialx/how-to/pyserial-migration.html)):
  - `serialx.open_serial_connection(url, baudrate=…)` returns `(asyncio.StreamReader, SerialStreamWriter)`. It is the same shape as pyserial-asyncio.
  - `serialx.create_serial_connection(loop, protocol_factory, url, baudrate, parity, stopbits, xonxoff, rtscts, exclusive=True, …)` returns `(transport, protocol)`.
  - `serialx.async_serial_for_url(url, …)` returns an `AsyncSerial` with `await readuntil()/write()/flush()/close()`, usable with `async with`.
- **Linux open path** (source, `platforms/serial_posix.py`, `descriptor_transport.py`): `os.open(path, O_RDWR|O_NOCTTY|O_NONBLOCK)` runs in the executor and is shielded against cancellation so the fd cannot leak. Then it takes an optional `flock(LOCK_EX|LOCK_NB)` and does `tcsetattr` from a zeroed struct (raw: no ICANON/ECHO/ICRNL/OPOST, CLOCAL|CREAD, no HUPCL unless asked). It sets the modem pins and runs `tcflush(TCIOFLUSH)` in the executor. On Linux it also sets `ASYNC_LOW_LATENCY` by default (`low_latency: bool = True`). For ftdi_sio this drops the FTDI latency timer from the driver default of 16 ms to 1 ms (see [disconnect-and-flush.md](./disconnect-and-flush.md)).
- **Reads.** `add_reader` → `os.read(fd, 256 KiB)`. On `b""` it says: "Linux's hung_up_tty_read returns 0 … surface this as -EIO … so consumers don't busy-loop on b''". The transport is then closed with `OSError(EIO)`. EIO/ENXIO is not sent to the loop's exception handler.
- **Writes.** It writes eagerly with `os.write`, buffers on EAGAIN and uses `add_writer`. `drain()` returns once the data has gone to the kernel. `transport.flush()` waits for an empty buffer, then `tcdrain` in the executor under a 10 s timeout. `AsyncSerial.write()` is `writer.write(); await writer.drain()`. The docs say: "`write()` queues the data and waits until it has been handed to the OS, so write errors surface at the call site" ([async how-to](https://puddly.github.io/serialx/how-to/async-serial.html)).
- **Exceptions.** From the [migration guide](https://puddly.github.io/serialx/how-to/pyserial-migration.html): "serialx raises native exceptions directly … Device missing: `FileNotFoundError` or another `OSError`; I/O error: `OSError`; … Read/write timeout: `TimeoutError`".
- **Testing support.** The README says "CI runs tests using both `socat` virtual PTYs (Linux/macOS) and socket-based serial pairs". `socket://host:port` URLs are also supported, which gives a second way to fake a device.
- **Extra.** There is an `esphome://` transport (optional `aioesphomeapi` extra) for ESPHome serial proxies. This repo already depends on `aioesphomeapi`. I note it only as an alternative to USB passthrough; it is not researched here.

## pyserial-asyncio-fast

- **What it is.** A fork of pyserial-asyncio maintained in `home-assistant-libs`, "fast asyncio extension package for pyserial that implements eager writes" ([repo](https://github.com/home-assistant-libs/pyserial-asyncio-fast)). The latest release is 0.16 (2025-03-27); there have been no releases since. Classifiers go up to 3.13, and `requires_python >=3.9`. It depends on pyserial 3.5 (2020).
- **Status.** HA created it as the drop-in fix for pyserial-asyncio. The 2026-01-05 HA blog says "all core integrations have now been migrated" to it ([blog](https://contributors.home-assistant.io/blog/2026/01/05/pyserial-asyncio-fast)). Four months later HA moved everything again, to serialx. Its open issue [#33](https://github.com/home-assistant-libs/pyserial-asyncio-fast/issues/33) (puddly, 2025-11-16), "Potential deadlock in `flush` operation during close", suspects `tcdrain` hanging during close left ZHA "in a zombie state … since `shutdown()` has been called but `connection_lost` has not yet fired. This is catastrophic." It adds: "Pyserial development is dead … we need to consider investing minimal resources in switching to something else."
- **Source behaviour** (0.16 `serial_asyncio_fast/__init__.py`):
  - `create_serial_connection` runs `serial.serial_for_url` in the executor.
  - The transport sets `timeout = 0` and `write_timeout = 0`. It uses `add_reader`/`add_writer` on POSIX and writes eagerly.
  - On close, `_call_connection_lost` runs `serial.flush` (tcdrain) and then `serial.close` in the executor, with no timeout. That is the hang #33 is about.
  - `_read_ready` catches `SerialException` → `_close(exc)` → `protocol.connection_lost(exc)`.
  - `transport.flush()` is "clears output buffer and stops any more data being written". It **discards** data and is not a drain, which is the opposite of pyserial's sync `Serial.flush()` (tcdrain).
- **Unplug.** pyserial's `read()` turns the hung-up tty's empty read into `SerialException('device reports readiness to read but returned no data (device disconnected or multiple access on port?)')` (pyserial 3.5 `serialposix.py`). The stream reader, the next `drain()` and `wait_closed()` all re-raise that exception (tested). `SerialException` subclasses `IOError`/`OSError`, so `except OSError` catches it.
- **Python 3.14.** It works on CPython 3.14.6, with no warnings under `-W error -X dev` (tested). `open_serial_connection` calls `asyncio.get_event_loop()` and reads the private `asyncio.streams._DEFAULT_LIMIT`. Inside a coroutine, `get_event_loop()` returns the running loop. Its 3.14 change ("Raises a RuntimeError if there is no current event loop", [docs](https://docs.python.org/3/library/asyncio-eventloop.html)) does not bite when it is called from a coroutine.

## pyserial-asyncio

- Release 0.6 dates from 2021-09-30, with classifiers up to 3.8 ([PyPI](https://pypi.org/project/pyserial-asyncio/)). HA: "`pyserial-asyncio` blocks the event loop because it does a blocking `sleep`. The library is also not maintained … Starting in `2026.7`, installation of `pyserial-asyncio` will be blocked in Home Assistant" ([blog](https://contributors.home-assistant.io/blog/2026/01/05/pyserial-asyncio-fast)).
- Source (0.6): `create_serial_connection` calls `serial.serial_for_url(...)` directly on the loop (open, tcsetattr, tcflush). `_call_connection_lost` calls `self._serial.flush()` (tcdrain) and `close()` on the loop. I did not find the `sleep` HA mentions in the POSIX path (it may be in the Windows polling path). The blocking open and drain are there either way.
- Unplug behaviour is identical to -fast (same pyserial underneath; tested).
- Verdict: do not use.

## aioserial

- Release 1.3.1 (2022-07-25) is sdist-only. Classifiers go up to 3.10 and the licence is MPL-2.0 ([PyPI](https://pypi.org/project/aioserial/)).
- The README says the motivation is wanting "an asyncio-based but not a (self-built) thread-based serial library" ([repo](https://github.com/changyuheng/aioserial.py)). The source does something else. `AioSerial` subclasses `serial.Serial`. Every `*_async` method is `loop.run_in_executor(<a private 1-worker ThreadPoolExecutor>, self.read/readline/read_until/write, …)` behind an `asyncio.Lock`. Cancellation calls pyserial's `cancel_read()`/`cancel_write()` through yet another executor. So it is a thread wrapper over blocking pyserial: four executors per port.
- Unplug: `read_until_async` raises `SerialException` (empty read), and `write_async` raises `SerialException('write failed: [Errno 5] Input/output error')` (tested).
- Denon lines end in CR, and pyserial's `readline` is LF-only, so you would need `read_until_async(b"\r")`.
- Verdict: unmaintained, thread-based, no wheel. Do not use.

## Raw asyncio over a non-blocking fd

What it takes (tested in [experiments.md](./experiments.md)):

1. `fd = os.open(path, O_RDWR|O_NOCTTY|O_NONBLOCK)`.
2. Set raw termios: `tty.cfmakeraw(attrs)` (3.12+), plus `CLOCAL|CREAD`, and `ispeed = ospeed = termios.B9600`. Apply it with `tcsetattr(TCSANOW)`, then `tcflush(TCIOFLUSH)`.
3. Either `loop.connect_read_pipe` plus `connect_write_pipe` on two `dup`'d fds, or your own `add_reader` plus `os.write`.

CPython 3.14's `_UnixReadPipeTransport` accepts character devices (`stat.S_ISCHR`). Its `_read_ready` treats `b""` as EOF: `eof_received()` then `connection_lost(None)`. It treats an `EIO` read as `connection_lost(exc)` (read from the installed 3.14.6 `asyncio/unix_events.py`).

Gotchas found:

- A hung-up tty returns `b""`, so **an unplug looks like a clean EOF** (`IncompleteReadError` from `readuntil`), not an error. Your code must treat EOF as a disconnect.
- `_UnixWritePipeTransport` only watches for peer close on sockets and FIFOs, not on character devices. The write side therefore learns of the unplug only on the next write (`ConnectionResetError('Connection lost')` from `drain()`).
- With a separate write transport, `StreamWriter.wait_closed()` raised `NotImplementedError`, because `FlowControlMixin` has no close waiter. You end up writing a small protocol class anyway.
- You own exclusivity (`fcntl.flock`), low-latency (`TIOCSSERIAL`), tcdrain-in-executor, and cancellation-safe open.

All of that is roughly serialx's `DescriptorTransport` (475 lines). It is viable at about 60–100 lines for one 9600-baud, CR-terminated port with tiny writes. It has zero dependencies, and you own every bug.

## Recommendation

**Use `serialx`** (pin `serialx>=1.15.1,<2`), through `open_serial_connection` with `reader.readuntil(b"\r")`, or through `create_serial_connection` with a small `asyncio.Protocol` if you want unsolicited events dispatched as they arrive.

Reasons:

- It is the only candidate under active maintenance.
- Home Assistant moved all its serial integrations to it, including, per the [2026.5 notes](https://www.home-assistant.io/blog/2026/05/06/release-20265), a new Denon RS-232 integration (the prior-art subtopic covers that).
- On Linux it is pure Python, so no build step.
- No blocking I/O runs on the loop.
- It reports an unplug as a plain `OSError(EIO)` that reaches readers and writers, and a missing node as `FileNotFoundError`.
- It has a real async tcdrain (`transport.flush()`) for command spacing.
- It holds an exclusive lock by default.
- It sets FTDI low-latency by default, which cuts reply latency.

Risks: it is less than a year old and releases often. In May 2026 it had a disconnect-detection bug that hung HA (since fixed). Pin it, and keep the transport behind the driver seam so you can swap it.

**Fallback:** `pyserial-asyncio-fast` 0.16. It is stable and small, but frozen (no release since March 2025, on pyserial from 2020). It has an open close/tcdrain hang report, and its `transport.flush()` naming trap discards the buffer. Avoid `pyserial-asyncio` and `aioserial`. Use raw asyncio only if you want no dependency and accept owning the edge cases above.
