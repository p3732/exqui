# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""`python3 test/ui_smoke <pkgdatadir> <outdir>`: see __init__.py."""

import os
import sys

# import the package from the parent dir so relative imports work
sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from ui_smoke import main

sys.exit(main(sys.argv[1:]))
