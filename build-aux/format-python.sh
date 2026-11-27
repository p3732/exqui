#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

set -euo pipefail

if ! command -v ruff >/dev/null; then
    echo "ruff not found, install it with e.g. 'pip install --user ruff'" >&2
    exit 1
fi

# ruff.toml paths are relative to the repository root
cd "$(dirname "$0")/.."

ruff_args=(--config build-aux/ruff.toml --force-exclude)
paths=(src test)

ruff check --fix --select I "${ruff_args[@]}" "${paths[@]}"
ruff format "${ruff_args[@]}" "${paths[@]}"
