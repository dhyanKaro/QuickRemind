# Changelog

All notable user-visible changes to QuickRemind, newest first. Version headings follow `VERSION`; documentation and test-only commits between version bumps are folded into the version they ship with. Dates are the commit dates. Release tags use the form `v<version>`.

## 0.14.5 (2027-01-02)

### Added
- **Snooze until next week from the Snooze menu.** The due popup's **Snooze** dropdown now includes **Next Week** alongside the other presets, moving the current occurrence seven days out at the same clock time while keeping any repeat schedule.

## 0.14.4 (2027-01-01)

### Added
- **Short AM/PM suffixes on clock times.** `10p` and `9a` (and minute forms like `10:30p`) now mean 10:00 PM and 9:00 AM, alongside the existing `10pm` / `9am` forms. The suffixes must be attached to the time, so plain numbers like `10 people` stay undated.

## 0.14.3 (2027-01-01)

### Added
- **Compact hour shorthand for relative times.** Phrases like `in 24h`, `in 2 h`, `2h from now`, and `in 2h and a half` now parse as elapsed hours, highlighted inline and handled as elapsed time in the date picker. Existing word forms such as `in 2 hours` are unchanged.

## 0.14.2 (2026-12-31)

### Changed
- **User guide rewritten for clarity.** `README.md` is now a focused user guide instead of a mix of feature changelog, implementation notes, and QA checklist. Build, signing, and manual verification instructions moved to `DEVELOPING.md`; the JSON format moved to `docs/export-format.md`.
- **Clearer platform wording.** QuickRemind is described as an app for Windows, with the requirement stated once: 64-bit Windows 10 (version 1809 or later) or Windows 11. The build is described as a no-install ZIP rather than a portable app whose data travels with the folder.
- **`START_HERE.txt` shortened** into a one-page quick start with a working link to the online guide and no legacy quote examples or implementation jargon.
- **Consistent in-app wording.** User-facing text now says "reminders" instead of mixing entries, notes, and thoughts. Quick Capture previews say "Will be saved as" before saving, the empty Edit dialog says the reminder "will be saved", the edit-dialog button says **Clear schedule**, and the window title is **Edit reminder**.
- **README screenshots regenerated** from the real UI using temporary sample data (`tools/make_screenshots.py`).

### Fixed
- **Quick Capture no longer says "Saved without a due date." before anything is typed.** The empty bar now shows a typing hint, and saved-state wording appears only after an item is saved.
- **Empty-list hint respects a custom hotkey** and no longer shows the hardcoded default.
- **Quick Capture keyboard hints are now visible** in the header instead of collapsing to zero width.
- **Import summaries use "reminders"** instead of "malformed entries".
- **Code signing and tray failure messages** point to `quickremind.log` in the QuickRemind data folder.

### Under the hood
- `requirements.txt` now keeps PySide6 below 6.13 so source installs do not silently move past the last Qt series supporting Windows 10; `requirements.lock` still pins 6.12.1.
- New tests cover the empty-capture hint, visible shortcut hint, custom-hotkey empty-list hint, and Edit dialog schedule copy.
- Added `tools/make_screenshots.py` to regenerate README images from the real UI without touching real user data.

## 0.14.1 (2026-12-30)

### Added
- **README screenshots** of Quick Capture (live date highlighting and preview) and the reminder list (`docs/screenshots/`), plus a test status badge.
- **GitHub Actions test workflow** (`.github/workflows/tests.yml`) runs the full unittest suite on `windows-latest` with Python 3.14 for every push and pull request.
- **Optional code signing in `build.ps1`.** `-Sign` Authenticode-signs and timestamps `QuickRemind.exe` with `signtool` using a certificate-store thumbprint (`QUICKREMIND_SIGN_THUMBPRINT`) or PFX file (`QUICKREMIND_SIGN_PFX` + password), verifies the signature, then builds the ZIP. Documented under README "Code signing (optional)".

### Fixed
- **Snooze menu no longer offers "This Evening" in the evening.** From 6:00 PM onward the due popup's third Snooze option is **Tomorrow Morning** (tomorrow at 9:00 AM) instead of **This Evening**; before 6:00 PM it remains **This Evening** (today at 6:00 PM).

## 0.14.0 (2026-12-30)

