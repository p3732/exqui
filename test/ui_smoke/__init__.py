"""Headless UI smoke test: drives the real window, writes screenshots.

Usage (after `meson install -C _build`):
    gtk4-broadwayd :5 &
    GDK_BACKEND=broadway BROADWAY_DISPLAY=:5 \
        python3 test/ui_smoke _install/share/exqui _build/screenshots

The steps are generator functions `<area>.<step>(ctx)` in the modules of this
package; runner.STEPS lists them in the order they run.
"""

import gettext
import locale
import os
import sys


def main(argv):
    """Prepare the process for Exqui, then run all steps; returns the exit status."""
    pkgdatadir, outdir = argv
    locale.setlocale(locale.LC_ALL, "")  # run with e.g. LANG=de_DE.UTF-8
    # the installed translations, as src/exqui.in binds them: checks compare with _("…") of
    # the English texts, so they pass in any language (English without a catalog)
    localedir = os.path.join(os.path.dirname(os.path.abspath(pkgdatadir)), "locale")
    locale.bindtextdomain("exqui", localedir)
    locale.textdomain("exqui")
    gettext.install("exqui", localedir, names=["ngettext"])
    os.environ["GSETTINGS_BACKEND"] = "memory"  # keep the user's real settings untouched
    sys.path.insert(1, pkgdatadir)
    os.makedirs(outdir, exist_ok=True)

    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("Graphene", "1.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gio

    Gio.Resource.load(os.path.join(pkgdatadir, "exqui.gresource"))._register()

    from . import runner  # imports Exqui, which needs all of the above

    return runner.run(outdir)
