"""Install scripts and units: cheap consistency checks. The real install test is
tests/install/install_test.sh (Docker, slow, run by hand)."""

import re
import subprocess

import pytest

from stereo import doctor
from stereo.config import SOFTWARE_ROOT, SerialConfig

INSTALL_SH = SOFTWARE_ROOT / "install.sh"
PROXMOX = SOFTWARE_ROOT / "proxmox"
SERIAL_HOST = PROXMOX / "serial" / "host"
SERIAL_PASSTHROUGH = PROXMOX / "serial" / "lxc" / "serial-passthrough.sh"
SCRIPTS = [
    INSTALL_SH,
    SOFTWARE_ROOT / "proxmox" / "create-container.sh",
    SOFTWARE_ROOT / "tests" / "install" / "install_test.sh",
    # Run by create-container.sh --lirc.
    SOFTWARE_ROOT / "irtx" / "deploy" / "host" / "install-host.sh",
    SOFTWARE_ROOT / "irtx" / "deploy" / "lxc" / "lirc-passthrough.sh",
    # Run by create-container.sh --serial (the node script by its systemd unit).
    SERIAL_HOST / "install-host.sh",
    SERIAL_HOST / "stereo-denon-serial-node",
    SERIAL_PASSTHROUGH,
]
UNIT = SOFTWARE_ROOT / "systemd" / "stereo.service"


def _assignment(name: str) -> str:
    match = re.search(rf"^{name}=(\S+)$", INSTALL_SH.read_text(), re.MULTILINE)
    assert match, name
    return match[1]


def test_pinned_versions_match_doctor() -> None:
    assert _assignment("NQPTP_VERSION") == doctor.NQPTP_VERSION
    assert _assignment("SHAIRPORT_VERSION") == doctor.SHAIRPORT_VERSION


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_script_parses(script) -> None:
    assert script.stat().st_mode & 0o111, f"{script.name} is not executable"
    subprocess.run(["bash", "-n", str(script)], check=True)


def test_service_unit() -> None:
    unit = UNIT.read_text()
    for line in [
        "User=stereo",
        "Requires=nqptp.service",
        "StateDirectory=stereo",  # app.Paths reads $STATE_DIRECTORY / $RUNTIME_DIRECTORY
        "RuntimeDirectory=stereo",
        "WorkingDirectory=@SOFTWARE_DIR@",
        "Restart=always",
        "SupplementaryGroups=audio dialout",  # DACs; the Denon serial adapter
    ]:
        assert re.search(rf"^{re.escape(line)}$", unit, re.MULTILINE), line
    assert re.search(r"^ExecStart=@UV@ run .* stereo run$", unit, re.MULTILINE)
    placeholders = set(re.findall(r"@[A-Z_]+@", unit))
    substituted = set(re.findall(r'"s\|(@[A-Z_]+@)\|', INSTALL_SH.read_text()))
    assert placeholders == substituted


def test_install_adds_the_service_user_to_audio_and_dialout() -> None:
    assert re.search(r"^\s*usermod -a -G audio,dialout stereo$", INSTALL_SH.read_text(), re.M)


def test_serial_host_files_name_each_other() -> None:
    rule = (SERIAL_HOST / "70-stereo-denon-serial.rules.in").read_text()
    unit = (SERIAL_HOST / "stereo-denon-serial-node.service").read_text()
    install = (SERIAL_HOST / "install-host.sh").read_text()
    node = (SERIAL_HOST / "stereo-denon-serial-node").read_text()
    for match in [
        'ATTRS{idVendor}=="0403"',
        'ATTRS{idProduct}=="6001"',
        'ATTRS{serial}=="@SERIAL@"',
        'SYMLINK+="denon-serial"',
        'ENV{ID_MM_DEVICE_IGNORE}="1"',
        'ENV{SYSTEMD_WANTS}+="stereo-denon-serial-node.service"',
    ]:
        assert match in rule, match
    assert "ExecStart=/usr/local/sbin/stereo-denon-serial-node" in unit
    assert "NODE_SCRIPT=/usr/local/sbin/stereo-denon-serial-node" in install
    assert "UNIT=stereo-denon-serial-node.service" in install
    assert "RULE=/etc/udev/rules.d/70-stereo-denon-serial.rules" in install
    # The node the container sees, owned by its root:dialout under the create-container idmap.
    assert "dir=/var/lib/stereo-serial" in node and "chown 100000:100020" in node
    assert "lxc.idmap: g 0 100000 29" in (PROXMOX / "create-container.sh").read_text()


def test_serial_device_default_is_the_container_node() -> None:
    assert SerialConfig().device == "/dev/stereo-serial/denon-serial"
    assert "dev/stereo-serial none bind,optional,create=dir" in SERIAL_PASSTHROUGH.read_text()


def test_serial_passthrough_adds_its_lines_before_snapshots_once(tmp_path) -> None:
    conf = tmp_path / "120.conf"
    conf.write_text("arch: amd64\nhostname: stereo\n\n[before-serial]\narch: amd64\n")
    env = {"PATH": "/usr/bin:/bin", "PVE_LXC_DIR": str(tmp_path)}
    for _ in range(2):
        done = subprocess.run(
            [str(SERIAL_PASSTHROUGH), "120"], env=env, capture_output=True, text=True, check=True
        )
        assert "configured" in done.stdout
    assert conf.read_text() == (
        "arch: amd64\nhostname: stereo\n\n"
        "lxc.cgroup2.devices.allow: c 188:* rwm\n"
        "lxc.mount.entry: /var/lib/stereo-serial dev/stereo-serial none bind,optional,create=dir\n"
        "[before-serial]\narch: amd64\n"
    )


def test_serial_passthrough_needs_the_container_config(tmp_path) -> None:
    env = {"PATH": "/usr/bin:/bin", "PVE_LXC_DIR": str(tmp_path)}
    done = subprocess.run([str(SERIAL_PASSTHROUGH), "999"], env=env, capture_output=True)
    assert done.returncode == 1 and b"no container config" in done.stderr


@pytest.mark.parametrize(
    ("args", "code", "text"),
    [
        (["--help"], 0, "--serial-number X"),
        (["--bogus"], 1, "unknown option: --bogus"),
        (["--serial-number"], 1, "--serial-number needs a value"),
    ],
)
def test_serial_install_host_arguments(args: list[str], code: int, text: str) -> None:
    done = subprocess.run(
        [str(SERIAL_HOST / "install-host.sh"), *args], capture_output=True, text=True
    )
    assert done.returncode == code and text in done.stdout + done.stderr


def test_create_container_serial_options() -> None:
    script = str(PROXMOX / "create-container.sh")
    usage = subprocess.run([script, "--help"], capture_output=True, text=True, check=True)
    assert "--serial sets up the FTDI" in usage.stdout
    assert "Options: --bridge" in usage.stdout  # the whole header, not a fixed line range
    args = ["--ctid", "1", "--ip", "10.0.0.2/24", "--gw", "10.0.0.1", "--serial-number", "X"]
    done = subprocess.run([script, *args], capture_output=True, text=True)
    assert done.returncode == 1 and "--serial-number needs --serial" in done.stderr
