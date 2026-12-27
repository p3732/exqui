# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Every GTK-free module imports alone (catches cycles a normal import order hides)."""

import json
import os
import pathlib
import subprocess
import sys

import pytest
from helpers import SRC, TESTS

MODULES = sorted(
    "exqui." + ".".join(path.relative_to(SRC).with_suffix("").parts)
    for path in (SRC / "core").rglob("*.py")
    if path.name != "__init__.py"
)


def _import_in_forks() -> dict[str, str]:
    """{module: error output}, see import_alone.py."""
    script = pathlib.Path(__file__).with_name("import_alone.py")
    run = subprocess.run([sys.executable, script, *MODULES], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _import_in_new_interpreters() -> dict[str, str]:
    """{module: error output}, one interpreter per CPU in parallel (slower, but needs no fork)."""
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
        failed = process.returncode != 0
        results[module] = (err.strip() or f"exit status {process.returncode}") if failed else ""
        del running[module]
    return results


@pytest.fixture(scope="module")
def import_errors() -> dict[str, str]:
    return _import_in_forks() if hasattr(os, "fork") else _import_in_new_interpreters()


@pytest.mark.parametrize("module", MODULES)
def test_module_imports_alone(module, import_errors):
    error = import_errors[module]
    assert not error, error.splitlines()[-1]