### Added
- **Portable Windows build.** `build.ps1` produces a self-contained, unsigned portable `QuickRemind` folder and `QuickRemind-<version>-portable.zip` with PyInstaller (one-folder, windowed): `QuickRemind.exe` carries the app's clock icon and a Windows version resource generated from `VERSION`, needs no Python installation, and keeps all data in `%LOCALAPPDATA%\QuickRemind`. The folder ships `LICENSE`, `THIRD_PARTY_NOTICES.txt`, `START_HERE.txt`, and `licenses/`.
- **Build helpers:** `tools/make_icon.py` (multi-resolution `.ico` from the in-app icon drawing), `tools/make_version_info.py`, `packaging/QuickRemind.spec`, `requirements-build.txt`, `THIRD_PARTY_NOTICES.txt`, and `licenses/` with the third-party license texts.

### Changed
- **Start with Windows works in the portable build.** In a frozen build the Startup shortcut points directly at `QuickRemind.exe` with no arguments (and the PowerShell helper runs without flashing a console window); source checkouts keep the existing `.venv\Scripts\pythonw.exe` + `app.pyw` target.
- **Startup failures show a native error dialog,** including unrecoverable database corruption, with the log path instead of exiting silently in windowed mode.
- **Docs rewritten around the portable download** (`README.md`, `START_HERE.txt`), with source setup retained for development.
- Batch files normalized to CRLF; build outputs and local build environment ignored in git.

### Fixed
- **Tests no longer write into the real data folder.** Generated checkbox images go to a temporary directory during tests instead of `%LOCALAPPDATA%\QuickRemind\qt-check.png`.

## 0.13.3 (2026-12-30)

### Fixed
- **Compact, stable due popup.** The due reminder window now sizes its height from actual content (compact header, tighter margins/card spacing, capped height with scrolling only for long lists) instead of a fixed minimum/estimated band, and its minimum width is content-safe from the five-action row (about 600 px on Windows). After creation, rebuilds (Done/Snooze/Tomorrow/Next Week/Choose Date or newly due reminders) keep the current top-left position and width, respecting manual drags/resizes instead of re-anchoring from the cursor.

## 0.13.2 (2026-12-30)

### Changed
- **Simpler overdue meta wording.** Due popup and list cards now always show plain `Due · …` text (for example `Due · Today · 2:00 PM`) for dated entries, including overdue ones, without an `Overdue` prefix or countdown. Overdue cards keep their tinted background, red left bar, red meta text, and the list's `Overdue` section header.

### Removed
- Removed the unused overdue-duration formatter from `core.py` and its tests.

## 0.13.1 (2026-12-30)

### Fixed
- **Restored native Windows 11 typography.** All text now uses the system `Segoe UI Variable` family with `Segoe UI` fallback instead of the previous bundled font, fixing aliased/irregular small text (12–14 px) while keeping the flat Fluent layout, colors, 12/14/18/20 px type ramp, and weights unchanged. Removed the bundled font asset and license files.

## 0.13.0 (2026-12-29)

### Added
- **Export / Import JSON (format version 1).** Tray menu **Export reminders...** saves every pending and completed entry to a UTF-8 JSON document (`format: "quickremind-reminders"`, `version: 1`, all fields including recurrence, status, and timestamps). **Import reminders...** validates the file, merges valid entries with fresh ids in one transaction without deleting existing reminders, skips malformed entries with a summary, and takes a daily backup first. Canceling the file dialog is a no-op.

## 0.12.10 (2026-12-29)

### Fixed
- **Startup database integrity check and recovery.** Existing non-empty databases are verified with `PRAGMA quick_check`. If corrupt, the database and any `-wal`/`-shm` sidecars are moved aside to timestamped `*.corrupt-*` files (never deleted), and the newest valid daily or pre-migration backup is restored and logged. If no valid backup exists, the corrupt files are left untouched and a clear error is raised instead of silently creating an empty database.

## 0.12.9 (2026-12-29)

### Added
- **Locale-aware slash dates and ambiguity notes.** Slash dates (`12/03/2027`, `12/03`) follow the Windows short-date day/month order (cached, with `MM/DD` fallback); unambiguous values like `25/12/2027` parse in either order and impossible dates never parse. Ambiguous dates show an `Assumes MM/DD` or `Assumes DD/MM` preview note, and a second date-like phrase left in the title shows `Another date-like phrase was kept in the text`.

## 0.12.8 (2026-12-29)

### Added
- **Full keyboard navigation in the reminder list.** `Up`/`Down` move focus between visible cards and scroll the focused row into view; `Space` toggles Done/Undo on the focused card (including advancing recurring entries); `Enter` opens Edit for a focused pending card. Typing in the quick-add bar, the Show completed checkbox, and open dialogs are never hijacked.

## 0.12.7 (2026-12-29)

### Added
- **Optional `keep_capture_open` config mode.** With `"keep_capture_open": true` in `config.json`, `Enter`/Add saves the entry, clears the input and preview, shows the saved toast, and keeps Quick Capture open and focused for the next entry; empty input still closes it, and `Escape` always closes it.

