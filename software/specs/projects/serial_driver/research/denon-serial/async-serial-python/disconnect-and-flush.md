# Unplug, reopen, drain and flush: what the kernel does and what the libraries show you

Sources: Linux v6.17 source from `raw.githubusercontent.com/torvalds/linux/v6.17/…`, the library sources (see [library-comparison.md](./library-comparison.md)), and tests on kernel 6.18 with Python 3.14.6 ([experiments.md](./experiments.md)).

## What a USB unplug looks like at the fd

1. **usb-serial hangs the tty up on disconnect.** `drivers/usb/serial/usb-serial.c`, `usb_serial_disconnect()`, loops over the ports and calls `tty_port_tty_vhangup(&port->port);`, then `device_del(&port->dev)`. The device node (`/dev/ttyUSB0`) and its udev `/dev/serial/by-id/…` symlink go away.
2. **A hung-up tty swaps in "hung up" file operations.** From `drivers/tty/tty_io.c`:
   ```c
   static ssize_t hung_up_tty_read(...)  { return 0; }
   static ssize_t hung_up_tty_write(...) { return -EIO; }
   static __poll_t hung_up_tty_poll(...)
   { return EPOLLIN | EPOLLOUT | EPOLLERR | EPOLLHUP | EPOLLRDNORM | EPOLLWRNORM; }
   static long hung_up_tty_ioctl(...) { return cmd == TIOCSPGRP ? -ENOTTY : -EIO; }
   ```
   So an fd still open after the pull is immediately readable, and its read returns `0` (EOF). Write returns `EIO`, and ioctls such as tcdrain, tcsetattr and TIOCMGET return `EIO`. Because poll reports readable straight away, an `add_reader`-based transport notices the unplug **at once, even while idle**. It does not need a heartbeat to find a pulled cable.
3. **What each library turns this into** (tested on a pty hangup, which goes through the same `tty_vhangup` path; see below):
   - serialx: `OSError(errno.EIO, "device disconnected or in use by another process")` from `readuntil`, the next `write`/`drain`, and `wait_closed()`.
   - pyserial-based (`-fast`, `pyserial-asyncio`, `aioserial`): `serial.SerialException("device reports readiness to read but returned no data (device disconnected or multiple access on port?)")`. pyserial raises this on purpose when `select` says readable but `os.read` returns empty (pyserial 3.5 `serialposix.py`: "Disconnected devices, at least on Linux, show the behavior that they are always ready to read immediately but reading returns nothing.").
   - raw asyncio pipe transport: EOF (`IncompleteReadError` from `readuntil`), then `ConnectionResetError` on the next write.
