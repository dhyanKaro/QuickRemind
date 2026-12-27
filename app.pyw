"""QuickRemind: a tiny, local-first Windows 11 personal reminder utility.

Press Ctrl + Alt + Space anywhere to capture an entry with optional natural-language
dates or recurring schedules. Stores everything locally in SQLite and reliably catches
up on overdue reminders after laptop sleep or restart.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import queue
import sqlite3
import sys
import threading
import time as time_mod
import traceback
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Callable, Optional

import tkinter as tk
from tkinter import messagebox

# Ensure sibling module imports work whether launched via pythonw app.pyw or imported by tests
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from core import (  # noqa: E402
    APP_DIR,
    APP_NAME,
    DATEPARSER_IMPORT_ERROR,
    DB_PATH,
    DEFAULT_REMINDER_TIME,
    ParsedEntry,
    RecurrenceRule,
    ReminderStore,
    add_months,
    format_clock_time,
    format_due_datetime,
    log_error,
    parse_date_input,
    parse_entry,
    parse_number,
    parse_reminder,
)

try:
    import pystray
    from PIL import Image, ImageDraw
except Exception as exc:  # pragma: no cover
    pystray = None
    Image = ImageDraw = None
    TRAY_IMPORT_ERROR: Optional[Exception] = exc
else:
    TRAY_IMPORT_ERROR = None

# Win32 constants
HOTKEY_ID = 0x5142
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20

WM_DESTROY = 0x0002
WM_QUIT = 0x0012
WM_POWERBROADCAST = 0x0218
WM_HOTKEY = 0x0312
WM_APP_SHOW_LIST = 0x8001
WM_APP_SHOW_CAPTURE = 0x8002

PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
ERROR_ALREADY_EXISTS = 183

MSG_WINDOW_CLASS = "QuickRemindWin32MessageHost"
SINGLETON_MUTEX_NAME = "Local\\QuickRemindSingletonMutex_v2"

POLL_INTERVAL_MS = 2000
SLEEP_GAP_THRESHOLD_SECONDS = 25.0

# Minimal native-inspired light palette
BG_WINDOW = "#F4F6F8"
BG_CARD = "#FFFFFF"
BG_OVERDUE = "#FFF7F6"
BG_ACCENT = "#1D5FA7"
BG_ACCENT_HOVER = "#174E8A"
BG_SUBTLE_BTN = "#EEF1F5"
BG_SUBTLE_HOVER = "#E1E6ED"
BORDER_LIGHT = "#DCE1E8"
BORDER_OVERDUE = "#F2B8B5"
TEXT_PRIMARY = "#151D26"
TEXT_SECONDARY = "#5A6675"
TEXT_MUTED = "#7B8794"
TEXT_OVERDUE = "#B42318"
TEXT_RECUR = "#1D5FA7"


def enable_high_dpi() -> None:
    """Enable sharp Per-Monitor v2 DPI scaling on Windows 11."""
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def force_foreground_window(win: tk.Toplevel) -> None:
    """Reliably bring a floating Tkinter window to foreground focus on Windows 11."""
    win.deiconify()
    win.lift()
    win.attributes("-topmost", True)
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
            fg_hwnd = user32.GetForegroundWindow()
            fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
            cur_tid = kernel32.GetCurrentThreadId()
            attached = False
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
            try:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(fg_tid, cur_tid, False)
        except Exception:
            pass
    try:
        win.focus_force()
    except tk.TclError:
        pass


def make_flat_button(
    parent: tk.Widget,
    text: str,
    command: Callable[[], None],
    primary: bool = False,
    danger: bool = False,
    padx: int = 10,
    pady: int = 4,
    font_size: int = 9,
) -> tk.Button:
    if primary:
        bg, fg, abg, afg = BG_ACCENT, "#FFFFFF", BG_ACCENT_HOVER, "#FFFFFF"
        weight = "bold"
    elif danger:
        bg, fg, abg, afg = "#FDF2F2", TEXT_OVERDUE, "#F9E0DF", TEXT_OVERDUE
        weight = "normal"
    else:
        bg, fg, abg, afg = BG_SUBTLE_BTN, TEXT_PRIMARY, BG_SUBTLE_HOVER, TEXT_PRIMARY
        weight = "normal"

    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=abg,
        activeforeground=afg,
        relief="flat",
        bd=0,
        padx=padx,
        pady=pady,
        cursor="hand2",
        font=("Segoe UI", font_size, weight),
    )
    btn.bind("<Enter>", lambda _e: btn.configure(bg=abg))
    btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
    return btn


def create_app_icon_image(size: int = 64, has_overdue: bool = False):
    if Image is None or ImageDraw is None:
        return None
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    fill = (180, 35, 24, 255) if has_overdue else (29, 95, 167, 255)
    pad = max(4, size // 10)
    draw.rounded_rectangle((pad, pad, size - pad, size - pad), radius=size // 5, fill=fill)
    c_pad = size // 4
    draw.ellipse((c_pad, c_pad, size - c_pad, size - c_pad), outline="white", width=max(2, size // 16))
    mid = size // 2
    draw.line(
        (mid, c_pad + size // 10, mid, mid, mid + size // 7, mid + size // 12),
        fill="white",
        width=max(2, size // 16),
    )
    return image


class ChooseDateDialog:
    """Compact date & optional time picker dialog with instant natural-language + calendar date preview."""

    def __init__(
        self,
        parent: tk.Misc,
        row: sqlite3.Row,
        on_select: Callable[[datetime], None],
    ):
        self.row = row
        self.on_select = on_select
        self.current_due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
        self.fallback_time = self.current_due.time() if self.current_due else DEFAULT_REMINDER_TIME

        win = tk.Toplevel(parent)
        self.win = win
        win.title("Choose Date")
        win.configure(bg=BG_WINDOW)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.transient(parent if isinstance(parent, (tk.Tk, tk.Toplevel)) else None)

        outer = tk.Frame(win, bg=BG_WINDOW, padx=18, pady=15)
        outer.pack(fill="both", expand=True)

        title_preview = row["title"] if len(row["title"]) <= 58 else row["title"][:55] + "…"
        tk.Label(
            outer,
            text=title_preview,
            font=("Segoe UI", 10, "bold"),
            bg=BG_WINDOW,
            fg=TEXT_PRIMARY,
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            outer,
            text="Enter a date and optional time (e.g. tomorrow at 2pm, next Tuesday, Dec 3, 2027-01-15 14:00):",
            font=("Segoe UI", 9),
            bg=BG_WINDOW,
            fg=TEXT_SECONDARY,
            anchor="w",
        ).pack(fill="x", pady=(6, 4))

        default_val = (
            (datetime.now().date() + timedelta(days=1)).strftime("%Y-%m-%d")
            + f" {self.fallback_time.strftime('%H:%M')}"
        )
        self.entry = tk.Entry(
            outer,
            font=("Segoe UI", 11),
            relief="solid",
            bd=1,
            bg="#FFFFFF",
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
        )
        self.entry.pack(fill="x", ipady=5)
        self.entry.insert(0, default_val)
        self.entry.selection_range(0, tk.END)

        self.preview_var = tk.StringVar(value="")
        self.preview_lbl = tk.Label(
            outer,
            textvariable=self.preview_var,
            font=("Segoe UI", 9),
            bg=BG_WINDOW,
            fg=BG_ACCENT,
            anchor="w",
        )
        self.preview_lbl.pack(fill="x", pady=(5, 8))

        # Quick preset chips
        presets = tk.Frame(outer, bg=BG_WINDOW)
        presets.pack(fill="x", pady=(0, 10))
        for label, expr in (
            ("Later today (+3h)", "in 3 hours"),
            ("Tomorrow 9am", "tomorrow at 9am"),
            ("This Evening", "today at 6pm"),
            ("Next Monday", "next Monday at 9am"),
            ("In 2 Weeks", "in 2 weeks"),
        ):
            make_flat_button(
                presets,
                label,
                command=lambda v=expr: self._set_expr(v),
                padx=8,
                pady=3,
                font_size=8,
            ).pack(side="left", padx=(0, 5))

        btns = tk.Frame(outer, bg=BG_WINDOW)
        btns.pack(fill="x")
        make_flat_button(btns, "Reschedule", self._confirm, primary=True, padx=14, pady=5).pack(side="right")
        make_flat_button(btns, "Cancel", win.destroy, padx=12, pady=5).pack(side="right", padx=(0, 8))

        self.entry.bind("<KeyRelease>", lambda _e: self._update_preview())
        self.entry.bind("<Return>", lambda _e: self._confirm())
        self.entry.bind("<Escape>", lambda _e: win.destroy())
        self._update_preview()

        QuickRemindApp.center_window(win, 500, 205)
        force_foreground_window(win)
        self.entry.focus_force()

    def _set_expr(self, expr: str) -> None:
        self.entry.delete(0, tk.END)
        self.entry.insert(0, expr)
        self._update_preview()
        self.entry.focus_force()

    def _update_preview(self) -> None:
        raw = self.entry.get().strip()
        try:
            dt = parse_date_input(raw, fallback_time=self.fallback_time)
            self.preview_var.set(f"New time: {format_due_datetime(dt)}  ({dt.strftime('%Y-%m-%d %H:%M')})")
            self.preview_lbl.configure(fg=BG_ACCENT)
        except ValueError as exc:
            self.preview_var.set(str(exc))
            self.preview_lbl.configure(fg=TEXT_OVERDUE)

    def _confirm(self) -> None:
        raw = self.entry.get().strip()
        try:
            dt = parse_date_input(raw, fallback_time=self.fallback_time)
        except ValueError as exc:
            messagebox.showwarning(APP_NAME, str(exc), parent=self.win)
            self.entry.focus_force()
            return
        self.win.destroy()
        self.on_select(dt)


class EditEntryDialog:
    """Simple dialog to edit an entry's text, change/clear its due date, or update its recurrence."""

    def __init__(
        self,
        parent: tk.Misc,
        row: sqlite3.Row,
        on_save: Callable[[str, Optional[datetime], Optional[RecurrenceRule]], None],
    ):
        self.row = row
        self.on_save = on_save
        self.orig_due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
        self.orig_rule = RecurrenceRule.from_json(row["recurrence"])

        win = tk.Toplevel(parent)
        self.win = win
        win.title("Edit Entry")
        win.configure(bg=BG_WINDOW)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.transient(parent if isinstance(parent, (tk.Tk, tk.Toplevel)) else None)

        outer = tk.Frame(win, bg=BG_WINDOW, padx=18, pady=15)
        outer.pack(fill="both", expand=True)

        tk.Label(outer, text="Text", font=("Segoe UI", 9, "bold"), bg=BG_WINDOW, fg=TEXT_PRIMARY).pack(anchor="w")
        self.title_entry = tk.Entry(
            outer,
            font=("Segoe UI", 11),
            relief="solid",
            bd=1,
            bg="#FFFFFF",
            fg=TEXT_PRIMARY,
        )
        self.title_entry.pack(fill="x", pady=(3, 10), ipady=5)
        self.title_entry.insert(0, row["title"])

        tk.Label(
            outer,
            text="Schedule (optional — e.g. 'tomorrow at 9am', 'every Sunday', '2027-01-15 14:00', or leave blank for no date)",
            font=("Segoe UI", 9, "bold"),
            bg=BG_WINDOW,
            fg=TEXT_PRIMARY,
            wraplength=490,
            justify="left",
        ).pack(anchor="w")

        sched_row = tk.Frame(outer, bg=BG_WINDOW)
        sched_row.pack(fill="x", pady=(3, 4))
        self.sched_entry = tk.Entry(
            sched_row,
            font=("Segoe UI", 10),
            relief="solid",
            bd=1,
            bg="#FFFFFF",
            fg=TEXT_PRIMARY,
        )
        self.sched_entry.pack(side="left", fill="x", expand=True, ipady=4)
        make_flat_button(
            sched_row,
            "Clear date",
            command=self._clear_schedule,
            padx=8,
            pady=4,
            font_size=8,
        ).pack(side="left", padx=(6, 0))

        initial_sched = ""
        if self.orig_rule is not None:
            initial_sched = self.orig_rule.describe()
            if self.orig_due is not None:
                # Keep original schedule string editable while tracking unchanged default
                initial_sched = f"{self.orig_due.strftime('%Y-%m-%d %H:%M')} ({self.orig_rule.describe()})"
        elif self.orig_due is not None:
            initial_sched = self.orig_due.strftime("%Y-%m-%d %H:%M")
        self._initial_sched_text = initial_sched
        self.sched_entry.insert(0, initial_sched)

        self.preview_var = tk.StringVar(value="")
        self.preview_lbl = tk.Label(
            outer,
            textvariable=self.preview_var,
            font=("Segoe UI", 9),
            bg=BG_WINDOW,
            fg=BG_ACCENT,
            anchor="w",
        )
        self.preview_lbl.pack(fill="x", pady=(2, 12))

        btns = tk.Frame(outer, bg=BG_WINDOW)
        btns.pack(fill="x")
        make_flat_button(btns, "Save", self._save, primary=True, padx=16, pady=5).pack(side="right")
        make_flat_button(btns, "Cancel", win.destroy, padx=12, pady=5).pack(side="right", padx=(0, 8))

        self.sched_entry.bind("<KeyRelease>", lambda _e: self._update_preview())
        self.title_entry.bind("<Return>", lambda _e: self._save())
        self.sched_entry.bind("<Return>", lambda _e: self._save())
        win.bind("<Escape>", lambda _e: win.destroy())
        self._update_preview()

        QuickRemindApp.center_window(win, 530, 240)
        force_foreground_window(win)
        self.title_entry.focus_force()
        self.title_entry.selection_range(0, tk.END)

    def _clear_schedule(self) -> None:
        self.sched_entry.delete(0, tk.END)
        self._update_preview()

    def _resolve_schedule(self) -> tuple[Optional[datetime], Optional[RecurrenceRule]]:
        raw = self.sched_entry.get().strip()
        if not raw:
            return None, None
        if raw == self._initial_sched_text:
            return self.orig_due, self.orig_rule

        # Try natural-language recurrence + date first
        parsed = parse_entry(f"Entry {raw}")
        if parsed.recurrence is not None:
            return parsed.due_at, parsed.recurrence

        fallback_t = self.orig_due.time() if self.orig_due else DEFAULT_REMINDER_TIME
        new_due = parse_date_input(raw, fallback_time=fallback_t)
        # Keep existing recurrence rule if user only typed a new date (unless they cleared it or typed a new recurrence)
        return new_due, self.orig_rule

    def _update_preview(self) -> None:
        try:
            due, rule = self._resolve_schedule()
            if due is None and rule is None:
                self.preview_var.set("No due date")
            elif rule is not None:
                self.preview_var.set(f"{format_due_datetime(due)}  ·  ↻ {rule.describe()}")
            else:
                self.preview_var.set(f"{format_due_datetime(due)}  ({due.strftime('%Y-%m-%d %H:%M')})")
            self.preview_lbl.configure(fg=BG_ACCENT)
        except ValueError as exc:
            self.preview_var.set(str(exc))
            self.preview_lbl.configure(fg=TEXT_OVERDUE)

    def _save(self) -> None:
        title = self.title_entry.get().strip()
        if not title:
            messagebox.showwarning(APP_NAME, "Entry text cannot be empty.", parent=self.win)
            self.title_entry.focus_force()
            return
        try:
            due, rule = self._resolve_schedule()
        except ValueError as exc:
            messagebox.showwarning(APP_NAME, str(exc), parent=self.win)
            self.sched_entry.focus_force()
            return
        self.win.destroy()
        self.on_save(title, due, rule)


