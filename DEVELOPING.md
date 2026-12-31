# Developing QuickRemind

QuickRemind is a Python desktop app built with PySide6 (Qt 6), SQLite, and `dateparser`. This guide covers source setup, tests, packaging, signing, and manual verification. For download and usage instructions, see [README.md](README.md).

## Compatibility

- **Supported systems:** 64-bit Windows 10 (version 1809 or later) and Windows 11.
- **Why those versions:** Python 3.14 supports Windows 10 and newer. PySide6 6.12 bundles Qt 6.12, which supports Windows 10 (1809+) and Windows 11. Windows 8.1, Windows 7, and Vista are not supported by this toolchain.
- **Windows 10 ceiling:** Qt 6.12 is the last Qt release that supports Windows 10. `requirements.lock` pins PySide6 6.12.1 and `requirements.txt` keeps a 6.12 ceiling. Do not move to a newer Qt series without deciding to drop Windows 10 support.
- **Fonts:** the UI requests `Segoe UI Variable` with `Segoe UI` as fallback. Windows 10 uses the fallback automatically.
- **CI:** GitHub Actions runs the test suite on `windows-latest`; it does not provide a Windows 10 runner. Windows 10 compatibility is checked manually with the smoke test below. As of 0.14.2 the packaged build has been smoke-tested on Windows 11 only; until step 7 is completed on Windows 10, document it as runtime-supported rather than hands-on tested.

## Run from source

Requirements: 64-bit Windows 10 (1809+) or Windows 11, Python 3.11-3.15 (3.14 is used for CI and release builds) with the Python Launcher (`py`) enabled, and network access for the first package install.

From the repository folder:

```powershell
install.bat        # creates .venv, installs requirements.lock, adds a Startup shortcut, launches the app
run.bat            # normal launch (starts in the tray)
run.bat --list     # open the reminder list
run.bat --capture  # open Quick Capture
uninstall.bat      # remove the source-mode Startup shortcut; data is untouched
```

Or run directly with the virtual environment:

```powershell
.\.venv\Scripts\pythonw.exe app.pyw
.\.venv\Scripts\pythonw.exe app.pyw --list
.\.venv\Scripts\pythonw.exe app.pyw --capture
```

`install.bat` installs from `requirements.lock`. `requirements.txt` lists the top-level runtime packages and their compatible ranges.

### Restarting a running source build after code changes

QuickRemind uses a single-instance mutex and hotkey, so an old process keeps running until it is closed. Stop only QuickRemind's `app.pyw` processes and relaunch:

```powershell
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
  Where-Object { $_.CommandLine -match 'QuickRemind-Windows' -and $_.CommandLine -match 'app\.pyw' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Process .\.venv\Scripts\pythonw.exe -ArgumentList 'app.pyw','--list'
```

Do not stop unrelated `python.exe` or `pythonw.exe` processes.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

or double-click `run-tests.bat`. The tests set `QT_QPA_PLATFORM=offscreen` before importing the UI, so they do not open windows or steal focus. GitHub Actions runs the same command on every push and pull request.

Every behavior change should include a test in `tests/test_core.py`. Run the whole suite before committing.

## Project layout

| Path | Purpose |
| --- | --- |
| `core.py` | UI-free logic: natural-language parser, recurrence rules, SQLite storage, backups, import/export, config loading. |
| `app.pyw` | PySide6 UI and controller: capture bar, reminder list, due popup, dialogs, tray, themes, Win32 hotkey and power-event host. |
| `tests/test_core.py` | Parser, recurrence, persistence, import/export, UI smoke tests, and Win32 host tests. |
| `tools/make_icon.py`, `tools/make_version_info.py` | Build-time icon and version-resource generators. |
| `tools/make_screenshots.py` | Regenerates the README screenshots from the real UI using temporary sample data. |
| `packaging/QuickRemind.spec` | PyInstaller one-folder, windowed build specification. |
| `docs/export-format.md` | JSON export/import format reference. |
| `docs/screenshots/` | README screenshots. |
| `requirements.lock` | Exact pinned runtime versions used by `install.bat` and release builds. |
| `requirements-build.txt` | Pinned PyInstaller toolchain for release builds. |
| `build.ps1` | Tests, builds, optionally signs, zips, and writes a SHA-256 checksum. |

## Runtime data

