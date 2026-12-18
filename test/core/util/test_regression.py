# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import math

from exqui.core.util import regression


def test_trend_points():
    xs = [1, 2, 3, 4, 5]
    line = regression.trend_points("linear", 2, xs, [3, 5, 7, 9, 11], 1, 5, samples=4)
    assert [round(y, 9) for _x, y in line] == [3, 5, 7, 9, 11]
    exp = regression.trend_points("exponential", 2, xs, [math.e**x for x in xs], 1, 5, samples=4)
    assert all(abs(y - math.e**x) < 1e-9 for x, y in exp)
    log = regression.trend_points("logarithmic", 2, xs, [2 + 3 * math.log(x) for x in xs], 1, 5, 4)
    assert all(abs(y - (2 + 3 * math.log(x))) < 1e-9 for x, y in log)
    power = regression.trend_points("power", 2, xs, [2 * x**1.5 for x in xs], 1, 5, samples=4)
    assert all(abs(y - 2 * x**1.5) < 1e-9 for x, y in power)
    poly = regression.trend_points("polynomial", 2, xs, [x * x - x for x in xs], 1, 5, samples=4)
    assert all(abs(y - (x * x - x)) < 1e-6 for x, y in poly)
    avg = regression.trend_points("moving_average", 2, xs, [1, 3, 5, None, 9], 1, 5)
    assert avg == [(2.0, 2.0), (3.0, 4.0), (5.0, 7.0)]  # gaps are skipped
    assert regression.trend_points("exponential", 2, xs, [-1, -2, 0, -3, -4], 1, 5) == []
    assert regression.trend_points("linear", 2, [1], [2], 1, 1) == []


def test_moving_average_period_capped_like_excel():
    assert regression.moving_average_period(5, 4) == 3  # below the number of points
    assert regression.moving_average_period(300, None) == 255
    assert regression.moving_average_period(0, 10) == 2
    assert regression.moving_average_period(2, 2) is None  # no valid period
    xs = [1, 2, 3]
    avg = regression.trend_points("moving_average", 5, xs, [1, 3, 5], 1, 3)
    assert avg == [(2.0, 2.0), (3.0, 4.0)]  # as with period 2
    assert regression.trend_points("moving_average", 2, [1, 2], [1, 3], 1, 2) == []
