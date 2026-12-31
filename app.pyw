"""QuickRemind: a tiny, local-first reminder app for Windows (Qt UI).

Press Ctrl+Alt+Space to capture a reminder with optional natural-language dates or
recurring schedules. Stored locally in SQLite; reliably catches up on overdue
reminders after laptop sleep or restart.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time as time_mod
import traceback
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from core import (  # noqa: E402
    APP_DIR,
    APP_NAME,
    DATEPARSER_IMPORT_ERROR,
    DB_PATH,
    DEFAULT_REMINDER_TIME,
    LIST_BUCKETS,
    LOG_PATH,
    DatabaseCorruptionError,
    ParsedEntry,
    RecurrenceRule,
    ReminderStore,
    add_elapsed_local,
    classify_due_bucket,
    export_reminders_to_file,
    format_due_datetime,
    import_reminders_from_file,
    load_config,
    log_error,
    parse_date_input,
    parse_entry,
    snooze_menu_presets,
)

try:
    from PySide6.QtCore import (
        QCoreApplication,
        QEvent,
        QPoint,
        QPointF,
        QRect,
        QRectF,
        Qt,
        QTimer,
        Signal,
        QObject,
    )
    from PySide6.QtGui import (
        QAction,
        QCursor,
        QFont,
        QFontMetrics,
        QGuiApplication,
        QIcon,
        QKeySequence,
        QPainter,
        QPalette,
        QPen,
        QColor,
        QPixmap,
        QShortcut,
        QTextCharFormat,
        QTextCursor,
        QTextOption,
    )
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QDialog,
        QFileDialog,
        QFrame,
        QGraphicsDropShadowEffect,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSystemTrayIcon,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )
except Exception as _qt_exc:  # pragma: no cover
    try:
        ctypes.windll.user32.MessageBoxW(
            0,
            f"QuickRemind is missing required packages (PySide6).\n\nIf you are running from source, run install.bat again.\n\n{_qt_exc}",
            "QuickRemind",
            0x10,
        )
    finally:
        raise SystemExit(1)

# ---------------------------------------------------------------------------
# Win32 constants & helpers
# ---------------------------------------------------------------------------

HOTKEY_ID = 0x5142
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20

_HOTKEY_MODIFIER_FLAGS = {
    "ctrl": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
}
_HOTKEY_MODIFIER_LABELS = {
    "ctrl": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "win": "Win",
}


def hotkey_modifier_flags(modifiers) -> int:
    """Map config modifier names (ctrl/alt/shift/win) to Win32 MOD_* flags (+ MOD_NOREPEAT)."""
    flags = MOD_NOREPEAT
    for name in modifiers or ():
        flags |= _HOTKEY_MODIFIER_FLAGS.get(str(name).strip().lower(), 0)
    return flags


def hotkey_virtual_key(key_name: str) -> int:
    """Map a validated config key name (Space, F1-F24, A-Z, 0-9) to its Win32 virtual-key code."""
    raw = str(key_name).strip()
    low = raw.lower()
    if low == "space":
        return VK_SPACE
    f_match = re.fullmatch(r"f(?:[1-9]|1\d|2[0-4])", low)
    if f_match:
        return 0x70 + int(low[1:]) - 1
    if len(raw) == 1 and raw.isascii() and raw.isalpha():
        return ord(raw.upper())
    if len(raw) == 1 and raw.isascii() and raw.isdigit():
        return ord(raw)
    return VK_SPACE


def format_hotkey_label(modifiers, key_name: str) -> str:
    """Human-readable hotkey combo, e.g. 'Ctrl+Alt+Space'."""
    parts = [_HOTKEY_MODIFIER_LABELS.get(str(m).strip().lower(), str(m)) for m in (modifiers or ())]
    parts.append(str(key_name))
    return "+".join(parts)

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
APP_USER_MODEL_ID = "QuickRemind.App.0.3"

POLL_INTERVAL_MS = 2000
SLEEP_GAP_THRESHOLD_SECONDS = 25.0
TOAST_DURATION_MS = 2400
UNDO_TOAST_DURATION_MS = 6000
DUE_POPUP_MIN_WIDTH = 600
DUE_POPUP_MAX_HEIGHT = 560
DUE_POPUP_SCREEN_MARGIN = 8
DUE_POPUP_INITIAL_OFFSET_X = 22
DUE_POPUP_INITIAL_OFFSET_Y = 28


class _Win32Api:
    """Lazily wraps Win32 DLLs with explicit 64-bit-safe argtypes/restype."""

    def __init__(self) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.shell32 = ctypes.WinDLL("shell32")
        self._configure()

    def _configure(self) -> None:
        u, k, s = self.user32, self.kernel32, self.shell32

        k.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        k.CreateMutexW.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = wintypes.HMODULE
        k.GetCurrentThreadId.argtypes = []
        k.GetCurrentThreadId.restype = wintypes.DWORD

        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.RegisterClassW.argtypes = [ctypes.c_void_p]
        u.RegisterClassW.restype = wintypes.ATOM
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL
        u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        u.RegisterHotKey.restype = wintypes.BOOL
        u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        u.UnregisterHotKey.restype = wintypes.BOOL
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = wintypes.BOOL
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.PostQuitMessage.restype = None
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostThreadMessageW.restype = wintypes.BOOL
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowW.restype = wintypes.HWND
        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        u.AttachThreadInput.restype = wintypes.BOOL
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindow.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.BringWindowToTop.argtypes = [wintypes.HWND]
        u.BringWindowToTop.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL

        s.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
        s.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long


_WIN32_API: Optional[_Win32Api] = None


def get_win32() -> _Win32Api:
    """Return the shared Win32 API wrapper (configured with safe signatures)."""
    global _WIN32_API
    if _WIN32_API is None:
        _WIN32_API = _Win32Api()
    return _WIN32_API

# ---------------------------------------------------------------------------
# Theme & icon helpers
# ---------------------------------------------------------------------------

_ICON_CACHE: dict[bool, QIcon] = {}
_CHECK_IMAGE_PATHS: dict[str, Path] = {}
# Optional override for where the generated checkbox checkmark PNG is written.
# Tests point this at a temporary directory so they never touch real user data.
_CHECK_IMAGE_DIR: Optional[Path] = None


def make_clock_pixmap(size: int, overdue: bool = False) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pad = max(1.0, size * 0.10)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#B42318" if overdue else "#1D5FA7"))
    p.drawRoundedRect(QRectF(pad, pad, size - 2 * pad, size - 2 * pad), size * 0.22, size * 0.22)

    pen = QPen(QColor("#FFFFFF"))
    pen.setWidthF(max(1.2, size / 13.0))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    m = size * 0.25
    p.drawEllipse(QRectF(m, m, size - 2 * m, size - 2 * m))
    cx = cy = size / 2.0
    p.drawLine(QPointF(cx, cy), QPointF(cx, cy - size * 0.16))
    p.drawLine(QPointF(cx, cy), QPointF(cx + size * 0.12, cy + size * 0.07))
    p.end()
    return pm


def get_app_icon(overdue: bool = False) -> QIcon:
    icon = _ICON_CACHE.get(overdue)
    if icon is None:
        icon = QIcon()
        for s in (16, 20, 24, 32, 48, 64, 128):
            icon.addPixmap(make_clock_pixmap(s, overdue))
        _ICON_CACHE[overdue] = icon
    return icon


def _ensure_check_image(directory: Optional[Path] = None) -> str:
    """Generate a crisp white checkmark PNG used by the styled Qt checkbox indicator."""
    if directory is not None:
        target_dir = Path(directory)
    elif _CHECK_IMAGE_DIR is not None:
        target_dir = Path(_CHECK_IMAGE_DIR)
    else:
        target_dir = APP_DIR
    path = target_dir / "qt-check.png"
    key = str(path)
    cached = _CHECK_IMAGE_PATHS.get(key)
    if cached is not None and cached.exists():
        return cached.as_posix()
    target_dir.mkdir(parents=True, exist_ok=True)
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor("#FFFFFF"))
    pen.setWidthF(4.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawLine(QPointF(6.5, 16.8), QPointF(13.0, 23.2))
    p.drawLine(QPointF(13.0, 23.2), QPointF(25.0, 9.0))
    p.end()
    pm.save(str(path), "PNG")
    _CHECK_IMAGE_PATHS[key] = path
    return path.as_posix()


THEMES: dict[str, dict[str, str]] = {
    "light": {
        "window_bg": "#FFFFFF",
        "panel_bg": "#FFFFFF",
        "panel_border": "#E3E3E3",
        "header_border": "#E8E8E8",
        "add_bg": "#F4F4F4",
        "card_bg": "#FFFFFF",
        "card_border": "#EDEDED",
        "row_hover": "#F6F6F6",
        "row_focus": "#EAF2FC",
        "row_divider": "#EDEDED",
        "overdue_bg": "#FFF5F4",
        "overdue_border": "#F0BBB8",
        "overdue_bar": "#D6453A",
        "completed_bg": "#FFFFFF",
        "completed_border": "#EDEDED",
        "capture_bg": "#FFFFFF",
        "capture_border": "#E3E3E3",
        "text_primary": "#16202B",
        "text_title": "#14202C",
        "text_secondary": "#64717F",
        "text_muted": "#697583",
        "text_hint": "#6C7886",
        "text_completed": "#7E8A97",
        "accent": "#1D5FA7",
        "accent_hover": "#174E8A",
        "accent_pressed": "#123F70",
        "accent_border": "#18528F",
        "recur": "#1D5FA7",
        "overdue_text": "#B42318",
        "preview_ok": "#0F4C89",
        "preview_muted": "#6C7886",
        "preview_error": "#B42318",
        "btn_bg": "#EEF1F5",
        "btn_bg_hover": "#EAEAEA",
        "btn_bg_pressed": "#DDDDDD",
        "btn_border": "#D6DDE6",
        "btn_text": "#1A2633",
        "btn_disabled_text": "#98A4B1",
        "danger_bg": "#FDF2F2",
        "danger_hover": "#F8E1E1",
        "danger_border": "#F0C9C9",
        "chip_bg": "#F1F1F1",
        "chip_hover": "#E6E6E6",
        "chip_border": "#E0E0E0",
        "chip_hover_border": "#BFD0E3",
        "chip_text": "#344354",
        "input_bg": "#F4F4F4",
        "input_focus_bg": "#FFFFFF",
        "input_border": "#D9D9D9",
        "input_text": "#16202B",
        "selection_bg": "#BBD8F8",
        "selection_text": "#0D2237",
        "placeholder": "#8492A2",
        "checkbox_text": "#3F4C5B",
        "checkbox_bg": "#FFFFFF",
        "checkbox_border": "#B6C1CE",
        "scroll_handle": "#D4D4D4",
        "scroll_handle_hover": "#B0B0B0",
        "menu_bg": "#FFFFFF",
        "menu_border": "#E0E0E0",
        "menu_item_text": "#16202B",
        "menu_selected_bg": "#E8F1FC",
        "menu_selected_text": "#0F477F",
        "menu_separator": "#ECECEC",
        "tooltip_bg": "#1D2733",
        "tooltip_text": "#FFFFFF",
        "tooltip_border": "#334152",
        "highlight_bg": "#D5E7FF",
        "highlight_fg": "#0A4A8F",
    },
    "dark": {
        "window_bg": "#12171D",
        "panel_bg": "#12171D",
        "panel_border": "#27313E",
        "header_border": "#27313E",
        "add_bg": "#1B222C",
        "card_bg": "#1B222C",
        "card_border": "#27313E",
        "row_hover": "#232C38",
        "row_focus": "#1B2C42",
        "row_divider": "#27313E",
        "overdue_bg": "#2A1A1A",
        "overdue_border": "#6A302D",
        "overdue_bar": "#E06A5F",
        "completed_bg": "#12171D",
        "completed_border": "#27313E",
        "capture_bg": "#1B222C",
        "capture_border": "#34465A",
        "text_primary": "#E8EDF3",
        "text_title": "#F1F5F9",
        "text_secondary": "#A7B3C2",
        "text_muted": "#8E9BAA",
        "text_hint": "#8E9BAA",
        "text_completed": "#7C8998",
        "accent": "#2F74D0",
        "accent_hover": "#3D84E2",
        "accent_pressed": "#2863C4",
        "accent_border": "#5B9BFF",
        "recur": "#7CC0FF",
        "overdue_text": "#FF8A80",
        "preview_ok": "#7CC0FF",
        "preview_muted": "#8E9BAA",
        "preview_error": "#FF8A80",
        "btn_bg": "#232C38",
        "btn_bg_hover": "#232C38",
        "btn_bg_pressed": "#2C3745",
        "btn_border": "#364352",
        "btn_text": "#E8EDF3",
        "btn_disabled_text": "#667586",
        "danger_bg": "#33201F",
        "danger_hover": "#432827",
        "danger_border": "#6B3835",
        "chip_bg": "#222B36",
        "chip_hover": "#2C3846",
        "chip_border": "#344252",
        "chip_hover_border": "#4A5D72",
        "chip_text": "#C7D2DE",
        "input_bg": "#1B222C",
        "input_focus_bg": "#12171D",
        "input_border": "#3A4758",
        "input_text": "#E8EDF3",
        "selection_bg": "#2F5E9A",
        "selection_text": "#FFFFFF",
        "placeholder": "#728193",
        "checkbox_text": "#C3CEDB",
        "checkbox_bg": "#12171D",
        "checkbox_border": "#4B596B",
        "scroll_handle": "#3A4758",
        "scroll_handle_hover": "#536379",
        "menu_bg": "#1B222C",
        "menu_border": "#34414F",
        "menu_item_text": "#E8EDF3",
        "menu_selected_bg": "#284566",
        "menu_selected_text": "#FFFFFF",
        "menu_separator": "#2E3A48",
        "tooltip_bg": "#0B1016",
        "tooltip_text": "#F1F5F9",
        "tooltip_border": "#3A4758",
        "highlight_bg": "#24456E",
        "highlight_fg": "#BBDDFF",
    },
}

ACTIVE_THEME_NAME = "light"

# ---------------------------------------------------------------------------
# Typography: Segoe UI Variable with Segoe UI fallback.
# Fluent 2 type ramp: 12px caption, 14px body, 20px subtitle. Sizes are pixels.
# ---------------------------------------------------------------------------

FONT_FAMILY = "Segoe UI Variable"
FALLBACK_FONT_FAMILY = "Segoe UI"
FONT_FAMILIES = (FONT_FAMILY, FALLBACK_FONT_FAMILY)
FONT_SIZE_SMALL = 12
FONT_SIZE_BODY = 14
FONT_SIZE_TITLE = 20
FONT_SIZE_CAPTURE = 18

CAPTURE_IDLE_HINT = "Type a reminder. Dates and times are highlighted as you type."
LIST_IDLE_HINT = "Type naturally: “Call the dentist in two weeks” or “Review goals every Monday.”"


def app_font(pixel_size: int = FONT_SIZE_BODY, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """QFont for the native app font stack at a pixel size (never hardcode a family elsewhere)."""
    font = QFont()
    font.setFamilies(list(FONT_FAMILIES))
    font.setPixelSize(int(pixel_size))
    font.setWeight(weight)
    return font


def _theme(theme_name: str) -> dict[str, str]:
    return THEMES["dark" if theme_name == "dark" else "light"]


def detect_system_theme() -> str:
    """Detect the current Windows light/dark app theme (falls back to Qt's color scheme)."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(value) != 0 else "dark"
        except Exception:
            pass
    try:
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return "dark"
        if scheme == Qt.ColorScheme.Light:
            return "light"
    except Exception:
        pass
    return "light"


def build_palette(theme_name: str = "light") -> QPalette:
    t = _theme(theme_name)
    pal = QPalette()
    role_colors = (
        (QPalette.ColorRole.Window, t["window_bg"]),
        (QPalette.ColorRole.WindowText, t["text_primary"]),
        (QPalette.ColorRole.Base, t["input_bg"]),
        (QPalette.ColorRole.AlternateBase, t["panel_bg"]),
        (QPalette.ColorRole.ToolTipBase, t["tooltip_bg"]),
        (QPalette.ColorRole.ToolTipText, t["tooltip_text"]),
        (QPalette.ColorRole.Text, t["text_primary"]),
        (QPalette.ColorRole.Button, t["btn_bg"]),
        (QPalette.ColorRole.ButtonText, t["btn_text"]),
        (QPalette.ColorRole.BrightText, "#FFFFFF"),
        (QPalette.ColorRole.Highlight, t["accent"]),
        (QPalette.ColorRole.HighlightedText, "#FFFFFF"),
        (QPalette.ColorRole.PlaceholderText, t["placeholder"]),
        (QPalette.ColorRole.Link, t["recur"]),
        (QPalette.ColorRole.Mid, t["btn_border"]),
        (QPalette.ColorRole.Dark, t["window_bg"]),
        (QPalette.ColorRole.Light, t["panel_bg"]),
    )
    for role, color in role_colors:
        pal.setColor(role, QColor(color))
    return pal


def build_stylesheet(theme_name: str = "light") -> str:
    """Flat Fluent 2-inspired stylesheet.

    Type ramp: 12px caption/meta, 14px body, 20px window title (family: Segoe UI Variable).
    Radii: 6px controls, 8px panels/menus, 10px floating capture card.
    List rows are flat (transparent with a bottom divider) rather than bordered cards.
    """
    check_url = _ensure_check_image()
    t = _theme(theme_name)
    return f"""
    QWidget {{
        color: {t['text_primary']};
        font-family: "{FONT_FAMILY}", "{FALLBACK_FONT_FAMILY}";
    }}
    QMainWindow, QDialog, QMessageBox, QWidget#pageRoot {{
        background: {t['window_bg']};
    }}
    QMessageBox QLabel {{
        color: {t['text_primary']};
        background: transparent;
    }}
    QMenu {{
        background: {t['menu_bg']};
        border: 1px solid {t['menu_border']};
        border-radius: 8px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 24px 6px 12px;
        border-radius: 4px;
        color: {t['menu_item_text']};
        background: transparent;
    }}
    QMenu::item:selected {{
        background: {t['menu_selected_bg']};
        color: {t['menu_selected_text']};
    }}
    QMenu::separator {{
        height: 1px;
        background: {t['menu_separator']};
        margin: 4px;
    }}
    QFrame#captureCard {{
        background: {t['capture_bg']};
        border: 1px solid {t['capture_border']};
        border-radius: 10px;
    }}
    QFrame#card {{
        background: transparent;
        border: none;
        border-bottom: 1px solid {t['row_divider']};
    }}
    QFrame#card:hover {{
        background: {t['row_hover']};
    }}
    QFrame#overdueCard {{
        background: {t['overdue_bg']};
        border: none;
        border-left: 3px solid {t['overdue_bar']};
        border-bottom: 1px solid {t['overdue_border']};
    }}
    QFrame#completedCard {{
        background: transparent;
        border: none;
        border-bottom: 1px solid {t['row_divider']};
    }}
    QFrame#completedCard:hover {{
        background: {t['row_hover']};
    }}
    QFrame#card:focus, QFrame#overdueCard:focus, QFrame#completedCard:focus {{
        background: {t['row_focus']};
    }}
    QFrame#headerPanel {{
        background: {t['panel_bg']};
        border: none;
        border-bottom: 1px solid {t['header_border']};
    }}
    QFrame#addPanel {{
        background: {t['add_bg']};
        border: none;
        border-radius: 8px;
    }}
    QWidget#transparentPane {{
        background: transparent;
    }}
    QLabel {{
        background: transparent;
    }}
    QLabel#appTitle {{
        font-size: 20px;
        font-weight: 600;
        color: {t['text_title']};
    }}
    QLabel#dueTitle {{
        font-size: 16px;
        font-weight: 600;
        color: {t['text_title']};
    }}
    QLabel#captureTitle {{
        font-size: 12px;
        font-weight: 600;
        color: {t['recur']};
    }}
    QLabel#sectionTitle {{
        font-size: 14px;
        font-weight: 600;
        color: {t['text_primary']};
    }}
    QLabel#muted, QLabel#hint {{
        color: {t['text_secondary']};
        font-size: 12px;
    }}
    QLabel#listSectionHeader {{
        color: {t['text_muted']};
        font-size: 12px;
        font-weight: 600;
        padding: 2px 2px 4px 2px;
    }}
    QLabel#cardTitle {{
        font-size: 14px;
        font-weight: 500;
        color: {t['text_title']};
    }}
    QLabel#cardTitleOverdue {{
        font-size: 14px;
        font-weight: 600;
        color: {t['text_title']};
    }}
    QLabel#cardMeta {{
        font-size: 12px;
        color: {t['text_secondary']};
    }}
    QLabel#cardMetaOverdue {{
        font-size: 12px;
        color: {t['overdue_text']};
    }}
    QLabel#cardMetaRecur {{
        font-size: 12px;
        color: {t['recur']};
    }}
    QLabel#completedTitle {{
        font-size: 14px;
        color: {t['text_completed']};
    }}
    QLabel#previewOk {{
        font-size: 12px;
        color: {t['preview_ok']};
    }}
    QLabel#previewMuted {{
        font-size: 12px;
        color: {t['preview_muted']};
    }}
    QLabel#previewError {{
        font-size: 12px;
        color: {t['preview_error']};
    }}
    QPushButton {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 5px 11px;
        min-height: 20px;
        color: {t['btn_text']};
        font-size: 14px;
    }}
    QPushButton:hover {{
        background: {t['btn_bg_hover']};
    }}
    QPushButton:pressed {{
        background: {t['btn_bg_pressed']};
    }}
    QPushButton:focus {{
        outline: none;
        border: 1px solid {t['text_primary']};
    }}
    QPushButton:disabled {{
        color: {t['btn_disabled_text']};
        background: transparent;
    }}
    QPushButton#primary {{
        background: {t['accent']};
        border: 1px solid transparent;
        color: #FFFFFF;
        font-weight: 600;
    }}
    QPushButton#primary:hover {{
        background: {t['accent_hover']};
    }}
    QPushButton#primary:pressed {{
        background: {t['accent_pressed']};
    }}
    QPushButton#primary:disabled {{
        background: {t['btn_bg']};
        color: {t['btn_disabled_text']};
    }}
    QPushButton#danger {{
        background: transparent;
        border: 1px solid transparent;
        color: {t['overdue_text']};
    }}
    QPushButton#danger:hover {{
        background: {t['danger_hover']};
    }}
    QPushButton#dangerCompact {{
        background: transparent;
        border: 1px solid transparent;
        color: {t['overdue_text']};
        padding: 4px 10px;
        font-size: 12px;
        border-radius: 6px;
    }}
    QPushButton#dangerCompact:hover {{
        background: {t['danger_hover']};
    }}
    QPushButton#chip {{
        background: {t['chip_bg']};
        border: none;
        border-radius: 6px;
        padding: 3px 10px;
        font-size: 12px;
        color: {t['chip_text']};
    }}
    QPushButton#chip:hover {{
        background: {t['chip_hover']};
    }}
    QPushButton#rowAction {{
        padding: 4px 10px;
        font-size: 12px;
        border-radius: 6px;
    }}
    QPushButton#primaryCompact {{
        background: {t['accent']};
        border: 1px solid transparent;
        color: #FFFFFF;
        font-weight: 600;
        padding: 4px 12px;
        font-size: 12px;
        border-radius: 6px;
    }}
    QPushButton#primaryCompact:hover {{
        background: {t['accent_hover']};
    }}
    QPushButton#primaryCompact:pressed {{
        background: {t['accent_pressed']};
    }}
    QLineEdit {{
        background: {t['input_bg']};
        border: 1px solid {t['input_bg']};
        border-radius: 6px;
        padding: 5px 10px;
        min-height: 20px;
        color: {t['input_text']};
        selection-background-color: {t['selection_bg']};
        selection-color: {t['selection_text']};
    }}
    QLineEdit:focus {{
        border: 1px solid {t['accent']};
        background: {t['input_focus_bg']};
    }}
    QPlainTextEdit {{
        background: transparent;
        border: none;
        color: {t['input_text']};
        selection-background-color: {t['selection_bg']};
        selection-color: {t['selection_text']};
    }}
    QCheckBox {{
        spacing: 8px;
        color: {t['checkbox_text']};
        font-size: 14px;
        background: transparent;
    }}
    QCheckBox::indicator {{
        width: 18px;
        height: 18px;
        border-radius: 4px;
        border: 1px solid {t['checkbox_border']};
        background: {t['checkbox_bg']};
    }}
    QCheckBox::indicator:hover {{
        border: 1px solid {t['accent_border']};
    }}
    QCheckBox::indicator:checked {{
        background: {t['accent']};
        border: 1px solid {t['accent']};
        image: url("{check_url}");
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollArea > QWidget > QWidget {{
        background: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 12px;
        margin: 2px 2px 2px 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {t['scroll_handle']};
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {t['scroll_handle_hover']};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    QToolTip {{
        background: {t['tooltip_bg']};
        color: {t['tooltip_text']};
        border: 1px solid {t['tooltip_border']};
        padding: 4px 8px;
        border-radius: 4px;
        font-size: 12px;
    }}
    """


def apply_theme_to_app(app, theme_name: str = "light") -> None:
    global ACTIVE_THEME_NAME
    normalized = "dark" if theme_name == "dark" else "light"
    ACTIVE_THEME_NAME = normalized
    app.setFont(app_font(FONT_SIZE_BODY))
    app.setPalette(build_palette(normalized))
    app.setStyleSheet(build_stylesheet(normalized))


def force_foreground_hwnd(hwnd: int) -> None:
    """Reliably bring a top-level window to foreground focus on Windows."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        api = get_win32()
        user32 = api.user32
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = api.kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            if not user32.IsWindowVisible(hwnd):
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
            else:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
    except Exception:
        pass


def apply_contact_shadow(widget: QWidget, blur: int = 28, y_offset: int = 8, alpha: int = 75) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setXOffset(0)
    effect.setYOffset(y_offset)
    effect.setColor(QColor(10, 20, 35, alpha))
    widget.setGraphicsEffect(effect)


def make_icon_label(size: int = 18) -> QLabel:
    lbl = QLabel()
    lbl.setFixedSize(size, size)
    lbl.setPixmap(make_clock_pixmap(size * 2, False))
    lbl.setScaledContents(True)
    return lbl


def make_button(text: str, object_name: str = "", parent: Optional[QWidget] = None) -> QPushButton:
    btn = QPushButton(text, parent)
    if object_name:
        btn.setObjectName(object_name)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    return btn


def format_due_detail(due: Optional[datetime], now: Optional[datetime] = None) -> str:
    """Full yet compact schedule label, e.g. 'Tomorrow · 9:00 AM' or 'Sun, Jan 3, 2027 · 9:00 AM'."""
    if due is None:
        return "No due date"
    now = now or datetime.now()
    rel = format_due_datetime(due, now=now)
    if " at " in rel:
        date_part, time_part = rel.rsplit(" at ", 1)
        if date_part in ("Today", "Tomorrow", "Yesterday"):
            return f"{date_part} · {time_part}"
    return f"{due.strftime('%a, %b')} {due.day}, {due.year} · {due.strftime('%I:%M %p').lstrip('0')}"


def format_due_meta(due: Optional[datetime], now: Optional[datetime] = None) -> str:
    """Plain due meta text shared by the due popup and main list cards."""
    if due is None:
        return "No due date"
    return f"Due · {format_due_detail(due, now=now)}"


# ---------------------------------------------------------------------------
# Live-highlighting single-line input (inline date/time highlighting)
# ---------------------------------------------------------------------------

class HighlightedLineEdit(QPlainTextEdit):
    """Single-line natural-language reminder input with live inline date/time/recurrence highlighting."""

    submitted = Signal()
    cancelled = Signal()
    openListRequested = Signal()

    def __init__(
        self,
        placeholder: str = "",
        font_size: int = FONT_SIZE_BODY,
        parent: Optional[QWidget] = None,
        default_time=None,
    ):
        super().__init__(parent)
        self.default_time = default_time
        self.setPlaceholderText(placeholder)
        self.setTabChangesFocus(True)
        self.setWordWrapMode(QTextOption.WrapMode.NoWrap)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setCursorWidth(2)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.document().setDocumentMargin(8)

        font = app_font(font_size)
        self.setFont(font)
        self.setFixedHeight(max(38, QFontMetrics(font).height() + 20))

        self.matched_spans: tuple[tuple[int, int], ...] = ()
        self._refreshing = False
        self.textChanged.connect(self._refresh_highlights)

    def setText(self, text: str) -> None:
        self.setPlainText(text)

    def text(self) -> str:
        return self.toPlainText()

    def insertFromMimeData(self, source) -> None:  # noqa: N802 (Qt override)
        if source is not None and source.hasText():
            single = " ".join(source.text().splitlines()).replace("\u2028", " ").replace("\u2029", " ")
            self.insertPlainText(single)
        else:
            super().insertFromMimeData(source)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        key = event.key()
        mods = event.modifiers()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Single-line input: Enter (even with Shift) submits instead of inserting a newline.
            self.submitted.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            self.cancelled.emit()
            event.accept()
            return
        if key == Qt.Key.Key_L and (mods & Qt.KeyboardModifier.ControlModifier):
            self.openListRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def _refresh_highlights(self) -> None:
        if self._refreshing:
            return
        text = self.toPlainText()
        spans: tuple[tuple[int, int], ...] = ()
        if text.strip():
            try:
                spans = parse_entry(
                    text, now=datetime.now(), default_time=self.default_time
                ).matched_spans
            except Exception:
                spans = ()
        self.matched_spans = spans
        selections = []
        theme = _theme(ACTIVE_THEME_NAME)
        fmt = QTextCharFormat()
        fmt.setBackground(QColor(theme["highlight_bg"]))
        fmt.setForeground(QColor(theme["highlight_fg"]))
        fmt.setFontWeight(QFont.Weight.DemiBold)
        doc = self.document()
        for s, e in spans:
            if s < 0 or e > len(text) or e <= s:
                continue
            sel = QTextEdit.ExtraSelection()
            cur = QTextCursor(doc)
            cur.setPosition(s)
            cur.setPosition(e, QTextCursor.MoveMode.KeepAnchor)
            sel.cursor = cur
            sel.format = fmt
            selections.append(sel)
        self._refreshing = True
        try:
            self.setExtraSelections(selections)
        finally:
            self._refreshing = False


# ---------------------------------------------------------------------------
# Floating Quick Capture window (Ctrl + Alt + Space)
# ---------------------------------------------------------------------------

class QuickCaptureWindow(QWidget):
    submitted = Signal()
    cancelled = Signal()
    openListRequested = Signal()

    def __init__(self, parent: Optional[QWidget] = None, default_time=None):
        super().__init__(parent)
        self.default_time = default_time or DEFAULT_REMINDER_TIME
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("QuickRemind")
        self.setWindowIcon(get_app_icon(False))
        self._drag_offset: Optional[QPoint] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 20)
        outer.setSpacing(0)

        card = QFrame(self)
        card.setObjectName("captureCard")
        apply_contact_shadow(card, blur=30, y_offset=8, alpha=80)
        outer.addWidget(card)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 13, 18, 13)
        layout.setSpacing(9)

        header = QHBoxLayout()
        header.setSpacing(7)
        header.addWidget(make_icon_label(17))
        title = QLabel("QuickRemind")
        title.setObjectName("captureTitle")
        header.addWidget(title)
        hint = QLabel("Enter to add  ·  Esc to close  ·  Ctrl+L: open list")
        hint.setObjectName("hint")
        # Ignored width lets the hint shrink on narrow screens; the stretch factor gives it
        # all remaining header space so it is fully visible at normal widths.
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hint.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(hint, 1)
        layout.addLayout(header)

        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self.input = HighlightedLineEdit(
            placeholder="Call the dentist in two weeks…",
            font_size=FONT_SIZE_CAPTURE,
            default_time=self.default_time,
        )
        self.input.setMinimumWidth(470)
        self.input.setAccessibleName("Quick capture input")
        self.input.setAccessibleDescription("Type a reminder with an optional date or recurrence.")
        input_row.addWidget(self.input, 1)
        self.add_btn = make_button("Add", "primary", self)
        self.add_btn.setMinimumHeight(38)
        self.add_btn.setMinimumWidth(64)
        self.add_btn.setAccessibleName("Add reminder")
        self.add_btn.setToolTip("Add reminder")
        input_row.addWidget(self.add_btn)
        layout.addLayout(input_row)

        self.preview_label = QLabel(CAPTURE_IDLE_HINT)
        self.preview_label.setAccessibleName("Reminder preview")
        self.preview_label.setObjectName("previewMuted")
        self.preview_label.setWordWrap(True)
        self.preview_label.setMinimumHeight(QFontMetrics(self.preview_label.font()).height() * 2 + 4)
        layout.addWidget(self.preview_label)

        self.input.submitted.connect(self._emit_submit)
        self.input.cancelled.connect(self.cancelled.emit)
        self.input.openListRequested.connect(self.openListRequested.emit)
        self.input.textChanged.connect(self._update_preview)
        self.add_btn.clicked.connect(self._emit_submit)

    def _emit_submit(self) -> None:
        self.submitted.emit()

    def _update_preview(self) -> None:
        text = self.input.toPlainText().strip()
        if not text:
            self.preview_label.setText(CAPTURE_IDLE_HINT)
            self.preview_label.setObjectName("previewMuted")
            self._repolish_preview()
            return
        try:
            parsed = parse_entry(text, now=datetime.now(), default_time=self.default_time)
        except Exception as exc:
            self.preview_label.setText(str(exc))
            self.preview_label.setObjectName("previewError")
            self._repolish_preview()
            return

        note_suffix = ("   ·   " + "   ·   ".join(parsed.notes)) if parsed.notes else ""
        if parsed.due_at is None and parsed.recurrence is None:
            self.preview_label.setText(f"No due date  ·  Will be saved as: “{parsed.title}”")
            self.preview_label.setObjectName("previewMuted")
        elif parsed.recurrence is not None:
            rule = parsed.recurrence
            self.preview_label.setText(
                f"↻ {rule.describe()}   ·   Next: {format_due_detail(parsed.due_at)}"
                f"   ·   Will be saved as: “{parsed.title}”{note_suffix}"
            )
            self.preview_label.setObjectName("previewOk")
        else:
            self.preview_label.setText(
                f"Due {format_due_detail(parsed.due_at)}   ·   Will be saved as: “{parsed.title}”{note_suffix}"
            )
            self.preview_label.setObjectName("previewOk")
        self._repolish_preview()

    def _repolish_preview(self) -> None:
        self.preview_label.style().unpolish(self.preview_label)
        self.preview_label.style().polish(self.preview_label)

    def grab_keyboard_focus(self) -> None:
        force_foreground_hwnd(int(self.winId()))
        self.raise_()
        self.activateWindow()
        self.input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self.grab_keyboard_focus)
        QTimer.singleShot(60, self.grab_keyboard_focus)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)


# ---------------------------------------------------------------------------
# Dialogs: Choose Date & Edit Entry
# ---------------------------------------------------------------------------

class ChooseDateDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        row,
        on_select: Callable[[datetime], None],
        default_time=None,
    ):
        super().__init__(parent)
        self.row = row
        self.on_select = on_select
        self.default_time = default_time or DEFAULT_REMINDER_TIME
        current_due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
        self.fallback_time = current_due.time() if current_due else self.default_time

        self.setWindowTitle("Choose Date")
        self.setWindowIcon(get_app_icon(False))
        self.setModal(True)
        self.setMinimumWidth(540)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setAccessibleName("Choose Date")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(10)

        title = row["title"] if len(row["title"]) <= 64 else row["title"][:61] + "…"
        title_lbl = QLabel(title)
        title_lbl.setObjectName("sectionTitle")
        title_lbl.setWordWrap(True)
        outer.addWidget(title_lbl)

        hint = QLabel(
            "Enter a date and optional time, e.g. “tomorrow at 2pm”, “next Tuesday”, "
            "“Dec 3”, or “2027-01-15 14:00”."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        self.entry = QLineEdit(self)
        self.entry.setAccessibleName("Date and time")
        self.entry.setAccessibleDescription("Enter a date and optional time for the reminder.")
        default_val = (
            (datetime.now().date() + timedelta(days=1)).strftime("%Y-%m-%d")
            + f" {self.fallback_time.strftime('%H:%M')}"
        )
        self.entry.setText(default_val)
        outer.addWidget(self.entry)

        self.preview_label = QLabel("")
        self.preview_label.setAccessibleName("Reschedule preview")
        self.preview_label.setObjectName("previewOk")
        self.preview_label.setWordWrap(True)
        outer.addWidget(self.preview_label)

        presets = QHBoxLayout()
        presets.setSpacing(6)
        for label, expr in (
            ("Later today (+3h)", "in 3 hours"),
            ("Tomorrow 9am", "tomorrow at 9am"),
            ("This Evening", "today at 6pm"),
            ("Next Monday", "next Monday at 9am"),
            ("In 2 Weeks", "in 2 weeks"),
        ):
            chip = make_button(label, "chip", self)
            chip.setAccessibleName(f"Use preset: {label}")
            chip.clicked.connect(lambda _checked=False, v=expr: self._set_expr(v))
            presets.addWidget(chip)
        presets.addStretch(1)
        outer.addLayout(presets)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = make_button("Cancel", "", self)
        cancel_btn.setAccessibleName("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)
        self.ok_btn = make_button("Reschedule", "primary", self)
        self.ok_btn.setAccessibleName("Reschedule reminder")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._confirm)
        btns.addWidget(self.ok_btn)
        outer.addLayout(btns)

        self.entry.textChanged.connect(self._update_preview)
        self._update_preview()
        self.entry.selectAll()
        self.entry.setFocus()

    def _set_expr(self, expr: str) -> None:
        self.entry.setText(expr)
        self.entry.setFocus()

    def _resolve_selection(self) -> datetime:
        raw = self.entry.text().strip()
        dt = parse_date_input(
            raw, fallback_time=self.fallback_time, default_time=self.default_time
        )
        if dt <= datetime.now():
            raise ValueError("That time has already passed.")
        return dt

    def _update_preview(self) -> None:
        try:
            dt = self._resolve_selection()
            self.preview_label.setText(
                f"New time: {format_due_detail(dt)}   ({dt.strftime('%Y-%m-%d %H:%M')})"
            )
            self.preview_label.setObjectName("previewOk")
            self.ok_btn.setEnabled(True)
        except ValueError as exc:
            self.preview_label.setText(str(exc))
            self.preview_label.setObjectName("previewError")
            self.ok_btn.setEnabled(False)
        self.preview_label.style().unpolish(self.preview_label)
        self.preview_label.style().polish(self.preview_label)

    def _confirm(self) -> None:
        try:
            dt = self._resolve_selection()
        except ValueError:
            self.entry.setFocus()
            return
        self.on_select(dt)
        self.accept()


class EditEntryDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        row,
        on_save: Callable[[str, Optional[datetime], Optional[RecurrenceRule]], None],
        default_time=None,
    ):
        super().__init__(parent)
        self.row = row
        self.on_save = on_save
        self.default_time = default_time or DEFAULT_REMINDER_TIME
        self.orig_due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
        self.orig_rule = RecurrenceRule.from_json(row["recurrence"])

        self.setWindowTitle("Edit reminder")
        self.setWindowIcon(get_app_icon(False))
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setAccessibleName("Edit reminder")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(8)

        text_lbl = QLabel("Text")
        text_lbl.setObjectName("sectionTitle")
        outer.addWidget(text_lbl)
        self.title_entry = QLineEdit(self)
        self.title_entry.setAccessibleName("Reminder text")
        self.title_entry.setText(row["title"])
        outer.addWidget(self.title_entry)

        sched_lbl = QLabel("Schedule")
        sched_lbl.setObjectName("sectionTitle")
        outer.addWidget(sched_lbl)

        sched_hint = QLabel(
            "Optional, e.g. “tomorrow at 9am”, “every Monday at 10am”, “2027-01-15 14:00”, "
            "or leave blank for no due date."
        )
        sched_hint.setObjectName("hint")
        sched_hint.setWordWrap(True)
        outer.addWidget(sched_hint)

        sched_row = QHBoxLayout()
        sched_row.setSpacing(8)
        self.sched_entry = QLineEdit(self)
        self.sched_entry.setAccessibleName("Schedule")
        self.sched_entry.setAccessibleDescription("Optional date, time, or recurring schedule.")
        if self.orig_rule is not None and self.orig_due is not None:
            initial_sched = f"{self.orig_due.strftime('%Y-%m-%d %H:%M')} · {self.orig_rule.describe()}"
        elif self.orig_due is not None:
            initial_sched = self.orig_due.strftime("%Y-%m-%d %H:%M")
        else:
            initial_sched = ""
        self._initial_sched_text = initial_sched
        self.sched_entry.setText(initial_sched)
        sched_row.addWidget(self.sched_entry, 1)
        clear_btn = make_button("Clear schedule", "", self)
        clear_btn.setAccessibleName("Clear schedule")
        clear_btn.clicked.connect(lambda: self.sched_entry.setText(""))
        sched_row.addWidget(clear_btn)
        outer.addLayout(sched_row)

        self.preview_label = QLabel("")
        self.preview_label.setAccessibleName("Schedule preview")
        self.preview_label.setObjectName("previewOk")
        self.preview_label.setWordWrap(True)
        outer.addWidget(self.preview_label)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = make_button("Cancel", "", self)
        cancel_btn.setAccessibleName("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)
        self.ok_btn = make_button("Save", "primary", self)
        self.ok_btn.setAccessibleName("Save changes")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._save)
        btns.addWidget(self.ok_btn)
        outer.addLayout(btns)

        self.sched_entry.textChanged.connect(self._update_preview)
        self._update_preview()
        self.title_entry.selectAll()
        self.title_entry.setFocus()

    def _resolve_schedule(self) -> tuple[Optional[datetime], Optional[RecurrenceRule]]:
        raw = self.sched_entry.text().strip()
        if not raw:
            return None, None
        if raw == self._initial_sched_text:
            return self.orig_due, self.orig_rule

        parsed = parse_entry(f"Entry {raw}", now=datetime.now(), default_time=self.default_time)
        if parsed.recurrence is not None:
            if parsed.due_at is not None and parsed.due_at <= datetime.now():
                raise ValueError("That time has already passed.")
            return parsed.due_at, parsed.recurrence

        fallback_t = self.orig_due.time() if self.orig_due else self.default_time
        new_due = parse_date_input(
            raw, fallback_time=fallback_t, default_time=self.default_time
        )
        if new_due <= datetime.now():
            raise ValueError("That time has already passed.")
        return new_due, self.orig_rule

    def _update_preview(self) -> None:
        try:
            due, rule = self._resolve_schedule()
            if due is None and rule is None:
                self.preview_label.setText("No due date. This reminder will be saved to your list.")
            elif rule is not None:
                self.preview_label.setText(f"Next: {format_due_detail(due)}   ·   ↻ {rule.describe()}")
            else:
                self.preview_label.setText(f"Due {format_due_detail(due)}   ({due.strftime('%Y-%m-%d %H:%M')})")
            self.preview_label.setObjectName("previewOk")
            self.ok_btn.setEnabled(True)
        except ValueError as exc:
            self.preview_label.setText(str(exc))
            self.preview_label.setObjectName("previewError")
            self.ok_btn.setEnabled(False)
        self.preview_label.style().unpolish(self.preview_label)
        self.preview_label.style().polish(self.preview_label)

    def _save(self) -> None:
        title = self.title_entry.text().strip()
        if not title:
            self.title_entry.setFocus()
            return
        try:
            due, rule = self._resolve_schedule()
        except ValueError:
            self.sched_entry.setFocus()
            return
        self.on_save(title, due, rule)
        self.accept()


# ---------------------------------------------------------------------------
# Toast notification
# ---------------------------------------------------------------------------

class ToastWindow(QWidget):
    def __init__(
        self,
        title: str,
        subtitle: str,
        action_text: Optional[str] = None,
        on_action: Optional[Callable[[], None]] = None,
    ):
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 14)
        card = QFrame(self)
        card.setStyleSheet(
            "QFrame { background: #1B2430; border-radius: 8px; border: 1px solid #334152; }"
            "QLabel { background: transparent; border: none; color: #FFFFFF; }"
        )
        apply_contact_shadow(card, blur=22, y_offset=6, alpha=90)
        outer.addWidget(card)

        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(12)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet("font-size: 13px; font-weight: 600;")
        t.setWordWrap(True)
        text_col.addWidget(t)
        s = QLabel(subtitle)
        s.setStyleSheet("font-size: 12px; color: #C5D0DC;")
        s.setWordWrap(True)
        text_col.addWidget(s)
        lay.addLayout(text_col, 1)

        self.action_button: Optional[QPushButton] = None
        if action_text and on_action is not None:
            action_btn = QPushButton(action_text, card)
            action_btn.setAccessibleName(action_text)
            action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            action_btn.setStyleSheet(
                "QPushButton { background: #2D3B4B; color: #FFFFFF; border: 1px solid #4A5D73;"
                " border-radius: 6px; padding: 5px 12px; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background: #3A4B60; }"
                "QPushButton:pressed { background: #253240; }"
            )
            action_btn.clicked.connect(lambda _checked=False: on_action())
            lay.addWidget(action_btn, 0, Qt.AlignmentFlag.AlignVCenter)
            self.action_button = action_btn

        self.setFixedWidth(380)
        self.adjustSize()
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.x() + geo.width() - self.width() - 10, geo.y() + geo.height() - self.height() - 12)


# ---------------------------------------------------------------------------
# Main application controller
# ---------------------------------------------------------------------------

class ListCard(QFrame):
    """Focusable list row whose Delete key requests deleting the entry.

    Secondary row actions (reveal widgets, e.g. Tomorrow / Date… / Edit) stay hidden
    until the pointer is over the row or keyboard focus is inside it, so each row
    shows only its primary actions at rest.
    """

    def __init__(
        self,
        on_delete: Callable[[], None],
        reveal_widgets: Optional[list[QWidget]] = None,
        on_navigate: Optional[Callable[[int], None]] = None,
        on_toggle_done: Optional[Callable[[], None]] = None,
        on_edit: Optional[Callable[[], None]] = None,
    ):
        super().__init__()
        self._on_delete = on_delete
        self._on_navigate = on_navigate
        self._on_toggle_done = on_toggle_done
        self._on_edit = on_edit
        self._reveal_widgets: list[QWidget] = []
        self._hover_depth = 0
        self._reveal_shown = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if reveal_widgets:
            self.set_reveal_widgets(reveal_widgets)

    def set_reveal_widgets(self, widgets: list[QWidget]) -> None:
        self._reveal_widgets = list(widgets)
        for widget in self._reveal_widgets:
            widget.setVisible(False)
        # Watch the row and every descendant so hover state survives moving between children.
        self.installEventFilter(self)
        for child in self.findChildren(QWidget):
            child.installEventFilter(self)
        self._reveal_shown = False

    def _focus_is_inside(self) -> bool:
        focus = QApplication.focusWidget()
        return focus is not None and (focus is self or self.isAncestorOf(focus))

    def _sync_reveal(self) -> None:
        show = self._hover_depth > 0 or self._focus_is_inside()
        if show == self._reveal_shown:
            return
        self._reveal_shown = show
        for widget in self._reveal_widgets:
            widget.setVisible(show)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt override)
        kind = event.type()
        if kind == QEvent.Type.Enter:
            self._hover_depth += 1
            self._sync_reveal()
        elif kind == QEvent.Type.Leave:
            self._hover_depth = max(0, self._hover_depth - 1)
            self._sync_reveal()
        elif kind in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            # Let the focus change settle before deciding whether focus is still inside.
            QTimer.singleShot(0, self, self._sync_reveal)
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        key = event.key()
        if key == Qt.Key.Key_Delete:
            self._on_delete()
            event.accept()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self._on_navigate is not None:
            self._on_navigate(-1 if key == Qt.Key.Key_Up else 1)
            event.accept()
            return
        if key == Qt.Key.Key_Space and self._on_toggle_done is not None:
            self._on_toggle_done()
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._on_edit is not None:
            self._on_edit()
            event.accept()
            return
        super().keyPressEvent(event)


LIST_WINDOW_DEFAULT_WIDTH = 780
LIST_WINDOW_DEFAULT_HEIGHT = 620
LIST_WINDOW_MIN_WIDTH = 700
LIST_WINDOW_MIN_HEIGHT = 540
LIST_WINDOW_STATE_FILENAME = "list_window_state.json"


def _centered_list_window_rect(screen_rect: QRect) -> QRect:
    width = LIST_WINDOW_DEFAULT_WIDTH
    height = LIST_WINDOW_DEFAULT_HEIGHT
    x = screen_rect.x() + max(0, (screen_rect.width() - width) // 2)
    y = screen_rect.y() + max(0, (screen_rect.height() - height) // 2)
    return QRect(x, y, width, height)


def save_list_window_geometry(path: Path, rect: QRect) -> None:
    """Persist the list window rect as small JSON; failures are logged, never fatal."""
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "x": int(rect.x()),
            "y": int(rect.y()),
            "width": int(rect.width()),
            "height": int(rect.height()),
        }
        path.write_text(json.dumps(payload), encoding="utf-8")
    except Exception as exc:
        log_error(f"Could not save list window geometry: {exc}")


def load_list_window_geometry(path: Path) -> Optional[QRect]:
    """Read a previously persisted list window rect; missing/corrupt state returns None."""
    try:
        path = Path(path)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        x = int(data["x"])
        y = int(data["y"])
        width = int(data["width"])
        height = int(data["height"])
    except Exception:
        return None
    if width <= 0 or height <= 0:
        return None
    return QRect(x, y, width, height)


def _current_screen_geometries() -> list[QRect]:
    rects = [screen.availableGeometry() for screen in QGuiApplication.screens()]
    rects = [rect for rect in rects if not rect.isEmpty()]
    if not rects:
        primary = QGuiApplication.primaryScreen()
        if primary is not None:
            rects = [primary.availableGeometry()]
    return rects


def clamp_rect_to_screen(
    rect: QRect,
    screen_rect: QRect,
    min_width: int = 0,
    min_height: int = 0,
    margin: int = 0,
) -> QRect:
    """Clamp a window rect (position and size) to fit fully inside one available screen area.

    Oversized windows shrink to the available area (minus ``margin`` on each edge) and
    off-screen positions are pulled back inside, including negative multi-monitor origins.
    """
    if not screen_rect.isValid() or screen_rect.isEmpty():
        return QRect(rect)
    avail = screen_rect.adjusted(margin, margin, -margin, -margin)
    if avail.width() <= 0 or avail.height() <= 0:
        avail = screen_rect
    max_w = max(1, avail.width())
    max_h = max(1, avail.height())
    req_w = int(rect.width()) if rect is not None else 0
    req_h = int(rect.height()) if rect is not None else 0
    if req_w <= 0:
        req_w = min(max_w, max(int(min_width), 1))
    if req_h <= 0:
        req_h = min(max_h, max(int(min_height), 1))
    width = min(max(req_w, min(int(min_width), max_w)), max_w)
    height = min(max(req_h, min(int(min_height), max_h)), max_h)
    x = min(max(int(rect.x()) if rect is not None else avail.x(), avail.x()), avail.x() + max_w - width)
    y = min(max(int(rect.y()) if rect is not None else avail.y(), avail.y()), avail.y() + max_h - height)
    return QRect(x, y, width, height)


def screen_rect_for_point(point: Optional[QPoint], screens: Optional[list[QRect]] = None) -> QRect:
    """Return the available rect containing ``point`` (cursor monitor), falling back to primary."""
    screen_rects = list(screens) if screens is not None else _current_screen_geometries()
    screen_rects = [r for r in screen_rects if r.isValid() and not r.isEmpty()]
    if not screen_rects:
        return QRect()
    if point is not None:
        px, py = int(point.x()), int(point.y())
        for rect in screen_rects:
            if rect.contains(px, py):
                return rect
    return screen_rects[0]


def clamp_rect_to_monitor(
    rect: QRect,
    point: Optional[QPoint] = None,
    screens: Optional[list[QRect]] = None,
    min_width: int = 0,
    min_height: int = 0,
    margin: int = 0,
) -> QRect:
    """Clamp a window rect to the monitor containing ``point`` (or the primary monitor)."""
    target = screen_rect_for_point(point, screens)
    if not target.isValid() or target.isEmpty():
        return QRect(rect)
    return clamp_rect_to_screen(rect, target, min_width=min_width, min_height=min_height, margin=margin)


def clamp_list_window_geometry(rect: Optional[QRect], screens: Optional[list[QRect]] = None) -> QRect:
    """Keep a restored rect on a current screen, or fall back to 780x620 centered."""
    screen_rects = list(screens) if screens is not None else _current_screen_geometries()
    screen_rects = [r for r in screen_rects if r.isValid() and not r.isEmpty()]
    if not screen_rects:
        return QRect(0, 0, LIST_WINDOW_DEFAULT_WIDTH, LIST_WINDOW_DEFAULT_HEIGHT)
    primary = screen_rects[0]
    if rect is None or rect.width() <= 0 or rect.height() <= 0:
        return _centered_list_window_rect(primary)

    best_screen: Optional[QRect] = None
    best_area = 0
    for screen_rect in screen_rects:
        overlap = rect.intersected(screen_rect)
        area = overlap.width() * overlap.height() if not overlap.isEmpty() else 0
        if area > best_area:
            best_area = area
            best_screen = screen_rect
    if best_screen is None:
        return _centered_list_window_rect(primary)

    return clamp_rect_to_screen(
        rect,
        best_screen,
        min_width=LIST_WINDOW_MIN_WIDTH,
        min_height=LIST_WINDOW_MIN_HEIGHT,
    )


def restore_list_window_geometry(path: Path, screens: Optional[list[QRect]] = None) -> QRect:
    """Load + validate saved list window geometry; first run gets the centered 780x620 default."""
    saved = load_list_window_geometry(path)
    return clamp_list_window_geometry(saved, screens)


# --- Windows Startup shortcut (tray "Start with Windows") ---

STARTUP_SHORTCUT_FILENAME = "QuickRemind.lnk"


class StartupShortcutSpec:
    """Link path + target details for the Windows Startup shortcut."""

    __slots__ = ("link_path", "target", "arguments", "working_dir")

    def __init__(self, link_path: Path, target: Path, arguments: str, working_dir: Path):
        self.link_path = link_path
        self.target = target
        self.arguments = arguments
        self.working_dir = working_dir


def default_startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _frozen_executable() -> Optional[Path]:
    """Return the running executable path when frozen (PyInstaller), else None."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    return None


def startup_shortcut_spec(
    startup_dir: Optional[Path] = None,
    interpreter_path: Optional[Path] = None,
    script_path: Optional[Path] = None,
    frozen_exe: Optional[Path] = None,
) -> StartupShortcutSpec:
    """Compute the Startup .lnk path and target.

    In a frozen build the shortcut points directly at the QuickRemind
    executable with no arguments. In a source checkout it matches install.bat:
    ``<APPDATA>\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\QuickRemind.lnk``
    pointing at ``<repo>\\.venv\\Scripts\\pythonw.exe`` with arguments
    ``"<repo>\\app.pyw"`` and working directory = repo.
    """
    startup = Path(startup_dir) if startup_dir is not None else default_startup_dir()
    if interpreter_path is None and script_path is None:
        exe = Path(frozen_exe) if frozen_exe is not None else _frozen_executable()
        if exe is not None:
            return StartupShortcutSpec(
                link_path=startup / STARTUP_SHORTCUT_FILENAME,
                target=exe,
                arguments="",
                working_dir=exe.parent,
            )
    script = Path(script_path) if script_path is not None else _HERE / "app.pyw"
    interpreter = (
        Path(interpreter_path)
        if interpreter_path is not None
        else _HERE / ".venv" / "Scripts" / "pythonw.exe"
    )
    return StartupShortcutSpec(
        link_path=startup / STARTUP_SHORTCUT_FILENAME,
        target=interpreter,
        arguments=f'"{script}"',
        working_dir=script.parent,
    )


def startup_shortcut_exists(startup_dir: Optional[Path] = None) -> bool:
    try:
        return startup_shortcut_spec(startup_dir=startup_dir).link_path.exists()
    except Exception:
        return False


def create_startup_shortcut(
    startup_dir: Optional[Path] = None,
    interpreter_path: Optional[Path] = None,
    script_path: Optional[Path] = None,
    frozen_exe: Optional[Path] = None,
) -> Path:
    """Create QuickRemind.lnk in Startup via WScript.Shell (exe in frozen builds)."""
    spec = startup_shortcut_spec(startup_dir, interpreter_path, script_path, frozen_exe)
    if sys.platform != "win32":
        raise RuntimeError("Windows startup shortcuts are only supported on Windows.")
    spec.link_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["QR_LNK_PATH"] = str(spec.link_path)
    env["QR_LNK_TARGET"] = str(spec.target)
    env["QR_LNK_ARGS"] = spec.arguments
    env["QR_LNK_WORKDIR"] = str(spec.working_dir)
    command = (
        "$w=New-Object -ComObject WScript.Shell;"
        "$s=$w.CreateShortcut($env:QR_LNK_PATH);"
        "$s.TargetPath=$env:QR_LNK_TARGET;"
        "$s.Arguments=$env:QR_LNK_ARGS;"
        "$s.WorkingDirectory=$env:QR_LNK_WORKDIR;"
        "$s.Description='QuickRemind background reminder app';"
        "$s.Save()"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
        creationflags=creationflags,
    )
    if completed.returncode != 0 or not spec.link_path.exists():
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(f"Could not create startup shortcut: {detail or 'unknown error'}")
    return spec.link_path


def remove_startup_shortcut(startup_dir: Optional[Path] = None) -> bool:
    """Remove QuickRemind.lnk from Startup if present; returns True when a file was removed."""
    spec = startup_shortcut_spec(startup_dir=startup_dir)
    try:
        spec.link_path.unlink()
        return True
    except FileNotFoundError:
        return False


class MainListWindow(QMainWindow):
    """Main single-list window; closing hides it to tray unless shutting down."""

    def __init__(
        self,
        allow_close_callback: Callable[[], bool],
        on_geometry_changed: Optional[Callable[[QRect], None]] = None,
    ):
        super().__init__(None)
        self._allow_close = allow_close_callback
        self._on_geometry_changed = on_geometry_changed
        self._geometry_save_timer = QTimer(self)
        self._geometry_save_timer.setSingleShot(True)
        self._geometry_save_timer.setInterval(250)
        self._geometry_save_timer.timeout.connect(self._persist_geometry_now)

    def _current_persisted_geometry(self) -> QRect:
        if self.isMaximized() or self.isMinimized():
            return self.normalGeometry()
        return self.geometry()

    def _schedule_geometry_save(self) -> None:
        if self._on_geometry_changed is not None:
            self._geometry_save_timer.start()

    def _persist_geometry_now(self) -> None:
        self._geometry_save_timer.stop()
        if self._on_geometry_changed is None:
            return
        try:
            self._on_geometry_changed(self._current_persisted_geometry())
        except Exception as exc:
            log_error(f"Could not persist list window geometry: {exc}")

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        self._schedule_geometry_save()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._schedule_geometry_save()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._persist_geometry_now()
        if self._allow_close():
            event.accept()
        else:
            event.ignore()
            self.hide()


class _StoreBridge(QObject):
    changed = Signal()


class QuickRemindApp(QObject):
    """Main Qt controller coordinating tray, hotkey, capture, due popup, list, and storage."""

    native_event = Signal(str)

    def __init__(
        self,
        store: Optional[ReminderStore] = None,
        start_services: bool = True,
        list_window_state_path: Optional[Path] = None,
        startup_dir: Optional[Path] = None,
        config_path: Optional[Path] = None,
    ):
        super().__init__()
        self.store = store or ReminderStore(DB_PATH)
        if list_window_state_path is not None:
            self.list_window_state_path = Path(list_window_state_path)
        else:
            self.list_window_state_path = Path(self.store.path).parent / LIST_WINDOW_STATE_FILENAME
        self.startup_dir = Path(startup_dir) if startup_dir is not None else None
        self.config = load_config(config_path)
        self.default_time = self.config.default_time
        self.hotkey_modifiers = self.config.hotkey_modifiers
        self.hotkey_key = self.config.hotkey_key
        self.hotkey_label = format_hotkey_label(self.hotkey_modifiers, self.hotkey_key)
        self.is_first_run = bool(getattr(self.store, "is_new_database", False))
        self.theme = detect_system_theme()
        self._theme_applied = False

        self._shutting_down = False
        self.capture_window: Optional[QuickCaptureWindow] = None
        self.due_window: Optional[QWidget] = None
        self.list_window: Optional[QWidget] = None
        self.toast_window: Optional[ToastWindow] = None
        self._pending_undo: Optional[tuple[object, dict]] = None

        self.displayed_due_ids: set[int] = set()
        self.native_events_log: list[str] = []

        # Win32 background thread state
        self.win32_thread: Optional[threading.Thread] = None
        self.win32_thread_id: Optional[int] = None
        self.win32_hwnd: Optional[int] = None
        self._wndproc_ref = None
        self._last_poll_monotonic = time_mod.monotonic()
        self._last_daily_backup_check = None

        # Store change bridge (thread-safe queued signal)
        self._store_bridge = _StoreBridge()
        self._store_bridge.changed.connect(self._on_store_changed, Qt.ConnectionType.QueuedConnection)
        self.store.add_listener(self._store_bridge.changed.emit)

        # Native event signal (from Win32 thread)
        self.native_event.connect(self._handle_native_event, Qt.ConnectionType.QueuedConnection)

        self.tray_icon: Optional[QSystemTrayIcon] = None
        self._tray_menu: Optional[QMenu] = None
        self._pause_1h_action: Optional[QAction] = None
        self._pause_tomorrow_action: Optional[QAction] = None
        self._resume_action: Optional[QAction] = None
        self._start_with_windows_action: Optional[QAction] = None
        self._last_tray_overdue: Optional[bool] = None

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll)

        try:
            QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_system_color_scheme_changed)
        except Exception:
            pass

        if start_services:
            self._start_win32_message_host()
            self._start_tray()
            self._poll_timer.start(POLL_INTERVAL_MS)
            QTimer.singleShot(300, lambda: self._check_due(catch_up=True))

    # --- System theme (light/dark) following ---

    def _on_system_color_scheme_changed(self, *_args) -> None:
        self._sync_system_theme()

    def _sync_system_theme(self) -> None:
        current = detect_system_theme()
        if current != self.theme or not self._theme_applied:
            self.set_theme(current)

    def set_theme(self, theme_name: str) -> None:
        normalized = "dark" if theme_name == "dark" else "light"
        if normalized == self.theme and self._theme_applied:
            return
        self.theme = normalized
        self._theme_applied = True
        app = QApplication.instance()
        if app is None:
            return
        apply_theme_to_app(app, normalized)
        # Re-apply inline highlight colors on any open natural-language inputs
        for widget in app.allWidgets():
            if isinstance(widget, HighlightedLineEdit):
                widget._refresh_highlights()
        # Refresh open list cards so any inline-styled/stateful widgets stay consistent
        if self.list_window is not None and self.list_window.isVisible():
            self.refresh_list_window()

    # --- Win32 Global Hotkey, Sleep/Resume & Single-Instance IPC ---

    def _start_win32_message_host(self, register_hotkey: bool = True) -> None:
        if sys.platform != "win32":
            return
        self.win32_thread = threading.Thread(
            target=self._win32_worker,
            args=(register_hotkey,),
            daemon=True,
            name="QuickRemindWin32",
        )
        self.win32_thread.start()

    def _win32_worker(self, register_hotkey: bool = True) -> None:
        api = get_win32()
        user32 = api.user32
        kernel32 = api.kernel32
        self.win32_thread_id = kernel32.GetCurrentThreadId()

        WNDPROCTYPE = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )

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
                self.native_event.emit("show-capture")
                return 0
            if msg == WM_POWERBROADCAST and wparam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                self.native_event.emit("system-resume")
                return 1
            if msg == WM_APP_SHOW_LIST:
                self.native_event.emit("show-list")
                return 0
            if msg == WM_APP_SHOW_CAPTURE:
                self.native_event.emit("show-capture")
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

        if register_hotkey and not user32.RegisterHotKey(
            hwnd,
            HOTKEY_ID,
            hotkey_modifier_flags(self.hotkey_modifiers),
            hotkey_virtual_key(self.hotkey_key),
        ):
            self.native_event.emit("hotkey-error")

        msg = wintypes.MSG()
        try:
            while not self._shutting_down:
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    self.native_event.emit("show-capture")
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                if register_hotkey:
                    user32.UnregisterHotKey(hwnd, HOTKEY_ID)
            except Exception:
                pass
            if hwnd:
                try:
                    user32.DestroyWindow(hwnd)
                except Exception:
                    pass

    def _handle_native_event(self, evt: str) -> None:
        self.native_events_log.append(evt)
        if self._shutting_down:
            return
        if evt == "show-capture":
            self.show_capture()
        elif evt == "show-list":
            self.show_list_window()
        elif evt == "system-resume":
            self._check_due(catch_up=True)
        elif evt == "hotkey-error":
            self._show_hotkey_warning()

    def _show_hotkey_warning(self) -> None:
        combo = self.hotkey_label
        log_error(f"Global hotkey {combo} could not be registered (already in use).")
        if self.tray_icon is not None and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon.showMessage(
                APP_NAME,
                f"Couldn't register {combo} (another app may be using it).\n"
                "You can still capture and view reminders from the tray icon.",
                QSystemTrayIcon.MessageIcon.Warning,
                6000,
            )
            return
        # Non-blocking fallback so the main event loop is never stalled (also safe in headless tests)
        box = QMessageBox()
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(f"QuickRemind couldn't register {combo} (another app may be using it).")
        box.setInformativeText("You can still capture and view reminders from the tray icon.")
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._hotkey_warning_box = box
        box.show()

    # --- System Tray ---

    def _start_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log_error("System tray not available; running without tray icon.")
            return
        tray = QSystemTrayIcon(get_app_icon(False), self)
        tray.setToolTip(APP_NAME)
        menu = self._build_tray_menu()

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray_icon = tray
        self._last_tray_overdue = len(self.store.due_pending()) > 0
        if self._last_tray_overdue:
            tray.setIcon(get_app_icon(True))
        self._refresh_tray_state()

    def _build_tray_menu(self) -> QMenu:
        menu = QMenu()
        self._tray_menu = menu
        open_action = QAction("Open reminder list", menu)
        open_action.setToolTip("Show the reminder list")
        open_action.triggered.connect(self.show_list_window)
        menu.addAction(open_action)
        menu.setDefaultAction(open_action)

        capture_action = QAction(f"Quick Capture ({self.hotkey_label})", menu)
        capture_action.setToolTip("Open Quick Capture to add a reminder")
        capture_action.triggered.connect(self.show_capture)
        menu.addAction(capture_action)
        menu.addSeparator()

        self._pause_1h_action = QAction("Pause reminders for 1 hour", menu)
        self._pause_1h_action.setToolTip("Pause reminder popups for one hour")
        self._pause_1h_action.triggered.connect(lambda _checked=False: self.pause_reminders_for_one_hour())
        menu.addAction(self._pause_1h_action)

        self._pause_tomorrow_action = QAction("Pause until tomorrow (9:00 AM)", menu)
        self._pause_tomorrow_action.setToolTip("Pause reminder popups until tomorrow at 9:00 AM")
        self._pause_tomorrow_action.triggered.connect(lambda _checked=False: self.pause_until_tomorrow())
        menu.addAction(self._pause_tomorrow_action)

        self._resume_action = QAction("Resume reminders", menu)
        self._resume_action.setToolTip("Resume reminder popups and show any missed reminders")
        self._resume_action.triggered.connect(lambda _checked=False: self.resume_reminders())
        menu.addAction(self._resume_action)
        menu.addSeparator()

        self._start_with_windows_action = QAction("Start with Windows", menu)
        self._start_with_windows_action.setToolTip("Launch QuickRemind automatically when you sign in to Windows")
        self._start_with_windows_action.setCheckable(True)
        self._start_with_windows_action.setChecked(startup_shortcut_exists(self.startup_dir))
        self._start_with_windows_action.triggered.connect(self._on_start_with_windows_toggled)
        menu.addAction(self._start_with_windows_action)
        menu.addSeparator()

        export_action = QAction("Export reminders...", menu)
        export_action.setToolTip("Export all pending and completed reminders to a JSON file")
        export_action.triggered.connect(lambda _checked=False: self.export_reminders())
        menu.addAction(export_action)

        import_action = QAction("Import reminders...", menu)
        import_action.setToolTip("Import reminders from a QuickRemind JSON export without deleting existing ones")
        import_action.triggered.connect(lambda _checked=False: self.import_reminders())
        menu.addAction(import_action)
        menu.addSeparator()

        exit_action = QAction("Exit QuickRemind", menu)
        exit_action.setToolTip("Exit QuickRemind completely")
        exit_action.triggered.connect(self.exit_app)
        menu.addAction(exit_action)
        menu.aboutToShow.connect(self._refresh_tray_menu_state)
        self._refresh_tray_state()
        return menu

    def _refresh_tray_menu_state(self) -> None:
        self._refresh_tray_state()
        if self._start_with_windows_action is not None:
            self._start_with_windows_action.setChecked(startup_shortcut_exists(self.startup_dir))

    def _show_tray_message(self, message: str, warning: bool = False) -> None:
        tray = self.tray_icon
        if tray is None or not hasattr(tray, "showMessage"):
            return
        try:
            icon = (
                QSystemTrayIcon.MessageIcon.Warning
                if warning
                else QSystemTrayIcon.MessageIcon.Information
            )
            tray.showMessage(APP_NAME, message, icon, 6000)
        except Exception:
            pass

    def _on_start_with_windows_toggled(self, checked: bool) -> None:
        self.set_start_with_windows(checked)

    def set_start_with_windows(self, enabled: bool) -> bool:
        """Create/remove the Startup shortcut; failures are logged and shown via tray."""
        try:
            if enabled:
                create_startup_shortcut(startup_dir=self.startup_dir)
            else:
                remove_startup_shortcut(startup_dir=self.startup_dir)
            actual = startup_shortcut_exists(self.startup_dir)
            if self._start_with_windows_action is not None:
                self._start_with_windows_action.setChecked(actual)
            return actual == bool(enabled)
        except Exception as exc:
            log_error(f"Start with Windows toggle failed: {exc}")
            actual = startup_shortcut_exists(self.startup_dir)
            if self._start_with_windows_action is not None:
                self._start_with_windows_action.setChecked(actual)
            self._show_tray_message(
                "Couldn't update Start with Windows. See quickremind.log in the QuickRemind data folder.",
                warning=True,
            )
            return False

    def export_reminders(self) -> None:
        default_target = str(self.store.path.parent / "quickremind-export.json")
        path, _ = QFileDialog.getSaveFileName(
            None,
            "Export reminders",
            default_target,
            "QuickRemind JSON (*.json);;All files (*)",
        )
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".json")
        try:
            count = export_reminders_to_file(self.store, target)
        except Exception as exc:
            log_error(f"Export reminders failed: {exc}")
            self._show_tray_message(
                "Couldn't export reminders. See quickremind.log in the QuickRemind data folder.", warning=True
            )
            return
        noun = "reminder" if count == 1 else "reminders"
        self._show_toast("Export complete", f"Exported {count} {noun} to {target.name}")

    def import_reminders(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            None,
            "Import reminders",
            str(self.store.path.parent),
            "QuickRemind JSON (*.json);;All files (*)",
        )
        if not path:
            return
        try:
            result = import_reminders_from_file(self.store, Path(path))
        except Exception as exc:
            log_error(f"Import reminders failed: {exc}")
            self._show_tray_message(
                "Couldn't import reminders. See quickremind.log in the QuickRemind data folder.", warning=True
            )
            return
        if self.list_window is not None and self.list_window.isVisible():
            self.refresh_list_window()
        self._refresh_tray_state()
        self._show_toast("Import complete", result.summary())
        QTimer.singleShot(150, lambda: self._check_due(catch_up=False))

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_list_window()
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_list_window()

    def pause_reminders_for_one_hour(self, now: Optional[datetime] = None) -> datetime:
        now_dt = now or datetime.now()
        until = add_elapsed_local(now_dt, timedelta(hours=1)).replace(microsecond=0)
        return self._pause_reminders_until(until, now_dt)

    def pause_until_tomorrow(self, now: Optional[datetime] = None) -> datetime:
        now_dt = now or datetime.now()
        until = datetime.combine(now_dt.date() + timedelta(days=1), DEFAULT_REMINDER_TIME)
        return self._pause_reminders_until(until, now_dt)

    def _pause_reminders_until(self, until: datetime, now_dt: datetime) -> datetime:
        self.store.set_paused_until(until)
        self._destroy_due_window()
        self._refresh_tray_state(now_dt)
        return until

    def resume_reminders(self, now: Optional[datetime] = None) -> None:
        now_dt = now or datetime.now()
        self.store.set_paused_until(None)
        self._refresh_tray_state(now_dt)
        # Catch up all reminders missed while paused in one pass.
        self._check_due(catch_up=True, now=now_dt)

    def _refresh_tray_state(self, now: Optional[datetime] = None) -> None:
        now_dt = now or datetime.now()
        try:
            paused_until = self.store.get_paused_until()
            is_paused = paused_until is not None and paused_until > now_dt
            if self._pause_1h_action is not None:
                self._pause_1h_action.setEnabled(not is_paused)
            if self._pause_tomorrow_action is not None:
                self._pause_tomorrow_action.setEnabled(not is_paused)
            if self._resume_action is not None:
                self._resume_action.setEnabled(is_paused)
            overdue_count = len(self.store.due_pending(now_dt))
            pending_count = len(self.store.all_pending())
            if self.tray_icon is None:
                return
            has_overdue = overdue_count > 0
            if has_overdue != self._last_tray_overdue:
                self._last_tray_overdue = has_overdue
                self.tray_icon.setIcon(get_app_icon(has_overdue))
            if is_paused and paused_until is not None:
                self.tray_icon.setToolTip(
                    f"{APP_NAME}: paused until {format_due_detail(paused_until, now=now_dt)}"
                )
            elif overdue_count > 0:
                self.tray_icon.setToolTip(f"{APP_NAME}: {overdue_count} due")
            elif pending_count > 0:
                self.tray_icon.setToolTip(f"{APP_NAME}: {pending_count} in list")
            else:
                self.tray_icon.setToolTip(APP_NAME)
        except Exception:
            pass

    def _on_store_changed(self) -> None:
        self._refresh_tray_state()
        if self.list_window is not None and self.list_window.isVisible():
            self.refresh_list_window()

    # --- Polling & Sleep Recovery ---

    def _poll(self) -> None:
        if self._shutting_down:
            return
        self._sync_system_theme()
        self._maybe_daily_backup()
        now_mono = time_mod.monotonic()
        elapsed = now_mono - self._last_poll_monotonic
        self._last_poll_monotonic = now_mono
        resumed = elapsed > SLEEP_GAP_THRESHOLD_SECONDS
        self._check_due(catch_up=resumed)

    def _maybe_daily_backup(self) -> None:
        today = datetime.now().date()
        if self._last_daily_backup_check == today:
            return
        self._last_daily_backup_check = today
        try:
            self.store.ensure_daily_backup()
        except Exception as exc:
            log_error(f"Daily backup failed: {exc}")

    def _check_due(self, catch_up: bool = False, now: Optional[datetime] = None) -> None:
        if self._shutting_down:
            return
        try:
            now_dt = now or datetime.now()
            paused_until = self.store.get_paused_until()
            if paused_until is not None:
                if paused_until > now_dt:
                    self._refresh_tray_state(now_dt)
                    return
                # Pause expired: clear it and run exactly one catch-up pass.
                self.store.set_paused_until(None)
                catch_up = True
            rows = self.store.due_for_alert(now_dt, catch_up=catch_up)
            if rows:
                self.present_due_reminders(rows, now=now_dt)
            self._refresh_tray_state(now_dt)
        except Exception as exc:
            log_error(f"Due scan failed: {exc}\n{traceback.format_exc()}")

    # --- Toast ---

    def _show_toast(
        self,
        title: str,
        subtitle: str,
        action_text: Optional[str] = None,
        on_action: Optional[Callable[[], None]] = None,
        duration_ms: int = TOAST_DURATION_MS,
    ) -> Optional[ToastWindow]:
        try:
            if self.toast_window is not None:
                previous = self.toast_window
                self.toast_window = None
                self._pending_undo = None
                previous.close()
                previous.deleteLater()
            toast = ToastWindow(title, subtitle, action_text=action_text, on_action=on_action)
            self.toast_window = toast
            toast.show()
            QTimer.singleShot(duration_ms, lambda t=toast: self._close_toast(t))
            return toast
        except Exception as exc:
            log_error(f"Toast failed: {exc}")
            return None

    def _close_toast(self, toast: ToastWindow) -> None:
        try:
            if self.toast_window is toast:
                self.toast_window = None
                self._pending_undo = None
            toast.close()
            toast.deleteLater()
        except Exception:
            pass

    def _undo_delete(self, token: object) -> None:
        pending = self._pending_undo
        if pending is None or pending[0] is not token:
            return
        snapshot = pending[1]
        self._pending_undo = None
        try:
            self.store.restore_entry(snapshot)
        except Exception as exc:
            log_error(f"Undo delete failed: {exc}")
            return
        if self.toast_window is not None:
            self._close_toast(self.toast_window)
        if self.list_window is not None and self.list_window.isVisible():
            self.refresh_list_window()
        self._refresh_tray_state()

    # --- 1. Quick Capture Floating Window (Ctrl + Alt + Space) ---

    def show_capture(self) -> None:
        if self.capture_window is not None:
            self.capture_window.show()
            self.capture_window.grab_keyboard_focus()
            self.capture_window.input.selectAll()
            return

        win = QuickCaptureWindow(None, default_time=self.default_time)
        self.capture_window = win

        win.submitted.connect(self.save_capture)
        win.cancelled.connect(self.hide_capture)
        win.openListRequested.connect(self._open_list_from_capture)
        win.destroyed.connect(self._on_capture_destroyed)

        # Position on the monitor where the mouse cursor currently is, clamped to fit fully.
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        win.adjustSize()
        if screen is not None:
            geo = screen.availableGeometry()
            w, h = win.width(), win.height()
            x = geo.x() + (geo.width() - w) // 2
            y = geo.y() + int(geo.height() * 0.18)
            clamped = clamp_rect_to_screen(QRect(x, y, w, h), geo, margin=8)
            win.setGeometry(clamped)
        win.show()
        win.raise_()
        win.grab_keyboard_focus()
        win.input.setFocus()

    def _on_capture_destroyed(self, *_args) -> None:
        self.capture_window = None

    def _open_list_from_capture(self) -> None:
        self.hide_capture()
        self.show_list_window()

    def save_capture(self) -> None:
        win = self.capture_window
        if win is None:
            return
        text = win.input.toPlainText().strip()
        if not text:
            self.hide_capture()
            return
        try:
            parsed = parse_entry(text, now=datetime.now(), default_time=self.default_time)
            self.store.add_parsed(parsed)
        except Exception as exc:
            log_error(f"Save capture failed: {exc}\n{traceback.format_exc()}")
            QMessageBox.critical(win, APP_NAME, f"Could not save reminder.\n\n{exc}")
            return
        if self.config.keep_capture_open:
            win.input.clear()
            self._show_saved_toast(parsed)
            win.raise_()
            win.activateWindow()
            win.input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        else:
            self.hide_capture()
            self._show_saved_toast(parsed)
        QTimer.singleShot(150, lambda: self._check_due(catch_up=False))

    def hide_capture(self) -> None:
        win = self.capture_window
        self.capture_window = None
        if win is not None:
            try:
                win.close()
                win.deleteLater()
            except Exception:
                pass

    def _show_saved_toast(self, parsed: ParsedEntry) -> None:
        title_short = parsed.title if len(parsed.title) <= 52 else parsed.title[:49] + "…"
        if parsed.recurrence is not None:
            sub = f"{format_due_detail(parsed.due_at)}   ·   ↻ {parsed.recurrence.describe()}"
        elif parsed.due_at is not None:
            sub = format_due_detail(parsed.due_at)
        else:
            sub = "Saved to list · no due date"
        self._show_toast(f"Saved: {title_short}", sub)

    # --- 2. Due Reminder Notification Popup & Rescheduling ---

    def present_due_reminders(self, new_rows: list, now: Optional[datetime] = None) -> None:
        now_dt = now or datetime.now()
        new_by_id = {int(r["id"]): r for r in new_rows}
        # Only merge newly due rows with the IDs already open in the popup. Do not pull in
        # other overdue reminders the user already dismissed; catch_up=True already includes
        # every overdue row in new_rows.
        wanted_ids = set(self.displayed_due_ids) | set(new_by_id)
        overdue_by_id = {
            int(r["id"]): r
            for r in self.store.due_pending(now_dt)
            if int(r["id"]) in wanted_ids
        }
        for rid, row in new_by_id.items():
            overdue_by_id.setdefault(rid, row)
        self.displayed_due_ids = set(overdue_by_id)

        ordered_rows = [
            overdue_by_id[rid]
            for rid in sorted(self.displayed_due_ids, key=lambda i: (overdue_by_id[i]["due_at"], i))
        ]
        if not ordered_rows:
            self._destroy_due_window()
            return

        if self.due_window is not None:
            self._populate_due_window(ordered_rows, now=now_dt)
            self.due_window.show()
            self.due_window.raise_()
            return

        win = QWidget(None)
        self.due_window = win
        win.setWindowTitle("QuickRemind - Due")
        win.setWindowIcon(get_app_icon(True))
        win.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        win.setMinimumWidth(DUE_POPUP_MIN_WIDTH)
        win.setObjectName("pageRoot")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)

        self.due_root_layout = QVBoxLayout(win)
        self.due_root_layout.setContentsMargins(14, 10, 14, 10)
        self.due_root_layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.due_header_layout = header
        self.due_header_label = QLabel("Reminder due")
        self.due_header_label.setObjectName("dueTitle")
        header.addWidget(self.due_header_label)
        header.addStretch(1)
        open_list_btn = make_button("Open list", "rowAction", win)
        open_list_btn.setAccessibleName("Open reminder list")
        open_list_btn.clicked.connect(self.show_list_window)
        header.addWidget(open_list_btn)
        self.due_root_layout.addLayout(header)

        self.due_scroll = QScrollArea(win)
        self.due_scroll.setWidgetResizable(True)
        self.due_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.due_content = QWidget()
        self.due_content.setObjectName("transparentPane")
        self.due_cards_layout = QVBoxLayout(self.due_content)
        self.due_cards_layout.setContentsMargins(0, 0, 4, 0)
        self.due_cards_layout.setSpacing(6)
        self.due_cards_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.due_scroll.setWidget(self.due_content)
        self.due_root_layout.addWidget(self.due_scroll, 1)

        footer = QHBoxLayout()
        footer.setSpacing(6)
        self.due_footer_layout = footer
        footer_note = QLabel("Closing keeps reminders in your list.")
        footer_note.setObjectName("muted")
        footer.addWidget(footer_note)
        footer.addStretch(1)
        close_btn = make_button("Close", "rowAction", win)
        close_btn.setAccessibleName("Close due reminder popup")
        close_btn.clicked.connect(self._user_dismiss_due_popup)
        footer.addWidget(close_btn)
        self.due_root_layout.addLayout(footer)

        self._populate_due_window(ordered_rows, initial=True, now=now_dt)
        win.show()
        win.raise_()

    def _populate_due_window(
        self, rows: list, initial: bool = False, now: Optional[datetime] = None
    ) -> None:
        if self.due_window is None:
            return
        # Clear existing cards
        while self.due_cards_layout.count():
            item = self.due_cards_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        now = now or datetime.now()
        count = len(rows)
        self.due_header_label.setText("Reminder due" if count == 1 else f"{count} reminders due")

        for row in rows:
            card = self._build_due_card(row, now)
            self.due_cards_layout.addWidget(card)
            card.show()

        self.due_cards_layout.invalidate()
        self.due_cards_layout.activate()
        content_h = max(1, self.due_cards_layout.sizeHint().height())
        header_h = max(1, self.due_header_layout.sizeHint().height())
        footer_h = max(1, self.due_footer_layout.sizeHint().height())
        root_margins = self.due_root_layout.contentsMargins()
        root_spacing = self.due_root_layout.spacing()
        natural_h = (
            root_margins.top()
            + header_h
            + root_spacing
            + content_h
            + root_spacing
            + footer_h
            + root_margins.bottom()
        )

        if initial:
            content_w = self.due_content.minimumSizeHint().width()
            required_w = max(
                DUE_POPUP_MIN_WIDTH,
                content_w + root_margins.left() + root_margins.right(),
            )
            self.due_window.setMinimumWidth(required_w)
            w = required_w
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                max_h = max(
                    1,
                    min(
                        DUE_POPUP_MAX_HEIGHT,
                        geo.height() - 2 * DUE_POPUP_SCREEN_MARGIN,
                    ),
                )
                h = min(natural_h, max_h)
                x = geo.x() + geo.width() - w - DUE_POPUP_INITIAL_OFFSET_X
                y = geo.y() + DUE_POPUP_INITIAL_OFFSET_Y
                clamped = clamp_rect_to_screen(
                    QRect(x, y, w, h), geo, margin=DUE_POPUP_SCREEN_MARGIN
                )
                self.due_window.setGeometry(clamped)
            else:
                self.due_window.resize(w, min(natural_h, DUE_POPUP_MAX_HEIGHT))
            return

        # Rebuilds keep the current top-left position and width (including manual drags/resizes);
        # only the height follows the content, capped to the screen area below the current top.
        pos = self.due_window.pos()
        w = self.due_window.width()
        max_h = DUE_POPUP_MAX_HEIGHT
        screen_rect = screen_rect_for_point(pos)
        if screen_rect.isValid() and not screen_rect.isEmpty():
            bottom_limit = screen_rect.y() + screen_rect.height() - DUE_POPUP_SCREEN_MARGIN
            max_h = max(
                1,
                min(
                    DUE_POPUP_MAX_HEIGHT,
                    screen_rect.height() - 2 * DUE_POPUP_SCREEN_MARGIN,
                    bottom_limit - pos.y(),
                ),
            )
        h = min(natural_h, max_h)
        self.due_window.move(pos)
        self.due_window.resize(w, h)

    def _build_due_card(self, row, now: datetime) -> QWidget:
        rid = int(row["id"])
        due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
        rule = RecurrenceRule.from_json(row["recurrence"])
        is_overdue = due is not None and (now - due).total_seconds() >= 120

        card = QFrame()
        card.setObjectName("overdueCard" if is_overdue else "card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(3)

        title = QLabel(row["title"])
        title.setObjectName("cardTitleOverdue" if is_overdue else "cardTitle")
        title.setWordWrap(True)
        lay.addWidget(title)

        meta_parts: list[str] = [format_due_meta(due, now=now)]
        if rule is not None:
            meta_parts.append(f"↻ {rule.describe()}")
        meta = QLabel("   ·   ".join(meta_parts))
        meta.setObjectName("cardMetaOverdue" if is_overdue else "cardMeta")
        meta.setWordWrap(True)
        lay.addWidget(meta)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(6)

        done_btn = make_button("Done", "primary", card)
        done_btn.setAccessibleName(f"Done: {row['title']}")
        done_btn.clicked.connect(lambda _c=False, i=rid: self._handle_due_action(i, "done"))
        actions.addWidget(done_btn)

        tomorrow_btn = make_button("Tomorrow", "", card)
        tomorrow_btn.setAccessibleName(f"Tomorrow: {row['title']}")
        tomorrow_btn.clicked.connect(lambda _c=False, i=rid: self._handle_due_action(i, "tomorrow"))
        actions.addWidget(tomorrow_btn)

        next_week_btn = make_button("Next Week", "", card)
        next_week_btn.setAccessibleName(f"Next Week: {row['title']}")
        next_week_btn.clicked.connect(lambda _c=False, i=rid: self._handle_due_action(i, "next_week"))
        actions.addWidget(next_week_btn)

        snooze_btn = make_button("Snooze", "", card)
        snooze_btn.setAccessibleName(f"Snooze options: {row['title']}")
        snooze_btn.setToolTip("Snooze for a preset duration")
        snooze_menu = QMenu(snooze_btn)
        snooze_menu.setObjectName("dueSnoozeMenu")
        for label, preset in snooze_menu_presets(now):
            menu_action = snooze_menu.addAction(label)
            menu_action.setToolTip(f"Snooze for {label.lower()}")
            menu_action.triggered.connect(
                lambda _checked=False, i=rid, p=preset: self._handle_due_action(i, p)
            )
        snooze_btn.setMenu(snooze_menu)
        actions.addWidget(snooze_btn)

        choose_btn = make_button("Choose Date…", "", card)
        choose_btn.setAccessibleName(f"Choose Date: {row['title']}")
        choose_btn.clicked.connect(lambda _c=False, r=row: self._choose_date_from_due(r))
        actions.addWidget(choose_btn)

        actions.addStretch(1)
        lay.addLayout(actions)
        return card

    def _handle_due_action(self, reminder_id: int, action: str) -> None:
        if action == "done":
            row = self.store.get(reminder_id)
            rule = RecurrenceRule.from_json(row["recurrence"]) if row is not None else None
            next_due = self.store.complete(reminder_id)
            if next_due is not None and rule is not None:
                self._show_toast(
                    f"Next: {format_due_detail(next_due)}",
                    f"↻ {rule.describe()}",
                )
        else:
            new_due = self.store.reschedule_preset(reminder_id, action)
            if new_due is not None:
                self._show_toast("Rescheduled", format_due_detail(new_due))
        self.displayed_due_ids.discard(reminder_id)
        self._refresh_open_due_window()

    def _choose_date_from_due(self, row) -> None:
        rid = int(row["id"])
        parent = self.due_window if self.due_window is not None else None

        def _apply(new_dt: datetime) -> None:
            self.store.reschedule(rid, new_dt)
            self.displayed_due_ids.discard(rid)
            self._refresh_open_due_window()

        dialog = ChooseDateDialog(parent, row, _apply, default_time=self.default_time)
        dialog.exec()

    def _refresh_open_due_window(self) -> None:
        remaining = self.store.due_pending(datetime.now())
        remaining_map = {int(r["id"]): r for r in remaining}
        still_visible = [remaining_map[rid] for rid in list(self.displayed_due_ids) if rid in remaining_map]
        if still_visible and self.due_window is not None:
            self._populate_due_window(still_visible)
        else:
            self._destroy_due_window()

    def _user_dismiss_due_popup(self) -> None:
        """Close the notification popup without completing, deleting, or losing any reminder."""
        if self.displayed_due_ids:
            self.store.acknowledge_popup_closed(list(self.displayed_due_ids))
        self._destroy_due_window()

    def _destroy_due_window(self) -> None:
        self.displayed_due_ids.clear()
        win = self.due_window
        self.due_window = None
        if win is not None:
            try:
                win.close()
                win.deleteLater()
            except Exception:
                pass

    # --- 3. Unified Single-List Management Window ---

    def show_list_window(self) -> None:
        if self.list_window is None:
            self._build_list_window()
        self.refresh_list_window()
        win = self.list_window
        assert win is not None
        force_foreground_hwnd(int(win.winId()))
        win.show()
        win.raise_()
        win.activateWindow()
        if self.list_add_input is not None:
            self.list_add_input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def toggle_list_window(self) -> None:
        win = self.list_window
        if win is not None and win.isVisible() and not win.isMinimized():
            win.hide()
            return
        self.show_list_window()

    def _build_list_window(self) -> None:
        win = MainListWindow(
            lambda: self._shutting_down,
            on_geometry_changed=lambda rect: save_list_window_geometry(self.list_window_state_path, rect),
        )
        self.list_window = win
        win.setWindowTitle(APP_NAME)
        win.setWindowIcon(get_app_icon(False))
        win.setMinimumSize(LIST_WINDOW_MIN_WIDTH, LIST_WINDOW_MIN_HEIGHT)
        win.setGeometry(restore_list_window_geometry(self.list_window_state_path))
        win.setObjectName("pageRoot")

        central = QWidget(win)
        central.setObjectName("pageRoot")
        win.setCentralWidget(central)
        root_lay = QVBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # Top white panel: title, checkbox, and quick-add input
        top = QFrame(central)
        top.setObjectName("headerPanel")
        top_lay = QVBoxLayout(top)
        top_lay.setContentsMargins(20, 16, 20, 12)
        top_lay.setSpacing(12)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_row.addWidget(make_icon_label(22))
        app_title = QLabel("QuickRemind")
        app_title.setObjectName("appTitle")
        title_row.addWidget(app_title)

        self.list_count_label = QLabel("0 reminders")
        self.list_count_label.setObjectName("muted")
        title_row.addWidget(self.list_count_label)
        title_row.addStretch(1)

        self.show_completed_checkbox = QCheckBox("Show completed", top)
        self.show_completed_checkbox.setAccessibleName("Show completed reminders")
        self.show_completed_checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_completed_checkbox.toggled.connect(lambda _checked: self.refresh_list_window())
        title_row.addWidget(self.show_completed_checkbox)
        top_lay.addLayout(title_row)

        add_frame = QFrame(top)
        add_frame.setObjectName("addPanel")
        add_lay = QVBoxLayout(add_frame)
        add_lay.setContentsMargins(12, 12, 12, 12)
        add_lay.setSpacing(6)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.list_add_input = HighlightedLineEdit(
            placeholder="Add a reminder…  e.g., Call the dentist in two weeks",
            font_size=FONT_SIZE_BODY,
            default_time=self.default_time,
        )
        self.list_add_input.setAccessibleName("Add reminder input")
        add_row.addWidget(self.list_add_input, 1)
        self.list_add_btn = make_button("Add", "primary", add_frame)
        self.list_add_btn.setAccessibleName("Add reminder to list")
        self.list_add_btn.setMinimumHeight(38)
        self.list_add_btn.setMinimumWidth(70)
        self.list_add_btn.clicked.connect(self._add_from_list_window)
        add_row.addWidget(self.list_add_btn)
        add_lay.addLayout(add_row)

        self.list_preview_label = QLabel(LIST_IDLE_HINT)
        self.list_preview_label.setObjectName("hint")
        self.list_preview_label.setWordWrap(True)
        add_lay.addWidget(self.list_preview_label)
        top_lay.addWidget(add_frame)

        root_lay.addWidget(top)

        # Scrollable unified list area
        self.list_scroll = QScrollArea(central)
        self.list_scroll.setWidgetResizable(True)
        self.list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_content = QWidget()
        self.list_content.setObjectName("pageRoot")
        self.list_cards_layout = QVBoxLayout(self.list_content)
        self.list_cards_layout.setContentsMargins(24, 4, 24, 16)
        self.list_cards_layout.setSpacing(0)
        self.list_cards_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.list_scroll.setWidget(self.list_content)
        root_lay.addWidget(self.list_scroll, 1)

        self.list_add_input.submitted.connect(self._add_from_list_window)
        self.list_add_input.cancelled.connect(win.hide)
        self.list_add_input.openListRequested.connect(self.list_add_input.setFocus)
        self.list_add_input.textChanged.connect(self._update_list_add_preview)

        # Keyboard shortcut Ctrl+N to focus quick add
        shortcut = QShortcut(QKeySequence("Ctrl+N"), win)
        shortcut.activated.connect(lambda: self.list_add_input.setFocus() if self.list_add_input else None)

    def _update_list_add_preview(self) -> None:
        if self.list_add_input is None or self.list_preview_label is None:
            return
        text = self.list_add_input.toPlainText().strip()
        if not text:
            self.list_preview_label.setText(LIST_IDLE_HINT)
            self._set_preview_style(self.list_preview_label, "hint")
            return
        try:
            parsed = parse_entry(text, now=datetime.now(), default_time=self.default_time)
        except Exception as exc:
            self.list_preview_label.setText(str(exc))
            self.list_preview_label.setObjectName("previewError")
            self.list_preview_label.style().unpolish(self.list_preview_label)
            self.list_preview_label.style().polish(self.list_preview_label)
            return

        note_suffix = ("   ·   " + "   ·   ".join(parsed.notes)) if parsed.notes else ""
        if parsed.due_at is None and parsed.recurrence is None:
            self.list_preview_label.setText(f"No due date  ·  Will be saved as: “{parsed.title}”")
            self._set_preview_style(self.list_preview_label, "previewMuted")
        elif parsed.recurrence is not None:
            self.list_preview_label.setText(
                f"↻ {parsed.recurrence.describe()}   ·   Next: {format_due_detail(parsed.due_at)}"
                f"   ·   Will be saved as: “{parsed.title}”{note_suffix}"
            )
            self._set_preview_style(self.list_preview_label, "previewOk")
        else:
            self.list_preview_label.setText(
                f"Due {format_due_detail(parsed.due_at)}   ·   Will be saved as: “{parsed.title}”{note_suffix}"
            )
            self._set_preview_style(self.list_preview_label, "previewOk")

    @staticmethod
    def _set_preview_style(label: QLabel, object_name: str) -> None:
        label.setObjectName(object_name)
        label.style().unpolish(label)
        label.style().polish(label)

    def _focus_list_add_input(self) -> None:
        if self.list_add_input is None:
            return
        self.list_add_input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _ensure_list_add_focus(self) -> None:
        # Deferred safety net: refocus the add bar after queued store refreshes,
        # unless the user has deliberately moved focus somewhere else.
        if self.list_add_input is None or self.list_window is None:
            return
        if not self.list_window.isVisible() or not self.list_window.isActiveWindow():
            return
        focus = QApplication.focusWidget()
        if focus is None or focus is self.list_add_btn:
            self._focus_list_add_input()

    def _add_from_list_window(self) -> None:
        if self.list_add_input is None:
            return
        text = self.list_add_input.toPlainText().strip()
        if not text:
            self._focus_list_add_input()
            return
        parsed = parse_entry(text, now=datetime.now(), default_time=self.default_time)
        self.store.add_parsed(parsed)
        self.list_add_input.clear()
        self._update_list_add_preview()
        self.refresh_list_window()
        self._focus_list_add_input()
        QTimer.singleShot(0, self._ensure_list_add_focus)

    def _settle_list_scroll(self, scroll_pos: int) -> None:
        # Explicitly show rebuilt widgets and flush pending layout requests so the
        # scrollbar range is settled before restoring the previous scroll offset.
        for i in range(self.list_cards_layout.count()):
            item = self.list_cards_layout.itemAt(i)
            w = item.widget()
            if w is not None:
                w.show()
        self.list_cards_layout.activate()
        self.list_content.adjustSize()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        if self.list_scroll is not None:
            bar = self.list_scroll.verticalScrollBar()
            if bar is not None:
                bar.setValue(scroll_pos)

    def refresh_list_window(self) -> None:
        if self.list_window is None or self.list_add_input is None:
            return
        # Preserve vertical scroll position across the destructive card rebuild.
        scroll_pos = 0
        if self.list_scroll is not None:
            bar = self.list_scroll.verticalScrollBar()
            if bar is not None:
                scroll_pos = bar.value()
        # Keep the quick-add input intact; rebuild only the cards container
        while self.list_cards_layout.count():
            item = self.list_cards_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        now = datetime.now()
        pending = self.store.all_pending()
        buckets: dict[str, list] = {key: [] for key in LIST_BUCKETS}
        for row in pending:
            due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
            buckets[classify_due_bucket(due, now)].append(row)
        overdue_count = len(buckets["overdue"])
        if not pending:
            count_text = "0 reminders"
        elif overdue_count:
            count_text = f"{len(pending)} pending  ·  {overdue_count} overdue"
        else:
            count_text = f"{len(pending)} pending"
        self.list_count_label.setText(count_text)

        if not pending and not self.show_completed_checkbox.isChecked():
            empty = QWidget(self.list_content)
            el = QVBoxLayout(empty)
            el.setContentsMargins(20, 60, 20, 40)
            el.setSpacing(6)
            el.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            empty_title = QLabel("Nothing pending.")
            empty_title.setObjectName("sectionTitle")
            empty_title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            el.addWidget(empty_title)
            empty_hint = QLabel(f"Press {self.hotkey_label} to capture a reminder from any app.")
            empty_hint.setObjectName("muted")
            empty_hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            empty_hint.setWordWrap(True)
            el.addWidget(empty_hint)
            self.list_cards_layout.addWidget(empty)
            self._settle_list_scroll(0)
            return

        section_labels = {
            "overdue": "Overdue",
            "today": "Today",
            "tomorrow": "Tomorrow",
            "upcoming": "Upcoming",
            "no_date": "No date",
        }
        for key in LIST_BUCKETS:
            rows = buckets[key]
            if not rows:
                continue
            if self.list_cards_layout.count():
                self.list_cards_layout.addSpacing(8)
            header = QLabel(section_labels[key])
            header.setObjectName("listSectionHeader")
            header.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            header.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.list_cards_layout.addWidget(header)
            for row in rows:
                self.list_cards_layout.addWidget(
                    self._build_list_card(row, now=now, completed=False)
                )

        if self.show_completed_checkbox.isChecked():
            completed_rows = self.store.recent_completed(limit=25)
            if completed_rows:
                self.list_cards_layout.addSpacing(8)
                header_row = QWidget(self.list_content)
                header_row.setObjectName("transparentPane")
                header_lay = QHBoxLayout(header_row)
                header_lay.setContentsMargins(0, 0, 0, 0)
                header_lay.setSpacing(8)
                header = QLabel("Recently completed", header_row)
                header.setObjectName("muted")
                header_lay.addWidget(header)
                header_lay.addStretch(1)
                clear_btn = make_button("Clear completed", "rowAction", header_row)
                clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                clear_btn.setAccessibleName("Clear completed reminders")
                clear_btn.setToolTip("Permanently remove completed reminders")
                clear_btn.clicked.connect(lambda _checked=False: self._clear_completed_from_list())
                header_lay.addWidget(clear_btn)
                self.list_cards_layout.addWidget(header_row)
                for row in completed_rows:
                    self.list_cards_layout.addWidget(
                        self._build_list_card(row, now=now, completed=True)
                    )
        self._settle_list_scroll(scroll_pos)

    def _confirm_clear_completed(self) -> bool:
        box = QMessageBox(self.list_window)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("Clear completed reminders?")
        box.setInformativeText(
            "This permanently removes completed reminders from your list. Pending reminders are not affected."
        )
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def _clear_completed_from_list(self) -> None:
        if not self.store.recent_completed(limit=1):
            self.refresh_list_window()
            return
        if not self._confirm_clear_completed():
            return
        try:
            self.store.clear_completed()
        except Exception as exc:
            log_error(f"Clear completed failed: {exc}")
            return
        self.refresh_list_window()
        self._refresh_tray_state()

    def _build_list_card(self, row, now: datetime, completed: bool) -> QWidget:
        rid = int(row["id"])
        due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
        rule = RecurrenceRule.from_json(row["recurrence"])
        is_overdue = (not completed) and due is not None and due <= now

        card = ListCard(
            lambda: self._delete_from_list(row),
            on_navigate=lambda step, i=rid: self._navigate_list_card(i, step),
            on_toggle_done=lambda i=rid: self._toggle_list_card_done(i),
            on_edit=None if completed else (lambda i=rid: self._edit_list_card(i)),
        )
        card.setProperty("reminderId", rid)
        if completed:
            card.setObjectName("completedCard")
        elif is_overdue:
            card.setObjectName("overdueCard")
        else:
            card.setObjectName("card")
        card_lay = QHBoxLayout(card)
        card_lay.setContentsMargins(12, 10, 12, 10)
        card_lay.setSpacing(12)

        # Left text column
        text_col = QVBoxLayout()
        text_col.setSpacing(4)
        title = QLabel(row["title"])
        if completed:
            title.setObjectName("completedTitle")
        elif is_overdue:
            title.setObjectName("cardTitleOverdue")
        else:
            title.setObjectName("cardTitle")
        title.setWordWrap(True)
        title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        text_col.addWidget(title)

        meta_parts: list[str] = []
        meta_state = "cardMeta"
        if completed:
            if row["completed_at"]:
                comp_dt = datetime.fromisoformat(row["completed_at"])
                meta_parts.append(f"Completed {format_due_detail(comp_dt, now=now)}")
        else:
            meta_parts.append(format_due_meta(due, now=now))
            if rule is not None:
                meta_parts.append(f"↻ {rule.describe()}")
                meta_state = "cardMetaRecur"
        if meta_parts:
            if is_overdue:
                meta_state = "cardMetaOverdue"
            meta_lbl = QLabel("   ·   ".join(meta_parts))
            meta_lbl.setObjectName(meta_state)
            meta_lbl.setWordWrap(True)
            text_col.addWidget(meta_lbl)
        card_lay.addLayout(text_col, 1)

        # Right action buttons
        btn_col = QHBoxLayout()
        btn_col.setSpacing(6)
        btn_col.setAlignment(Qt.AlignmentFlag.AlignTop)

        reveal_buttons: list[QWidget] = []
        row_title = row["title"]
        if completed:
            undo_btn = make_button("Undo", "rowAction", card)
            undo_btn.setAccessibleName(f"Undo completed: {row_title}")
            undo_btn.clicked.connect(lambda _c=False, i=rid: self._uncomplete_from_list(i))
            btn_col.addWidget(undo_btn)
        else:
            done_btn = make_button(
                "Done", "primaryCompact" if is_overdue else "rowAction", card
            )
            done_btn.setAccessibleName(f"Done: {row_title}")
            done_btn.clicked.connect(lambda _c=False, i=rid: self._complete_from_list(i))
            btn_col.addWidget(done_btn)

            tomorrow_btn = make_button("Tomorrow", "rowAction", card)
            tomorrow_btn.setAccessibleName(f"Tomorrow: {row_title}")
            tomorrow_btn.clicked.connect(lambda _c=False, i=rid: self._reschedule_from_list(i, "tomorrow"))
            btn_col.addWidget(tomorrow_btn)

            date_btn = make_button("Date…", "rowAction", card)
            date_btn.setAccessibleName(f"Choose date: {row_title}")
            date_btn.clicked.connect(lambda _c=False, r=row: self._choose_date_from_list(r))
            btn_col.addWidget(date_btn)

            edit_btn = make_button("Edit", "rowAction", card)
            edit_btn.setAccessibleName(f"Edit: {row_title}")
            edit_btn.clicked.connect(lambda _c=False, r=row: self._edit_from_list(r))
            btn_col.addWidget(edit_btn)

            # Secondary actions show on hover or keyboard focus; Done and Delete stay visible.
            reveal_buttons = [tomorrow_btn, date_btn, edit_btn]

        delete_btn = make_button("Delete", "dangerCompact", card)
        delete_btn.setAccessibleName(f"Delete: {row_title}")
        delete_btn.clicked.connect(lambda _c=False, r=row: self._delete_from_list(r))
        btn_col.addWidget(delete_btn)
        if reveal_buttons:
            card.set_reveal_widgets(reveal_buttons)

        card_lay.addLayout(btn_col)
        return card

    def _visible_list_cards(self) -> list[ListCard]:
        if self.list_window is None or not self.list_window.isVisible():
            return []
        cards: list[ListCard] = []
        if self.list_cards_layout is None:
            return cards
        for i in range(self.list_cards_layout.count()):
            item = self.list_cards_layout.itemAt(i)
            widget = item.widget() if item is not None else None
            if isinstance(widget, ListCard) and widget.isVisible():
                cards.append(widget)
        return cards

    def _visible_list_card_index(self, reminder_id: int) -> int:
        for index, card in enumerate(self._visible_list_cards()):
            if card.property("reminderId") == reminder_id:
                return index
        return -1

    def _focus_list_card_at(self, index: int) -> None:
        cards = self._visible_list_cards()
        if not cards:
            return
        target = cards[max(0, min(int(index), len(cards) - 1))]
        target.setFocus(Qt.FocusReason.OtherFocusReason)
        if self.list_scroll is not None:
            self.list_scroll.ensureWidgetVisible(target, 0, 0)

    def _navigate_list_card(self, reminder_id: int, step: int) -> None:
        cards = self._visible_list_cards()
        if not cards:
            return
        index = next(
            (i for i, card in enumerate(cards) if card.property("reminderId") == reminder_id),
            -1,
        )
        if index < 0:
            return
        target = cards[max(0, min(index + int(step), len(cards) - 1))]
        target.setFocus(Qt.FocusReason.OtherFocusReason)
        if self.list_scroll is not None:
            self.list_scroll.ensureWidgetVisible(target, 0, 0)

    def _toggle_list_card_done(self, reminder_id: int) -> None:
        row = self.store.get(reminder_id)
        if row is None:
            return
        index = self._visible_list_card_index(reminder_id)
        if row["status"] == "completed":
            self._uncomplete_from_list(reminder_id)
        else:
            self._complete_from_list(reminder_id)
        cards = self._visible_list_cards()
        if cards:
            self._focus_list_card_at(min(max(index, 0), len(cards) - 1))

    def _edit_list_card(self, reminder_id: int) -> None:
        row = self.store.get(reminder_id)
        if row is None or row["status"] == "completed":
            return
        index = self._visible_list_card_index(reminder_id)
        self._edit_from_list(row)
        cards = self._visible_list_cards()
        if cards:
            self._focus_list_card_at(min(max(index, 0), len(cards) - 1))

    def _complete_from_list(self, reminder_id: int) -> None:
        row = self.store.get(reminder_id)
        rule = RecurrenceRule.from_json(row["recurrence"]) if row is not None else None
        next_due = self.store.complete(reminder_id)
        if next_due is not None and rule is not None:
            self._show_toast(
                f"Next: {format_due_detail(next_due)}",
                f"↻ {rule.describe()}",
            )
        if reminder_id in self.displayed_due_ids:
            self.displayed_due_ids.discard(reminder_id)
            self._refresh_open_due_window()
        self.refresh_list_window()

    def _uncomplete_from_list(self, reminder_id: int) -> None:
        self.store.uncomplete(reminder_id)
        self.refresh_list_window()

    def _reschedule_from_list(self, reminder_id: int, preset: str) -> None:
        new_due = self.store.reschedule_preset(reminder_id, preset)
        if new_due is not None:
            self._show_toast("Rescheduled", format_due_detail(new_due))
        if reminder_id in self.displayed_due_ids:
            self.displayed_due_ids.discard(reminder_id)
            self._refresh_open_due_window()
        self.refresh_list_window()

    def _choose_date_from_list(self, row) -> None:
        rid = int(row["id"])
        parent = self.list_window if self.list_window is not None else None

        def _apply(new_dt: datetime) -> None:
            self.store.reschedule(rid, new_dt)
            if rid in self.displayed_due_ids:
                self.displayed_due_ids.discard(rid)
                self._refresh_open_due_window()
            self.refresh_list_window()

        dialog = ChooseDateDialog(parent, row, _apply, default_time=self.default_time)
        dialog.exec()

    def _edit_from_list(self, row) -> None:
        rid = int(row["id"])
        parent = self.list_window if self.list_window is not None else None

        def _apply(title: str, due: Optional[datetime], rule: Optional[RecurrenceRule]) -> None:
            self.store.update_entry(rid, title, due, rule)
            if rid in self.displayed_due_ids:
                self.displayed_due_ids.discard(rid)
                self._refresh_open_due_window()
            self.refresh_list_window()

        dialog = EditEntryDialog(parent, row, _apply, default_time=self.default_time)
        dialog.exec()

    def _delete_from_list(self, row) -> None:
        rid = int(row["id"])
        stored = self.store.get(rid)
        if stored is None:
            return
        snapshot = dict(stored)
        self.store.delete(rid)
        if rid in self.displayed_due_ids:
            self.displayed_due_ids.discard(rid)
            self._refresh_open_due_window()
        self.refresh_list_window()
        token = object()
        toast = self._show_toast(
            f"Deleted “{snapshot['title']}”",
            f"Undo within {UNDO_TOAST_DURATION_MS // 1000} seconds",
            action_text="Undo",
            on_action=lambda: self._undo_delete(token),
            duration_ms=UNDO_TOAST_DURATION_MS,
        )
        if toast is not None:
            self._pending_undo = (token, snapshot)

    # --- Clean Shutdown ---

    def exit_app(self) -> None:
        box = QMessageBox()
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("Exit QuickRemind?")
        box.setInformativeText("Due reminders won't pop up until QuickRemind starts again.")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        self.shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def shutdown(self) -> None:
        self._shutting_down = True
        self._pending_undo = None
        try:
            self._poll_timer.stop()
        except Exception:
            pass
        if sys.platform == "win32":
            try:
                if self.win32_hwnd:
                    get_win32().user32.PostMessageW(self.win32_hwnd, WM_DESTROY, 0, 0)
                elif self.win32_thread_id:
                    get_win32().user32.PostThreadMessageW(self.win32_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        for obj in (self.capture_window, self.due_window, self.list_window, self.toast_window):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        if self.tray_icon is not None:
            try:
                self.tray_icon.hide()
            except Exception:
                pass
        try:
            self.store.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Single-instance helper & entry point
# ---------------------------------------------------------------------------

def _acquire_single_instance_or_signal(open_capture: bool = False) -> Optional[int]:
    """Ensure only one QuickRemind background process runs per user session.
    If already running, signal the existing instance to open its window and return None.
    """
    if sys.platform != "win32":
        return 1
    api = get_win32()
    mutex = api.kernel32.CreateMutexW(None, False, SINGLETON_MUTEX_NAME)
    last_err = ctypes.get_last_error()
    if not mutex:
        log_error(f"Could not create single-instance mutex (error {last_err}); continuing without it.")
        return 1
    if last_err == ERROR_ALREADY_EXISTS:
        existing_hwnd = api.user32.FindWindowW(MSG_WINDOW_CLASS, APP_NAME)
        if existing_hwnd:
            msg = WM_APP_SHOW_CAPTURE if open_capture else WM_APP_SHOW_LIST
            api.user32.PostMessageW(existing_hwnd, msg, 0, 0)
        api.kernel32.CloseHandle(mutex)
        return None
    return mutex


def startup_window_purpose(is_first_run: bool, want_list: bool, want_capture: bool) -> Optional[str]:
    """Pick the window to open on launch. Explicit flags win; otherwise open the list only on the very first run."""
    if want_capture:
        return "capture"
    if want_list or is_first_run:
        return "list"
    return None


def startup_failure_message(exc: BaseException) -> str:
    """User-facing message shown when QuickRemind cannot open its data or start."""
    if isinstance(exc, DatabaseCorruptionError):
        return (
            "QuickRemind could not open your reminders database because it is damaged, "
            "and no valid backup was found to restore.\n\n"
            f"{exc}\n\n"
            "Your existing files were left untouched. Details were written to:\n"
            f"{LOG_PATH}"
        )
    return (
        "QuickRemind could not start.\n\n"
        f"{exc}\n\n"
        f"Details were written to:\n{LOG_PATH}"
    )


def main() -> None:
    if sys.platform != "win32":
        print("QuickRemind requires Windows 10 or Windows 11.")
        return

    want_capture = "--capture" in sys.argv
    want_list = "--list" in sys.argv
    mutex_handle = _acquire_single_instance_or_signal(open_capture=want_capture)
    if mutex_handle is None:
        return

    APP_DIR.mkdir(parents=True, exist_ok=True)
    try:
        get_win32().shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(get_app_icon(False))
    app.setStyle("Fusion")
    app.setFont(app_font(FONT_SIZE_BODY))
    initial_theme = detect_system_theme()
    apply_theme_to_app(app, initial_theme)

    try:
        qr = QuickRemindApp(store=None, start_services=True)
    except Exception as exc:
        log_error(f"Startup failed: {exc}\n{traceback.format_exc()}")
        if mutex_handle and mutex_handle != 1 and sys.platform == "win32":
            try:
                get_win32().kernel32.CloseHandle(mutex_handle)
            except Exception:
                pass
        QMessageBox.critical(None, APP_NAME, startup_failure_message(exc))
        return
    qr.theme = initial_theme
    qr._theme_applied = True
    app._quickremind = qr  # type: ignore[attr-defined]  # keep a strong reference

    startup_target = startup_window_purpose(qr.is_first_run, want_list, want_capture)
    if startup_target == "capture":
        QTimer.singleShot(150, qr.show_capture)
    elif startup_target == "list":
        QTimer.singleShot(150, qr.show_list_window)

    try:
        code = app.exec()
    except Exception as exc:
        log_error(f"Fatal app error: {exc}\n{traceback.format_exc()}")
        raise
    finally:
        if mutex_handle and mutex_handle != 1 and sys.platform == "win32":
            try:
                get_win32().kernel32.CloseHandle(mutex_handle)
            except Exception:
                pass
    sys.exit(code)


if __name__ == "__main__":
    main()
