#!/usr/bin/env bash
# Windows build in an MSYS2 UCRT64 shell (packages: install-deps.sh):
#   1. Meson installs Exqui into a staging prefix
#   2. PyInstaller bundles it with Python, GTK and libadwaita (exqui.spec)
#   3. GSettings schemas compiled into the bundle, sanity checks, start test
#   4. portable zip + NSIS installer (installer.nsi)
# Output: _windows/exqui-<version>-portable.zip, _windows/exqui-<version>-setup.exe
set -euo pipefail

if [[ "${MSYSTEM:-}" != UCRT64 ]]; then
    echo "Run this in an MSYS2 UCRT64 shell." >&2
    exit 1
fi

cd "$(dirname "$0")/../.."
here=build-aux/windows
out=$PWD/_windows
stage=$out/stage
rm -rf "$out"
mkdir -p "$out"

echo "== Meson"
meson setup "$out/build" --prefix="$stage" --buildtype=release
meson install -C "$out/build"
version=$(meson introspect --projectinfo "$out/build" |
    python -c 'import json, sys; print(json.load(sys.stdin)["version"])')

echo "== PyInstaller"
rsvg-convert -w 256 -h 256 data/icons/hicolor/scalable/apps/io.github.p3732.exqui.svg \
    -o "$out/exqui.png"
python -c 'import sys; from PIL import Image
Image.open(sys.argv[1]).save(sys.argv[2], sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])' \
    "$out/exqui.png" "$out/exqui.ico"
EXQUI_STAGE=$stage EXQUI_ICON=$out/exqui.ico pyinstaller --noconfirm \
    --distpath "$out/dist" --workpath "$out/pyinstaller" "$here/exqui.spec"

app=$out/dist/exqui
data=$app/_internal

echo "== GSettings schemas"
# all of the prefix's schemas (GTK's own are needed, e.g. by the colour
# chooser) plus ours, compiled together: a missing schema aborts the app
schemas=$data/share/glib-2.0/schemas
mkdir -p "$schemas"
cp "$MINGW_PREFIX"/share/glib-2.0/schemas/*.xml "$schemas"/
cp "$stage"/share/glib-2.0/schemas/*.gschema.xml "$schemas"/
glib-compile-schemas --strict "$schemas"

echo "== Checks"
missing=0
for typelib in Gtk-4.0 Gdk-4.0 Gsk-4.0 Graphene-1.0 Adw-1 Pango-1.0 PangoCairo-1.0 Gio-2.0; do
    if ! find "$data" -name "$typelib.typelib" | grep -q .; then
        echo "missing typelib: $typelib" >&2
        missing=1
    fi
done
for dll in libgtk-4-1.dll libadwaita-1-0.dll libintl-8.dll; do
    if ! find "$data" -name "$dll" | grep -q .; then
        echo "missing library: $dll" >&2
        missing=1
    fi
done
for file in share/exqui/exqui.gresource share/glib-2.0/schemas/gschemas.compiled; do
    [[ -e "$data/$file" ]] || { echo "missing: $file" >&2; missing=1; }
done
((missing == 0)) || exit 1

# starts Python, loads GTK, libadwaita, the gresource and every module, then
# prints the help (to no console: only the exit code counts)
"$app/exqui.exe" --help
echo "start test passed"

echo "== Packages"
python - "$app" "$out/exqui-$version-portable.zip" <<'EOF'
import pathlib, sys, zipfile
app, target = pathlib.Path(sys.argv[1]), sys.argv[2]
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
    for path in sorted(app.rglob("*")):
        z.write(path, pathlib.Path("Exqui") / path.relative_to(app))
EOF
makensis -V2 -DVERSION="$version" -DSOURCE="$(cygpath -w "$app")" \
    -DICON="$(cygpath -w "$out/exqui.ico")" \
    -DOUTFILE="$(cygpath -w "$out/exqui-$version-setup.exe")" "$(cygpath -w "$here/installer.nsi")"
ls -l "$out"/*.zip "$out"/*.exe
