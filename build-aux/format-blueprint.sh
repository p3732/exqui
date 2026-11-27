#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

srcdir="src"
find "$srcdir" -name '*.blp' -exec blueprint-compiler format --fix "$@" {} +
