#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

LANG=C.utf8

status=0

build-aux/format-blueprint.sh || status=1
build-aux/format-meson.sh || status=1
build-aux/format-python.sh || status=1

exit $status
