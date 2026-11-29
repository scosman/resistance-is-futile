"""Install scripts and units: cheap consistency checks. The real install test is
tests/install/install_test.sh (Docker, slow, run by hand)."""

import re
import subprocess

import pytest

from stereo import doctor
from stereo.config import SOFTWARE_ROOT

INSTALL_SH = SOFTWARE_ROOT / "install.sh"
SCRIPTS = [
    INSTALL_SH,
    SOFTWARE_ROOT / "proxmox" / "create-container.sh",
    SOFTWARE_ROOT / "tests" / "install" / "install_test.sh",
    # Run by create-container.sh --lirc.
    SOFTWARE_ROOT / "irtx" / "deploy" / "host" / "install-host.sh",
    SOFTWARE_ROOT / "irtx" / "deploy" / "lxc" / "lirc-passthrough.sh",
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
    ]:
        assert re.search(rf"^{re.escape(line)}$", unit, re.MULTILINE), line
    assert re.search(r"^ExecStart=@UV@ run .* stereo run$", unit, re.MULTILINE)
    placeholders = set(re.findall(r"@[A-Z_]+@", unit))
    substituted = set(re.findall(r'"s\|(@[A-Z_]+@)\|', INSTALL_SH.read_text()))
    assert placeholders == substituted
