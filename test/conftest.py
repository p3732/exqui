# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Make src/ importable as the `exqui` package."""

import gettext
import importlib.util
import pathlib
import sys

SRC = pathlib.Path(__file__).resolve().parent.parent / "src"

# as in the launcher; no catalog, so texts stay English
gettext.install("exqui", names=["ngettext"])

if "exqui" not in sys.modules:
    spec = importlib.util.spec_from_file_location(
        "exqui", SRC / "__init__.py", submodule_search_locations=[str(SRC)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["exqui"] = module
    spec.loader.exec_module(module)


def pytest_configure(config):
    """Generate missing example files before collection (test_examples.py lists them at import)."""
    spec = importlib.util.spec_from_file_location(
        "exqui_examples", pathlib.Path(__file__).resolve().parent / "examples" / "generate.py"
    )
    examples = importlib.util.module_from_spec(spec)
    sys.modules["exqui_examples"] = examples
    spec.loader.exec_module(examples)
    examples.generate(missing_only=True)
