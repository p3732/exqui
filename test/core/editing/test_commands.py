# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import pytest
from exqui.core.editing.commands import Chain, SetCells, SpliceItems, Transaction
from helpers import make, raw

BAD_SPLICE = [(5, 1, [])]  # past the end of an empty list


@pytest.mark.parametrize("wrap", [Transaction, lambda cs: Chain([lambda c=c: c for c in cs])])
def test_failed_step_leaves_no_change(wrap):
    doc, sheet = make({"A1": "1"})
    steps = len(doc.history._undo)
    command = wrap([SetCells(sheet, {(0, 0): ("2",)}), SpliceItems(sheet, "merges", BAD_SPLICE)])
    with pytest.raises(IndexError):
        doc.execute(command)
    assert raw(sheet, "A1") == "1"
    assert len(doc.history._undo) == steps
