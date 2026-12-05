"""Policy (`stereo.control`, `stereo.ha`) sees the amp only through `stereo.amp.amp` and the
state model: the IR press logic, the serial driver and the transports are implementation details
below `Amp`."""

import ast
from pathlib import Path

import pytest

import stereo

PACKAGE = Path(stereo.__file__).parent
POLICY = ("control", "ha")
INTERNALS = (
    "stereo.amp.reconciler",
    "stereo.amp.ir_driver",
    "stereo.amp.driver",
    "stereo.amp.button",
    "stereo.ir",
    "stereo.serial",
)


def imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def is_internal(module: str) -> bool:
    return any(module == m or module.startswith(f"{m}.") for m in INTERNALS)


@pytest.mark.parametrize(
    "path",
    [p for package in POLICY for p in sorted((PACKAGE / package).rglob("*.py"))],
    ids=lambda p: str(p.relative_to(PACKAGE)),
)
def test_policy_does_not_import_amp_internals(path: Path) -> None:
    assert sorted(m for m in imported_modules(path) if is_internal(m)) == []


def test_the_check_sees_internal_imports(tmp_path: Path) -> None:
    source = tmp_path / "bad.py"
    source.write_text(
        "import stereo.ir.codes\n"
        "from stereo.amp import reconciler\n"
        "from stereo.amp.amp import Amp\n"
    )
    found = sorted(m for m in imported_modules(source) if is_internal(m))
    assert found == ["stereo.amp.reconciler", "stereo.ir.codes"]
