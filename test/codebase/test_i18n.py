# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Translatable texts use the builtins _ and ngettext; a local `_` (`lambda *_:`, `for _ in`)
shadows the builtin."""

import ast

from helpers import SRC, syntax_tree

FILES = sorted(SRC.rglob("*.py"))


def _has_underscore_parameter(node) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return False
    a = node.args
    params = a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]
    return any(p is not None and p.arg == "_" for p in params)


def _scan(node, found: list) -> tuple[bool, bool]:
    """(assigns `_`, calls `_`) anywhere in `node`; functions binding and calling it go to `found`.

    One pass for all nesting levels. A parameter `_` counts only for its own function.
    """
    assigns = isinstance(node, ast.Name) and node.id == "_" and isinstance(node.ctx, ast.Store)
    calls = isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_"
    for child in ast.iter_child_nodes(node):
        child_assigns, child_calls = _scan(child, found)
        assigns |= child_assigns
        calls |= child_calls
    if calls and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        if assigns or _has_underscore_parameter(node):
            found.append(node)
    return assigns, calls


def test_underscore_not_shadowed_where_texts_are_translated():
    problems = []
    for path in FILES:
        found = []
        _scan(syntax_tree(path), found)
        for node in sorted(found, key=lambda n: n.lineno):
            name = getattr(node, "name", "lambda")
            problems.append(f"{path.relative_to(SRC)}:{node.lineno} {name}")
    assert not problems, problems


def test_marked_files_are_in_potfiles():
    listed = set((SRC.parent / "po" / "POTFILES.in").read_text(encoding="utf-8").split())
    missing = []
    for path in FILES:
        if any(
            isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name)
            and c.func.id in ("_", "ngettext")
            for c in ast.walk(syntax_tree(path))
        ):
            rel = str(path.relative_to(SRC.parent))
            if rel not in listed:
                missing.append(rel)
    assert not missing, missing
