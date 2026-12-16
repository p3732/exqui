# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""core/ may use only display-free GLib, GObject and Gio, no GTK stack (Gtk, Gdk, Adw, Pango, …):
testable without a display, usable without the UI."""

import ast

import pytest
from helpers import SRC

ALLOWED = {"GLib", "GObject", "Gio"}

FILES = sorted((SRC / "core").rglob("*.py"))


def _gi_modules(tree: ast.AST) -> set[str]:
    used = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "gi.repository":
            used |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("gi.repository."):
            used.add(node.module.split(".", 3)[2])
        elif isinstance(node, ast.Import):
            used |= {
                a.name.split(".", 3)[2] for a in node.names if a.name.startswith("gi.repository.")
            }
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "require_version":
            used.add(ast.literal_eval(node.args[0]))
    return used


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(SRC)))
def test_only_display_free_gi_modules(path):
    used = _gi_modules(ast.parse(path.read_text(encoding="utf-8")))
    assert used <= ALLOWED, f"{sorted(used - ALLOWED)} needs the UI layer"
