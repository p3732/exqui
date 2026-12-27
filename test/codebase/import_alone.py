# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""`python3 import_alone.py <module>…`: imports each exqui module in a process of its own.

Prints {module: error output, "" if it imports} as JSON. The processes are forked once the
slow third-party libraries are loaded, but before any exqui module is. Not for Windows (no fork).
"""

import importlib
import json
import os
import pathlib
import sys
import tempfile
import traceback

LIBRARIES = ("gi.repository.Gio", "gi.repository.GObject", "openpyxl", "xlsxwriter")


def import_and_exit(module: str, log):
    """In the forked process: import `module`, errors go to `log`."""
    os.dup2(log.fileno(), sys.stderr.fileno())
    status = 1
    try:
        importlib.import_module(module)
        status = 0
    except BaseException:  # noqa: BLE001  (SystemExit as well)
        traceback.print_exc()
    finally:
        sys.stderr.flush()
        os._exit(status)


def main(modules: list[str]) -> dict[str, str]:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
    importlib.import_module("conftest")  # makes src/ the package exqui
    for name in LIBRARIES:
        importlib.import_module(name)
    loaded = [name for name in sys.modules if name.startswith("exqui.")]
    assert not loaded, f"already loaded, import cycles would go unnoticed: {loaded}"

    results = {}
    running = {}  # process id: (module, log)

    def finish_one():
        pid, status = os.wait()
        module, log = running.pop(pid)
        with log:
            log.seek(0)
            results[module] = (log.read().strip() or f"wait status {status}") if status else ""

    for module in modules:
        if len(running) >= (os.cpu_count() or 2):
            finish_one()
        log = tempfile.TemporaryFile("w+", encoding="utf-8")
        pid = os.fork()
        if pid == 0:
            import_and_exit(module, log)
        running[pid] = module, log
    while running:
        finish_one()
    return results


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:])))
