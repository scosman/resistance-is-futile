# Experiments: the five candidates against a pty fake device

Run 2026-11-30 in a scratch uv project, outside the repo.

- **Environment:** CPython 3.14.6 (uv-managed), Linux 6.18.44, x86_64, socat 1.8.0.0.
- **Packages:** `serialx 1.15.1`, `pyserial-asyncio-fast 0.16`, `pyserial-asyncio 0.6`, `aioserial 1.3.1` (uv built it from the sdist), `pyserial 3.5`, `pytest 9.2.0`, `pytest-asyncio 1.5.0`.
- **Caveat:** no real FTDI adapter was available. "Unplug" is simulated by hanging up the pty. That uses the same kernel `tty_vhangup` path as a USB disconnect ([disconnect-and-flush.md](./disconnect-and-flush.md)), but it is not a real USB pull.

## 1. Request/reply, termios, and unplug for each library

The script opens `/dev/pts/N` at 9600. The library writes `PW?\r`, the fake device answers `PWON\r`, and the library reads until `\r`. Then the master closes (run 1) or the slave gets `ioctl(TIOCVHANGUP)` (run 2). After that the script tries a read, a write plus drain, and `close()` plus `wait_closed()`. The raw variant does `os.open` + `tty.cfmakeraw` + `CLOCAL|CREAD` + `B9600` + `tcflush`, then `connect_read_pipe`/`connect_write_pipe` on dup'd fds.

Output of run 1 (master close). Run 2 (vhangup) was identical apart from timing jitter:

```
== pyserial-asyncio-fast
  default slave termios: ICRNL=True OPOST=True ICANON=True ECHO=True speed=15/15 (B9600=13)
  after open termios:   ICRNL=False OPOST=False ICANON=False ECHO=False speed=13/13 (B9600=13)
  device got b'PW?\r'
  lib got b'PWON\r'
  read after unplug raised serial.serialutil.SerialException: SerialException('device reports readiness to read but returned no data (device disconnected or multiple access on port?)') after 0.000s
  writer.is_closing: True
  write after unplug raised SerialException: (same)
  wait_closed raised SerialException: (same)

== pyserial-asyncio
  (identical to pyserial-asyncio-fast)

== serialx
  default slave termios: ICRNL=True OPOST=True ICANON=True ECHO=True speed=15/15
  after open termios:   ICRNL=False OPOST=False ICANON=False ECHO=False speed=13/13
  device got b'PW?\r'
  lib got b'PWON\r'
  read after unplug raised builtins.OSError: OSError(5, 'device disconnected or in use by another process') after 0.000s
  writer.is_closing: True
  write after unplug raised OSError: OSError(5, 'device disconnected or in use by another process')
  wait_closed raised OSError: OSError(5, 'device disconnected or in use by another process')

== raw asyncio pipes
  after open termios:   ICRNL=False OPOST=False ICANON=False ECHO=False speed=13/13
  lib got b'PWON\r'
  read after unplug raised asyncio.exceptions.IncompleteReadError: IncompleteReadError('0 bytes read on a total of undefined expected bytes')
  writer.is_closing: False
  write after unplug raised ConnectionResetError: ConnectionResetError('Connection lost')
  wait_closed raised NotImplementedError: NotImplementedError()

== aioserial
  lib got b'PWON\r'
  read after unplug raised SerialException: SerialException('device reports readiness to read but returned no data (device disconnected or multiple access on port?)')
  write after unplug raised SerialException: SerialException('write failed: [Errno 5] Input/output error')
```

What the run shows:

- All the pyserial and serialx paths switch the tty to raw and B9600, and they detect the hangup within a millisecond.
- In serialx and both pyserial-asyncio variants, the error reaches read, write and `wait_closed`.
- The raw pipe approach sees a *clean EOF*, and its writer doesn't know it is closed until it writes.
- The `NotImplementedError` from `wait_closed` comes from pairing `StreamWriter` with `asyncio.streams.FlowControlMixin`, which has no close waiter. It is a pitfall of the raw approach, not a kernel behaviour.
- Running the same script under `python -W error -X dev` produced no warnings or slow-callback reports from any library.

## 2. Open errors, exclusivity, drain, pty quirks, replug

```
== open nonexistent path
  fast: serial.serialutil.SerialException errno=2 [Errno 2] could not open port /dev/ttyNOPE: [Errno 2] No such file or directory: '/dev/ttyNOPE'
     isinstance OSError: True
  serialx: builtins.FileNotFoundError errno=2 [Errno 2] No such file or directory: '/dev/ttyNOPE'
     isinstance OSError: True
== second open of same pty
  serialx second open: OSError [Errno 16] Serial port '/dev/pts/0' is already locked by another process
  fast (exclusive default None) second open while serialx holds flock: succeeded
  fast exclusive=True: SerialException [Errno 11] Could not exclusively lock port /dev/pts/0: [Errno 11] Resource temporarily unavailable
== drain() vs tcdrain on pty when nobody reads the master
  serialx drain(): 0.0000s (returns once handed to kernel)
  serialx transport.flush() (tcdrain): 0.0003s
  master read: b'MV45\r'
  raw termios.tcdrain on pty with 10 unread bytes: 0.0000s
== master read when no slave fd is open
  os.read(master) -> OSError errno=5 (Input/output error)
  after a slave reopen, master reads: b'hi\r'
== slave in default (cooked) mode: what CR becomes
  slave read (cooked, ICANON+ICRNL): b'PWON\n'
  master sees echo: b'PWON\r\n'
== replug simulation: re-point a symlink at a new pty
  first connection lost: [Errno 5] device disconnected or in use by another process
  reopened via symlink, got: b'PWON\r'
```

## 3. socat null-modem pair

```
socat -d -d pty,raw,echo=0,link=$D/ttyAMP pty,raw,echo=0,link=$D/ttyDEV
```

Both ends were opened with serialx. Output:

```
links: /dev/pts/0 /dev/pts/1
device got: b'PW?\r'
amp side got: b'PWON\r'
split line: b'MV45\r' b'MVMAX 98\r'        # device wrote b"MV4", slept 50 ms, wrote b"5\rMVMAX 98\r"
after socat killed: OSError: [Errno 5] device disconnected or in use by another process
links still exist? False False
```

## 4. pty timing and ioctls

```
960 bytes at 'B9600' written+drained in 0.02 ms (a real 9600 8N1 line needs ~1000 ms)
master got 960 bytes
TIOCMGET on pty: ENOTTY
slave write buffer filled after 21504 bytes with master unread
```

## 5. Bytes sent before the client opens

The device wrote `EARLY\r` to the master before the library opened the slave, then wrote `LATE\r` after:

```
serialx: first line seen = b'LATE\r'
pyserial-asyncio-fast: first line seen = b'LATE\r'
```

Both flush input on open.

## 6. pytest-asyncio fixture

A `FakeAmp` class and `amp` fixture (full code in [testing-with-ptys.md](./testing-with-ptys.md)) drove three tests against serialx:

- query and reply;
- set echo plus an unsolicited `MV50` push;
- unplug, which gives `OSError(EIO)`, then `wait_closed` raises, then a reopen raises `FileNotFoundError`.

They ran under `asyncio_mode=auto`, `asyncio_default_fixture_loop_scope=function` and `-W error::ResourceWarning`: `3 passed in 0.08s`.
