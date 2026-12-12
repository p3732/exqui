# Compatibility Checks

Generate with `python3 test/compat/generate.py`.

## How to check

1. Open the file and recalculate forumlas (Excel `Ctrl+Alt+F9`, LibreOffice *Data > Calculate > Recalculate Hard*)
2. Red cells indicate compatibility issues
3. Follow the note in row 2 of a sheet (if any)
4. Save the file
5. List incompatibilities with `python3 test/compat/compare.py <file>`

The generator prints each check Exqui itself does not find TRUE, and fails if
a function has no row on *All functions*.

### `compat.xlsx`

Open with Excel (Microsoft 365 or 2024).
Also compare the charts on *Charts* and *Area chart* in Exqui after saving.

### `compat-invalid.xlsx`

Open with Excel (Microsoft 365 or 2024)
Accept the offer to repair the file on opening.
Note which cells lose their formula (they then show 0), what the kept formulas show, and which formulas Excel doesn't allow when inserted.

### `compat.ods`

Open with LibreOffice Calc.
Note how LibreOffice shows the functions on *Functions* and the formats on *Formats*.
On *Frozen* freeze at C4 in LibreOffice, save the file and see if Exqui matches that when opened.
