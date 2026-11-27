#!/usr/bin/env bash
# Headless UI smoke test (test/ui_smoke) against a private install of the
# build; registered in meson.build, so: meson test -C _build --suite ui
#
#   run-ui-smoke.sh BUILD_DIR PKGDATADIR
#
# PKGDATADIR is the configured prefix/datadir/exqui. The build is installed
# with DESTDIR below BUILD_DIR/smoke-install, so a real install is not
# touched. Screenshots and PDFs go to BUILD_DIR/screenshots.
#
# The checks work in any locale, with the installed translations (they compare
# UI texts with _() of the English ones). It runs in de_DE.UTF-8 by default (a
# decimal comma exercises more of the locale handling than the C/English
# defaults, and the German texts are longer); set EXQUI_SMOKE_LANG to run in
# another one, e.g. fr_FR.UTF-8 or ja_JP.UTF-8.

set -euo pipefail

build_dir=$(realpath "$1")
pkgdatadir=$2
source_root=$(realpath "$(dirname "$0")/..")

if ! command -v gtk4-broadwayd >/dev/null; then
    echo "gtk4-broadwayd not found: skipping the UI smoke test" >&2
    exit 77  # meson: skipped
fi

# example files the steps open (test/examples is not in git)
python3 "$source_root/test/examples/generate.py" --missing >/dev/null

destdir="$build_dir/smoke-install"
rm -rf "$destdir"
meson install -C "$build_dir" --destdir "$destdir" --quiet >/dev/null

# a display number of its own, so parallel runs do not meet
display=":$((50 + $$ % 100))"
gtk4-broadwayd "$display" >/dev/null 2>&1 &
broadway=$!
trap 'kill "$broadway" 2>/dev/null || true' EXIT
sleep 1

LANG=${EXQUI_SMOKE_LANG:-de_DE.UTF-8} LC_ALL= \
    GDK_BACKEND=broadway BROADWAY_DISPLAY="$display" \
    python3 "$source_root/test/ui_smoke" "$destdir$pkgdatadir" "$build_dir/screenshots"