## 0.12.6 (2026-12-29)

### Added
- **Optional `config.json` for hotkey and default time.** `%LOCALAPPDATA%\QuickRemind\config.json` accepts a validated `hotkey` (`modifiers` subset of `ctrl`/`alt`/`shift`/`win` plus `Space`, `F1`–`F24`, `A`–`Z`, or `0`–`9`) and `default_time` (`HH:MM`, default `09:00`). Missing files or invalid values safely fall back to defaults with a logged warning. The configured hotkey is used for `RegisterHotKey`, the conflict warning, and the tray Quick Capture label; `default_time` applies to date-only entries, recurring entries without a time, and list/dialog parsing.

## 0.12.5 (2026-12-29)

### Added
- **Accessible controls.** Key inputs, buttons, checkboxes, dialogs, due-popup actions, row actions, and tray actions expose screen-reader names and helpful tooltips.
- **Monitor-aware placement and clamping.** Quick Capture and the due popup open on the cursor's monitor and are clamped to fit fully inside that monitor's available area, including negative multi-monitor coordinates, oversized windows, and mixed-DPI setups.

## 0.12.4 (2026-12-29)

### Added
- **Clear completed.** When **Show completed** is checked and completed entries exist, a compact **Clear completed** button appears beside the `Recently completed` header. After Yes/No confirmation it deletes only completed rows in one transaction (pending and recurring rows are never touched), refreshes the list and tray, and hides itself when nothing remains.

## 0.12.3 (2026-12-29)

### Added
- **Start with Windows tray toggle.** A checkable tray action reflects whether `QuickRemind.lnk` exists in the Windows Startup folder and creates or removes the same shortcut as `install.bat`/`uninstall.bat`. Its checkmark refreshes whenever the tray menu opens; failures are logged and reported with a tray notification.

## 0.12.2 (2026-12-29)

### Fixed
- **Error-log rotation.** `quickremind.log` is rotated to `quickremind.log.1` once it reaches ~256 KB, keeping one previous backup and swallowing all errors without touching unrelated files.

## 0.12.1 (2026-12-29)

### Added
- **Locked dependencies and test runner.** `requirements.lock` pins exact runtime and transitive versions and `install.bat` installs from it; `requirements.txt` remains the short human-facing dependency list. New `run-tests.bat` runs the full unittest suite.

## 0.12.0 (2026-12-29)

### Added
- **Persisted main list window geometry.** Size and position are saved to `list_window_state.json` next to the database (debounced on move/resize and on close), validated against current screens on restore, clamped back on-screen or reset to a centered 780x620 window when missing or off-screen.

## 0.11.0 (2026-12-29)

### Changed
- **Overdue meta text.** Due popup and list cards updated their meta text for overdue entries.

## 0.10.0 (2026-12-29)

### Added
- **Snooze presets.** The due popup Snooze menu offers **10 Minutes**, **1 Hour**, and **This Evening** (today 6:00 PM, or tomorrow 9:00 AM once 6:00 PM has passed). Elapsed snoozes are DST-safe and keep recurring schedules intact.

## 0.9.0 (2026-12-29)

### Changed
- **First-run startup behavior.** The first launch opens the reminder list; later launches, including Windows startup, stay minimized to the tray. `--list` and `--capture` still open that window immediately on any launch.

## 0.8.0 (2026-12-29)

### Added
- **Pause / Resume reminders.** Tray menu actions pause for 1 hour, pause until tomorrow 9:00 AM, or resume (enabled only while paused). The pause end time persists in the database, due popups are suppressed while paused, the tray tooltip/menu reflect the state, and expiry or resume runs one catch-up pass.

### Documentation
- Noted the Windows UIPI limitation that can block the global hotkey while an elevated window has focus.

## 0.7.0 (2026-12-29)

### Added
- **Subtle due section headers.** Pending entries are grouped in the single list under non-interactive `Overdue`, `Today`, `Tomorrow`, `Upcoming`, and `No date` headers, shown only when the group has entries; `Recently completed` stays as its own section.

## 0.6.0 (2026-12-29)

### Changed
- **Undo toast instead of delete confirmation.** Deleting a list entry removes it immediately and shows an Undo toast for about 6 seconds; Undo restores the exact entry (same id and fields).

## 0.5.0 (2026-12-29)

### Changed
- **Flat Fluent-style list.** Borderless rows separated by dividers with hover/focus tints and a left accent bar on overdue rows; `Tomorrow`, `Date...`, and `Edit` stay hidden until row hover or keyboard focus; refreshed light/dark theme tokens and a Fluent 2-inspired 12/14/20 px type ramp.

