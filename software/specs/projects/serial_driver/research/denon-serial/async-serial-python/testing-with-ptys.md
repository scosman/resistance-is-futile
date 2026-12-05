# Testing against a fake device on a pty (no hardware, CI-friendly)

The goal is for the real transport, the same `serialx.open_serial_connection(path, …)` the service uses, to open a tty path whose other end is a fake Denon in the test process. Everything below was run on Linux 6.18 with CPython 3.14.6, pytest 9.2 and pytest-asyncio 1.5 (`asyncio_mode = "auto"`, as in this repo's `pyproject.toml`). Scripts and output are in [experiments.md](./experiments.md).

## Option A (recommended): `os.openpty()` in-process

`os.openpty()` returns `(master_fd, slave_fd)`. `os.ttyname(slave_fd)` gives `/dev/pts/N`, which any serial library can open as if it were `/dev/ttyUSB0`. The fake device reads and writes the master fd. It needs no external binary, it is fast (0.08 s for three tests), and it runs anywhere `/dev/ptmx` exists: Linux CI runners and Docker containers with the default `/dev/pts` mount. The fixture below passed with `-W error::ResourceWarning`:

```python
import asyncio, errno, os
from collections.abc import AsyncIterator, Callable
import pytest, serialx

class FakeAmp:
    """Device end of a pty pair. The code under test opens `path` like a real tty."""

    def __init__(self, respond: Callable[[bytes], list[bytes]]) -> None:
        self.master, self._slave = os.openpty()   # hold the slave so master reads don't EIO
        self.path = os.ttyname(self._slave)
        os.set_blocking(self.master, False)
        self.received: list[bytes] = []
        self._buf = b""
        self._respond = respond
        self._loop = asyncio.get_running_loop()
        self._loop.add_reader(self.master, self._on_readable)

    def _on_readable(self) -> None:
        try:
            data = os.read(self.master, 1024)
        except OSError as exc:                 # EIO: no slave open any more; stop or busy-loop
            if exc.errno == errno.EIO:
                self._loop.remove_reader(self.master)
                return
            raise
        self._buf += data
        while b"\r" in self._buf:
            line, self._buf = self._buf.split(b"\r", 1)
            self.received.append(line)
            for reply in self._respond(line):
                os.write(self.master, reply)

    def push(self, data: bytes) -> None:       # unsolicited event (front-panel knob, etc.)
        os.write(self.master, data)

    def unplug(self) -> None:                  # master close == tty hangup == USB pull
        self._loop.remove_reader(self.master)
        os.close(self.master)
        self.master = -1

    def close(self) -> None:
        if self.master >= 0:
            self.unplug()
        os.close(self._slave)

@pytest.fixture
async def amp() -> AsyncIterator[FakeAmp]:
    fake = FakeAmp(lambda line: [b"PWON\r"] if line == b"PW?" else [])
    yield fake
    fake.close()

async def test_unplug(amp: FakeAmp) -> None:
    reader, writer = await serialx.open_serial_connection(amp.path, baudrate=9600)
    amp.unplug()
    with pytest.raises(OSError) as info:
        await asyncio.wait_for(reader.readuntil(b"\r"), 1)
    assert info.value.errno == errno.EIO
    writer.close()
    with pytest.raises(OSError):
        await writer.wait_closed()
    with pytest.raises(FileNotFoundError):     # node is gone, like a pulled adapter
        await serialx.open_serial_connection(amp.path, baudrate=9600)
```

Why closing the master is a faithful unplug: in `drivers/tty/pty.c`, `pty_close()` for the master calls `devpts_pty_kill(...)`, which removes `/dev/pts/N`, and then `tty_vhangup(tty->link)`. That is the same `tty_vhangup` family that `usb_serial_disconnect()` triggers through `tty_port_tty_vhangup` (see [disconnect-and-flush.md](./disconnect-and-flush.md)). The client sees the same hung-up file operations (read returns 0, write returns EIO) and the node disappears. All five candidate libraries behaved the same whether I closed the master or forced `ioctl(TIOCVHANGUP)`. `TIOCVHANGUP` needs `CAP_SYS_ADMIN`, so prefer closing the master in CI.

Use a symlink to model the udev by-id path and a replug. Point `tmp_path / "ttyAMP"` at `/dev/pts/N`. To "replug", create a new pty and re-point the symlink. That was tested: serialx reopened through the re-pointed link and read the new device's line.

## Option B: socat null-modem pair

```
socat -d -d pty,raw,echo=0,link=/tmp/x/ttyAMP pty,raw,echo=0,link=/tmp/x/ttyDEV
```

This gives two linked ptys with stable symlink names. The service opens `ttyAMP`, and the fake device opens `ttyDEV` through any serial library. That was tested: request and reply worked, a line split across two writes was reassembled by `readuntil`, and `proc.terminate()` produced `OSError(EIO)` on the client and **removed both symlinks**.

Gotchas:

- socat creates the links asynchronously after it starts, so poll for them (or wait for socat's `-d -d` "N PTY is" / "starting data transfer loop" stderr lines) before opening.
- It needs the `socat` binary on the runner (`apt-get install socat`). serialx's own CI uses socat pairs ("CI runs tests using both `socat` virtual PTYs (Linux/macOS) and socket-based serial pairs", [serialx README](https://github.com/puddly/serialx)). Its fixture runs two socat processes bridged by a UNIX socket "so that killing one socat process closes its PTY and propagates EOF to the other" (`tests/common.py` `create_socat_pair`). Its test quirk table marks socat pairs as `NO_RTS_CTS`, `NO_DTR_DSR`, `NO_RESET_WRITE_BUFFER`, `NO_EXCLUSIVITY` and `NO_BUFFER_CONTROL`.
- Each test spawns a process, which is slower and needs process cleanup. Option A covers everything this project needs. Keep socat for manual poking, for example running `miniterm`/`picocom` on one end while the service runs on the other.

## Option C: skip the tty entirely

- serialx accepts `socket://host:port` URLs (pyserial too). A fake device can be an `asyncio.start_server`. This tests the parser but not tty behaviour (termios, hangup, the node vanishing).
- For pure protocol and parser unit tests, inject a `(StreamReader, StreamWriter)` pair, or feed `StreamReader.feed_data()` directly, and keep pty tests for the transport and reconnect layer.

## pty and termios gotchas (each one observed)

1. **A fresh pty slave is in cooked mode.** Defaults on Linux: `ICANON`, `ECHO`, `ICRNL` and `OPOST` are all on. In that state:
   - a `b"PWON\r"` written by the device arrives at the slave as `b"PWON\n"` (ICRNL);
   - nothing is readable until a newline (ICANON);
   - the master sees its own bytes echoed back as `b"PWON\r\n"` (ECHO plus ONLCR).

   Every library tested switches the slave to raw on open (after open: `ICRNL=False OPOST=False ICANON=False ECHO=False`, speed `B9600`). A raw-fd implementation must do `tty.cfmakeraw` itself, or a CR-terminated protocol breaks silently.
2. **Bytes written before the client opens are flushed.** Both pyserial and serialx run `tcflush` on open, so a line the fake device sends early never arrives. Worse, while the slave is still cooked, the device's early bytes are **echoed back to the master**, where a naive fake could parse them as a command. Rule: the fake device only speaks after the client has spoken, or after a handshake. To push an unsolicited event, first do a round trip (for example `PW?`) so you know the client is up.
3. **A master read with no slave open returns `EIO`.** This was tested: `os.read(master)` raised `OSError(EIO)` after the only slave fd closed, and worked again once a slave reopened. With `add_reader` on the master, that EIO makes the fd readable forever and **busy-loops** unless you remove the reader. Either hold your own slave fd for the fixture's lifetime (as above) or remove the reader on EIO.
4. **Baud rate is not simulated.** `tcsetattr(B9600)` is accepted and read back, but 960 bytes wrote and drained in 0.03 ms (a real 9600 8N1 line needs about 1000 ms). `tcdrain` on a pty returns at once even when the master hasn't read anything. Any test of command-spacing or timeout logic needs an injected clock, or explicit sleeps in the fake device. It cannot rely on the pty for timing.
5. **Modem-control ioctls fail.** `TIOCMGET` on a pty returns `ENOTTY`. pyserial ignores `EINVAL`/`ENOTTY` when setting DTR/RTS on open, and serialx logs `ENOTTY` at debug level. Both opened ptys fine. A raw implementation that sets DTR must tolerate it.
6. **Low-latency ioctl.** serialx's `TIOCSSERIAL` low-latency call gets `ENOTTY` on a pty and is ignored. That is fine, but it means the pty never exercises the EPERM path that bit Raspberry Pi UARTs ([serialx#141](https://github.com/puddly/serialx/issues/141)).
7. **Exclusivity works on ptys.** serialx's default `flock` made a second serialx open fail with `OSError(EBUSY)`. pyserial-asyncio-fast's default open (no `exclusive`) still succeeded alongside it, because `flock` is advisory. With `exclusive=True` it failed with `SerialException(errno=11)`.
8. **The pty write buffer is finite.** The slave accepted 21,504 bytes with nobody reading the master before `EAGAIN`. That is irrelevant for short commands, but a test that never drains the master can stall a large write.
9. **`wait_closed()` re-raises the disconnect error** in serialx and pyserial-asyncio-fast. Test teardown and production close paths should `contextlib.suppress(OSError)`.
10. **macOS is unverified.** This repo locks for `darwin/arm64` too, so developers may run tests on a Mac. macOS pty semantics differ: device names are `/dev/ttysNNN`, and I believe master-close hangup and node removal behave differently. I could not test that here. serialx claims socat-pty CI on macOS. Mark the pty unplug and node-vanishes tests `skipif(sys.platform != "linux")` until someone checks them on a Mac.

## pytest-asyncio notes

- The fixture above is an `async def` fixture, so `asyncio.get_running_loop()` inside `FakeAmp.__init__` gets the test's loop. With `asyncio_default_fixture_loop_scope = "function"` (this repo's setting), fixture and test share a loop. That was tested.
- Always wrap reads in `asyncio.wait_for(..., 1)` so a protocol bug fails the test instead of hanging the suite. serialx's own suite uses `pytest-timeout` (`timeout = 20` in its `pyproject.toml`), and that is worth adding here.
- Close everything in teardown: the writer, then `wait_closed` (suppressing `OSError`), then the master and slave fds. Run with `-W error::ResourceWarning` to catch leaked transports. serialx warns `unclosed transport` from `__del__`.