4. **Why this matters.** A library that hands `b""` up as "no data" makes a naive parser loop forever. That was the HA 2026.5 serialx bug: "Earlier versions allowed `.read()` to return `b""`, which caused some integrations to get into parsing loops" ([home-assistant/core#170368](https://github.com/home-assistant/core/pull/170368); symptom in [#170257](https://github.com/home-assistant/core/issues/170257): "When unplugged cpu usage spikes and core hangs").

**An unplug is not the amp going quiet.** If the amp loses mains power or is switched off at the back, the FTDI adapter stays on the USB bus, so the tty is not hung up. The transport sees nothing: no exception and no EOF. Only an application-level reply timeout (for example, a `PW?` with no answer) can detect that. This is an inference from the mechanism above (the adapter gets its power from USB, not from the amp). It is worth an explicit design decision in the driver.

## Reopen pattern

- **Path.** Open the stable udev symlink (`/dev/serial/by-id/usb-FTDI_…-if00-port0`, or a custom udev name), not `/dev/ttyUSB0`, whose number can change on replug. The symlink and its passthrough into the container belong to the LXC subtopic. On unplug the symlink disappears, so `open` fails with `FileNotFoundError` under serialx, or `SerialException(errno=2)` under pyserial. Both are `OSError`. This was tested with a pty: once the master closes, `/dev/pts/N` is gone even if the test still holds a slave fd, and a reopen raised `FileNotFoundError`.
- **Loop shape** (my design suggestion, not from a source): one supervisor task.
  ```python
  backoff = 1.0
  while True:
      try:
          reader, writer = await serialx.open_serial_connection(PATH, baudrate=9600)
      except OSError:                      # FileNotFoundError, EACCES, EBUSY (lock), ...
          await asyncio.sleep(backoff); backoff = min(backoff * 2, 30); continue
      backoff = 1.0
      try:
          await resync_state(reader, writer)   # re-query PW?/MV?/Z2?/SI?: state may have changed
          async for line in lines(reader):     # readuntil(b"\r") until it raises
              dispatch(line)
      except (OSError, asyncio.IncompleteReadError):
          pass                                 # unplugged or hung up
      finally:
          writer.close()
          with contextlib.suppress(OSError):   # wait_closed re-raises the disconnect error
              await writer.wait_closed()
  ```
  Notes:
  - With every library tested, `wait_closed()` **re-raises** the disconnect exception, so suppress it.
  - With serialx's default `exclusive=True`, a second opener (a stale instance, a `miniterm` left open) gets `OSError(EBUSY, "… already locked by another process")` (tested). That is useful, but it is advisory `flock` only, and processes that don't call `flock` are not blocked.
  - After a replug, udev or ModemManager may hold or probe the port briefly (an LXC-subtopic concern). A retry loop absorbs that.
  - HA users reported the reconnect half missing even after the hang fix ("there is no reconnection after connection is lost", [#170257](https://github.com/home-assistant/core/issues/170257)). Reconnect is the application's job in every library here. None of them reopens for you.

## drain vs flush vs tcdrain (bytes on the wire)

Three different "done" points exist for a write:

| Point | How to wait for it | What it means |
|---|---|---|
| Handed to the kernel tty buffer | `writer.drain()` (any library) | Returns once the transport's own buffer is under the high-water mark (64 KiB default in serialx and -fast). For a 5-byte command that is immediately. It says nothing about the wire. |
| Kernel buffer empty *and* UART shift register empty | `tcdrain(fd)`: serialx `await transport.flush()` / `AsyncSerial.flush()`; pyserial `Serial.flush()` (in an executor) | On ftdi_sio this really waits for the chip to finish sending (see below). |
| Device replied | Your protocol | The only end-to-end acknowledgement. |

Kernel detail (v6.17):

- `tcdrain()` is the `TCSBRK` ioctl with a non-zero argument. `tty_io.c`: "non-zero arg means wait for all output data to be sent … This is used by the tcdrain() termios function." It calls `tty_wait_until_sent(tty, 0)`.
- `tty_wait_until_sent` (`drivers/tty/tty_ioctl.c`) waits for `!tty_chars_in_buffer(tty)` and then calls `tty->ops->wait_until_sent`. A timeout of 0 means `MAX_SCHEDULE_TIMEOUT`, so **no timeout**.
- For usb-serial that is `usb_serial_generic_wait_until_sent` (`drivers/usb/serial/generic.c`). It polls `while (!port->serial->type->tx_empty(port)) schedule_timeout_interruptible(period);`, with a period of about one character time (`10 * HZ / bps`).
- ftdi_sio's `ftdi_tx_empty` (`drivers/usb/serial/ftdi_sio.c`) reads the modem status and returns false while `!(buf[1] & FTDI_RS_TEMT)`. That is the transmitter-empty bit, so tcdrain waits until the last stop bit has left the FT232R.
- An unbounded tcdrain is what pyserial-asyncio-fast issue [#33](https://github.com/home-assistant-libs/pyserial-asyncio-fast/issues/33) suspects of hanging HA shutdown (it cites pyserial#625, "`tcdrain` hanging"). serialx bounds its async flush with `FLUSH_TIMEOUT = 10.0` (`serial_posix.py`), although the executor thread itself stays blocked until the kernel returns. serialx does **not** tcdrain on close; its comment says "no modern serial driver requires this: once the data is enqueued, even `os.close` blocks for the entire transmit duration."

**For command spacing** (Denon wants a gap between commands; the protocol subtopic has the exact figure):

- If you start the gap timer after `drain()`, the gap includes the command's own transmit time. At 9600 8N1 that is about 1.04 ms per byte, so a 6-byte `MV455\r` takes about 6 ms. For a 50 ms gap the simple, robust choice is `await writer.drain(); await asyncio.sleep(gap + len(cmd) * 10 / 9600)`.
- `await transport.flush()` then `sleep(gap)` is exact, but it costs one executor round-trip and a USB control transfer per poll for each command.
- Either works at these rates. This is my analysis, not a source.

**Naming trap.** In pyserial-asyncio and -fast, `SerialTransport.flush()` is documented as "clears output buffer and stops any more data being written". It **discards** data. In pyserial's sync `Serial.flush()` and in serialx's `transport.flush()`, flush means *wait until written*. Don't port code between them blindly.

**Reset input on open.** Both pyserial (`_reset_input_buffer()` in `open`) and serialx (`tcflush(TCIOFLUSH)` after `tcsetattr`) throw away bytes that arrived before the port was configured. In testing, a line written before open was not seen. Anything the amp sent while the port was closed is gone, which is another reason to re-query state after every open.

## FTDI latency timer (reply latency)

- ftdi_sio sets `priv->latency = 16` at port probe (`ftdi_sio.c`). The FT232R holds received bytes for up to that many milliseconds before sending a short USB packet. A reply can therefore reach userspace up to about 16 ms late.
- `write_latency_timer()`: `if (priv->flags & ASYNC_LOW_LATENCY) l = 1;`. Setting `ASYNC_LOW_LATENCY` through `TIOCSSERIAL` lowers it to 1 ms. That flag is in `ASYNC_USR_MASK` (`include/uapi/linux/tty_flags.h`: `#define ASYNC_USR_MASK (ASYNC_SPD_MASK|ASYNC_CALLOUT_NOHUP| ASYNC_LOW_LATENCY)`). Per `set_serial_info`'s `if (!capable(CAP_SYS_ADMIN)) { if ((ss->flags ^ priv->flags) & ~ASYNC_USR_MASK) return -EPERM; }`, an unprivileged process may set it. My inference is that this holds in an unprivileged LXC too.
- serialx does this by default on Linux (`LinuxSerial(low_latency=True)`) and, since 1.15.x, only logs EPERM ([serialx#141](https://github.com/puddly/serialx/issues/141)). pyserial does not set it unless you use `serial.rs485`/ioctl yourself. Alternatives: the sysfs `latency_timer` attribute, or a udev rule. 16 ms is harmless for a volume knob. This is a nicety, not a requirement.

## DTR/RTS on open and close

- pyserial asserts DTR and RTS on open (`_update_dtr_state`/`_update_rts_state`, defaults True) and leaves the default `HUPCL` in place, so they drop on close.
- serialx builds cflag from zero (no HUPCL unless `dtr_on_close=rts_on_close=LOW`) and sets the pins from `dtr_on_open`/`rts_on_open`.
- A 4-wire TTL hookup (GND/TX/RX/maybe VCC) into the amp's header doesn't use these lines, so this should be irrelevant. Worth one check if the adapter's DTR pin is wired anywhere.
