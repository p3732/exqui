# Windows build (MSYS2)

Exqui runs natively on Windows with GTK 4, libadwaita and PyGObject from
[MSYS2](https://www.msys2.org/) (UCRT64 environment). The build installs it
with Meson into a staging prefix, bundles that with PyInstaller and wraps
the bundle in an NSIS installer. CI: `.github/workflows/windows.yml`.

## Build

In an **MSYS2 UCRT64** shell, from the repository root:

```sh
build-aux/windows/install-deps.sh   # pacman packages from packages.txt
python -m pytest -q test            # optional: unit tests
build-aux/windows/build.sh
```

Results in `_windows/`:

| File | What |
|---|---|
| `exqui-<version>-setup.exe` | installer: Program Files, Start Menu, uninstaller, file types |
| `exqui-<version>-portable.zip` | the same bundle to unpack anywhere, `Exqui\exqui.exe` |
| `stage/` | the Meson install; `python stage/share/exqui/exqui-windows.py` runs it unbundled |

## Files

| File | Role |
|---|---|
| `packages.txt` | MSYS2 packages (build, runtime, tests, bundling) |
| `install-deps.sh` | installs them with pacman |
| `build.sh` | Meson → PyInstaller → schemas → checks and start test → zip + installer |
| `exqui.spec` | PyInstaller spec: entry `exqui-windows.py`, data under `share/` like the prefix |
| `installer.nsi` | NSIS script; `.exqui` opens with Exqui, `.xlsx/.xlsm/.csv/.tsv` get "Open with" entries only |

## How it differs from Linux

- **Launcher:** `src/exqui-windows.py.in` (installed only on Windows) finds
  its data relative to itself or the bundle (`sys._MEIPASS`), not paths fixed
  at build time. Both launchers call `src/startup.py`.
- **Language:** Windows sets no `LANG`; `startup.py` sets it from the Windows
  display language and binds GTK's libintl (Blueprint texts) with ctypes.
- **Number and date conventions** come from the regional settings:
  `localeconv()` for numbers and currency, `GetLocaleInfoEx` for the short
  date order (`core/presentation/localization.py`; there is no `nl_langinfo`).
- **GSettings:** `build.sh` compiles GTK's schemas and ours together in the
  bundle (a missing schema aborts the app).

## To check on a real Windows machine

The build has only been written, not run, on Windows. Check in particular:

- GTK's own texts and Exqui's are German with a German display language;
  numbers and dates follow the regional settings, also when the display
  language differs from them.
- Opening a second file from Explorer while Exqui runs: `GApplication`
  uniqueness needs a D-Bus session bus, which Windows lacks. Without it,
  each start may become its own instance.
- Printing and PDF export (Windows print dialog), file dialogs, links to
  workbooks on another drive.
