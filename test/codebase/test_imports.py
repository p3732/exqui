"""Every GTK-free module imports on its own (catches import cycles that
the import order of a normal run would hide)."""

import os
import subprocess
import sys

import pytest
from helpers import SRC, TESTS

MODULES = sorted(
    "exqui." + ".".join(path.relative_to(SRC).with_suffix("").parts)
    for path in (SRC / "core").rglob("*.py")
    if path.name != "__init__.py"
)


@pytest.fixture(scope="module")
def import_results() -> dict[str, subprocess.CompletedProcess]:
    """Import each module in a fresh interpreter, one per CPU in parallel."""
    pending = list(MODULES)
    running: dict[str, subprocess.Popen] = {}
    results = {}
    limit = max(2, (os.cpu_count() or 2))
    while pending or running:
        while pending and len(running) < limit:
            module = pending.pop()
            code = (
                f"import sys; sys.path.insert(0, {str(TESTS)!r}); "
                f"import conftest, importlib; importlib.import_module({module!r})"
            )
            running[module] = subprocess.Popen(
                [sys.executable, "-c", code],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
        module, process = next(iter(running.items()))
        _out, err = process.communicate()
        results[module] = subprocess.CompletedProcess(process.args, process.returncode, "", err)
        del running[module]
    return results


@pytest.mark.parametrize("module", MODULES)
def test_module_imports_alone(module, import_results):
    result = import_results[module]
    assert result.returncode == 0, result.stderr.strip().splitlines()[-1]
