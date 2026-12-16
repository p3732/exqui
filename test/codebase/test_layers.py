# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""core/ layering (see Readme.md): modules import only from their own and lower layers.
Isolated units (each rule feature, each top-layer package) do not import each other.
Lazy imports count; `if TYPE_CHECKING:` imports do not."""

import ast
from fnmatch import fnmatch

import pytest
from helpers import SRC

CORE = SRC / "core"

# bottom to top
LAYERS = {
    "L0 foundation": ["", "base", "util"],  # "": core/__init__.py
    "L1 formula language and text": ["formula", "text"],
    "L2 document model": ["model"],
    "L3 evaluation": ["evaluation"],
    "L4 rule features": ["features", "registry"],
    "L5 view, editing and persistence": ["presentation", "editing", "fileio"],
    "L6 copies kept in step": ["sync"],  # uses editing and fileio
}


def _unit(module: str) -> str | None:
    """Unit that must not import another unit of its layer, or None."""
    if fnmatch(module, "features.*"):
        return module  # each rule feature
    package = module.split(".", 1)[0]
    return package if package in ("presentation", "editing", "fileio") else None


def _name(path) -> str:
    parts = list(path.relative_to(CORE).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


FILES = {_name(p): p for p in sorted(CORE.rglob("*.py"))}


def _layer(module: str) -> int:
    package = module.split(".", 1)[0]
    found = [i for i, packages in enumerate(LAYERS.values()) if package in packages]
    assert len(found) == 1, f"package {package!r} is in {len(found)} layers, needs exactly one"
    return found[0]


def _imports(module: str) -> set[str]:
    """core/ modules imported outside `if TYPE_CHECKING:`."""
    path = FILES[module]
    tree = ast.parse(path.read_text(encoding="utf-8"))
    typing_only = {
        id(n)
        for node in tree.body
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test)
        for n in ast.walk(node)
    }
    package = module.split(".") if path.name == "__init__.py" else module.split(".")[:-1]
    package = [p for p in package if p]
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or id(node) in typing_only:
            continue
        if node.level:
            base = package[: len(package) - node.level + 1]
            target = ".".join(base + ([node.module] if node.module else []))
        elif (node.module or "").startswith("exqui.core"):
            target = node.module.removeprefix("exqui.core").lstrip(".")
        else:
            continue
        for alias in node.names:
            sub = f"{target}.{alias.name}".lstrip(".")
            found.add(sub if sub in FILES else target)
    found.discard(module)
    return found


GRAPH = {module: _imports(module) for module in FILES}


@pytest.mark.parametrize("module", FILES, ids=lambda m: m or "core")
def test_imports_follow_layers(module):
    own, unit = _layer(module), _unit(module)
    names = list(LAYERS)
    bad = []
    for target in sorted(GRAPH[module]):
        layer = _layer(target)
        if layer > own:
            bad.append(f"{target} ({names[layer]})")
        elif layer == own and unit and _unit(target) not in (None, unit):
            bad.append(f"{target} (another unit of {names[own]})")
    assert not bad, f"{module} ({names[own]}) imports {', '.join(bad)}"
