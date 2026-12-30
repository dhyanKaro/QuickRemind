# QuickRemind

[![Tests](https://github.com/dhyanKaro/QuickRemind/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/dhyanKaro/QuickRemind/actions/workflows/tests.yml)

A minimal, local-first personal reminder utility for Windows 11 with a clean native Qt interface.

Press **Ctrl + Alt + Space** from anywhere, type a line in plain English, verify the highlighted date and preview, and press **Enter**.

Everything lives as a single entry in one unified list: tasks, reminders, quotes, notes, and recurring prompts. No projects, tags, priorities, accounts, or cloud services. QuickRemind stores exactly the literal text you type; it never fetches quotes or calls external APIs.

---

## Screenshots

Quick Capture highlights recognized date and time phrases as you type and previews the exact due date before saving:

![Quick Capture with live date highlighting](docs/screenshots/quick-capture.png)

The single reminder list groups overdue, today, tomorrow, upcoming, recurring, and undated entries in one place:

![Reminder list with overdue, upcoming, recurring, and undated entries](docs/screenshots/reminder-list.png)

---

## Download & Run (Portable)

**[Download the latest release](https://github.com/dhyanKaro/QuickRemind/releases/latest)** (`QuickRemind-<version>-portable.zip`).

QuickRemind is distributed as a portable folder containing **`QuickRemind.exe`**. No Python installation or administrator rights are needed.

1. Download `QuickRemind-<version>-portable.zip` and extract the whole `QuickRemind` folder somewhere permanent (for example `Documents\QuickRemind` or `%LOCALAPPDATA%\Programs\QuickRemind`). Keep `QuickRemind.exe`, the `_internal` folder, and the `licenses` folder together.
2. Double-click **`QuickRemind.exe`**. The first launch opens your reminder list; every later launch (including Windows startup) starts minimized to the system tray.
3. Press **Ctrl + Alt + Space** anywhere to open Quick Capture.

> **Unsigned build:** The executable is not code-signed, so Windows SmartScreen may show *"Windows protected your PC"* the first time. Click **More info**, then **Run anyway**. If you prefer, you can [run from source](#run-from-source-development) instead.

### Start with Windows

Right-click the QuickRemind tray icon and tick **Start with Windows**. This creates `QuickRemind.lnk` in your Startup folder pointing directly at `QuickRemind.exe` where it currently lives. If you move the portable folder, untick and re-tick the option so the shortcut follows it.

### Your data

All data lives outside the program folder in **`%LOCALAPPDATA%\QuickRemind\`**:

- `quickremind.sqlite3` - main SQLite database (WAL mode)
- `config.json` - optional settings (hotkey, default time, keep-capture-open)
- `backups\quickremind-YYYYMMDD.sqlite3` - last 7 daily backups
- `quickremind.log` / `quickremind.log.1` - rotated error log (~256 KB cap)
- `list_window_state.json`, `qt-check.png`, pre-migration/corrupt-day copies as described below

Because data is stored separately, you can replace or move the program folder without losing your reminders.

### Updating

Exit QuickRemind from the tray menu, replace the `QuickRemind` folder with the new version, and run `QuickRemind.exe` again. Your reminders, settings, and backups stay in `%LOCALAPPDATA%\QuickRemind`.

### Uninstalling

Exit QuickRemind from the tray menu, untick **Start with Windows**, and delete the `QuickRemind` program folder. To also remove your reminders, backups, and settings, delete `%LOCALAPPDATA%\QuickRemind` (this cannot be undone; export first if unsure).

---

## Features

- **Instant global capture (`Ctrl + Alt + Space`)**: Floating Spotlight-style card that grabs keyboard focus immediately, highlights recognized date/time/recurrence phrases inline as you type (like TickTick), shows a clear schedule preview, saves on `Enter`, and closes on `Escape`. It opens on the monitor where the cursor is and is clamped to fit fully inside that monitor's available area, including high-DPI and mixed-DPI multi-monitor setups. Set `"keep_capture_open": true` in `config.json` to keep the capture bar open, cleared, and focused after each save for rapid entry (press `Enter` on an empty input or `Escape` to close).
- **Local natural-language date & recurrence parsing**: Understands relative dates, calendar dates, times of day, and recurring schedules 100% locally without sending text to external APIs:
  - *Relative:* `Call John in 10 days`, `Dentist after two weeks`, `Check oven in 10 minutes`, `In 6 months replace filter`, `Book the trip next year`, `Call mom in an hour and a half`, `Call mom 2 hours from now`
  - *Calendar:* `Renew passport December 3rd`, `December 3rd, 2027`, `12/03/2027`, `2027-01-12`, `Tomorrow`, `Next Friday`, `Pay bill on the 15th`, `Review budget end of month`
  - *Times:* `Tomorrow at 9am`, `Friday at 3:30pm`, `Next Tuesday evening`, `Friday evening at 8` (8 PM), `Tonight`, `Tomorrow at noon`, `Tomorrow at midnight`
  - *Recurring:* `Every day`, `Every week`, `Weekly`, `Every Sunday`, `Every Monday at 10am`, `Every month`, `Every year`
  - *Undated:* Any entry without a date expression is saved cleanly without a due date.
- **Actionable due popup**: When an entry becomes due, a compact notification window offers one-click actions:
  - **Done** (completes the entry, or automatically schedules the next occurrence if recurring)
  - **Tomorrow**
  - **Next Week**
  - **Snooze** (opens a small menu with **10 Minutes**, **1 Hour**, and **This Evening** before 6:00 PM — today at 6:00 PM — or **Tomorrow Morning** from 6:00 PM onward — tomorrow at 9:00 AM)
  - **Choose Date…** (supports natural language or `YYYY-MM-DD HH:MM` with quick presets; past times are rejected with a "That time has already passed." hint)
  - Due popup and list cards show plain due wording (for example `Due · Today · 2:00 PM`), including for overdue entries, while overdue rows keep their red styling and the main list keeps its `Overdue` section header.
  - The popup opens on the cursor's monitor and is clamped so the whole window and all five action buttons stay inside that monitor's available area.
  - Closing the popup never deletes or completes your reminder.
- **Reliable missed-reminder recovery after sleep or restart**: QuickRemind listens for Windows power-resume events (`WM_POWERBROADCAST`), detects sleep time jumps, and scans on startup. If your laptop sleeps through a 2:00 PM reminder and you open it at 4:00 PM, the overdue reminder appears immediately without waking your machine during sleep or bombarding you in an aggressive loop.
- **Pause reminders when you need quiet**: Right-click the tray icon to choose **Pause reminders for 1 hour**, **Pause until tomorrow (9:00 AM)**, or **Resume reminders** (enabled only while paused). The pause end time is persisted in `%LOCALAPPDATA%\QuickRemind\quickremind.sqlite3` so it survives restarts, and the tray tooltip and menu reflect the paused state. While paused, due popups are suppressed and overdue entries stay pending in the list. When the pause expires or you resume, a single catch-up pass shows any missed reminders once without duplicates.
- **Start with Windows toggle in the tray**: The tray menu's checkable **Start with Windows** action reflects whether `QuickRemind.lnk` exists in your Windows Startup folder. Clicking it creates or removes that shortcut (pointing at `QuickRemind.exe` in the portable build, or at `.venv\Scripts\pythonw.exe` + `app.pyw` when running from source), and the checkmark refreshes every time the tray menu opens. Failures are logged and reported with a tray notification.
- **Recurring reminders that stay intact**: Completing a recurring occurrence advances it to its next future slot instead of deleting it. Rescheduling the current occurrence (e.g., moving Monday's reminder to Tuesday) preserves the underlying weekly/monthly schedule. **Next Week** on a recurring reminder defers the current occurrence to the same time next week while keeping the rule, with no duplicate entries created: a daily reminder stays quiet until that day next week, fires once, and resumes its daily cadence from there. **Tomorrow** works the same way for a single day. The **Snooze** presets (10 Minutes, 1 Hour, This Evening / Tomorrow Morning) also keep the recurring schedule intact and clear any earlier alert state.
- **Optional `config.json` for custom hotkey and default time**: Create `%LOCALAPPDATA%\QuickRemind\config.json` (optional; missing or invalid values safely fall back to defaults with a log warning) to change the global capture hotkey and the default time used for date-only entries:

  ```json
  {
    "hotkey": { "modifiers": ["ctrl", "alt"], "key": "Space" },
    "default_time": "09:00",
    "keep_capture_open": false
  }
  ```

  `modifiers` accepts any subset of `ctrl`, `alt`, `shift`, `win`; `key` accepts `Space`, `F1`–`F24`, a single letter `A`–`Z`, or a digit `0`–`9`. `default_time` is 24-hour `HH:MM` (default `09:00`). `keep_capture_open` (default `false`) saves with `Enter`/Add, clears the input and preview, and keeps Quick Capture open and focused for the next entry; pressing `Enter` on an empty input or `Escape` still closes it. The tray Quick Capture entry and the hotkey-conflict warning show the configured combination, and the configured default time is used for date-only entries, recurring entries without a time, and list/dialog date parsing.
- **Starts quietly in the tray after the first run**: The very first launch opens the reminder list so new users can see where everything lives; every later launch (including Windows startup) starts minimized to the system tray, ready for `Ctrl + Alt + Space` or a click on the tray icon. Passing `--list` or `--capture` still opens that window immediately on any launch (including on a running instance).
- **Follows Windows light/dark theme automatically**: Detects the Windows app theme at startup (registry / Qt color scheme) and switches live whenever Windows switches between Light and Dark mode, including all windows, dialogs, menus, tray menu, checkboxes, and inline highlight colors.
- **One clean list**: Click the QuickRemind tray icon to toggle the list open or hidden (or press `Ctrl + L` inside Quick Capture) to view overdue, upcoming, recurring, and undated entries in one linear list where you can add, edit, reschedule, complete, or delete items. Subtle non-interactive section headers (`Overdue`, `Today`, `Tomorrow`, `Upcoming`, `No date`) group the same single list, appearing only when that group has entries while `Recently completed` keeps its existing section. Edited schedules that point to a time already in the past are rejected with a hint, while title-only edits to overdue entries still save normally. Your scroll position is preserved after Done, Tomorrow, Delete, or Edit, so long lists stay right where you were. Focus a card and press `Delete` (or click **Delete**) to remove it immediately; a toast with an **Undo** button appears for about 6 seconds and restores the exact entry if clicked. Keyboard navigation: `Up`/`Down` move focus between the visible rows in display order and scroll the focused row into view, `Space` toggles Done on the focused card (completing or advancing a recurring entry, or Undo on a completed row), and `Enter` opens Edit for a focused pending card. These keys never hijack typing in the quick-add bar, the Show completed checkbox, or open dialogs. After adding an entry, keyboard focus stays in the quick-add bar so you can type the next one right away. When **Show completed** is checked and completed entries exist, a compact **Clear completed** button appears next to the **Recently completed** header; after a Yes/No confirmation it permanently deletes only completed entries (pending and recurring reminders are never touched) and hides itself when nothing remains. Each row shows **Done** and **Delete**; hover a row (or Tab to it) to reveal **Tomorrow**, **Date…**, and **Edit**. Window resizing is smooth, preview hints wrap cleanly, and controls use a flat Windows 11-style look with native Segoe UI Variable typography. The list window remembers its size and position across launches (saved to `%LOCALAPPDATA%\QuickRemind\list_window_state.json`); if a saved position is off-screen after a monitor change it is clamped back on-screen or resets to a centered 780x620 window, while a first launch keeps the default size. Only the main list window is remembered.
- **Accessible controls**: Key inputs, buttons, checkboxes, dialogs, and row actions expose screen-reader names (with helpful tooltips on tray and icon-style actions) so the capture bar and reminder list work with assistive technology.
- **100% local SQLite storage**: Stored in `%LOCALAPPDATA%\QuickRemind\quickremind.sqlite3` (WAL mode enabled), with automatic database backup before schema upgrades, a rotating daily backup in `%LOCALAPPDATA%\QuickRemind\backups\` (last 7 kept), and a single-instance guard. On startup QuickRemind runs a SQLite integrity check on an existing database; if it is corrupt, the bad database and any `-wal`/`-shm` sidecars are moved aside as timestamped `*.corrupt-YYYYMMDD-HHMMSS*` files (never deleted) and the newest valid daily backup (or pre-migration backup) is restored automatically. If no valid backup exists, the corrupt files are left untouched and QuickRemind shows a clear error dialog instead of creating an empty database.
- **Export / Import JSON (format version 1)**: Right-click the tray icon and choose **Export reminders...** to save every pending and completed entry to a UTF-8 JSON file, or **Import reminders...** to merge reminders from a QuickRemind export into your list. Export documents use `"format": "quickremind-reminders"`, `"version": 1`, and include `title`, `due_at`, `recurrence`, `status`, `created_at`, `last_alerted_at`, `acknowledged_due_at`, and `completed_at` for each reminder. Import validates the file, inserts valid entries with fresh ids in one transaction without deleting existing reminders, skips malformed entries with a short summary, triggers a daily backup first, and does nothing if you cancel the file dialog. See [Export / Import JSON Format](#export--import-json-format).

---

## Keyboard Shortcuts & Controls

| Shortcut / Control | Action |
| --- | --- |
| **`Ctrl + Alt + Space`** (Global, default; configurable) | Open floating Quick Capture from any app (change via `hotkey` in `config.json`) |
| **`Enter`** (in Quick Capture / Dialogs) | Save entry / confirm reschedule (with `keep_capture_open`, clears and stays open; empty input closes) |
| **`Escape`** (in Quick Capture / List / Dialogs) | Close window without saving (always closes Quick Capture even with `keep_capture_open`) |
| **`Ctrl + L`** (in Quick Capture) | Switch directly to the main reminder list |
| **`Ctrl + N`** (in Reminder List) | Jump to the quick-add bar |
| **`Up` / `Down`** (focused card in Reminder List) | Move focus to the previous / next visible row in display order and scroll it into view |
| **`Space`** (focused card in Reminder List) | Toggle Done on the focused card: complete/advance a pending row, or Undo a completed row |
| **`Enter`** (focused pending card in Reminder List) | Open Edit for the focused pending entry |
| **`Delete`** (focused card in Reminder List) | Delete the focused entry immediately (Undo toast for ~6 seconds) |
| **Left-click Tray Icon** | Toggle the main reminder list open/hidden |
| **Right-click Tray Icon** | Open list, open Quick Capture, pause reminders (1 hour or until tomorrow 9:00 AM), resume reminders, toggle **Start with Windows**, **Export reminders...** / **Import reminders...**, or exit QuickRemind |

---

## Default Date Rules

- **Date-only entries** default to **9:00 AM** local time (configurable with `default_time` in `config.json`, e.g. `"07:30"`). Explicit times and time-of-day words always win.
- **Time-of-day words:** `morning` → 9:00 AM, `afternoon` → 2:00 PM, `evening` → 6:00 PM, `tonight` → 8:00 PM. Next to a clock time they decide AM or PM instead: `Friday evening at 8` → 8:00 PM, `Friday morning at 9` → 9:00 AM.
- **Month/day without a year** (e.g. `December 3rd`) automatically selects the next future occurrence.
- **"On the Nth"** (e.g. `on the 15th`) selects the next future occurrence of that day of the month; if this month's day has already passed (or the month has no such day), it moves to the next month that has it.
- **"End of month"** means the last day of the current month; if that day's time has already passed, it means the last day of next month.
- **Numeric slash dates** (`12/03/2027` or `12/03`) follow your Windows short-date day/month order (for example `M/d/yyyy` → `MM/DD`, `dd/MM/yyyy` → `DD/MM`), falling back to `MM/DD`. Unambiguous values like `25/12/2027` work in either order, and impossible dates never parse. When both numbers are 12 or less, the preview shows a small note (`Assumes MM/DD` or `Assumes DD/MM`); if a second date-like phrase is left in the title, the preview notes `Another date-like phrase was kept in the text`.

---

## Export / Import JSON Format

**Export reminders...** and **Import reminders...** live in the tray icon's right-click menu. Exports are UTF-8 JSON with format version 1:

```json
{
  "format": "quickremind-reminders",
  "version": 1,
  "exported_at": "2026-12-29T12:00:00",
  "reminders": [
    {
      "title": "Pay rent",
      "due_at": "2027-01-01T09:00:00",
      "recurrence": { "freq": "monthly", "interval": 1, "day_of_month": 1, "time": "09:00" },
      "status": "pending",
      "created_at": "2026-12-29T12:00:00",
      "last_alerted_at": null,
      "acknowledged_due_at": null,
      "completed_at": null
    }
  ]
}
```

`due_at`, `created_at`, `last_alerted_at`, `acknowledged_due_at`, and `completed_at` are naive local ISO datetimes (or `null`); `status` is `pending` or `completed`; `recurrence` is an object (or `null`). Imports require `"format": "quickremind-reminders"` and `"version": 1`, skip malformed entries while reporting how many were imported/skipped, assign fresh ids, and never delete existing reminders.

---

## Manual Verification (High DPI & Multi-Monitor)

Window clamping and scaling are pure-logic tested, but also check these on real displays after UI changes (use the built `QuickRemind.exe`, not just the source run):

1. **150% and 200% display scaling (single monitor):** set Windows *Settings → System → Display → Scale* to 150%, then 200%. Press `Ctrl + Alt + Space` and confirm the capture card is fully visible (Add button and preview inside the screen) and text/preview stay readable. Trigger an overdue reminder and confirm the due popup fits fully inside the work area with all five actions on one row.
2. **Mixed-DPI multi-monitor:** connect a secondary monitor (for example 100% and 150%, or landscape + portrait). Move the mouse onto the secondary monitor, press `Ctrl + Alt + Space`, and confirm the capture bar opens on that monitor and fits inside it. Move the mouse to the other monitor, trigger an overdue reminder, and confirm the popup appears on the cursor's monitor and stays fully on-screen.
3. **Negative/offset monitor layouts:** arrange a monitor to the left of or above the primary display (Windows gives it negative coordinates). Repeat step 2; both the capture bar and due popup should stay fully inside the correct monitor.
4. **List window restore:** resize/move the main list on one monitor, close it, change the monitor layout or scaling, and reopen it. It should clamp back on-screen (or fall back to the centered 780x620 default) rather than opening off-screen.
5. **Accessibility spot-check:** enable Windows Narrator (or Inspect.exe) and Tab through Quick Capture, the due popup, the list header/rows, and both dialogs; controls should announce their names (for example "Quick capture input", "Add reminder", "Show completed entries").
6. **Portable build smoke check on a machine without Python:** unzip on a clean Windows 11 machine (or a new Windows Sandbox), launch `QuickRemind.exe`, confirm no console window appears, the tray icon and list open, an overdue popup works, **Start with Windows** creates a Startup shortcut pointing at `QuickRemind.exe`, and `%LOCALAPPDATA%\QuickRemind` is used for all data.

---

## Run from Source (Development)

Requirements: Windows 11, Python 3.11+ (with the Python Launcher `py` enabled), and network access for first-time package installation.

1. Place the `quickremind` folder somewhere permanent and double-click **`install.bat`**. It creates a `.venv`, installs pinned dependencies from `requirements.lock`, adds a Startup shortcut, and launches QuickRemind.
2. Run manually with **`run.bat`** (or `.\.venv\Scripts\pythonw.exe app.pyw` from inside `quickremind\`). Optional flags: `run.bat --list`, `run.bat --capture`.
3. **`uninstall.bat`** removes the source-mode Startup shortcut; your database is untouched.

Run the automated test suite (125 tests, offscreen Qt):

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

or double-click `run-tests.bat`. Every push and pull request also runs the same test suite on Windows through GitHub Actions (`.github/workflows/tests.yml`).

`requirements.lock` pins exact runtime versions; `requirements.txt` lists the top-level runtime packages (`dateparser`, `PySide6-Essentials`).

---

## Building the Portable Release

The release build is a PyInstaller one-folder bundle zipped for distribution:

```powershell
.\build.ps1
```

The script:

1. Runs the unittest suite (use `-SkipTests` to skip while iterating).
2. Creates `.venv-build` on first run and installs `requirements.lock` + `requirements-build.txt` (PyInstaller pinned).
3. Regenerates `assets\quickremind.ico` from the app's clock-icon drawing (`tools\make_icon.py`) and `build\version_info.txt` from `VERSION` (`tools\make_version_info.py`).
4. Builds `dist\QuickRemind\QuickRemind.exe` using `packaging\QuickRemind.spec` (windowed, one-folder, with file icon and Windows version resource).
5. Copies `LICENSE`, `THIRD_PARTY_NOTICES.txt`, `START_HERE.txt`, and `licenses\` next to the exe.
6. If `-Sign` is passed, Authenticode-signs and timestamps `QuickRemind.exe` before packaging (see [Code signing](#code-signing-optional)).
7. Zips the folder as `dist\QuickRemind-<version>-portable.zip` and writes `dist\SHA256SUMS.txt`.

Build outputs (`build\`, `dist\`, `.venv-build\`, `*.zip`) are git-ignored. Releases are tagged `v<version>` in git; attach the portable ZIP and `SHA256SUMS.txt` to the release page (`gh release create v<version> dist\QuickRemind-<version>-portable.zip dist\SHA256SUMS.txt --title ... --notes-file ...`).

### Code signing (optional)

The current release is unsigned, so Windows SmartScreen may warn on first launch. Future builds can be signed once you have a code-signing certificate and the Windows SDK (`signtool.exe` on `PATH` or under `Windows Kits\10\bin`):

```powershell
# Certificate in the Windows certificate store (recommended):
$env:QUICKREMIND_SIGN_THUMBPRINT = "<certificate SHA-1 thumbprint>"
.\build.ps1 -Sign

# Or sign with a PFX file:
$env:QUICKREMIND_SIGN_PFX = "C:\path\to\certificate.pfx"
$env:QUICKREMIND_SIGN_PFX_PASSWORD = "<password>"
.\build.ps1 -Sign
```

The script signs `QuickRemind.exe` with SHA-256 and a timestamp server (default `http://timestamp.digicert.com`, override with `QUICKREMIND_SIGN_TIMESTAMP_URL`), verifies the signature with `signtool verify /pa`, and then creates the ZIP. EV certificates establish SmartScreen reputation immediately; OV certificates build reputation over time. Without `-Sign` the build script behaves exactly as before.

---

## Known Limitations

- **Does not wake a sleeping PC:** By design, QuickRemind does not use wake timers or sound alarms while Windows is asleep; it catches up as soon as Windows resumes or QuickRemind starts.
- **Requires QuickRemind to be running:** If you explicitly exit QuickRemind from the tray menu, reminders won't pop up until you launch it again (at which point any missed reminders are caught up immediately).
- **Global shortcut conflicts:** If another running application has already claimed your configured hotkey (default `Ctrl + Alt + Space`), Windows won't allow a second registration; QuickRemind will warn you and remain accessible from the system tray icon or `QuickRemind.exe --capture`.
- **Elevated windows and the global hotkey:** When a window running as administrator/elevated has focus, Windows UIPI (User Interface Privilege Isolation) can prevent non-elevated QuickRemind from receiving the global `Ctrl + Alt + Space` hotkey. As a workaround, use the tray icon or `QuickRemind.exe --capture`, or run QuickRemind elevated if needed (not recommended by default).
- **Wall-clock local time (time zones & DST):** Due times are stored as naive local wall-clock datetimes (for example `2026-12-28T09:00:00`, with no UTC offset). A 9:00 AM reminder fires at 9:00 AM in whatever time zone Windows is currently using, and calendar-day phrases and recurring reminders keep their local clock time across daylight-saving changes. Traveling to another time zone reinterprets existing reminders in the new local clock rather than preserving the original zone's instant. Sub-day relative phrases such as "in 2 hours" and the elapsed Snooze presets (10 Minutes, 1 Hour) add real elapsed time before storing the local wall-clock result, so they stay accurate across spring-forward jumps; This Evening and Tomorrow Morning are calendar wall-clock time. Explicit times in the repeated fall-back hour are stored as local wall-clock time and can fire on the first occurrence (up to an hour early); times in a spring-forward gap fire at the next valid clock time.
- **Unsigned portable build:** Distribution is a portable ZIP with `QuickRemind.exe` (no installer, no auto-updater, and the current release is not code-signed). Windows SmartScreen may warn on first launch; see [Download & Run](#download--run-portable). Future builds can be signed with `build.ps1 -Sign` (see [Code signing](#code-signing-optional)).

## Technical Notes

- Python + **PySide6 (Qt 6)** native Windows 11 UI (smooth resizing, crisp DPI scaling, flat list rows with native Windows 11 Segoe UI Variable typography, custom app/tray icon generated from code, automatic Light/Dark theme following)
- SQLite persistence (`core.py`, WAL mode, automatic pre-migration and daily rotating backups); the error log `%LOCALAPPDATA%\QuickRemind\quickremind.log` rotates to `quickremind.log.1` at ~256 KB and keeps one previous file
- Naive local wall-clock timestamps (`YYYY-MM-DDTHH:MM:SS`, no UTC offset) stored in SQLite; sub-day relative durations and snooze use elapsed real-time arithmetic across DST, while calendar days and recurrence use local wall-clock time
- Windows `RegisterHotKey` global shortcut (`Ctrl + Alt + Space`) and `WM_POWERBROADCAST` sleep-resume listener, using explicit 64-bit-safe Win32 ctypes signatures
- `dateparser` fallback for uncommon date phrases (core relative/calendar/recurrence expressions parsed deterministically locally)
- Single-instance guard (named mutex + IPC) to open the list or capture window from a second launch
- Portable executable built with PyInstaller (one-folder, windowed) from `packaging/QuickRemind.spec`; third-party notices and license texts ship in `THIRD_PARTY_NOTICES.txt` and `licenses/`
