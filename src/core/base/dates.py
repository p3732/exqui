# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Serial date numbers (1900 date system, epoch 1899-12-30).

Correct from 1900-03-01 on; Excel's fictitious 1900-02-29 is not reproduced.
"""

import datetime as dt

EPOCH = dt.datetime(1899, 12, 30)


def to_serial(value: dt.date | dt.datetime) -> float:
    if not isinstance(value, dt.datetime):
        value = dt.datetime(value.year, value.month, value.day)
    delta = value - EPOCH
    return delta.days + delta.seconds / 86400 + delta.microseconds / 86400e6


def from_serial(serial: float) -> dt.datetime:
    # ms rounding avoids 23:59:59.999 artifacts
    ms = round(serial * 86400000)
    return EPOCH + dt.timedelta(milliseconds=ms)


def make_date(year: int, month: int, day: int) -> float:
    """DATE() semantics: month and day overflow roll over."""
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    base = dt.datetime(year, month, 1)
    return to_serial(base) + (day - 1)
