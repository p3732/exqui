# Compatibility check files

Files for checking compatibility with Excel and LibreOffice: `compat.xlsx`,
`compat-invalid.xlsx` and `compat.ods`.
Generate them with `python3 test/compat/generate.py`, then open them by hand with the respective app.
`--split` also writes each section of `compat.xlsx` as its own file into `split/`
(same content): if a program refuses `compat.xlsx` without saying why, open
these one by one to find the part it refuses.

Each check sheet has the same columns:
**Check** | **Exqui** (blue: Exqui's result, computed by the generator, which loads
the file into Exqui or runs Exqui's commands on it) | **Excel / LibreOffice: same?**
| **Formula or object**.
Row 2 of each sheet describes the steps. If a check needs a step done on a fresh
copy, close the file without saving before the next step.

For formula checks the third column is a formula: green (TRUE) when the other
program calculates the same value as Exqui, red (FALSE) otherwise. Numbers match
within a relative 1e-9, text exactly, errors by `ERROR.TYPE` (Exqui has no
`ERROR.TYPE`, so in Exqui those rows show red), spills cell by cell, plus empty
cells right of and below them. Checks without a formula value (validation,
protection, clipboard, pictures, steps on a copy) keep a yellow cell to fill in.

Every sheet with formulas also lists them as text, right of everything the sheet
uses: **Type into** (the cell), **Formula to type** (only the formula, as typed:
without the file prefixes `_xlfn.`/`_xlpm.`, `C1#` instead of `ANCHORARRAY(C1)`),
**Enter with** (only on sheets with array formulas: Ctrl+Shift+Enter) and **Exqui result**. To
retype a formula, copy the text from the formula bar (copying the cell pastes
text). Wherever a sheet shows a formula as text, the cell holds only the
formula; values and expectations have their own columns.

Recalculate before looking at the colours: Excel `Ctrl+Alt+F9`, LibreOffice
*Data > Calculate > Recalculate Hard*. LibreOffice may otherwise show the values
Exqui wrote (setting *Tools > Options > LibreOffice Calc > Formula >
Recalculation on File Load*).

The generator prints every match cell that Exqui itself does not find TRUE after
writing the file (for `.ods` after reading it back), and fails if a function
Exqui knows has no row on *All functions*.

## Excel version

The xlsx files need Microsoft 365 or Excel 2024. Excel 2019 has no `LET`,
`LAMBDA` or dynamic arrays: there *Recursion*, the LAMBDA rows (*All functions*,
*Invalid shapes* D8/D9) and the newer functions (`LET`, `FILTER`, `SORT`,
`UNIQUE`, `SEQUENCE`, `XLOOKUP`, `TEXTSPLIT`, …) show `#NAME?`, and spills
(*Whole columns*, *Lifting*, spill rows of *All functions*) are fixed-size
array formulas.

## `compat.xlsx`

Should open in Excel without a repair; formulas Excel refuses are in
`compat-invalid.xlsx`. The workbook structure is protected (see *Iterated hash*); no step needs to add,
delete or move sheets.

| Sheets | todo.md point | What to do |
|---|---|---|
| *3D refs*, *Jan*–*Mar* | 3D references not shifted | Do steps 1–3 (insert/delete a row in one sheet of `Jan:Mar`, move cells), each on a fresh copy; note the formulas in D5:D8 |
| *Validation* | Validation: case/trim; multi-range anchor; empty bound | Type the listed inputs; the multi-range rule is written as `D15:D16 B12:B13` (first range is not the top-left one); H30 is empty |
| *Iterated hash*, *Insert links* | Iterated password hash; "Insert links" | Unprotect sheet and workbook with `exqui` (SHA-512 hash, 100,000 spins, computed by Exqui); try links in locked A5 and unlocked C5. Then the other way round: protect a sheet in Excel with `exqui`, save, open in Exqui |
| *Names*, *Use* | Relative names; relative ranges `XFD1048576:B2` | Check values, Name Manager (A1 selected), each step on a fresh copy; save in Excel and look at the `<definedName>` entries in `xl/workbook.xml` |
| *Recursion* | LAMBDA recursion limit | Note the values for depths 10 to 200,000 (Excel may take a while) |
| *Whole columns*, *Lifting*, *Legacy* | Whole column spills; lifting; '@' in legacy formulas; small CSE ranges | Compare values and (Legacy) the formula bar text |
| *Edge cases* | Function edge cases | Compare the values |
| *All functions* | Every function Exqui knows | Recalculate, look for red cells in C; *TEXT* rows with separators or date codes assume an English locale |
| *Clipboard* | Paste/autofill replace notes, links, merges, validation | Copy A3:C5 → E3; on a fresh copy, fill A3:C5 down to row 11; note what remains |
| *Pictures* | Cut + paste moves pictures | Cut A3:H16, paste at R3; the pictures have all three "move/size with cells" options |
| *Chart sheets*, *First*, *Chart1*, *Last* | 3D references spanning a chart sheet | Compare D4:D5 |
| *Charts*, *Area chart* | Combined charts / charts from Excel files | Open in Excel, save as `compat-excel.xlsx`, open that in Exqui: compare charts and the import report |

## `compat-invalid.xlsx`

Formulas Excel refuses. Exqui refuses them when typed
(`src/core/formula/excel_compat.py`) and gives an error value when it reads
them from a file. Excel offers to repair the file on opening: note which cells
lose their formula (the formula bar then shows a plain value, the 0 the file
stored) and whether retyping a formula is refused.

| Sheets | todo.md point | What to do |
|---|---|---|
| *Invalid shapes* | Invalid argument shapes | Which formulas does the repair remove, what do the others show; retype the removed ones. D11:D17 are open questions Exqui accepts when typed (an expression or a number where a range belongs, too few arguments): retype them too |
| *Chart refs*, *Chart data*, *Chart1* | References to chart sheet cells | Does Excel keep the formulas, what do D4:D7 show |

Excel 2019 (2026-12-10): the repair removes *Invalid shapes* D4, D5, D7, D10
and *Chart refs* D4:D7; D6 shows `#VALUE!` like Exqui; D8/D9 show `#NAME?`
(no LAMBDA in 2019). Still to check with Microsoft 365: D8/D9.

## `compat.ods`

Written by Exqui (from a temporary xlsx), plus one hand-written table. Open in LibreOffice.

| Sheets | todo.md point | What to do |
|---|---|---|
| *Functions*, *Unparsable*, *Formats*, *Frozen* | ODS: CEILING/FLOOR, `msoxl:`, currencies, fill characters, frozen panes | For frozen panes also freeze at C4 in LibreOffice, save as `lo-frozen.ods`, open in Exqui |
| *All functions* | Every function Exqui knows | As in `compat.xlsx`, after *Recalculate Hard* |
| *msoxl* | `msoxl:` namespace | Hand-written: simple `msoxl:` formulas with wrong cached values, to show whether LibreOffice reads and recalculates them |

Not covered by a file: linked workbooks in the Flatpak (document portal
attribute, file chooser preselection) – that needs a Flatpak build and two
files in different folders, not a special workbook.
