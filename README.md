# QuickRemind

[![Tests](https://github.com/dhyanKaro/QuickRemind/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/dhyanKaro/QuickRemind/actions/workflows/tests.yml)

A minimal, offline reminder app for Windows. Press **Ctrl+Alt+Space**, type a reminder in plain English, and press **Enter**.

QuickRemind keeps one simple list. Each reminder is plain text with an optional date, time, or repeating schedule. Everything runs on your PC: no account, cloud sync, or telemetry.

## Screenshots

Quick Capture highlights recognized date and time phrases as you type and previews the reminder before you save it:

![Quick Capture highlighting a date and time](docs/screenshots/quick-capture.png)

The reminder list keeps overdue, today, tomorrow, upcoming, and undated reminders together. Repeating reminders stay in their normal date group and show their schedule on the card:

![Reminder list grouped by Overdue, Today, Tomorrow, Upcoming, and No date](docs/screenshots/reminder-list.png)

## Download and run

**[Download the latest release](https://github.com/dhyanKaro/QuickRemind/releases/latest)** (`QuickRemind-<version>-portable.zip`).

QuickRemind is built for **64-bit Windows 10 (version 1809 or later) and Windows 11**. The download is a no-install folder containing `QuickRemind.exe`; Python and administrator rights are not required.

1. Download the ZIP and extract the whole `QuickRemind` folder somewhere permanent, such as `Documents\QuickRemind` or `%LOCALAPPDATA%\Programs\QuickRemind`. Keep `QuickRemind.exe`, `_internal`, and `licenses` together.
2. Double-click **`QuickRemind.exe`**. The first launch opens your reminder list; later launches start in the system tray.
3. Press **Ctrl+Alt+Space** to open Quick Capture from another app.

> **Unsigned build:** Windows SmartScreen may show *"Windows protected your PC"* the first time. Click **More info**, then **Run anyway**. You can also [run from source](DEVELOPING.md#run-from-source).

### Start with Windows

Right-click the QuickRemind tray icon and check **Start with Windows**. QuickRemind creates a shortcut in your Startup folder pointing at `QuickRemind.exe` where it currently lives. If you move the program folder, uncheck and recheck the option.

### Your data

Everything is stored outside the program folder in **`%LOCALAPPDATA%\QuickRemind\`**:

- `quickremind.sqlite3` - reminders and settings, including the current pause state
- `config.json` - optional settings (hotkey, default time, keep-capture-open)
- `backups\quickremind-YYYYMMDD.sqlite3` - the last 7 daily backups
- `quickremind.log` / `quickremind.log.1` - a small rotating error log
- `list_window_state.json` - the list window's saved size and position

Because your data lives separately, you can replace or move the program folder without losing reminders.

QuickRemind checks the database at startup. If it is damaged, the original files are kept and the newest valid backup is restored. If no valid backup exists, QuickRemind shows an error instead of creating an empty list.

**Export and import:** Right-click the tray icon and choose **Export reminders...** or **Import reminders...** to save or merge reminders as JSON. Import adds reminders without deleting existing ones. See [Export/Import JSON format](docs/export-format.md).

### Updating

Exit QuickRemind from the tray menu, replace the program folder with the new version, and run `QuickRemind.exe` again. Reminders, settings, and backups stay in `%LOCALAPPDATA%\QuickRemind`.

### Uninstalling

Exit QuickRemind from the tray menu, uncheck **Start with Windows**, and delete the program folder. To remove reminders, backups, and settings as well, delete `%LOCALAPPDATA%\QuickRemind` (this cannot be undone; export first if unsure).

## Using QuickRemind

- **Capture from another app:** The default hotkey **Ctrl+Alt+Space** opens a floating capture bar. Recognized dates, times, and repeat phrases are highlighted as you type, and the preview shows when the reminder will be due. Press **Enter** or **Add** to save, **Escape** to cancel, or **Ctrl+L** to open the list. Set `"keep_capture_open": true` in `config.json` to keep the bar open and cleared after each save.
- **Natural-language dates and repeats:** Try `Call the dentist in two weeks`, `Pay rent tomorrow at 9am`, `Renew passport December 3rd`, or `Review this document every Monday at 10am`. Text without a date is saved to the **No date** group. See [Dates, times, and repeats](#dates-times-and-repeats).
- **One reminder list:** Add reminders at the top, then hover a row (or Tab to it) for **Tomorrow**, **Date...**, and **Edit**. Each row also has **Done** and **Delete**. Deleting shows an **Undo** toast for about 6 seconds. **Show completed** reveals finished reminders, and **Clear completed** permanently removes them after confirmation. The list remembers its size and position.
- **Due reminders:** When a reminder is due, a popup offers **Done**, **Tomorrow**, **Next Week**, **Snooze**, and **Choose Date...**. The **Snooze** menu includes **10 Minutes**, **1 Hour**, **This Evening** (or **Tomorrow Morning** from 6:00 PM onward), and **Next Week**. Closing the popup leaves the reminder in your list. If the PC was asleep or QuickRemind was closed, missed reminders appear when Windows resumes or QuickRemind starts again.
- **Repeating reminders:** **Done** advances a repeating reminder to its next occurrence. **Tomorrow**, **Next Week**, and **Snooze** move only the current occurrence and keep the schedule; **Done** then resumes the normal cadence.
- **Quiet mode:** Right-click the tray icon to pause reminders for 1 hour or until tomorrow at 9:00 AM, or to resume them. Pausing survives restarts; reminders that come due while paused are shown in one catch-up when the pause ends.
- **Appearance and access:** QuickRemind follows the Windows light/dark setting and scales with display DPI. Buttons, inputs, and row actions have accessible names for screen readers.

### Keyboard shortcuts

| Shortcut | Where | Action |
| --- | --- | --- |
| **Ctrl+Alt+Space** | Anywhere (default; configurable) | Open Quick Capture |
| **Enter** | Quick Capture / dialogs | Add the reminder / confirm the dialog |
| **Escape** | Quick Capture / list / dialogs | Close without saving |
| **Ctrl+L** | Quick Capture | Open the reminder list |
| **Ctrl+N** | Reminder list | Focus the add bar |
| **Up / Down** | Focused row | Move between visible rows |
| **Space** | Focused row | Mark done, or undo a completed reminder |
| **Enter** | Focused pending row | Edit the reminder |
| **Delete** | Focused row | Delete with an Undo toast |
| **Left-click tray icon** | Tray | Show or hide the reminder list |
| **Right-click tray icon** | Tray | Open the list, capture, pause/resume, Start with Windows, export/import, or exit |

### Settings

Create `%LOCALAPPDATA%\QuickRemind\config.json` (optional). Missing or invalid values fall back to defaults and are noted in the log.

```json
{
  "hotkey": { "modifiers": ["ctrl", "alt"], "key": "Space" },
  "default_time": "09:00",
  "keep_capture_open": false
}
```

- `hotkey`: `modifiers` can combine `ctrl`, `alt`, `shift`, and `win`; `key` can be `Space`, `F1`-`F24`, `A`-`Z`, or `0`-`9`.
- `default_time`: 24-hour `HH:MM`, used when a date has no explicit time.
- `keep_capture_open`: keep Quick Capture open after saving.

## Dates, times, and repeats

- **Date only:** uses 9:00 AM local time by default (`default_time` changes this). An explicit time always wins.
- **Times of day:** `morning` = 9:00 AM, `afternoon` = 2:00 PM, `evening` = 6:00 PM, `tonight` = 8:00 PM. Next to a clock time they choose AM or PM instead: `Friday evening at 8` means 8:00 PM. Clock times accept `am`/`pm` or the short suffixes `a`/`p` (`9a` = 9:00 AM, `10p` = 10:00 PM).
- **Month and day without a year:** picks the next future occurrence.
- **On the Nth:** `on the 15th` picks the next future 15th, skipping months that do not have that day.
- **End of month:** the last day of the current month, or next month if that time has already passed.
- **Numeric slash dates:** `12/03/2027` and `12/03` follow your Windows short-date order (month/day or day/month). Unambiguous dates such as `25/12/2027` work either way. The preview notes an assumption when both numbers are 12 or less.
- **Relative times:** `in 10 minutes` and `in 2 hours` count real elapsed time; `in 3 days`, `tomorrow`, and `next week` use calendar days. `in an hour and a half` and `2 hours from now` are also supported, and hours can be written compactly as `h` (`in 24h`, `2h from now`).
- **Repeats:** `every day`, `every weekday`, `every week`, `weekly`, `every Sunday`, `every Monday at 10am`, `every month`, and `every year`. Weekly repeats keep their original weekday even if one occurrence is moved.

Parsing happens entirely on your PC. Uncommon date phrases are handled by the local `dateparser` library; text is never sent to an external service.

## Known limitations

- **Sleeping PCs:** QuickRemind does not wake a sleeping PC or play an alarm. It catches up when Windows resumes or QuickRemind starts.
- **QuickRemind must be running:** If you exit from the tray, popups stop until you launch it again; missed reminders are shown on the next launch.
- **Hotkey conflicts:** If another app already owns your hotkey, QuickRemind warns you and remains usable from the tray icon.
- **Elevated windows:** When an administrator window has focus, Windows can block a non-elevated app from receiving the global hotkey. Use the tray icon or run QuickRemind elevated if needed (not recommended by default).
- **Local wall-clock time:** Reminders are stored as local date and time, so they follow your current Windows time zone. Calendar and repeating reminders keep their local clock time across daylight-saving changes. An ambiguous time during the repeated fall-back hour can fire on its first occurrence (up to an hour early).
- **Unsigned download:** The ZIP has no installer, auto-updater, or code signature, so SmartScreen may warn on first launch.

## Development

Build, test, signing, and manual verification instructions are in [DEVELOPING.md](DEVELOPING.md). Source setup is summarized below:

1. Put the repository folder somewhere permanent.
2. Double-click **`install.bat`** to create `.venv`, install pinned packages, add a Startup shortcut, and launch QuickRemind.
3. Use **`run.bat`** (or `run.bat --list` / `run.bat --capture`) to launch it later. **`uninstall.bat`** removes the Startup shortcut without touching your data.

Requirements for source mode: 64-bit Windows 10 (1809+) or Windows 11, Python 3.11-3.15 (64-bit) with the Python Launcher (`py`) enabled, and internet access for first-time package installation.

## License

QuickRemind is released under the [MIT License](LICENSE). Third-party attributions are in [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).