## 0.4.6 (2026-12-28)

### Added
- **End-of-month phrases.** `end of month` / `end of the month` resolves to the last day of the current month at the effective time, or of the next month once that slot has passed.

## 0.4.5 (2026-12-28)

### Added
- **Day-of-month phrases.** `on the 15th` resolves to the next future occurrence of that day of the month, skipping months that lack it.

## 0.4.4 (2026-12-28)

### Added
- **Time-of-day words qualify bare clock times.** Phrases like `evening at 8` and `at 8 in the evening` resolve to 8 PM; with an explicit `am`/`pm` clock the time-of-day word is only consumed.

## 0.4.3 (2026-12-28)

### Added
- **More relative duration phrases.** `in an hour and a half`, `... and a half from now`, and `<n> <unit> from now` (seconds through years) are parsed; sub-day units use elapsed real time while days/weeks/months/years use calendar math. Anchors are required so prose like "ran an hour and a half" stays undated.

## 0.4.2 (2026-12-28)

### Added
- **Tray toggle and list focus improvements.** Left-clicking the tray icon toggles the list open/hidden; `Delete` removes the focused list card immediately; focus stays in the list quick-add bar after adding an entry.
- Pinned daily **Next Week** pause-and-resume behavior with tests.

## 0.4.1 (2026-12-28)

### Fixed
- **DST-safe relative durations and snooze.** Sub-day relative phrases and the 10-minute/1-hour snooze presets add real elapsed time across daylight-saving transitions, while calendar-day phrases and recurrence keep local wall-clock time.

## 0.4.0 (2026-12-28)

### Added
- **Rotating daily database backups.** On open and once per calendar day in long-running processes, QuickRemind writes a consistent copy to `backups\quickremind-YYYYMMDD.sqlite3`, keeping the last 7 and ignoring unrelated or pre-migration files.

## 0.3.5 (2026-12-28)

### Fixed
- **Editing an overdue schedule.** `EditEntryDialog` rejects past times with a hint only when the schedule changes; a title-only edit of an overdue entry still saves.

## 0.3.4 (2026-12-28)

### Fixed
- **Choose Date past-time rejection.** `ChooseDateDialog` rejects times at or before now with a "That time has already passed." hint and a disabled Reschedule button.

## 0.3.3 (2026-12-28)

### Fixed
- **List scroll position.** Done, Tomorrow, Delete, and Edit no longer jump the list back to the top; the vertical scroll offset is preserved across rebuilds.

## 0.3.2 (2026-12-28)

### Fixed
- **Win32 safety and shutdown.** Explicit 64-bit-safe ctypes signatures for Win32 calls and cleaner application shutdown.
- **Single-line Quick Capture input.** `Shift+Enter` and paste no longer insert newlines.
- **Dismissed overdue reminders.** Closing an overdue popup no longer lets those reminders reappear when another alert fires.
- **Dash handling in parser punctuation.** Escaped en/em dashes in the punctuation regex; replaced em dashes in user-facing text.

## 0.3.1 (2026-12-28)

### Added
- **Automatic Windows light/dark theme.** QuickRemind detects the Windows app theme at startup and switches live on theme changes across windows, dialogs, menus, checkboxes, and inline highlights.

### Fixed
- **Due popup Done button contrast.** Replaced the cascading local stylesheet with theme QSS/palette so primary buttons are no longer white-on-white.

## 0.3.0 (2026-12-28)

### Changed
- **Native PySide6 (Qt 6) UI.** Replaced the Tkinter UI and `pystray`/`Pillow` tray with PySide6-Essentials: floating quick capture, due popup, unified list window, dialogs, and system tray.

### Added
- **Live inline date highlighting.** The parser exposes `matched_spans` for recognized date, time, and recurrence phrases, and Quick Capture highlights them inline as you type.

## 0.2.0 (2026-12-28)

### Added
- **First tracked baseline (Tkinter + pystray interface).** Global `Ctrl + Alt + Space` floating capture with live schedule preview; local natural-language date/recurrence parsing with `dateparser` fallback; actionable due popup (Done, Tomorrow, Next Week, Snooze 10m, Choose Date); sleep/resume catch-up via Windows power events; recurring reminder lifecycle; single unified list; local SQLite storage (WAL mode) with pre-migration backups and single-instance guard; `install.bat`/`run.bat`/`uninstall.bat`.

## 0.1.0 (pre-git)

- Initial release. This version predates the repository's recorded git history (the earliest commit is `0.2.0`).
