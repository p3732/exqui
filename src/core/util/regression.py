# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Trend lines through points: least-squares fits and moving averages."""

import math
from contextlib import suppress

MAX_PERIOD = 255  # Excel's limit for moving averages


def moving_average_period(period: int, points: int | None) -> int | None:
    capped = min(max(2, period), MAX_PERIOD, MAX_PERIOD if points is None else points - 1)
    return capped if capped >= 2 else None


def trend_points(
    kind: str, order: int, xs: list, ys: list, x_from: float, x_to: float, samples: int = 60
) -> list:
    """Trend line points through (xs, ys) over x_from..x_to; [] if unfittable
    (too few points; values ≤ 0 are skipped for exp/log/power fits)."""
    pairs = [
        (float(x), float(y)) for x, y in zip(xs, ys, strict=True) if x is not None and y is not None
    ]
    if kind == "moving_average":
        n = moving_average_period(order, len(xs))
        if n is None:
            return []
        return [
            (pairs[i][0], sum(y for _x, y in pairs[i - n + 1 : i + 1]) / n)
            for i in range(n - 1, len(pairs))
        ]

    def fit(pts):  # y = a + b x, least squares
        n = len(pts)
        if n < 2:
            return None
        sx = sum(x for x, _ in pts)
        sy = sum(y for _, y in pts)
        sxx = sum(x * x for x, _ in pts)
        sxy = sum(x * y for x, y in pts)
        d = n * sxx - sx * sx
        if d == 0:
            return None
        b = (n * sxy - sx * sy) / d
        return (sy - b * sx) / n, b

    if kind == "polynomial":
        f = _polyfit(pairs, max(2, min(6, order)))
    elif kind == "linear":
        ab = fit(pairs)
        f = (lambda x: ab[0] + ab[1] * x) if ab else None
    elif kind == "exponential":
        ab = fit([(x, math.log(y)) for x, y in pairs if y > 0])
        f = (lambda x: math.exp(ab[0] + ab[1] * x)) if ab else None
    elif kind == "logarithmic":
        ab = fit([(math.log(x), y) for x, y in pairs if x > 0])
        f = (lambda x: ab[0] + ab[1] * math.log(x)) if ab else None
        x_from = max(x_from, 1e-9)
    elif kind == "power":
        ab = fit([(math.log(x), math.log(y)) for x, y in pairs if x > 0 and y > 0])
        f = (lambda x: math.exp(ab[0]) * x ** ab[1]) if ab else None
        x_from = max(x_from, 1e-9)
    else:
        f = None
    if f is None or x_to <= x_from:
        return []
    out = []
    for i in range(samples + 1):
        x = x_from + (x_to - x_from) * i / samples
        with suppress((OverflowError, ValueError)):
            out.append((x, f(x)))
    return out


def _polyfit(pairs: list, order: int):
    """Least-squares polynomial (normal equations, Gaussian elimination)."""
    if len(pairs) <= order:
        return None
    size = order + 1
    m = [[sum(x ** (i + j) for x, _ in pairs) for j in range(size)] for i in range(size)]
    v = [sum(y * x**i for x, y in pairs) for i in range(size)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            return None
        m[col], m[pivot], v[col], v[pivot] = m[pivot], m[col], v[pivot], v[col]
        for r in range(size):
            if r != col:
                k = m[r][col] / m[col][col]
                m[r] = [a - k * b for a, b in zip(m[r], m[col], strict=True)]
                v[r] -= k * v[col]
    coef = [v[i] / m[i][i] for i in range(size)]
    return lambda x: sum(c * x**i for i, c in enumerate(coef))
