"""`python3 test/ui_smoke <pkgdatadir> <outdir>`: see __init__.py."""

import os
import sys

# Run as a directory, Python puts this directory on the path; the package
# is imported from its parent instead, so its relative imports work.
sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from ui_smoke import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
