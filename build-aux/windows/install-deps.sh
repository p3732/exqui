#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

# Install packages.txt with pacman.
set -euo pipefail

if [[ "${MSYSTEM:-}" != UCRT64 ]]; then
    echo "Run this in an MSYS2 UCRT64 shell." >&2
    exit 1
fi

list="$(dirname "$0")/packages.txt"
mapfile -t packages < <(sed -e 's/#.*//' -e '/^\s*$/d' -e "s/^\s*/${MINGW_PACKAGE_PREFIX}-/" "$list")
pacman -S --needed --noconfirm "${packages[@]}"
