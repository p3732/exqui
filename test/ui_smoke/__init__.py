# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Headless UI smoke test: drives the real window, writes screenshots.

Usage (after `meson install -C _build`):
    gtk4-broadwayd :5 &
    GDK_BACKEND=broadway BROADWAY_DISPLAY=:5 \
        python3 test/ui_smoke _install/share/exqui _build/screenshots

Steps: generator functions `<area>.<step>(ctx)`; runner.STEPS lists them in run order.
"""

import gettext
import locale
import os
import sys


def main(argv):
    """Prepare the process for Exqui, run all steps; returns the exit status."""
    pkgdatadir, outdir = argv
    locale.setlocale(locale.LC_ALL, "")  # run with e.g. LANG=de_DE.UTF-8
    # as src/exqui.in: checks compare with _("…") of English texts, so they pass in any language
    localedir = os.path.join(os.path.dirname(os.path.abspath(pkgdatadir)), "locale")
    locale.bindtextdomain("exqui", localedir)
    locale.textdomain("exqui")
    gettext.install("exqui", localedir, names=["ngettext"])
    os.environ["GSETTINGS_BACKEND"] = "memory"  # keep real settings untouched
    sys.path.insert(1, pkgdatadir)
    os.makedirs(outdir, exist_ok=True)

    from gi.repository import Gio

    Gio.Resource.load(os.path.join(pkgdatadir, "exqui.gresource"))._register()

    from . import runner  # imports Exqui: needs all of the above

    return runner.run(outdir)