QuickRemind stores data outside the repository in `%LOCALAPPDATA%\QuickRemind\`:

- `quickremind.sqlite3` - SQLite database (WAL mode), including `paused_until` in `app_state`
- `config.json` - optional `hotkey`, `default_time`, and `keep_capture_open` settings
- `list_window_state.json` - saved main-window geometry
- `quickremind.log` and `quickremind.log.1` - log capped at about 256 KB
- `qt-check.png` - cached checkbox checkmark image
- `backups\quickremind-YYYYMMDD.sqlite3` - last 7 daily backups
- `quickremind.backup-YYYYMMDD-HHMMSS.sqlite3` - pre-migration backups
- `quickremind.corrupt-YYYYMMDD-HHMMSS.sqlite3` plus `-wal`/`-shm` siblings - preserved corrupt files

Never delete or overwrite user data during development or tests. Tests use temporary directories; `_CHECK_IMAGE_DIR` can redirect the checkbox image cache.

## Building the release ZIP

```powershell
.\build.ps1
.\build.ps1 -SkipTests -SkipZip   # quick local build while iterating
```

`build.ps1`:

1. Runs the test suite (unless `-SkipTests`).
2. Creates `.venv-build` on first run and installs `requirements.lock` + `requirements-build.txt`.
3. Regenerates `assets\quickremind.ico` and `build\version_info.txt`.
4. Builds `dist\QuickRemind\QuickRemind.exe` with PyInstaller (one-folder, windowed).
5. Copies `LICENSE`, `THIRD_PARTY_NOTICES.txt`, `START_HERE.txt`, and `licenses\` next to the executable.
6. Optionally signs `QuickRemind.exe` when `-Sign` is passed.
7. Creates `dist\QuickRemind-<version>-portable.zip` and `dist\SHA256SUMS.txt` (unless `-SkipZip`).

Build outputs (`build\`, `dist\`, `.venv-build\`, `*.zip`) are git-ignored. Release tags use `v<version>`. Publish releases with the ZIP and `SHA256SUMS.txt`, for example:

```powershell
gh release create v0.14.2 dist\QuickRemind-0.14.2-portable.zip dist\SHA256SUMS.txt --title "QuickRemind 0.14.2" --notes-file release-notes.md
```

## Code signing (optional)

The current release is unsigned, so SmartScreen may warn on first launch. To sign a build, install the Windows SDK (`signtool.exe` on `PATH` or under `Windows Kits\10\bin`) and provide a certificate:

```powershell
# Certificate in the Windows certificate store:
$env:QUICKREMIND_SIGN_THUMBPRINT = "<certificate SHA-1 thumbprint>"
.\build.ps1 -Sign

# Or a PFX file:
$env:QUICKREMIND_SIGN_PFX = "C:\path\to\certificate.pfx"
$env:QUICKREMIND_SIGN_PFX_PASSWORD = "<password>"
.\build.ps1 -Sign
```

The script signs and timestamps `QuickRemind.exe` with SHA-256, verifies the signature with `signtool verify /pa`, and then creates the ZIP. The timestamp URL defaults to `http://timestamp.digicert.com` and can be overridden with `QUICKREMIND_SIGN_TIMESTAMP_URL`.

## Screenshots

Regenerate the README images from the real UI with temporary sample data:

```powershell
.\.venv\Scripts\python.exe tools\make_screenshots.py
```

This writes `docs\screenshots\quick-capture.png` and `docs\screenshots\reminder-list.png`. It never reads or writes the real `%LOCALAPPDATA%\QuickRemind` data folder.

## Manual verification

Automated tests cover window clamping and scaling logic, but check these on real displays after UI changes, using the built `QuickRemind.exe` rather than only the source run:

1. **150% and 200% display scaling (single monitor):** set Windows *Settings > System > Display > Scale* to 150%, then 200%. Press the hotkey and confirm Quick Capture is fully visible and readable. Trigger an overdue reminder and confirm the due popup fits on-screen with all five actions on one row.
2. **Mixed-DPI multi-monitor:** connect a secondary display at a different scale (for example 100% and 150%, or landscape and portrait). Move the pointer to the secondary display, open Quick Capture, and confirm it opens there and fits. Repeat with the due popup.
3. **Negative monitor layouts:** place a monitor to the left of or above the primary display. Repeat step 2; both windows should stay inside the correct monitor.
4. **List window restore:** move or resize the list, close it, change the monitor layout or scaling, and reopen it. It should clamp back on-screen or fall back to the centered 780x620 default.
5. **Accessibility spot-check:** with Windows Narrator (or Inspect.exe), Tab through Quick Capture, the due popup, the list, and both dialogs. Controls should announce useful names such as "Quick capture input" and "Add reminder".
6. **Packaged build smoke check on Windows 11:** unzip the release on a clean Windows 11 machine (or Windows Sandbox), launch `QuickRemind.exe`, and confirm there is no console window, the tray icon and list work, an overdue popup works, **Start with Windows** creates a Startup shortcut pointing at `QuickRemind.exe`, and data is stored in `%LOCALAPPDATA%\QuickRemind`.
7. **Windows 10 smoke check:** repeat step 6 on a clean 64-bit Windows 10 22H2 environment. Confirm the app starts, Quick Capture opens with the configured hotkey, the list renders with the Segoe UI fallback, theme switching works, and no Windows 11-only APIs are required. After it passes, update the Windows 10 testing note in `README.md` and this section.
