#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

# Headless UI smoke test (test/ui_smoke) against a DESTDIR install in
# BUILD_DIR/smoke-install; screenshots and PDFs go to BUILD_DIR/screenshots.
#
#   run-ui-smoke.sh BUILD_DIR PKGDATADIR    (PKGDATADIR: prefix/datadir/exqui)
#
# Locale-independent (UI texts compared with _() of the English ones).
# Default de_DE.UTF-8: decimal comma and longer texts exercise more than C;
# override with EXQUI_SMOKE_LANG.

set -euo pipefail

build_dir=$(realpath "$1")
pkgdatadir=$2
source_root=$(realpath "$(dirname "$0")/..")

if ! command -v gtk4-broadwayd >/dev/null; then
    echo "gtk4-broadwayd not found: skipping the UI smoke test" >&2
    exit 77  # meson: skipped
fi

# test/examples is not in git
python3 "$source_root/test/examples/generate.py" --missing >/dev/null

destdir="$build_dir/smoke-install"
rm -rf "$destdir"
meson install -C "$build_dir" --destdir "$destdir" --quiet >/dev/null

# own display number for parallel runs
display=":$((50 + $$ % 100))"
gtk4-broadwayd "$display" >/dev/null 2>&1 &
broadway=$!
trap 'kill "$broadway" 2>/dev/null || true' EXIT
sleep 1

LANG=${EXQUI_SMOKE_LANG:-de_DE.UTF-8} LC_ALL= \
    GDK_BACKEND=broadway BROADWAY_DISPLAY="$display" \
    python3 "$source_root/test/ui_smoke" "$destdir$pkgdatadir" "$build_dir/screenshots"
