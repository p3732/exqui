#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

# REUSE license/copyright check of the whole repository.

set -euo pipefail

if command -v reuse >/dev/null; then
    reuse=(reuse)
elif command -v pipx >/dev/null; then
    reuse=(pipx run reuse)
else
    echo "reuse not found, install it with e.g. 'pipx install reuse'" >&2
    exit 1
fi

cd "$(dirname "$0")/.."

"${reuse[@]}" lint "$@"