class QuickRemindApp:
    """Main Windows 11 background reminder controller and UI."""

    def __init__(self, root: tk.Tk, store: Optional[ReminderStore] = None, start_services: bool = True):
        self.root = root
        self.root.title(APP_NAME)
        self.root.withdraw()
        self.store = store or ReminderStore(DB_PATH)
        self.store.add_listener(self._on_store_changed)

        # Windows / dialogs
        self.capture_win: Optional[tk.Toplevel] = None
        self.capture_entry: Optional[tk.Entry] = None
        self.capture_preview_var: Optional[tk.StringVar] = None

        self.due_win: Optional[tk.Toplevel] = None
        self.due_cards_frame: Optional[tk.Frame] = None
        self.due_canvas: Optional[tk.Canvas] = None
        self.displayed_due_ids: set[int] = set()

        self.list_win: Optional[tk.Toplevel] = None
        self.list_add_entry: Optional[tk.Entry] = None
        self.list_preview_var: Optional[tk.StringVar] = None
        self.list_items_frame: Optional[tk.Frame] = None
        self.list_canvas: Optional[tk.Canvas] = None
        self.list_count_var: Optional[tk.StringVar] = None
        self.show_completed_var = tk.BooleanVar(value=False)

        # Background Win32 & Tray state
        self.tray_icon = None
        self._last_tray_overdue_state: Optional[bool] = None
        self.shutdown_event = threading.Event()
        self.event_queue: queue.Queue[str] = queue.Queue()
        self.win32_thread: Optional[threading.Thread] = None
        self.win32_thread_id: Optional[int] = None
        self.win32_hwnd: Optional[int] = None
        self._wndproc_ref = None  # keep ctypes callback alive
        self._last_poll_monotonic = time_mod.monotonic()

        self.root.protocol("WM_DELETE_WINDOW", self.hide_capture)

        if start_services:
            self._start_win32_message_host()
            self._start_tray()
            # Immediate startup catch-up for reminders missed while app was closed or Windows restarted
            self.root.after(250, lambda: self._check_due(catch_up=True))
            self.root.after(POLL_INTERVAL_MS, self._poll)

    # --- Win32 Global Hotkey, Sleep/Resume & Single-Instance IPC ---

    def _start_win32_message_host(self) -> None:
        if sys.platform != "win32":
            return
        self.win32_thread = threading.Thread(target=self._win32_worker, daemon=True, name="QuickRemindWin32")
        self.win32_thread.start()

    def _win32_worker(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self.win32_thread_id = kernel32.GetCurrentThreadId()

        WNDPROCTYPE = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROCTYPE),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        @WNDPROCTYPE
        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_HOTKEY and wparam == HOTKEY_ID:
                self.event_queue.put("show-capture")
                return 0
            if msg == WM_POWERBROADCAST and wparam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                self.event_queue.put("system-resume")
                return 1
            if msg == WM_APP_SHOW_LIST:
                self.event_queue.put("show-list")
                return 0
            if msg == WM_APP_SHOW_CAPTURE:
                self.event_queue.put("show-capture")
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = wnd_proc
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = wnd_proc
        wc.hInstance = hinst
        wc.lpszClassName = MSG_WINDOW_CLASS
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0,
            MSG_WINDOW_CLASS,
            APP_NAME,
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            hinst,
            None,
        )
        self.win32_hwnd = hwnd

        if not user32.RegisterHotKey(hwnd, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE):
            self.event_queue.put("hotkey-error")

        msg = wintypes.MSG()
        try:
            while not self.shutdown_event.is_set():
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    self.event_queue.put("show-capture")
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                user32.UnregisterHotKey(hwnd, HOTKEY_ID)
            except Exception:
                pass
            if hwnd:
                try:
                    user32.DestroyWindow(hwnd)
                except Exception:
                    pass

    # --- System Tray ---

    def _start_tray(self) -> None:
        if pystray is None:
            log_error(f"Tray package not available: {TRAY_IMPORT_ERROR}")
            return
        try:
            has_overdue = len(self.store.due_pending()) > 0
            self._last_tray_overdue_state = has_overdue
            image = create_app_icon_image(64, has_overdue=has_overdue)
            menu = pystray.Menu(
                pystray.MenuItem(
                    "Open Reminders",
                    lambda icon, item: self._ui_call(self.show_list_window),
                    default=True,
                ),
                pystray.MenuItem(
                    "Quick Capture  (Ctrl+Alt+Space)",
                    lambda icon, item: self._ui_call(self.show_capture),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Exit QuickRemind",
                    lambda icon, item: self._ui_call(self.exit_app),
                ),
            )
            self.tray_icon = pystray.Icon(APP_NAME, image, APP_NAME, menu)
            threading.Thread(target=self.tray_icon.run, daemon=True, name="QuickRemindTray").start()
            self._refresh_tray_state()
        except Exception as exc:
            log_error(f"Could not start tray icon: {exc}\n{traceback.format_exc()}")

    def _refresh_tray_state(self) -> None:
        if self.tray_icon is None:
            return
        try:
            overdue_count = len(self.store.due_pending())
            pending_count = len(self.store.all_pending())
            has_overdue = overdue_count > 0
            if has_overdue != self._last_tray_overdue_state:
                self._last_tray_overdue_state = has_overdue
                new_img = create_app_icon_image(64, has_overdue=has_overdue)
                if new_img is not None:
                    self.tray_icon.icon = new_img
            if overdue_count > 0:
                self.tray_icon.title = f"{APP_NAME} — {overdue_count} due"
            elif pending_count > 0:
                self.tray_icon.title = f"{APP_NAME} — {pending_count} in list"
            else:
                self.tray_icon.title = APP_NAME
        except Exception:
            pass

    def _ui_call(self, callback: Callable[[], None]) -> None:
        try:
            self.root.after(0, callback)
        except tk.TclError:
            pass

    def _on_store_changed(self) -> None:
        def _sync() -> None:
            self._refresh_tray_state()
            if self.list_win and self.list_win.winfo_exists():
                self.refresh_list_window()

        self._ui_call(_sync)

    # --- Polling & Sleep Recovery ---

    def _poll(self) -> None:
        if self.shutdown_event.is_set():
            return

        now_mono = time_mod.monotonic()
        elapsed = now_mono - self._last_poll_monotonic
        self._last_poll_monotonic = now_mono
        resumed_from_sleep = elapsed > SLEEP_GAP_THRESHOLD_SECONDS

        try:
            while True:
                evt = self.event_queue.get_nowait()
                if evt == "show-capture":
                    self.show_capture()
                elif evt == "show-list":
                    self.show_list_window()
                elif evt == "system-resume":
                    resumed_from_sleep = True
                elif evt == "hotkey-error":
                    messagebox.showwarning(
                        APP_NAME,
                        "QuickRemind couldn't register Ctrl+Alt+Space (another app may be using it).\n\n"
                        "You can still capture and view reminders from the QuickRemind tray icon.",
                    )
        except queue.Empty:
            pass

        self._check_due(catch_up=resumed_from_sleep)
        self.root.after(POLL_INTERVAL_MS, self._poll)

    def _check_due(self, catch_up: bool = False) -> None:
        if self.shutdown_event.is_set():
            return
        try:
            now = datetime.now()
            rows = self.store.due_for_alert(now, catch_up=catch_up)
            if rows:
                self.present_due_reminders(rows)
            self._refresh_tray_state()
        except Exception as exc:
            log_error(f"Due scan failed: {exc}\n{traceback.format_exc()}")

    # --- 1. Quick Capture Floating Window (Ctrl + Alt + Space) ---

    def show_capture(self) -> None:
        if self.capture_win and self.capture_win.winfo_exists():
            force_foreground_window(self.capture_win)
            if self.capture_entry:
                self.capture_entry.focus_force()
                self.capture_entry.selection_range(0, tk.END)
            return

        win = tk.Toplevel(self.root)
        self.capture_win = win
        win.title("QuickRemind")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.configure(bg=BG_CARD)
        win.protocol("WM_DELETE_WINDOW", self.hide_capture)

        outer = tk.Frame(
            win,
            bg=BG_CARD,
            padx=18,
            pady=14,
            highlightthickness=1,
            highlightbackground=BORDER_LIGHT,
        )
        outer.pack(fill="both", expand=True)

        top_bar = tk.Frame(outer, bg=BG_CARD)
        top_bar.pack(fill="x", pady=(0, 6))
        tk.Label(
            top_bar,
            text="QuickRemind",
            font=("Segoe UI", 9, "bold"),
            bg=BG_CARD,
            fg=BG_ACCENT,
        ).pack(side="left")
        tk.Label(
            top_bar,
            text="Enter to save  ·  Esc to close  ·  Ctrl+L for list",
            font=("Segoe UI", 8),
            bg=BG_CARD,
            fg=TEXT_MUTED,
        ).pack(side="right")

        entry = tk.Entry(
            outer,
            font=("Segoe UI", 14),
            relief="solid",
            bd=1,
            bg="#FAFBFD",
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            width=50,
        )
        entry.pack(fill="x", ipady=7)
        self.capture_entry = entry

        self.capture_preview_var = tk.StringVar(
            value="Type a thought or add a time: “Call dentist in two weeks”, “Quote every Sunday”"
        )
        self.capture_preview_lbl = tk.Label(
            outer,
            textvariable=self.capture_preview_var,
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.capture_preview_lbl.pack(fill="x", pady=(7, 0))

        entry.bind("<Return>", lambda _e: self.save_capture())
        entry.bind("<Escape>", lambda _e: self.hide_capture())
        entry.bind("<Control-l>", lambda _e: self._open_list_from_capture())
        entry.bind("<Control-L>", lambda _e: self._open_list_from_capture())
        entry.bind("<KeyRelease>", lambda _e: self._update_capture_preview())

        self.center_window(win, 590, 122, y_ratio=0.26)
        force_foreground_window(win)
        entry.focus_force()

    def _open_list_from_capture(self) -> str:
        self.hide_capture()
        self.show_list_window()
        return "break"

    def _update_capture_preview(self) -> None:
        if not self.capture_entry or not self.capture_preview_var:
            return
        text = self.capture_entry.get().strip()
        if not text:
            self.capture_preview_var.set(
                "Type a thought or add a time: “Call dentist in two weeks”, “Quote every Sunday”"
            )
            return
        try:
            parsed = parse_entry(text)
            self.capture_preview_var.set(parsed.preview_text())
        except Exception as exc:
            self.capture_preview_var.set(str(exc))

    def save_capture(self) -> None:
        if not self.capture_entry:
            return
        text = self.capture_entry.get().strip()
        if not text:
            self.hide_capture()
            return
        try:
            parsed = parse_entry(text)
            self.store.add_parsed(parsed)
        except Exception as exc:
            log_error(f"Save capture failed: {exc}\n{traceback.format_exc()}")
            messagebox.showerror(APP_NAME, f"Could not save reminder.\n\n{exc}", parent=self.capture_win)
            return
        self.hide_capture()
        self._show_saved_toast(parsed)
        # If the user entered something due immediately / in the past, surface it promptly
        self.root.after(150, lambda: self._check_due(catch_up=False))

    def hide_capture(self) -> None:
        if self.capture_win and self.capture_win.winfo_exists():
            self.capture_win.destroy()
        self.capture_win = None
        self.capture_entry = None
        self.capture_preview_var = None

    def _show_saved_toast(self, parsed: ParsedEntry) -> None:
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        bg = "#1B2430"
        win.configure(bg=bg)
        frame = tk.Frame(win, bg=bg, padx=14, pady=10, highlightthickness=1, highlightbackground="#324154")
        frame.pack(fill="both", expand=True)

        if parsed.recurrence is not None:
            sub = f"{format_due_datetime(parsed.due_at)}  ·  ↻ {parsed.recurrence.describe()}"
        elif parsed.due_at is not None:
            sub = format_due_datetime(parsed.due_at)
        else:
            sub = "Saved to list (no due date)"

        title_short = parsed.title if len(parsed.title) <= 46 else parsed.title[:43] + "…"
        tk.Label(frame, text=f"Saved: {title_short}", font=("Segoe UI", 9, "bold"), bg=bg, fg="#FFFFFF").pack(
            anchor="w"
        )
        tk.Label(frame, text=sub, font=("Segoe UI", 8), bg=bg, fg="#CBD5E1").pack(anchor="w", pady=(2, 0))

        width, height = 350, 62
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"{width}x{height}+{sw - width - 22}+{sh - height - 64}")
        win.after(2200, lambda: win.destroy() if win.winfo_exists() else None)

    # --- 2. Due Reminder Notification Popup & Rescheduling ---

    def present_due_reminders(self, new_rows: list[sqlite3.Row]) -> None:
        for r in new_rows:
            self.displayed_due_ids.add(int(r["id"]))

        # Always fetch current state of all overdue pending entries so cards stay accurate
        all_overdue = self.store.due_pending(datetime.now())
        overdue_by_id = {int(r["id"]): r for r in all_overdue}
        self.displayed_due_ids = {rid for rid in self.displayed_due_ids if rid in overdue_by_id}
        for rid in overdue_by_id:
            self.displayed_due_ids.add(rid)

        ordered_rows = [overdue_by_id[rid] for rid in sorted(self.displayed_due_ids, key=lambda i: (overdue_by_id[i]["due_at"], i))]
        if not ordered_rows:
            self._destroy_due_window()
            return

        if self.due_win and self.due_win.winfo_exists():
            self._populate_due_cards(ordered_rows)
            self.due_win.deiconify()
            self.due_win.lift()
            return

        win = tk.Toplevel(self.root)
        self.due_win = win
        win.title("QuickRemind — Due")
        win.configure(bg=BG_WINDOW)
        win.attributes("-topmost", True)
        win.resizable(False, True)
        win.protocol("WM_DELETE_WINDOW", self._user_dismiss_due_popup)

        header = tk.Frame(win, bg=BG_WINDOW, padx=16, pady=12)
        header.pack(fill="x")
        self.due_header_var = tk.StringVar(value="Reminder")
        tk.Label(
            header,
            textvariable=self.due_header_var,
            font=("Segoe UI", 12, "bold"),
            bg=BG_WINDOW,
            fg=TEXT_PRIMARY,
        ).pack(side="left")
        make_flat_button(
            header,
            "Open List",
            command=self.show_list_window,
            padx=9,
            pady=3,
            font_size=8,
        ).pack(side="right")

        shell = tk.Frame(win, bg=BG_WINDOW, padx=12)
        shell.pack(fill="both", expand=True)
        canvas = tk.Canvas(shell, bg=BG_WINDOW, highlightthickness=0, width=470)
        scrollbar = tk.Scrollbar(shell, orient="vertical", command=canvas.yview)
        cards_frame = tk.Frame(canvas, bg=BG_WINDOW)
        cards_frame.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas_win = canvas.create_window((0, 0), window=cards_frame, anchor="nw", width=466)
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(canvas_win, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        self.due_canvas = canvas
        self.due_scrollbar = scrollbar
        self.due_cards_frame = cards_frame
        canvas.pack(side="left", fill="both", expand=True)

        footer = tk.Frame(win, bg=BG_WINDOW, padx=16, pady=10)
        footer.pack(fill="x")
        tk.Label(
            footer,
            text="Closing keeps reminders in your list.",
            font=("Segoe UI", 8),
            bg=BG_WINDOW,
            fg=TEXT_MUTED,
        ).pack(side="left")
        make_flat_button(footer, "Close", self._user_dismiss_due_popup, padx=12, pady=4).pack(side="right")

        self._populate_due_cards(ordered_rows)
        self._position_due_window(len(ordered_rows))
        win.deiconify()
        win.lift()

    def _position_due_window(self, count: int) -> None:
        if not self.due_win or not self.due_win.winfo_exists():
            return
        width = 510
        height = min(520, 108 + count * 114)
        sw = self.due_win.winfo_screenwidth()
        x = max(16, sw - width - 24)
        y = 42
        self.due_win.geometry(f"{width}x{height}+{x}+{y}")

    def _populate_due_cards(self, rows: list[sqlite3.Row]) -> None:
        if not self.due_cards_frame or not self.due_cards_frame.winfo_exists():
            return
        for child in self.due_cards_frame.winfo_children():
            child.destroy()

        now = datetime.now()
        count = len(rows)
        self.due_header_var.set("Reminder due" if count == 1 else f"{count} reminders due")

        if count > 3:
            self.due_scrollbar.pack(side="right", fill="y")
        else:
            self.due_scrollbar.pack_forget()

        for row in rows:
            rid = int(row["id"])
            due = datetime.fromisoformat(row["due_at"])
            rule = RecurrenceRule.from_json(row["recurrence"])
            overdue_mins = (now - due).total_seconds() / 60.0
            is_overdue = overdue_mins >= 2.0

            card_bg = BG_OVERDUE if is_overdue else BG_CARD
            border_col = BORDER_OVERDUE if is_overdue else BORDER_LIGHT
            card = tk.Frame(
                self.due_cards_frame,
                bg=card_bg,
                padx=12,
                pady=10,
                highlightthickness=1,
                highlightbackground=border_col,
            )
            card.pack(fill="x", padx=2, pady=4)

            tk.Label(
                card,
                text=row["title"],
                font=("Segoe UI", 11, "bold"),
                bg=card_bg,
                fg=TEXT_PRIMARY,
                anchor="w",
                justify="left",
                wraplength=435,
            ).pack(fill="x")

            prefix = "Overdue · " if is_overdue else "Due · "
            meta = f"{prefix}{format_due_datetime(due, now=now)}"
            if rule is not None:
                meta += f"   ·   ↻ {rule.describe()}"
            tk.Label(
                card,
                text=meta,
                font=("Segoe UI", 8),
                bg=card_bg,
                fg=TEXT_OVERDUE if is_overdue else TEXT_SECONDARY,
                anchor="w",
            ).pack(fill="x", pady=(2, 8))

            actions = tk.Frame(card, bg=card_bg)
            actions.pack(fill="x")
            make_flat_button(
                actions,
                "Done",
                command=lambda i=rid: self._handle_due_action(i, "done"),
                primary=True,
                padx=11,
                pady=4,
            ).pack(side="left", padx=(0, 5))
            make_flat_button(
                actions,
                "Tomorrow",
                command=lambda i=rid: self._handle_due_action(i, "tomorrow"),
                padx=8,
                pady=4,
            ).pack(side="left", padx=(0, 5))
            make_flat_button(
                actions,
                "Next Week",
                command=lambda i=rid: self._handle_due_action(i, "next_week"),
                padx=8,
                pady=4,
            ).pack(side="left", padx=(0, 5))
            make_flat_button(
                actions,
                "Snooze 10m",
                command=lambda i=rid: self._handle_due_action(i, "snooze_10m"),
                padx=8,
                pady=4,
            ).pack(side="left", padx=(0, 5))
            make_flat_button(
                actions,
                "Choose Date…",
                command=lambda r=row: self._choose_date_from_due(r),
                padx=8,
                pady=4,
            ).pack(side="left")

        if self.due_canvas:
            self.due_canvas.configure(height=min(390, max(98, count * 106)))
        self._position_due_window(count)

    def _handle_due_action(self, reminder_id: int, action: str) -> None:
        if action == "done":
            self.store.complete(reminder_id)
        else:
            self.store.reschedule_preset(reminder_id, action)
        self.displayed_due_ids.discard(reminder_id)
        self._refresh_open_due_window()

    def _choose_date_from_due(self, row: sqlite3.Row) -> None:
        rid = int(row["id"])
        parent = self.due_win if (self.due_win and self.due_win.winfo_exists()) else self.root

        def _apply(new_dt: datetime) -> None:
            self.store.reschedule(rid, new_dt)
            self.displayed_due_ids.discard(rid)
            self._refresh_open_due_window()

        ChooseDateDialog(parent, row, _apply)

    def _refresh_open_due_window(self) -> None:
        remaining = self.store.due_pending(datetime.now())
        remaining_map = {int(r["id"]): r for r in remaining}
        still_visible = [remaining_map[rid] for rid in list(self.displayed_due_ids) if rid in remaining_map]
        if still_visible and self.due_win and self.due_win.winfo_exists():
            self._populate_due_cards(still_visible)
        else:
            self._destroy_due_window()

    def _user_dismiss_due_popup(self) -> None:
        """Close the notification popup without completing, deleting, or losing any reminder."""
        if self.displayed_due_ids:
            self.store.acknowledge_popup_closed(list(self.displayed_due_ids))
        self._destroy_due_window()

    def _destroy_due_window(self) -> None:
        self.displayed_due_ids.clear()
        if self.due_win and self.due_win.winfo_exists():
            self.due_win.destroy()
        self.due_win = None
        self.due_cards_frame = None
        self.due_canvas = None

    # --- 3. Unified Single-List Management Window ---

    def show_list_window(self) -> None:
        if self.list_win and self.list_win.winfo_exists():
            self.refresh_list_window()
            force_foreground_window(self.list_win)
            if self.list_add_entry:
                self.list_add_entry.focus_force()
            return

        win = tk.Toplevel(self.root)
        self.list_win = win
        win.title(APP_NAME)
        win.configure(bg=BG_WINDOW)
        win.minsize(560, 400)
        win.protocol("WM_DELETE_WINDOW", self.hide_list_window)

        # Header + Quick-Add bar
        top = tk.Frame(win, bg=BG_CARD, padx=18, pady=14, highlightthickness=1, highlightbackground=BORDER_LIGHT)
        top.pack(fill="x")

        title_row = tk.Frame(top, bg=BG_CARD)
        title_row.pack(fill="x", pady=(0, 8))
        tk.Label(
            title_row,
            text=APP_NAME,
            font=("Segoe UI", 13, "bold"),
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
        ).pack(side="left")

        self.list_count_var = tk.StringVar(value="")
        tk.Label(
            title_row,
            textvariable=self.list_count_var,
            font=("Segoe UI", 9),
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
        ).pack(side="left", padx=(10, 0))

        tk.Checkbutton(
            title_row,
            text="Show completed",
            variable=self.show_completed_var,
            command=self.refresh_list_window,
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            activebackground=BG_CARD,
            selectcolor=BG_CARD,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="right")

        input_row = tk.Frame(top, bg=BG_CARD)
        input_row.pack(fill="x")
        add_entry = tk.Entry(
            input_row,
            font=("Segoe UI", 11),
            relief="solid",
            bd=1,
            bg="#FAFBFD",
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
        )
        add_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.list_add_entry = add_entry

        make_flat_button(
            input_row,
            "Add",
            command=self._add_from_list_window,
            primary=True,
            padx=14,
            pady=6,
            font_size=9,
        ).pack(side="left", padx=(8, 0))

        self.list_preview_var = tk.StringVar(
            value="Add anything — e.g. “Pay electricity bill Friday”, “Random quote every Sunday”, or an undated note"
        )
        tk.Label(
            top,
            textvariable=self.list_preview_var,
            font=("Segoe UI", 8),
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            anchor="w",
        ).pack(fill="x", pady=(6, 0))

        add_entry.bind("<Return>", lambda _e: self._add_from_list_window())
        add_entry.bind("<KeyRelease>", lambda _e: self._update_list_add_preview())
        win.bind("<Escape>", lambda _e: self.hide_list_window())

        # Scrollable single unified list
        body = tk.Frame(win, bg=BG_WINDOW, padx=14, pady=10)
        body.pack(fill="both", expand=True)

        canvas = tk.Canvas(body, bg=BG_WINDOW, highlightthickness=0)
        scrollbar = tk.Scrollbar(body, orient="vertical", command=canvas.yview)
        items_frame = tk.Frame(canvas, bg=BG_WINDOW)
        items_frame.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas_win = canvas.create_window((0, 0), window=items_frame, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(canvas_win, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        # Smooth mousewheel scrolling inside list window
        def _on_mousewheel(event) -> None:
            if canvas.winfo_exists():
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_mousewheel))
        canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.list_canvas = canvas
        self.list_items_frame = items_frame

        self.center_window(win, 650, 540, y_ratio=0.22)
        self.refresh_list_window()
        force_foreground_window(win)
        self.root.after(80, lambda: win.attributes("-topmost", False) if win.winfo_exists() else None)
        add_entry.focus_force()

    def hide_list_window(self) -> None:
        if self.list_win and self.list_win.winfo_exists():
            try:
                self.list_win.unbind_all("<MouseWheel>")
            except Exception:
                pass
            self.list_win.destroy()
        self.list_win = None
        self.list_add_entry = None
        self.list_preview_var = None
        self.list_items_frame = None
        self.list_canvas = None

    def _update_list_add_preview(self) -> None:
        if not self.list_add_entry or not self.list_preview_var:
            return
        text = self.list_add_entry.get().strip()
        if not text:
            self.list_preview_var.set(
                "Add anything — e.g. “Pay electricity bill Friday”, “Random quote every Sunday”, or an undated note"
            )
            return
        try:
            parsed = parse_entry(text)
            self.list_preview_var.set(parsed.preview_text())
        except Exception as exc:
            self.list_preview_var.set(str(exc))

    def _add_from_list_window(self) -> None:
        if not self.list_add_entry:
            return
        text = self.list_add_entry.get().strip()
        if not text:
            return
        parsed = parse_entry(text)
        self.store.add_parsed(parsed)
        self.list_add_entry.delete(0, tk.END)
        self._update_list_add_preview()
        self.refresh_list_window()

    def refresh_list_window(self) -> None:
        if not self.list_items_frame or not self.list_items_frame.winfo_exists():
            return
        for child in self.list_items_frame.winfo_children():
            child.destroy()

        now = datetime.now()
        pending = self.store.all_pending()
        overdue_count = sum(
            1 for r in pending if r["due_at"] is not None and datetime.fromisoformat(r["due_at"]) <= now
        )
        if self.list_count_var is not None:
            if not pending:
                self.list_count_var.set("0 entries")
            elif overdue_count:
                self.list_count_var.set(f"{len(pending)} pending ({overdue_count} overdue)")
            else:
                self.list_count_var.set(f"{len(pending)} pending")

        if not pending and not self.show_completed_var.get():
            empty = tk.Frame(self.list_items_frame, bg=BG_WINDOW, pady=48)
            empty.pack(fill="x")
            tk.Label(
                empty,
                text="Nothing pending.",
                font=("Segoe UI", 11, "bold"),
                bg=BG_WINDOW,
                fg=TEXT_SECONDARY,
            ).pack()
            tk.Label(
                empty,
                text="Press Ctrl + Alt + Space from anywhere to capture a reminder.",
                font=("Segoe UI", 9),
                bg=BG_WINDOW,
                fg=TEXT_MUTED,
            ).pack(pady=(4, 0))
            return

        for row in pending:
            self._render_entry_row(row, now=now, completed=False)

        if self.show_completed_var.get():
            completed_rows = self.store.recent_completed(limit=25)
            if completed_rows:
                tk.Label(
                    self.list_items_frame,
                    text="Recently completed",
                    font=("Segoe UI", 9, "bold"),
                    bg=BG_WINDOW,
                    fg=TEXT_MUTED,
                    anchor="w",
                    pady=6,
                ).pack(fill="x", padx=4, pady=(10, 2))
                for row in completed_rows:
                    self._render_entry_row(row, now=now, completed=True)

    def _render_entry_row(self, row: sqlite3.Row, now: datetime, completed: bool) -> None:
        rid = int(row["id"])
        due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
        rule = RecurrenceRule.from_json(row["recurrence"])
        is_overdue = (not completed) and (due is not None) and (due <= now)

        bg = "#F8FAFC" if completed else (BG_OVERDUE if is_overdue else BG_CARD)
        border = BORDER_OVERDUE if is_overdue else BORDER_LIGHT

        card = tk.Frame(
            self.list_items_frame,
            bg=bg,
            padx=12,
            pady=9,
            highlightthickness=1,
            highlightbackground=border,
        )
        card.pack(fill="x", pady=3)

        top_line = tk.Frame(card, bg=bg)
        top_line.pack(fill="x")

        # Left completion button + entry text
        if completed:
            done_btn = make_flat_button(
                top_line,
                "✓",
                command=lambda i=rid: self.store.uncomplete(i),
                padx=7,
                pady=2,
                font_size=9,
            )
            title_fg = TEXT_MUTED
            title_font = ("Segoe UI", 10, "overstrike")
        else:
            done_btn = make_flat_button(
                top_line,
                "Done",
                command=lambda i=rid: self._complete_from_list(i),
                primary=is_overdue,
                padx=9,
                pady=3,
                font_size=8,
            )
            title_fg = TEXT_PRIMARY
            title_font = ("Segoe UI", 10, "bold" if is_overdue else "normal")

        done_btn.pack(side="left", padx=(0, 10), anchor="n")

        text_col = tk.Frame(top_line, bg=bg)
        text_col.pack(side="left", fill="x", expand=True)

        title_lbl = tk.Label(
            text_col,
            text=row["title"],
            font=title_font,
            bg=bg,
            fg=title_fg,
            anchor="w",
            justify="left",
            wraplength=340,
        )
        title_lbl.pack(fill="x")

        # Subtitle line (date / overdue / recurrence / undated)
        meta_parts: list[str] = []
        if completed:
            if row["completed_at"]:
                comp_dt = datetime.fromisoformat(row["completed_at"])
                meta_parts.append(f"Completed {format_due_datetime(comp_dt, now=now)}")
        else:
            if due is not None:
                prefix = "Overdue · " if is_overdue else ""
                meta_parts.append(f"{prefix}{format_due_datetime(due, now=now)}")
            else:
                meta_parts.append("No due date")
            if rule is not None:
                meta_parts.append(f"↻ {rule.describe()}")

        if meta_parts:
            meta_fg = TEXT_OVERDUE if is_overdue else (TEXT_RECUR if (rule and not completed) else TEXT_SECONDARY)
            tk.Label(
                text_col,
                text="   ·   ".join(meta_parts),
                font=("Segoe UI", 8),
                bg=bg,
                fg=meta_fg,
                anchor="w",
            ).pack(fill="x", pady=(2, 0))

        # Compact per-row actions on the right
        btns = tk.Frame(top_line, bg=bg)
        btns.pack(side="right", anchor="n", padx=(8, 0))

        if not completed:
            make_flat_button(
                btns,
                "Tomorrow",
                command=lambda i=rid: self._reschedule_from_list(i, "tomorrow"),
                padx=7,
                pady=3,
                font_size=8,
            ).pack(side="left", padx=(0, 4))
            make_flat_button(
                btns,
                "Date…",
                command=lambda r=row: self._choose_date_from_list(r),
                padx=7,
                pady=3,
                font_size=8,
            ).pack(side="left", padx=(0, 4))
            make_flat_button(
                btns,
                "Edit",
                command=lambda r=row: self._edit_from_list(r),
                padx=7,
                pady=3,
                font_size=8,
            ).pack(side="left", padx=(0, 4))

        make_flat_button(
            btns,
            "Delete",
            command=lambda i=rid: self._delete_from_list(i),
            danger=True,
            padx=7,
            pady=3,
            font_size=8,
        ).pack(side="left")

    def _complete_from_list(self, reminder_id: int) -> None:
        self.store.complete(reminder_id)
        if reminder_id in self.displayed_due_ids:
            self.displayed_due_ids.discard(reminder_id)
            self._refresh_open_due_window()

    def _reschedule_from_list(self, reminder_id: int, preset: str) -> None:
        self.store.reschedule_preset(reminder_id, preset)
        if reminder_id in self.displayed_due_ids:
            self.displayed_due_ids.discard(reminder_id)
            self._refresh_open_due_window()

    def _choose_date_from_list(self, row: sqlite3.Row) -> None:
        rid = int(row["id"])
        parent = self.list_win if (self.list_win and self.list_win.winfo_exists()) else self.root

        def _apply(new_dt: datetime) -> None:
            self.store.reschedule(rid, new_dt)
            if rid in self.displayed_due_ids:
                self.displayed_due_ids.discard(rid)
                self._refresh_open_due_window()

        ChooseDateDialog(parent, row, _apply)

    def _edit_from_list(self, row: sqlite3.Row) -> None:
        rid = int(row["id"])
        parent = self.list_win if (self.list_win and self.list_win.winfo_exists()) else self.root

        def _apply(title: str, due: Optional[datetime], rule: Optional[RecurrenceRule]) -> None:
            self.store.update_entry(rid, title, due, rule)
            if rid in self.displayed_due_ids:
                self.displayed_due_ids.discard(rid)
                self._refresh_open_due_window()

        EditEntryDialog(parent, row, _apply)

    def _delete_from_list(self, reminder_id: int) -> None:
        self.store.delete(reminder_id)
        if reminder_id in self.displayed_due_ids:
            self.displayed_due_ids.discard(reminder_id)
            self._refresh_open_due_window()

    # --- Window Utilities & Clean Shutdown ---

    @staticmethod
    def center_window(win: tk.Toplevel, width: int, height: int, y_ratio: float = 0.30) -> None:
        win.update_idletasks()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, int((sh - height) * y_ratio))
        win.geometry(f"{width}x{height}+{x}+{y}")

    def exit_app(self) -> None:
        if not messagebox.askyesno(
            APP_NAME,
            "Exit QuickRemind?\n\nDue reminders won't pop up until QuickRemind starts again.",
        ):
            return
        self.shutdown()

    def shutdown(self) -> None:
        self.shutdown_event.set()
        if sys.platform == "win32":
            try:
                if self.win32_hwnd:
                    ctypes.windll.user32.PostMessageW(self.win32_hwnd, WM_DESTROY, 0, 0)
                elif self.win32_thread_id:
                    ctypes.windll.user32.PostThreadMessageW(self.win32_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        try:
            self.store.close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


def _acquire_single_instance_or_signal(open_capture: bool = False) -> Optional[int]:
    """Ensure only one QuickRemind background process runs per user session.
    If already running, signal the existing instance to open its window and return None.
    """
    if sys.platform != "win32":
        return 1
    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    mutex = kernel32.CreateMutexW(None, False, SINGLETON_MUTEX_NAME)
    last_err = kernel32.GetLastError()
    if last_err == ERROR_ALREADY_EXISTS:
        existing_hwnd = user32.FindWindowW(MSG_WINDOW_CLASS, APP_NAME)
        if existing_hwnd:
            msg = WM_APP_SHOW_CAPTURE if open_capture else WM_APP_SHOW_LIST
            user32.PostMessageW(existing_hwnd, msg, 0, 0)
        if mutex:
            kernel32.CloseHandle(mutex)
        return None
    return mutex


def main() -> None:
    enable_high_dpi()
    if sys.platform != "win32":
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(APP_NAME, "QuickRemind is designed for Windows 11.")
        root.destroy()
        return

    if DATEPARSER_IMPORT_ERROR is not None or TRAY_IMPORT_ERROR is not None:
        root = tk.Tk()
        root.withdraw()
        missing = []
        if DATEPARSER_IMPORT_ERROR is not None:
            missing.append(f"dateparser: {DATEPARSER_IMPORT_ERROR}")
        if TRAY_IMPORT_ERROR is not None:
            missing.append(f"pystray/Pillow: {TRAY_IMPORT_ERROR}")
        messagebox.showerror(
            APP_NAME,
            "QuickRemind is missing required packages. Run install.bat again.\n\n" + "\n".join(missing),
        )
        root.destroy()
        return

    want_capture = "--capture" in sys.argv
    want_list = "--list" in sys.argv
    mutex_handle = _acquire_single_instance_or_signal(open_capture=want_capture)
    if mutex_handle is None:
        return

    APP_DIR.mkdir(parents=True, exist_ok=True)
    root = tk.Tk()
    app = QuickRemindApp(root)
    if want_capture:
        root.after(150, app.show_capture)
    elif want_list:
        root.after(150, app.show_list_window)

    try:
        root.mainloop()
    except Exception as exc:
        log_error(f"Fatal app error: {exc}\n{traceback.format_exc()}")
        raise
    finally:
        if mutex_handle and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.CloseHandle(mutex_handle)
            except Exception:
                pass


if __name__ == "__main__":
    main()
