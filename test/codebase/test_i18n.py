# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Translatable texts use the builtins _ and ngettext; a local `_` (`lambda *_:`, `for _ in`)
shadows the builtin."""

import ast

from helpers import SRC


def _binds_underscore(node) -> bool:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        a = node.args
        params = a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]
        if any(p is not None and p.arg == "_" for p in params):
            return True
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id == "_" and isinstance(child.ctx, ast.Store):
            return True
    return False


def _calls_underscore(node) -> bool:
    return any(
        isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "_"
        for c in ast.walk(node)
    )


def test_underscore_not_shadowed_where_texts_are_translated():
    problems = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                and _binds_underscore(node)
                and _calls_underscore(node)
            ):
                name = getattr(node, "name", "lambda")
                problems.append(f"{path.relative_to(SRC)}:{node.lineno} {name}")
    assert not problems, problems


def test_marked_files_are_in_potfiles():
    listed = set((SRC.parent / "po" / "POTFILES.in").read_text(encoding="utf-8").split())
    missing = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(
            isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name)
            and c.func.id in ("_", "ngettext")
            for c in ast.walk(tree)
        ):
            rel = str(path.relative_to(SRC.parent))
            if rel not in listed:
                missing.append(rel)
    assert not missing, missing
