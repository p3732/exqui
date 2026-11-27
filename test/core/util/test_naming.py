# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from exqui.core.util.naming import unique_name


def test_unique_name():
    taken = {"Sheet1", "Sheet2", "Sheet4"}
    assert unique_name("Sheet", taken.__contains__) == "Sheet3"
    assert unique_name("Sheet", taken.__contains__, start=4) == "Sheet5"
    assert unique_name("Table", lambda _name: False) == "Table1"
