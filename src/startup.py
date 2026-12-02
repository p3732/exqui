"""Process setup shared by the launchers (src/exqui.in, src/exqui-windows.py.in):
translations, the GResource bundle, then the application.

Imports only the standard library at module level: the builtins `_` and
`ngettext` that the rest of Exqui uses exist only after `setup_translations`.
"""

import gettext
import locale
import os
import sys

DOMAIN = "exqui"
_LANGUAGE_VARIABLES = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")


def _windows_language() -> None:
    """Python's gettext and GTK's libintl pick the language from the variables
    above, which Windows does not set: use the Windows display language."""
    if any(os.environ.get(name) for name in _LANGUAGE_VARIABLES):
        return
    import ctypes

    name = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    if name:
        os.environ["LANG"] = name


def _bind_libintl(localedir: str) -> None:
    """Point GTK's libintl (it translates the Blueprint templates) at our
    catalogs; Python's locale module offers bindtextdomain only on Unix.
    Call after GLib is loaded, so the libintl GTK uses is the one found."""
    import ctypes

    for dll in ("libintl-8.dll", "intl.dll"):
        try:
            intl = ctypes.CDLL(dll)
            break
        except OSError:
            continue
    else:
        return

    def function(name: str):
        return getattr(intl, "libintl_" + name, None) or getattr(intl, name, None)

    wbind, bind = function("wbindtextdomain"), function("bindtextdomain")
    codeset, textdomain = function("bind_textdomain_codeset"), function("textdomain")
    if (wbind is None and bind is None) or codeset is None or textdomain is None:
        return
    domain = DOMAIN.encode()
    if wbind is not None:  # gettext ≥ 0.21: wide path, any characters
        wbind.argtypes = (ctypes.c_char_p, ctypes.c_wchar_p)
        wbind.restype = ctypes.c_void_p
        wbind(domain, localedir)
    else:
        bind.argtypes = (ctypes.c_char_p, ctypes.c_char_p)
        bind.restype = ctypes.c_char_p
        bind(domain, localedir.encode("mbcs"))
    for func in (codeset, textdomain):
        func.restype = ctypes.c_char_p
    codeset(domain, b"UTF-8")
    textdomain(domain)


def setup_translations(localedir: str) -> None:
    """Install the builtins `_` and `ngettext` and bind the C library's
    gettext (used by GtkBuilder) to the same catalogs."""
    if sys.platform == "win32":
        _windows_language()
        from gi.repository import GLib  # noqa: F401  loads libintl-8.dll

        _bind_libintl(localedir)
    else:
        locale.bindtextdomain(DOMAIN, localedir)
        locale.textdomain(DOMAIN)
    gettext.install(DOMAIN, localedir, names=["ngettext"])


def run(version: str, pkgdatadir: str, localedir: str) -> int:
    """Start Exqui with its data in pkgdatadir and catalogs in localedir."""
    setup_translations(localedir)

    from gi.repository import Gio

    Gio.Resource.load(os.path.join(pkgdatadir, "exqui.gresource"))._register()

    from . import main

    return main.main(version)
