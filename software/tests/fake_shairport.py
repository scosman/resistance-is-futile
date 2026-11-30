"""Stand-in for `shairport-sync -c <conf>` in supervisor tests (stdlib only, run as a child).

Reads `pipe_name` from the config and runs a script from `<conf dir>/<key>.script`, where
`<key>` is the config file's stem. Sections separated by `---` lines script successive spawns:
the Nth spawn runs section N, and the last section repeats. The spawn count is kept in
`<conf dir>/<key>.runs`, and its pid is written to `<conf dir>/<key>.pid`. With no script the
fake just holds until signalled.

Commands, one per line:
    item <code> [text]   write an `ssnc` item (5.6.3 wire format) with `text` as its data
    stderr <text>        print a line to stderr
    env <NAME>           print `NAME=<value>` to stderr
    wait <file>          block until `<conf dir>/<file>` exists
    hold                 block until signalled
    ignore_term          ignore SIGTERM from here on
    exit <code>          exit with that code
Reaching the end of a section exits 0.
"""

import base64
import os
import re
import signal
import sys
import time
from pathlib import Path

SSNC = "73736e63"


def item_bytes(code: str, data: bytes = b"") -> bytes:
    """One metadata item exactly as shairport-sync 5.6.3 writes it (`metadata/pipe.c`)."""
    head = f"<item><type>{SSNC}</type><code>{code.encode().hex()}</code>"
    head += f"<length>{len(data)}</length>"
    if not data:
        return f"{head}</item>\n".encode()
    encoded = base64.b64encode(data).decode()
    return f'{head}\n<data encoding="base64">\n{encoded}</data></item>\n'.encode()


def _section(script: Path, runs_file: Path) -> list[str]:
    runs = int(runs_file.read_text()) if runs_file.exists() else 0
    runs_file.write_text(str(runs + 1))
    if not script.exists():
        return ["hold"]
    sections = re.split(r"^---\s*$", script.read_text(), flags=re.MULTILINE)
    return sections[min(runs, len(sections) - 1)].splitlines()


def main() -> int:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    conf = Path(sys.argv[sys.argv.index("-c") + 1])
    pipe_name = re.search(r'pipe_name = "([^"]+)";', conf.read_text())
    assert pipe_name, "no pipe_name in config"
    conf.with_suffix(".pid").write_text(str(os.getpid()))
    pipe = os.open(pipe_name[1], os.O_WRONLY)
    for line in _section(conf.with_suffix(".script"), conf.with_suffix(".runs")):
        command, _, arg = line.strip().partition(" ")
        match command:
            case "item":
                code, _, text = arg.partition(" ")
                os.write(pipe, item_bytes(code, text.encode()))
            case "stderr":
                print(arg, file=sys.stderr, flush=True)
            case "env":
                print(f"{arg}={os.environ.get(arg, '')}", file=sys.stderr, flush=True)
            case "wait":
                while not (conf.parent / arg).exists():
                    time.sleep(0.01)
            case "hold":
                while True:
                    time.sleep(3600)
            case "ignore_term":
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
            case "exit":
                return int(arg)
            case "":
                pass
            case _:
                raise SystemExit(f"fake_shairport: unknown command {line!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
