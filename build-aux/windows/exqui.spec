# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

# Bundles the Meson install in EXQUI_STAGE; sys._MEIPASS mirrors its share/.

import os
import sys
from pathlib import Path

stage = Path(os.environ["EXQUI_STAGE"])
icon = os.environ.get("EXQUI_ICON")
root = Path(SPECPATH).parents[1]  # noqa: F821  (set by PyInstaller)
share = stage / "share"
pkgdatadir = share / "exqui"
package = pkgdatadir / "exqui"

# some modules are imported lazily
hiddenimports = sorted(
    ".".join(("exqui", *path.relative_to(package).with_suffix("").parts)).removesuffix(".__init__")
    for path in package.rglob("*.py")
)
hiddenimports += [f"gi.repository.{ns}" for ns in ("Adw", "Gsk", "Graphene", "PangoCairo")]

datas = [
    (str(pkgdatadir / "exqui.gresource"), "share/exqui"),
    (str(share / "icons" / "hicolor"), "share/icons/hicolor"),
]
for catalog in (share / "locale").glob("*/LC_MESSAGES/exqui.mo"):
    datas.append((str(catalog), catalog.parent.relative_to(stage).as_posix()))

languages = [
    line.strip()
    for line in (root / "po" / "LINGUAS").read_text().splitlines()
    if line.strip() and not line.startswith("#")
]

sys.path.insert(0, str(pkgdatadir))

a = Analysis(  # noqa: F821
    [str(pkgdatadir / "exqui-windows.py")],
    pathex=[str(pkgdatadir)],
    datas=datas,
    hiddenimports=hiddenimports,
    hooksconfig={
        "gi": {
            "module-versions": {"Gtk": "4.0", "Gdk": "4.0", "Gsk": "4.0"},
            "icons": ["Adwaita", "hicolor"],
            "themes": [],
            "languages": ["en_GB", *languages],
        },
    },
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="exqui",
    console=False,
    icon=icon,
)
coll = COLLECT(exe, a.binaries, a.datas, name="exqui")  # noqa: F821
