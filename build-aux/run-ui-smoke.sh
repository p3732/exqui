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
#
# The steps run split across EXQUI_SMOKE_JOBS processes (default: one per CPU,
# up to 10), each with its own display; their outputs follow one another.
# BUILD_DIR/smoke-times keeps the step times, to split the steps evenly next time.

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

# this build's GSettings schema, not one installed on the system
export GSETTINGS_SCHEMA_DIR="$destdir$(dirname "$pkgdatadir")/glib-2.0/schemas"
glib-compile-schemas "$GSETTINGS_SCHEMA_DIR"

jobs=${EXQUI_SMOKE_JOBS:-$(( $(nproc) < 10 ? $(nproc) : 10 ))}
logs="$build_dir/smoke-logs"
times="$build_dir/smoke-times"
rm -rf "$logs"
mkdir -p "$logs"

# own display numbers for parallel runs of this script
base=$((100 + $$ % 1000 * jobs))
# display :N listens on broadway<N+1>.socket, left behind when killed
socket() { echo "${XDG_RUNTIME_DIR:-/tmp}/broadway$((base + $1 + 1)).socket"; }

pids=()  # displays
runs=()  # test processes
cleanup() {
    kill "${pids[@]}" "${runs[@]}" 2>/dev/null || true
    for ((i = 0; i < jobs; i++)); do rm -f "$(socket "$i")"; done
}
trap cleanup EXIT

for ((i = 0; i < jobs; i++)); do
    rm -f "$(socket "$i")"
    gtk4-broadwayd ":$((base + i))" >/dev/null 2>&1 &
    pids+=($!)
done
for ((i = 0; i < jobs; i++)); do  # until each display is up, at most 5 s
    for ((t = 0; t < 100; t++)); do
        [[ -S $(socket "$i") ]] && break
        sleep 0.05
    done
done

for ((i = 0; i < jobs; i++)); do
    mkdir -p "$logs/tmp-$i" "$logs/config-$i"
    # use own config folder with GTK defaults
    LANG=${EXQUI_SMOKE_LANG:-de_DE.UTF-8} LC_ALL= \
        GDK_BACKEND=broadway BROADWAY_DISPLAY=":$((base + i))" \
        EXQUI_SMOKE_SHARD="$i/$jobs" TMPDIR="$logs/tmp-$i" \
        EXQUI_SMOKE_TIMES="$times" EXQUI_SMOKE_TIMES_OUT="$logs/times-$i" \
        XDG_CONFIG_HOME="$logs/config-$i" \
        python3 "$source_root/test/ui_smoke" "$destdir$pkgdatadir" "$build_dir/screenshots" \
        >"$logs/$i.log" 2>&1 &
    runs+=($!)
done

status=0
for ((i = 0; i < jobs; i++)); do
    wait "${runs[i]}" || status=1
    if ((jobs > 1)); then
        echo "==== process $((i + 1)) of $jobs"
    fi
    cat "$logs/$i.log"
done

# only now: all processes must have read the same times. Keeps those of steps not run
touch "$times"
cat "$times" "$logs"/times-* 2>/dev/null \
    | awk 'NF == 2 && $1 ~ /^[0-9.]+$/ { seconds[$2] = $1 } END { for (name in seconds) print seconds[name], name }' \
        >"$times.new"
mv "$times.new" "$times"

exit "$status"
