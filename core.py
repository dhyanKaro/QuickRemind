"""Core logic for QuickRemind: natural-language date/recurrence parsing and SQLite persistence."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Callable, Optional

try:
    from dateparser.search import search_dates
except Exception as exc:  # pragma: no cover
    search_dates = None
    DATEPARSER_IMPORT_ERROR: Optional[Exception] = exc
else:
    DATEPARSER_IMPORT_ERROR = None

APP_NAME = "QuickRemind"
DEFAULT_REMINDER_TIME = time(9, 0)
EVENING_SNOOZE_CUTOFF = time(18, 0)

APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME
DB_PATH = APP_DIR / "quickremind.sqlite3"
CONFIG_PATH = APP_DIR / "config.json"
LOG_PATH = APP_DIR / "quickremind.log"
HOTKEY_MODIFIER_NAMES = ("ctrl", "alt", "shift", "win")
DEFAULT_HOTKEY_MODIFIERS = ("ctrl", "alt")
DEFAULT_HOTKEY_KEY = "Space"
LOG_MAX_BYTES = 256 * 1024  # rotate the active log at ~256 KB (one .log.1 backup kept)
BACKUP_DIR_NAME = "backups"
KEEP_DAILY_BACKUPS = 7
EXPORT_FORMAT = "quickremind-reminders"
EXPORT_VERSION = 1

WEEKDAY_PREFIXES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90,
}

TIME_OF_DAY_MAP = {
    "morning": time(9, 0),
    "afternoon": time(14, 0),
    "evening": time(18, 0),
    "night": time(20, 0),
}

# --- Compiled Regexes ---

TIME_AMPM_RE = re.compile(
    r"\b(?:at\s+)?(?P<hour>\d{1,2})(?:[:.](?P<minute>[0-5]\d))?"
    r"(?:\s*(?P<ampm>a\.?m\.?|p\.?m\.?)|(?P<short>[ap]))"
    r"(?=\b|\s|$|[,.!?])",
    re.IGNORECASE,
)
TIME_24_RE = re.compile(
    r"\bat\s+(?P<hour>(?:[01]?\d|2[0-3]))[:.](?P<minute>[0-5]\d)\b",
    re.IGNORECASE,
)
TIME_BARE_AT_RE = re.compile(
    r"\bat\s+(?P<hour>1[0-2]|[1-9])(?::(?P<minute>[0-5]\d))?\b(?!\s*(?:a\.?m\.?|p\.?m\.?|\d|/|-\d))",
    re.IGNORECASE,
)
TIME_SPECIAL_RE = re.compile(
    r"\b(?:at\s+)?(?P<special>noon|midnight)\b",
    re.IGNORECASE,
)
TIME_OF_DAY_RE = re.compile(
    r"\b(?:in\s+the\s+|at\s+)?(?P<tod>morning|afternoon|evening)\b",
    re.IGNORECASE,
)
# A time-of-day word directly attached to a clock time, e.g. "evening at 8" or "at 8 in the evening".
TOD_BEFORE_TIME_RE = re.compile(
    r"\b(?:this\s+)?(?P<tod>morning|afternoon|evening|night)\s+$", re.IGNORECASE
)
TOD_AFTER_TIME_RE = re.compile(
    r"\s+in\s+the\s+(?P<tod>morning|afternoon|evening|night)\b", re.IGNORECASE
)

# Recurrence patterns
RECUR_SHORTHAND_RE = re.compile(
    r"\b(?P<kind>daily|weekly|monthly|yearly|annually)\b",
    re.IGNORECASE,
)
RECUR_WEEKDAY_RE = re.compile(
    r"\bevery\s+(?:(?P<other>other)\s+)?"
    r"(?P<weekday>mon(?:day)?s?|tue(?:sday)?s?|wed(?:nesday)?s?|"
    r"thu(?:rsday)?s?|fri(?:day)?s?|sat(?:urday)?s?|sun(?:day)?s?)\b",
    re.IGNORECASE,
)
RECUR_WEEKDAYS_SET_RE = re.compile(
    r"\b(?:every\s+weekday|on\s+weekdays|weekdays)\b",
    re.IGNORECASE,
)
RECUR_INTERVAL_RE = re.compile(
    r"\bevery\s+(?:(?P<other>other)\s+|(?P<num>\d+|[a-z]+(?:[- ]+[a-z]+)?)\s+)?"
    r"(?P<unit>days?|weeks?|months?|years?)"
    r"(?:\s+on\s+the\s+(?P<dom>\d{1,2})(?:st|nd|rd|th)?)?\b",
    re.IGNORECASE,
)
RECUR_MONTH_DAY_RE = re.compile(
    r"\bevery\s+(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?\b",
    re.IGNORECASE,
)
RECUR_DOM_ONLY_RE = re.compile(
    r"\bevery\s+(?P<dom>\d{1,2})(?:st|nd|rd|th)(?:\s+of\s+the\s+month)?\b",
    re.IGNORECASE,
)
RECUR_TOD_DAILY_RE = re.compile(
    r"\bevery\s+(?P<tod>morning|afternoon|evening|night)\b",
    re.IGNORECASE,
)

# Relative and calendar date patterns
RELATIVE_RE = re.compile(
    r"\b(?:in|after)\s+(?P<num>\d+|[a-z]+(?:[- ]+[a-z]+)?)\s*"
    r"(?P<unit>seconds?|minutes?|mins?|hours?|hrs?|h|days?|weeks?|months?|years?)\b",
    re.IGNORECASE,
)
RELATIVE_HALF_HOUR_RE = re.compile(
    r"\b(?:in|after)\s+(?:half\s+an\s+hour|an?\s+half\s+hour)\b",
    re.IGNORECASE,
)
# "in an hour and a half" / "after two hours and a half" / "an hour and a half from now".
# At least one anchor (in/after prefix or "from now" suffix) is required so ordinary
# sentences like "The film ran an hour and a half" are never treated as reminders.
RELATIVE_AND_HALF_RE = re.compile(
    r"\b(?:(?P<pre>in|after)\s+)?(?P<num>\d+|[a-z]+)\s*"
    r"(?P<unit>hours?|hrs?|h)\s+and\s+a\s+half(?:\s+(?P<suf>from\s+now))?\b",
    re.IGNORECASE,
)
# "2 hours from now" / "in 3 days from now" (same unit semantics as "in"/"after").
RELATIVE_FROM_NOW_RE = re.compile(
    r"\b(?:(?:in|after)\s+)?(?P<num>\d+|[a-z]+(?:[- ]+[a-z]+)?)\s*"
    r"(?P<unit>seconds?|minutes?|mins?|hours?|hrs?|h|days?|weeks?|months?|years?)"
    r"\s+from\s+now\b",
    re.IGNORECASE,
)
MONTH_NAME_PAT = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)"
)
MONTH_DAY_RE = re.compile(
    rf"\b(?:on\s+)?(?P<month>{MONTH_NAME_PAT})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?"
    r"(?:,?\s+(?P<year>\d{4}))?\b",
    re.IGNORECASE,
)
DAY_MONTH_RE = re.compile(
    rf"\b(?:on\s+)?(?:the\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<month>{MONTH_NAME_PAT})\.?"
    r"(?:,?\s+(?P<year>\d{4}))?\b",
    re.IGNORECASE,
)
ISO_DATE_RE = re.compile(
    r"\b(?:on\s+)?(?P<year>\d{4})-(?P<month>0?[1-9]|1[0-2])-(?P<day>0?[1-9]|[12]\d|3[01])\b",
    re.IGNORECASE,
)
_SLASH_DATE_NUM_PAT = r"(?:0?[1-9]|[12]\d|3[01])"
SLASH_DATE_RE = re.compile(
    rf"\b(?:on\s+)?(?P<first>{_SLASH_DATE_NUM_PAT})/(?P<second>{_SLASH_DATE_NUM_PAT})"
    r"(?:/(?P<year>\d{2}|\d{4}))?\b",
    re.IGNORECASE,
)
# "on the 15th" / "on the 1st" (a specific day of an upcoming month). "on" is required
# so bare ordinals in prose ("ranked 15th") are never turned into dates.
DAY_OF_MONTH_RE = re.compile(
    r"\bon\s+(?:the\s+)?(?P<day>\d{1,2})(?:st|nd|rd|th)\b",
    re.IGNORECASE,
)
# "end of month" / "the end of the month" (last day of the current or next month).
END_OF_MONTH_RE = re.compile(
    r"\b(?:the\s+)?end\s+of\s+(?:the\s+)?month\b",
    re.IGNORECASE,
)
WEEKDAY_RE = re.compile(
    r"\b(?:on\s+)?(?:(?P<mod>next|this)\s+)?(?P<weekday>mon(?:day)?|tue(?:sday)?|"
    r"wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b",
    re.IGNORECASE,
)


def log_error(
    message: str,
    log_path: Optional[Path] = None,
    max_bytes: Optional[int] = None,
) -> None:
    """Append an error line, rotating the active log once it reaches ~256 KB.

    Rotation renames the active file to ``<name>.1`` (replacing any previous
    backup) before appending. All errors are swallowed so logging never breaks
    the app, and only the active log path and its ``.1`` sibling are touched.
    """
    target = Path(log_path) if log_path is not None else LOG_PATH
    limit = LOG_MAX_BYTES if max_bytes is None else int(max_bytes)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if limit > 0 and target.exists() and target.stat().st_size >= limit:
                target.replace(target.with_name(target.name + ".1"))
        except Exception:
            pass
        with target.open("a", encoding="utf-8") as handle:
            handle.write(f"\n[{datetime.now().isoformat(timespec='seconds')}] {message}\n")
    except Exception:
        pass


@dataclass(frozen=True)
class AppConfig:
    """Validated user configuration loaded from optional ``%LOCALAPPDATA%\\QuickRemind\\config.json``."""

    hotkey_modifiers: tuple[str, ...] = DEFAULT_HOTKEY_MODIFIERS
    hotkey_key: str = DEFAULT_HOTKEY_KEY
    default_time: time = DEFAULT_REMINDER_TIME
    keep_capture_open: bool = False


def normalize_hotkey_key(value: Any) -> Optional[str]:
    """Normalize a config key name (Space, F1-F24, A-Z, 0-9) or return None if invalid."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    low = raw.lower()
    if low == "space":
        return "Space"
    if re.fullmatch(r"f(?:[1-9]|1\d|2[0-4])", low):
        return low.upper()
    if len(raw) == 1 and raw.isascii() and raw.isalpha():
        return raw.upper()
    if len(raw) == 1 and raw.isascii() and raw.isdigit():
        return raw
    return None


def normalize_hotkey_modifiers(value: Any) -> Optional[tuple[str, ...]]:
    """Validate a hotkey modifier list (subset of ctrl/alt/shift/win) or return None."""
    if not isinstance(value, list):
        return None
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str):
            return None
        name = item.strip().lower()
        if name not in HOTKEY_MODIFIER_NAMES:
            return None
        if name not in normalized:
            normalized.append(name)
    return tuple(normalized)


def load_config(path: Optional[Path] = None) -> AppConfig:
    """Load optional config.json with validation and safe Ctrl+Alt+Space / 09:00 fallbacks.

    A missing file returns defaults silently. Invalid JSON, bad field values, or read
    errors fall back to the defaults for the affected fields and append a warning to
    the error log; loading never raises.
    """
    target = Path(path) if path is not None else CONFIG_PATH
    try:
        if not target.exists():
            return AppConfig()
        raw_text = target.read_text(encoding="utf-8")
    except Exception as exc:
        log_error(f"Could not read config {target}: {exc}; using defaults.")
        return AppConfig()
    try:
        data = json.loads(raw_text)
    except Exception as exc:
        log_error(f"Invalid JSON in config {target}: {exc}; using defaults.")
        return AppConfig()
    if not isinstance(data, dict):
        log_error(f"Config {target} must be a JSON object; using defaults.")
        return AppConfig()

    modifiers: tuple[str, ...] = DEFAULT_HOTKEY_MODIFIERS
    key_name: str = DEFAULT_HOTKEY_KEY
    if "hotkey" in data:
        hk = data.get("hotkey")
        valid = isinstance(hk, dict)
        parsed_mods = normalize_hotkey_modifiers(hk.get("modifiers")) if valid else None
        parsed_key = normalize_hotkey_key(hk.get("key")) if valid else None
        if not valid or parsed_mods is None or parsed_key is None:
            log_error(
                "Invalid hotkey in config (need modifiers from ctrl/alt/shift/win and key "
                "Space/F1-F24/A-Z/0-9); falling back to Ctrl+Alt+Space."
            )
        else:
            modifiers = parsed_mods
            key_name = parsed_key

    default_time_val: time = DEFAULT_REMINDER_TIME
    if "default_time" in data:
        raw_time = data.get("default_time")
        parsed_time: Optional[time] = None
        if isinstance(raw_time, str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", raw_time.strip()):
            hour_s, minute_s = raw_time.strip().split(":")
            parsed_time = time(int(hour_s), int(minute_s))
        if parsed_time is None:
            log_error(
                "Invalid default_time in config (expected 24-hour HH:MM); falling back to 09:00."
            )
        else:
            default_time_val = parsed_time

    keep_open = False
    if "keep_capture_open" in data:
        raw_keep = data.get("keep_capture_open")
        if isinstance(raw_keep, bool):
            keep_open = raw_keep
        else:
            log_error(
                "Invalid keep_capture_open in config (expected true or false); falling back to false."
            )

    return AppConfig(
        hotkey_modifiers=modifiers,
        hotkey_key=key_name,
        default_time=default_time_val,
        keep_capture_open=keep_open,
    )


def add_elapsed_local(dt: datetime, delta: timedelta, tz: Optional[tzinfo] = None) -> datetime:
    """Add an absolute elapsed duration to a local datetime, accounting for DST.

    Naive ``dt`` is interpreted as wall-clock time in ``tz`` (or the system local
    timezone when ``tz`` is None). ``delta`` is applied to the absolute instant so
    e.g. "in 2 hours" stays two real hours across a DST transition, and the result
    is returned as naive local wall-clock time.
    """
    if tz is not None:
        aware = dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)
        elapsed = aware.astimezone(timezone.utc) + delta
        return elapsed.astimezone(tz).replace(tzinfo=None)
    aware = dt.astimezone()
    elapsed = aware.astimezone(timezone.utc) + delta
    return elapsed.astimezone().replace(tzinfo=None)


def format_clock_time(t: time) -> str:
    hour12 = t.hour % 12 or 12
    ampm = "AM" if t.hour < 12 else "PM"
    return f"{hour12}:{t.minute:02d} {ampm}"


def format_due_datetime(due: Optional[datetime], now: Optional[datetime] = None) -> str:
    if due is None:
        return "No date"
    now = now or datetime.now()
    clock = format_clock_time(due.time())
    delta_days = (due.date() - now.date()).days
    if delta_days == 0:
        return f"Today at {clock}"
    if delta_days == 1:
        return f"Tomorrow at {clock}"
    if delta_days == -1:
        return f"Yesterday at {clock}"
    if due.year == now.year:
        return f"{due.strftime('%a, %b')} {due.day} at {clock}"
    return f"{due.strftime('%a, %b')} {due.day}, {due.year} at {clock}"


LIST_BUCKETS = ("overdue", "today", "tomorrow", "upcoming", "no_date")


def classify_due_bucket(due_at: Optional[datetime], now: Optional[datetime] = None) -> str:
    """Classify a due datetime into the list's section buckets.

    Overdue wins for anything due at or before ``now`` (including earlier times
    today). Future dated entries are Today (same calendar day), Tomorrow (next
    calendar day), or Upcoming (later). Undated entries are No date.
    """
    if due_at is None:
        return "no_date"
    now = now or datetime.now()
    if due_at <= now:
        return "overdue"
    day_offset = (due_at.date() - now.date()).days
    if day_offset == 0:
        return "today"
    if day_offset == 1:
        return "tomorrow"
    return "upcoming"


def snooze_menu_presets(now: Optional[datetime] = None) -> tuple[tuple[str, str], ...]:
    """Return ``(label, preset)`` pairs for the due popup Snooze menu.

    Before 6:00 PM the third option is This Evening (today 6:00 PM). From
    6:00 PM onward, when this evening has passed or arrived, it becomes
    Tomorrow Morning (tomorrow 9:00 AM). Next Week is always offered last.
    """
    current = now or datetime.now()
    options = [("10 Minutes", "snooze_10m"), ("1 Hour", "snooze_1h")]
    if current.time() < EVENING_SNOOZE_CUTOFF:
        options.append(("This Evening", "this_evening"))
    else:
        options.append(("Tomorrow Morning", "tomorrow_morning"))
    options.append(("Next Week", "next_week"))
    return tuple(options)


def parse_number(value: str) -> Optional[int]:
    cleaned = value.lower().strip().replace("-", " ")
    if cleaned.isdigit():
        return int(cleaned)
    if cleaned in NUMBER_WORDS:
        return NUMBER_WORDS[cleaned]
    if " " in cleaned:
        parts = [p for p in cleaned.split() if p != "and"]
        if not parts:
            return None
        total = 0
        for part in parts:
            if part in NUMBER_WORDS:
                total += NUMBER_WORDS[part]
            else:
                return None
        return total or None
    return None


def last_day_of_month(year: int, month: int) -> int:
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    return (next_month - timedelta(days=1)).day


def add_months(day: date, months: int, preferred_day: Optional[int] = None) -> date:
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    target_day = preferred_day if preferred_day is not None else day.day
    return date(year, month, min(target_day, last_day_of_month(year, month)))


def safe_date(year: int, month: int, day: int) -> Optional[date]:
    try:
        return date(year, month, day)
    except ValueError:
        return None


# --- Windows short-date day/month order (for slash dates) ---

SHORT_DATE_ORDER_MDY = "MDY"
SHORT_DATE_ORDER_DMY = "DMY"
_SHORT_DATE_ORDER_CACHE: Optional[str] = None


def infer_short_date_order(short_date_pattern: str) -> Optional[str]:
    """Infer day/month order from a Windows short-date pattern such as ``M/d/yyyy``."""
    if not isinstance(short_date_pattern, str):
        return None
    # Quoted sections are literals (e.g. ``'day' d/M/yyyy``) and must be ignored.
    pattern = re.sub(r"'[^']*'", "", short_date_pattern)
    for token in re.findall(r"[dMy]+", pattern, flags=re.IGNORECASE):
        first = token[0].lower()
        if first == "d":
            return SHORT_DATE_ORDER_DMY
        if first == "m":
            return SHORT_DATE_ORDER_MDY
    return None


def _read_windows_short_date_pattern() -> str:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International") as key:
        value, _ = winreg.QueryValueEx(key, "sShortDate")
    return str(value)


def _detect_windows_short_date_order() -> str:
    """Read the current Windows short-date order from the registry, defaulting to MDY."""
    try:
        order = infer_short_date_order(_read_windows_short_date_pattern())
        if order:
            return order
    except Exception:
        pass
    return SHORT_DATE_ORDER_MDY


def get_short_date_order() -> str:
    """Return the cached Windows short-date day/month order ("MDY" or "DMY")."""
    global _SHORT_DATE_ORDER_CACHE
    if _SHORT_DATE_ORDER_CACHE is None:
        _SHORT_DATE_ORDER_CACHE = _detect_windows_short_date_order()
    return _SHORT_DATE_ORDER_CACHE


def reset_short_date_order_cache() -> None:
    """Clear the cached locale order (used by tests and after locale changes)."""
    global _SHORT_DATE_ORDER_CACHE
    _SHORT_DATE_ORDER_CACHE = None


def _resolve_date_order(date_order: Optional[str] = None) -> str:
    if isinstance(date_order, str):
        normalized = date_order.strip().upper()
        if normalized in (SHORT_DATE_ORDER_MDY, SHORT_DATE_ORDER_DMY):
            return normalized
    return get_short_date_order()


def _resolve_slash_date(
    first: int,
    second: int,
    year_raw: Optional[str],
    prefer_order: str,
    now: datetime,
    eff_time: time,
) -> tuple[Optional[date], Optional[str], bool]:
    """Resolve a numeric slash date with locale preference and unambiguous inference.

    Returns ``(resolved_date, order_used, ambiguous)``. When both numbers are <= 12
    the locale's day/month order wins and the result is flagged ambiguous. Values
    above 12 pin the order regardless of locale. Impossible dates return ``None``.
    """
    if 1 <= first <= 12 and 1 <= second <= 12:
        order = prefer_order
        ambiguous = True
    elif 1 <= second <= 12 and 1 <= first <= 31:
        order = SHORT_DATE_ORDER_DMY
        ambiguous = False
    elif 1 <= first <= 12 and 1 <= second <= 31:
        order = SHORT_DATE_ORDER_MDY
        ambiguous = False
    else:
        return None, None, False
    month = second if order == SHORT_DATE_ORDER_DMY else first
    day = first if order == SHORT_DATE_ORDER_DMY else second
    if year_raw:
        year_num = int(year_raw)
        if year_num < 100:
            year_num += 2000
        return safe_date(year_num, month, day), order, ambiguous
    d_opt = safe_date(now.year, month, day)
    if d_opt is None or datetime.combine(d_opt, eff_time) <= now:
        d_opt = safe_date(now.year + 1, month, day)
    return d_opt, order, ambiguous


# --- Recurrence Engine ---

@dataclass(frozen=True)
class RecurrenceRule:
    freq: str  # "daily", "weekly", "weekdays", "monthly", "yearly"
    interval: int = 1
    weekday: Optional[int] = None  # 0=Mon .. 6=Sun
    day_of_month: Optional[int] = None  # 1..31
    month: Optional[int] = None  # 1..12
    time_str: str = "09:00"  # HH:MM

    @property
    def anchor_time(self) -> time:
        parts = self.time_str.split(":")
        return time(int(parts[0]), int(parts[1]))

    def to_json(self) -> str:
        payload: dict[str, Any] = {
            "freq": self.freq,
            "interval": self.interval,
            "time": self.time_str,
        }
        if self.weekday is not None:
            payload["weekday"] = self.weekday
        if self.day_of_month is not None:
            payload["day_of_month"] = self.day_of_month
        if self.month is not None:
            payload["month"] = self.month
        return json.dumps(payload, separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: Optional[str]) -> Optional["RecurrenceRule"]:
        if not raw:
            return None
        data = json.loads(raw)
        return cls(
            freq=str(data["freq"]),
            interval=max(1, int(data.get("interval", 1))),
            weekday=int(data["weekday"]) if data.get("weekday") is not None else None,
            day_of_month=int(data["day_of_month"]) if data.get("day_of_month") is not None else None,
            month=int(data["month"]) if data.get("month") is not None else None,
            time_str=str(data.get("time", "09:00")),
        )

    def describe(self) -> str:
        clock = format_clock_time(self.anchor_time)
        if self.freq == "daily":
            base = "Every day" if self.interval == 1 else f"Every {self.interval} days"
        elif self.freq == "weekdays":
            base = "Every weekday"
        elif self.freq == "weekly":
            if self.weekday is not None:
                wname = WEEKDAY_NAMES[self.weekday]
                base = f"Every {wname}" if self.interval == 1 else f"Every {self.interval} weeks on {wname}"
            else:
                base = "Every week" if self.interval == 1 else f"Every {self.interval} weeks"
        elif self.freq == "monthly":
            base = "Every month" if self.interval == 1 else f"Every {self.interval} months"
        elif self.freq == "yearly":
            base = "Every year" if self.interval == 1 else f"Every {self.interval} years"
        else:
            base = "Recurring"
        return f"{base} at {clock}"

    def first_occurrence(self, now: datetime, explicit_date: Optional[date] = None) -> datetime:
        t = self.anchor_time
        if explicit_date is not None:
            candidate = datetime.combine(explicit_date, t)
            if candidate > now:
                return candidate
        if self.freq == "daily":
            candidate = datetime.combine(now.date(), t)
            if candidate <= now:
                candidate += timedelta(days=1)
            return candidate
        if self.freq == "weekdays":
            d = now.date()
            while True:
                if d.weekday() < 5:
                    candidate = datetime.combine(d, t)
                    if candidate > now:
                        return candidate
                d += timedelta(days=1)
        if self.freq == "weekly":
            target_wd = self.weekday if self.weekday is not None else now.weekday()
            delta = (target_wd - now.weekday()) % 7
            candidate = datetime.combine(now.date() + timedelta(days=delta), t)
            if candidate <= now:
                candidate += timedelta(days=7)
            return candidate
        if self.freq == "monthly":
            dom = self.day_of_month or now.day
            clamped = min(dom, last_day_of_month(now.year, now.month))
            candidate = datetime.combine(date(now.year, now.month, clamped), t)
            if candidate <= now:
                next_m = add_months(date(now.year, now.month, 1), 1, preferred_day=dom)
                candidate = datetime.combine(next_m, t)
            return candidate
        if self.freq == "yearly":
            m = self.month or now.month
            dom = self.day_of_month or now.day
            clamped = min(dom, last_day_of_month(now.year, m))
            candidate = datetime.combine(date(now.year, m, clamped), t)
            if candidate <= now:
                next_y = now.year + 1
                clamped_next = min(dom, last_day_of_month(next_y, m))
                candidate = datetime.combine(date(next_y, m, clamped_next), t)
            return candidate
        return datetime.combine(now.date() + timedelta(days=1), t)

    def next_occurrence(self, current_due: Optional[datetime], now: datetime) -> datetime:
        """Advance to the next future occurrence without losing the underlying schedule."""
        t = self.anchor_time
        base_date = current_due.date() if current_due else now.date()

        if self.freq == "daily":
            d = base_date + timedelta(days=self.interval)
            candidate = datetime.combine(d, t)
            while candidate <= now:
                d += timedelta(days=self.interval)
                candidate = datetime.combine(d, t)
            return candidate

        if self.freq == "weekdays":
            d = max(base_date, now.date()) + timedelta(days=1)
            while True:
                if d.weekday() < 5:
                    candidate = datetime.combine(d, t)
                    if candidate > now:
                        return candidate
                d += timedelta(days=1)

        if self.freq == "weekly":
            if self.weekday is not None:
                # Anchor strictly to the configured weekday.
                # If current_due was rescheduled off-schedule (e.g. Monday moved to Wednesday)
                # and completed on Wednesday, schedule the upcoming Monday strictly after now.
                ref_date = max(base_date, now.date())
                delta = (self.weekday - ref_date.weekday()) % 7
                if delta == 0:
                    delta = 7 * self.interval
                elif self.interval > 1:
                    delta += 7 * (self.interval - 1)
                candidate = datetime.combine(ref_date + timedelta(days=delta), t)
                while candidate <= now:
                    candidate += timedelta(days=7 * self.interval)
                return candidate
            else:
                d = base_date + timedelta(weeks=self.interval)
                candidate = datetime.combine(d, t)
                while candidate <= now:
                    d += timedelta(weeks=self.interval)
                    candidate = datetime.combine(d, t)
                return candidate

        if self.freq == "monthly":
            dom = self.day_of_month or base_date.day
            d = add_months(date(base_date.year, base_date.month, 1), self.interval, preferred_day=dom)
            candidate = datetime.combine(d, t)
            while candidate <= now:
                d = add_months(date(d.year, d.month, 1), self.interval, preferred_day=dom)
                candidate = datetime.combine(d, t)
            return candidate

        if self.freq == "yearly":
            m = self.month or base_date.month
            dom = self.day_of_month or base_date.day
            year = base_date.year + self.interval
            candidate = datetime.combine(date(year, m, min(dom, last_day_of_month(year, m))), t)
            while candidate <= now:
                year += self.interval
                candidate = datetime.combine(date(year, m, min(dom, last_day_of_month(year, m))), t)
            return candidate

        return datetime.combine(now.date() + timedelta(days=1), t)


# --- Natural-Language Entry Parser ---

@dataclass(frozen=True)
class ParsedEntry:
    title: str
    due_at: Optional[datetime]
    recurrence: Optional[RecurrenceRule] = None
    matched_spans: tuple[tuple[int, int], ...] = ()
    notes: tuple[str, ...] = ()

    def preview_text(self, now: Optional[datetime] = None) -> str:
        if self.due_at is None and self.recurrence is None:
            return f"{self.title}   ·   No due date (will be saved to list)"
        due_label = format_due_datetime(self.due_at, now=now)
        if self.recurrence is not None:
            text = f"{self.title}   ·   {due_label}   (↻ {self.recurrence.describe()})"
        else:
            text = f"{self.title}   ·   {due_label}"
        if self.notes:
            text += "   ·   " + "   ·   ".join(self.notes)
        return text


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for s, e in sorted(spans):
        if e <= s:
            continue
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def _mask_span(spans: list[tuple[int, int]], start: int, end: int) -> None:
    spans.append((start, end))


def _overlaps(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(not (end <= s or start >= e) for s, e in spans)


def _strip_spans_and_clean(original: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return re.sub(r"\s+", " ", original).strip()
    merged: list[list[int]] = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])

    pieces: list[str] = []
    cursor = 0
    for s, e in merged:
        # Also consume an immediate preceding preposition like "on ", "at ", "by ", "starting "
        prefix_slice = original[cursor:s]
        prep_match = re.search(r"(?:^|\s)(?:on|at|by|starting)\s+$", prefix_slice, re.IGNORECASE)
        if prep_match:
            trim_start = cursor + prep_match.start()
            pieces.append(original[cursor:trim_start])
            pieces.append(" ")
        else:
            pieces.append(prefix_slice)
            pieces.append(" ")
        cursor = e

    # If the final matched date/time span went right up to trailing punctuation (e.g. "in 10 days."),
    # drop that sentence-ending period so "Call John in 10 days." becomes "Call John".
    tail = original[cursor:]
    if re.fullmatch(r"\s*[.,;]+", tail):
        tail = ""
    pieces.append(tail)
    title = "".join(pieces)
    title = re.sub(r"\b(?:on|at|in|after|by)\s*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"^[\s,.;:\-\u2013\u2014]+|[\s,;:\-\u2013\u2014]+$", "", title)
    title = re.sub(r"\s+([,.!?])", r"\1", title)
    title = re.sub(r"\s+", " ", title).strip()
    return title


def _qualified_clock_span(
    text: str, match: "re.Match[str]", spans: list[tuple[int, int]]
) -> tuple[int, int, Optional[str]]:
    """Extend a clock-time match to cover an adjacent time-of-day word.

    Returns (start, end, tod) where ``tod`` is the qualifying word if one directly
    precedes ("evening at 8") or follows ("at 8 in the evening") the clock time.
    """
    start, end = match.span()
    tod: Optional[str] = None
    before = TOD_BEFORE_TIME_RE.search(text[:start])
    if before:
        # Include a leading "this " so "this evening at 7" strips cleanly.
        start = before.start()
        tod = before.group("tod").lower()
    after = TOD_AFTER_TIME_RE.match(text, end)
    if after:
        end = after.end()
        tod = after.group("tod").lower()
    if tod is None or _overlaps(spans, start, end):
        return match.start(), match.end(), None
    return start, end, tod


def _apply_time_of_day(hour: int, tod: str) -> int:
    """Resolve a bare 12-hour clock value using morning/afternoon/evening/night."""
    tod = tod.lower()
    if tod == "morning":
        return 0 if hour == 12 else hour
    if 1 <= hour <= 11:
        return hour + 12
    return hour


def _extract_time(
    text: str, spans: list[tuple[int, int]]
) -> tuple[Optional[time], bool]:
    """Extract explicit clock time or time-of-day word.
    Returns (parsed_time, is_exact_clock_time).
    """
    match = TIME_SPECIAL_RE.search(text)
    if match and not _overlaps(spans, *match.span()):
        _mask_span(spans, *match.span())
        word = match.group("special").lower()
        return (time(12, 0) if word == "noon" else time(0, 0)), True

    match = TIME_AMPM_RE.search(text)
    if match and not _overlaps(spans, *match.span()):
        hour = int(match.group("hour"))
        minute = int(match.group("minute") or 0)
        ampm = (match.group("ampm") or match.group("short")).lower().replace(".", "")
        if ampm == "a":
            ampm = "am"
        elif ampm == "p":
            ampm = "pm"
        if 1 <= hour <= 12:
            if ampm == "pm" and hour != 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
            # "evening at 8pm": the clock is already exact; just consume the qualifier too.
            start, end, _ = _qualified_clock_span(text, match, spans)
            _mask_span(spans, start, end)
            return time(hour, minute), True

    match = TIME_24_RE.search(text)
    if match and not _overlaps(spans, *match.span()):
        _mask_span(spans, *match.span())
        return time(int(match.group("hour")), int(match.group("minute"))), True

    match = TIME_BARE_AT_RE.search(text)
    if match and not _overlaps(spans, *match.span()):
        hour = int(match.group("hour"))
        minute = int(match.group("minute") or 0)
        start, end, tod = _qualified_clock_span(text, match, spans)
        if tod:
            # "evening at 8" -> 8 PM, "morning at 8" -> 8 AM
            hour = _apply_time_of_day(hour, tod)
        else:
            # Sensible daytime interpretation for bare "at 9" or "at 3:30":
            # 1..7 -> PM (13:00..19:00), 8..11 -> AM, 12 -> 12:00 PM
            if 1 <= hour <= 7:
                hour += 12
        _mask_span(spans, start, end)
        return time(hour, minute), True

    match = TIME_OF_DAY_RE.search(text)
    if match and not _overlaps(spans, *match.span()):
        tod = match.group("tod").lower()
        # Only consume "morning"/"afternoon"/"evening" as a time modifier when paired with
        # a day/recurrence token OR preceded by "this/tomorrow/in the/every"
        before = text[:match.start()].rstrip().lower()
        after = text[match.end():].lstrip().lower()
        contextual = (
            before.endswith((
                "today", "tomorrow", "monday", "tuesday", "wednesday",
                "thursday", "friday", "saturday", "sunday",
                "mon", "tue", "wed", "thu", "fri", "sat", "sun",
                "this",
            ))
            or before.endswith(("days", "day", "weeks", "week", "months", "month", "years", "year"))
            or match.group(0).lower().startswith(("in the ", "at "))
            or after.startswith(("every ", "tomorrow", "today"))
        )
        if contextual:
            # If preceded by standalone "this" (e.g. "this evening"), consume "this " too
            this_m = re.search(r"\bthis\s+$", text[:match.start()], re.IGNORECASE)
            if this_m and not _overlaps(spans, this_m.start(), match.end()):
                _mask_span(spans, this_m.start(), match.end())
            else:
                _mask_span(spans, *match.span())
            return TIME_OF_DAY_MAP[tod], False

    return None, False


def _extract_recurrence(
    text: str,
    now: datetime,
    explicit_time: Optional[time],
    spans: list[tuple[int, int]],
    default_time: time = DEFAULT_REMINDER_TIME,
) -> Optional[RecurrenceRule]:
    t = explicit_time or default_time
    t_str = f"{t.hour:02d}:{t.minute:02d}"

    # 0. "every morning" / "every evening" -> daily at that time of day
    m = RECUR_TOD_DAILY_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        tod_t = explicit_time or TIME_OF_DAY_MAP[m.group("tod").lower()]
        _mask_span(spans, *m.span())
        return RecurrenceRule(freq="daily", interval=1, time_str=f"{tod_t.hour:02d}:{tod_t.minute:02d}")

    # 1. "every December 3rd" (yearly on specific month/day)
    m = RECUR_MONTH_DAY_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        month_num = MONTH_MAP[m.group("month").lower().rstrip(".")]
        day_num = int(m.group("day"))
        if 1 <= day_num <= 31:
            _mask_span(spans, *m.span())
            return RecurrenceRule(freq="yearly", interval=1, month=month_num, day_of_month=day_num, time_str=t_str)

    # 2. "every weekday" / "weekdays"
    m = RECUR_WEEKDAYS_SET_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        _mask_span(spans, *m.span())
        return RecurrenceRule(freq="weekdays", interval=1, time_str=t_str)

    # 3. "every Monday" / "every other Friday"
    m = RECUR_WEEKDAY_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        wd_prefix = m.group("weekday").lower()[:3]
        wd = WEEKDAY_PREFIXES.index(wd_prefix)
        interval = 2 if m.group("other") else 1
        _mask_span(spans, *m.span())
        return RecurrenceRule(freq="weekly", interval=interval, weekday=wd, time_str=t_str)

    # 4. "every 15th" / "every 1st of the month"
    m = RECUR_DOM_ONLY_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        dom = int(m.group("dom"))
        if 1 <= dom <= 31:
            _mask_span(spans, *m.span())
            return RecurrenceRule(freq="monthly", interval=1, day_of_month=dom, time_str=t_str)

    # 5. "every day", "every 2 weeks", "every month on the 1st", "every other day", "every year"
    m = RECUR_INTERVAL_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        if m.group("other"):
            interval: Optional[int] = 2
        elif m.group("num"):
            interval = parse_number(m.group("num"))
        else:
            interval = 1
        if interval is not None and interval >= 1:
            unit = m.group("unit").lower()
            dom_group = m.group("dom")
            dom = int(dom_group) if dom_group else None
            _mask_span(spans, *m.span())
            if unit.startswith("day"):
                return RecurrenceRule(freq="daily", interval=interval, time_str=t_str)
            if unit.startswith("week"):
                return RecurrenceRule(freq="weekly", interval=interval, weekday=None, time_str=t_str)
            if unit.startswith("month"):
                return RecurrenceRule(
                    freq="monthly",
                    interval=interval,
                    day_of_month=dom or now.day,
                    time_str=t_str,
                )
            if unit.startswith("year"):
                return RecurrenceRule(
                    freq="yearly",
                    interval=interval,
                    month=now.month,
                    day_of_month=now.day,
                    time_str=t_str,
                )

    # 6. "daily", "weekly", "monthly", "yearly", "annually"
    m = RECUR_SHORTHAND_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        kind = m.group("kind").lower()
        _mask_span(spans, *m.span())
        if kind == "daily":
            return RecurrenceRule(freq="daily", interval=1, time_str=t_str)
        if kind == "weekly":
            return RecurrenceRule(freq="weekly", interval=1, weekday=None, time_str=t_str)
        if kind == "monthly":
            return RecurrenceRule(freq="monthly", interval=1, day_of_month=now.day, time_str=t_str)
        return RecurrenceRule(freq="yearly", interval=1, month=now.month, day_of_month=now.day, time_str=t_str)

    return None


def _future_weekday(now: datetime, weekday: int, modifier: Optional[str], target_time: time) -> date:
    delta = (weekday - now.weekday()) % 7
    mod = (modifier or "").lower()
    if mod == "next":
        # In natural English:
        # If today is Friday and someone says "next Friday", that's 7 days away.
        # If today is Sunday (Dec 27) and someone says "next Friday", the upcoming Friday (Jan 1) is 5 days away.
        if delta == 0:
            delta = 7
    elif mod == "this":
        if delta == 0 and now.time() >= target_time:
            delta = 7
    else:
        if delta == 0 and now.time() >= target_time:
            delta = 7
    return now.date() + timedelta(days=delta)


def _next_day_of_month(now: datetime, day: int, target_time: time) -> tuple[Optional[datetime], Optional[date]]:
    """Next future occurrence of a bare day-of-month, skipping months that lack that day."""
    year, month = now.year, now.month
    for _ in range(13):
        d_opt = safe_date(year, month, day)
        if d_opt and datetime.combine(d_opt, target_time) > now:
            return datetime.combine(d_opt, target_time), d_opt
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None, None


def _end_of_month(now: datetime, target_time: time) -> tuple[Optional[datetime], Optional[date]]:
    """Last day of the current month at ``target_time``, or of the next month if that has passed."""
    year, month = now.year, now.month
    for _ in range(2):
        d = date(year, month, last_day_of_month(year, month))
        due = datetime.combine(d, target_time)
        if due > now:
            return due, d
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None, None


def _relative_due(
    now: datetime, amount: int, unit: str, eff_time: time, tz: Optional[tzinfo]
) -> tuple[datetime, date]:
    """Resolve a relative offset: sub-day units are real elapsed time, longer units are calendar math."""
    unit = unit.lower()
    if unit.startswith("second"):
        due = add_elapsed_local(now, timedelta(seconds=amount), tz=tz)
        return due, due.date()
    if unit.startswith(("minute", "min")):
        due = add_elapsed_local(now, timedelta(minutes=amount), tz=tz)
        return due, due.date()
    if unit == "h" or unit.startswith(("hour", "hr")):
        due = add_elapsed_local(now, timedelta(hours=amount), tz=tz)
        return due, due.date()
    if unit.startswith("day"):
        d = now.date() + timedelta(days=amount)
    elif unit.startswith("week"):
        d = now.date() + timedelta(weeks=amount)
    elif unit.startswith("month"):
        d = add_months(now.date(), amount)
    else:
        d = add_months(now.date(), amount * 12)
    return datetime.combine(d, eff_time), d


def _is_subday_relative(text: str) -> bool:
    """True when text contains a relative phrase whose due time is elapsed sub-day time."""
    m = RELATIVE_AND_HALF_RE.search(text)
    if m and (m.group("pre") or m.group("suf")):
        return True
    for pattern in (RELATIVE_FROM_NOW_RE, RELATIVE_RE):
        m = pattern.search(text)
        if m and m.group("unit").lower().startswith(("sec", "min", "hour", "hr", "h")):
            return True
    return bool(RELATIVE_HALF_HOUR_RE.search(text))


def _extract_date(
    text: str,
    now: datetime,
    explicit_time: Optional[time],
    spans: list[tuple[int, int]],
    tz: Optional[tzinfo] = None,
    default_time: time = DEFAULT_REMINDER_TIME,
    date_order: Optional[str] = None,
    notes: Optional[list[str]] = None,
) -> tuple[Optional[datetime], Optional[date]]:
    """Return (full_due_datetime, date_only) if a date expression is found."""
    eff_time = explicit_time or default_time

    # 1. Half an hour
    m = RELATIVE_HALF_HOUR_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        _mask_span(spans, *m.span())
        due = add_elapsed_local(now, timedelta(minutes=30), tz=tz)
        return due, due.date()

    # 2. "in an hour and a half" (elapsed time, e.g. 90 minutes)
    m = RELATIVE_AND_HALF_RE.search(text)
    if m and (m.group("pre") or m.group("suf")) and not _overlaps(spans, *m.span()):
        amount = parse_number(m.group("num"))
        if amount is not None and amount > 0:
            _mask_span(spans, *m.span())
            due = add_elapsed_local(now, timedelta(hours=amount, minutes=30), tz=tz)
            return due, due.date()

    # 3. "2 hours from now" / "in 3 days from now"
    m = RELATIVE_FROM_NOW_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        amount = parse_number(m.group("num"))
        if amount is not None and amount > 0:
            _mask_span(spans, *m.span())
            return _relative_due(now, amount, m.group("unit"), eff_time, tz)

    # 4. Relative offsets: "in 10 minutes", "in 2 hours", "in 3 days", "after two weeks", "in 6 months"
    m = RELATIVE_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        amount = parse_number(m.group("num"))
        if amount is not None and amount > 0:
            _mask_span(spans, *m.span())
            return _relative_due(now, amount, m.group("unit"), eff_time, tz)

    # 5. Simple day words: "day after tomorrow", "tomorrow", "tonight", "today"
    m = re.search(r"\b(?:the\s+)?day\s+after\s+tomorrow\b", text, re.IGNORECASE)
    if m and not _overlaps(spans, *m.span()):
        _mask_span(spans, *m.span())
        d = now.date() + timedelta(days=2)
        return datetime.combine(d, eff_time), d

    m = re.search(r"\btomorrow\b", text, re.IGNORECASE)
    if m and not _overlaps(spans, *m.span()):
        _mask_span(spans, *m.span())
        d = now.date() + timedelta(days=1)
        return datetime.combine(d, eff_time), d

    m = re.search(r"\btonight\b", text, re.IGNORECASE)
    if m and not _overlaps(spans, *m.span()):
        _mask_span(spans, *m.span())
        t = explicit_time or TIME_OF_DAY_MAP["night"]
        d = now.date()
        candidate = datetime.combine(d, t)
        if candidate <= now and explicit_time is None:
            candidate = add_elapsed_local(now, timedelta(hours=1), tz=tz)
        return candidate, candidate.date()

    m = re.search(r"\btoday\b", text, re.IGNORECASE)
    if m and not _overlaps(spans, *m.span()):
        _mask_span(spans, *m.span())
        d = now.date()
        if explicit_time is not None:
            return datetime.combine(d, explicit_time), d
        # Like Alfred Reminders: if the default time today already passed, schedule 1 hour from now
        default_today = datetime.combine(d, eff_time)
        if default_today > now:
            return default_today, d
        return add_elapsed_local(now, timedelta(hours=1), tz=tz).replace(second=0, microsecond=0), d

    # 6. ISO date: 2027-01-12
    m = ISO_DATE_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        d_opt = safe_date(int(m.group("year")), int(m.group("month")), int(m.group("day")))
        if d_opt:
            _mask_span(spans, *m.span())
            return datetime.combine(d_opt, eff_time), d_opt

    # 7. Slash date: 12/03/2027 or 12/03 (locale day/month order; unambiguous values any order)
    m = SLASH_DATE_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        preferred_order = _resolve_date_order(date_order)
        d_opt, order_used, ambiguous = _resolve_slash_date(
            int(m.group("first")),
            int(m.group("second")),
            m.group("year"),
            preferred_order,
            now,
            eff_time,
        )
        if d_opt:
            _mask_span(spans, *m.span())
            if notes is not None and ambiguous and order_used:
                notes.append(
                    "Assumes DD/MM" if order_used == SHORT_DATE_ORDER_DMY else "Assumes MM/DD"
                )
            return datetime.combine(d_opt, eff_time), d_opt

    # 8. Named calendar dates: "December 3rd", "December 3rd, 2027", "3rd of December"
    for pattern in (MONTH_DAY_RE, DAY_MONTH_RE):
        m = pattern.search(text)
        if m and not _overlaps(spans, *m.span()):
            month_key = m.group("month").lower().rstrip(".")
            month_num = MONTH_MAP.get(month_key)
            day_num = int(m.group("day"))
            year_raw = m.group("year")
            if month_num:
                next_yr_m = re.search(r"\bnext\s+year\b", text, re.IGNORECASE)
                if year_raw:
                    d_opt = safe_date(int(year_raw), month_num, day_num)
                elif next_yr_m and not _overlaps(spans, *next_yr_m.span()):
                    d_opt = safe_date(now.year + 1, month_num, day_num)
                    if d_opt:
                        _mask_span(spans, *next_yr_m.span())
                else:
                    d_opt = safe_date(now.year, month_num, day_num)
                    if d_opt and datetime.combine(d_opt, eff_time) <= now:
                        d_opt = safe_date(now.year + 1, month_num, day_num)
                if d_opt:
                    _mask_span(spans, *m.span())
                    return datetime.combine(d_opt, eff_time), d_opt

    # 9. Day of month: "on the 15th" (rolls to the next month that has that day)
    m = DAY_OF_MONTH_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        day_num = int(m.group("day"))
        due_opt, d_opt = _next_day_of_month(now, day_num, eff_time)
        if due_opt is not None and d_opt is not None:
            _mask_span(spans, *m.span())
            return due_opt, d_opt

    # 10. "end of month" (last day of the current month, or next month if that slot passed)
    m = END_OF_MONTH_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        due_opt, d_opt = _end_of_month(now, eff_time)
        if due_opt is not None and d_opt is not None:
            _mask_span(spans, *m.span())
            return due_opt, d_opt

    # 11. Next week / month / year
    m = re.search(r"\bnext\s+(?P<period>week|month|year)\b", text, re.IGNORECASE)
    if m and not _overlaps(spans, *m.span()):
        period = m.group("period").lower()
        _mask_span(spans, *m.span())
        if period == "week":
            d = now.date() - timedelta(days=now.weekday()) + timedelta(days=7)
        elif period == "month":
            d = date(now.year + (1 if now.month == 12 else 0), (now.month % 12) + 1, 1)
        else:
            d = date(now.year + 1, 1, 1)
        return datetime.combine(d, eff_time), d

    # 12. Weekdays: "Friday", "this Tuesday", "next Monday"
    m = WEEKDAY_RE.search(text)
    if m and not _overlaps(spans, *m.span()):
        # Guard against "Sun" inside capitalized expressions if unlikely, though \b handles words;
        # avoid matching abbreviated "Sun" or "Sat" unless capitalized or full weekday or has next/this/on
        raw_wd = m.group("weekday")
        mod = m.group("mod")
        has_on = m.group(0).lower().startswith("on ")
        is_short_ambiguous = raw_wd.lower() in ("sat", "sun", "wed", "mar", "may") and not (
            mod or has_on or raw_wd[0].isupper()
        )
        if not is_short_ambiguous:
            wd = WEEKDAY_PREFIXES.index(raw_wd.lower()[:3])
            _mask_span(spans, *m.span())
            d = _future_weekday(now, wd, mod, eff_time)
            return datetime.combine(d, eff_time), d

    return None, None


def _has_another_date_phrase(
    text: str,
    spans: list[tuple[int, int]],
    now: datetime,
    tz: Optional[tzinfo],
    default_time: time,
    date_order: Optional[str],
) -> bool:
    """True when text outside the matched spans still contains a parseable date-like phrase."""
    chars = list(text)
    for start, end in _merge_spans(spans):
        for idx in range(max(0, start), min(len(chars), end)):
            chars[idx] = " "
    remaining = "".join(chars)
    if not remaining.strip():
        return False
    probe_spans: list[tuple[int, int]] = []
    due, _ = _extract_date(
        remaining, now, None, probe_spans, tz=tz, default_time=default_time, date_order=date_order
    )
    return due is not None


# Guarded dateparser fallback: only accept phrases that visibly look like temporal expressions,
# so normal English thoughts/quotes ("May we be happy", "Read 1984", "March forward") are never
# silently turned into unintended dates.
_SAFE_DATEPARSER_HINT_RE = re.compile(
    r"\b(?:in\s+\d+|after\s+\d+|tomorrow|yesterday|next\s+|last\s+|"
    r"jan(?:uary)?\s+\d|feb(?:ruary)?\s+\d|mar(?:ch)?\s+\d|apr(?:il)?\s+\d|"
    r"may\s+\d|jun(?:e)?\s+\d|jul(?:y)?\s+\d|aug(?:ust)?\s+\d|"
    r"sep(?:t(?:ember)?)?\s+\d|oct(?:ober)?\s+\d|nov(?:ember)?\s+\d|dec(?:ember)?\s+\d|"
    r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4})\b",
    re.IGNORECASE,
)


def parse_entry(
    text: str,
    now: Optional[datetime] = None,
    tz: Optional[tzinfo] = None,
    default_time: Optional[time] = None,
    date_order: Optional[str] = None,
) -> ParsedEntry:
    """Parse natural-language reminder entry locally into (title, optional due_at, optional recurrence).

    Entries without any date or recurrence expression are valid and saved without a due date.
    ``tz`` overrides the system local timezone used for elapsed-time phrases (e.g. "in 2 hours").
    ``default_time`` overrides the 9:00 AM fallback used for date-only/recurring entries.
    ``date_order`` overrides the Windows short-date order ("MDY" or "DMY") for ambiguous slash dates.
    """
    now = (now or datetime.now()).replace(microsecond=0)
    eff_default_time = default_time or DEFAULT_REMINDER_TIME
    left_pad = len(text) - len(text.lstrip())
    original = text.strip()
    if not original:
        raise ValueError("Type something to remember first.")

    def _spans_out(raw_spans: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
        cleaned: list[tuple[int, int]] = []
        for s, e in _merge_spans(raw_spans):
            # Trim trailing sentence punctuation from highlight spans (e.g. "at 9am.")
            while e > s and original[e - 1] in ".,;":
                e -= 1
            if e > s:
                cleaned.append((s + left_pad, e + left_pad))
        return tuple(cleaned)

    spans: list[tuple[int, int]] = []
    notes: list[str] = []
    explicit_time, _ = _extract_time(original, spans)
    recurrence = _extract_recurrence(original, now, explicit_time, spans, default_time=eff_default_time)
    due_dt, explicit_date = _extract_date(
        original,
        now,
        explicit_time,
        spans,
        tz=tz,
        default_time=eff_default_time,
        date_order=date_order,
        notes=notes,
    )
    if due_dt is not None and _has_another_date_phrase(
        original, spans, now, tz, eff_default_time, date_order
    ):
        notes.append("Another date-like phrase was kept in the text")

    if recurrence is not None:
        # Lock in an anchor weekday for "every week" / "weekly" so rescheduling one occurrence
        # does not permanently drift the weekly cadence.
        if recurrence.freq == "weekly" and recurrence.weekday is None:
            anchor_wd = explicit_date.weekday() if explicit_date is not None else now.weekday()
            recurrence = RecurrenceRule(
                freq="weekly",
                interval=recurrence.interval,
                weekday=anchor_wd,
                time_str=recurrence.time_str,
            )
        # If an explicit starting date was also provided (e.g. "starting December 3rd every month"),
        # respect its day_of_month / month where sensible.
        if explicit_date is not None:
            if recurrence.freq == "monthly" and recurrence.day_of_month == now.day:
                recurrence = RecurrenceRule(
                    freq="monthly",
                    interval=recurrence.interval,
                    day_of_month=explicit_date.day,
                    time_str=recurrence.time_str,
                )
            elif recurrence.freq == "yearly":
                recurrence = RecurrenceRule(
                    freq="yearly",
                    interval=recurrence.interval,
                    month=explicit_date.month,
                    day_of_month=explicit_date.day,
                    time_str=recurrence.time_str,
                )
        first_due = recurrence.first_occurrence(now, explicit_date=explicit_date)
        title = _strip_spans_and_clean(original, spans) or original
        return ParsedEntry(
            title=title,
            due_at=first_due,
            recurrence=recurrence,
            matched_spans=_spans_out(spans),
            notes=tuple(notes),
        )

    if due_dt is not None:
        title = _strip_spans_and_clean(original, spans) or original
        return ParsedEntry(
            title=title,
            due_at=due_dt,
            recurrence=None,
            matched_spans=_spans_out(spans),
            notes=tuple(notes),
        )

    # Time-only entry, e.g., "Call John at 4pm" or "Take walk this evening"
    if explicit_time is not None:
        candidate = datetime.combine(now.date(), explicit_time)
        if candidate <= now:
            candidate += timedelta(days=1)
        title = _strip_spans_and_clean(original, spans) or original
        return ParsedEntry(title=title, due_at=candidate, recurrence=None, matched_spans=_spans_out(spans))

    # Guarded dateparser fallback for uncommon explicit date expressions
    if search_dates is not None and _SAFE_DATEPARSER_HINT_RE.search(original):
        try:
            results = search_dates(
                original,
                languages=["en"],
                settings={
                    "RELATIVE_BASE": now,
                    "PREFER_DATES_FROM": "future",
                    "PREFER_DAY_OF_MONTH": "current",
                    "RETURN_AS_TIMEZONE_AWARE": False,
                },
            )
        except Exception as exc:  # pragma: no cover
            log_error(f"dateparser fallback error: {exc}")
            results = None
        if results:
            for phrase, parsed in results:
                if not _SAFE_DATEPARSER_HINT_RE.search(phrase):
                    continue
                if parsed.tzinfo is not None:
                    if tz is not None:
                        parsed = parsed.astimezone(tz).replace(tzinfo=None)
                    else:
                        parsed = parsed.astimezone().replace(tzinfo=None)
                if parsed.hour or parsed.minute or parsed.second:
                    due_fallback = parsed.replace(microsecond=0)
                else:
                    due_fallback = datetime.combine(parsed.date(), eff_default_time)
                idx = original.lower().find(phrase.lower())
                fallback_spans = list(spans)
                if idx >= 0:
                    _mask_span(fallback_spans, idx, idx + len(phrase))
                fallback_notes = list(notes)
                if idx >= 0 and _has_another_date_phrase(
                    original, fallback_spans, now, tz, eff_default_time, date_order
                ):
                    fallback_notes.append("Another date-like phrase was kept in the text")
                title = _strip_spans_and_clean(original, fallback_spans) or original
                return ParsedEntry(
                    title=title,
                    due_at=due_fallback,
                    recurrence=None,
                    matched_spans=_spans_out(fallback_spans),
                    notes=tuple(fallback_notes),
                )

    # No date or recurrence found -> save cleanly as an undated entry (preserve full original text)
    return ParsedEntry(title=re.sub(r"\s+", " ", original).strip(), due_at=None, recurrence=None)


def parse_reminder(text: str, now: Optional[datetime] = None) -> tuple[str, Optional[datetime]]:
    """Backwards-compatible helper returning (title, optional due_at)."""
    parsed = parse_entry(text, now=now)
    return parsed.title, parsed.due_at


def parse_date_input(
    raw: str,
    now: Optional[datetime] = None,
    fallback_time: Optional[time] = None,
    tz: Optional[tzinfo] = None,
    default_time: Optional[time] = None,
    date_order: Optional[str] = None,
) -> datetime:
    """Parse a date/time entered in a Choose Date / Reschedule dialog.

    Supports natural language ('tomorrow at 3pm', 'next Tuesday', 'in 3 days', '2027-01-15 14:30', '12/03/2027').
    Raises ValueError if no date or time can be understood.
    """
    now = (now or datetime.now()).replace(microsecond=0)
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Enter a date or time (for example: 'tomorrow at 2pm', 'next Monday', or '2027-01-15 09:00').")

    # Direct YYYY-MM-DD HH:MM format
    iso_dt = re.match(
        r"^(?P<y>\d{4})-(?P<m>0?[1-9]|1[0-2])-(?P<d>0?[1-9]|[12]\d|3[01])"
        r"(?:[T\s]+(?P<h>[01]?\d|2[0-3]):(?P<min>[0-5]\d))?$",
        cleaned,
    )
    if iso_dt:
        d_opt = safe_date(int(iso_dt.group("y")), int(iso_dt.group("m")), int(iso_dt.group("d")))
        if not d_opt:
            raise ValueError("That calendar date does not exist.")
        if iso_dt.group("h") is not None:
            t = time(int(iso_dt.group("h")), int(iso_dt.group("min")))
        else:
            t = fallback_time or default_time or DEFAULT_REMINDER_TIME
        return datetime.combine(d_opt, t)

    # Prefix dummy title so parse_entry extracts any date/time cleanly
    probe = f"Item {cleaned}"
    parsed = parse_entry(
        probe, now=now, tz=tz, default_time=default_time, date_order=date_order
    )
    if parsed.due_at is not None:
        # If user typed a date without an explicit time and we have a fallback_time, preserve fallback_time
        # unless the input actually contained a time or relative minutes/hours.
        temp_spans: list[tuple[int, int]] = []
        ext_time, _ = _extract_time(cleaned, temp_spans)
        is_subday_rel = _is_subday_relative(cleaned) or bool(
            re.search(r"\btonight\b", cleaned, re.IGNORECASE)
        )
        if ext_time is None and not is_subday_rel and fallback_time is not None:
            return datetime.combine(parsed.due_at.date(), fallback_time)
        return parsed.due_at

    raise ValueError("Couldn't understand that date. Try 'tomorrow at 2pm', 'next Friday', or '2027-01-15 9:00am'.")


# --- SQLite Persistence & Migration ---

class DatabaseCorruptionError(RuntimeError):
    """Raised when the main database is corrupt and no valid backup can be restored."""


def _quick_check_ok(conn: sqlite3.Connection) -> bool:
    """True only when ``PRAGMA quick_check`` reports a single healthy ``ok`` row."""
    try:
        rows = conn.execute("PRAGMA quick_check").fetchall()
    except sqlite3.DatabaseError:
        return False
    if not rows:
        return False
    values = [str(row[0]).strip().lower() for row in rows]
    return values == ["ok"]


class ReminderStore:
    """Thread-safe local SQLite storage for QuickRemind entries."""

    def __init__(self, path: Path, auto_backup: bool = True):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.is_new_database = (not self.path.exists()) or self.path.stat().st_size == 0
        except OSError:
            self.is_new_database = False
        self.lock = threading.RLock()
        self._listeners: list[Callable[[], None]] = []
        self.recovered_from_backup: Optional[Path] = None
        self.corrupt_files: list[Path] = []
        self.conn: Optional[sqlite3.Connection] = None
        existed_nonempty = not self.is_new_database
        if existed_nonempty:
            try:
                self._initialize_connection(auto_backup, check_integrity=True)
            except sqlite3.DatabaseError as exc:
                # SQLite may delete -wal/-shm sidecars when closing a connection to a
                # corrupt database, so snapshot them first to preserve the bytes.
                sidecar_snapshot = self._snapshot_sidecars()
                self._close_connection_quietly()
                self._recover_or_raise_corrupt_database(exc, sidecar_snapshot)
                self._initialize_connection(auto_backup, check_integrity=True)
        else:
            self._initialize_connection(auto_backup, check_integrity=False)

    def _sidecar_paths(self) -> tuple[Path, Path]:
        return Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm")

    def _snapshot_sidecars(self) -> dict[Path, bytes]:
        snapshot: dict[Path, bytes] = {}
        for sidecar in self._sidecar_paths():
            try:
                if sidecar.is_file():
                    snapshot[sidecar] = sidecar.read_bytes()
            except OSError:
                pass
        return snapshot

    def _initialize_connection(self, auto_backup: bool, check_integrity: bool) -> None:
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            if check_integrity and not _quick_check_ok(self.conn):
                raise sqlite3.DatabaseError("database failed PRAGMA quick_check")
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self._init_or_migrate()
            if auto_backup:
                self.ensure_daily_backup()

    def _close_connection_quietly(self) -> None:
        conn = self.conn
        self.conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _is_valid_backup_file(backup_path: Path) -> bool:
        try:
            if not backup_path.is_file() or backup_path.stat().st_size == 0:
                return False
            conn = sqlite3.connect(str(backup_path), timeout=2.0)
            try:
                if not _quick_check_ok(conn):
                    return False
                row = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='reminders'"
                ).fetchone()
                return row is not None
            finally:
                conn.close()
        except Exception:
            return False

    def _find_valid_backup(self) -> Optional[Path]:
        """Find the newest valid daily backup, then the newest valid pre-migration backup."""
        parent = self.path.parent
        stem = self.path.stem
        suffix = self.path.suffix
        daily_dir = parent / BACKUP_DIR_NAME
        daily: list[Path] = []
        try:
            entries = list(daily_dir.iterdir()) if daily_dir.is_dir() else []
        except OSError:
            entries = []
        for item in entries:
            name = item.name
            if not name.startswith(f"{stem}-"):
                continue
            if suffix and not name.endswith(suffix):
                continue
            end = len(name) - len(suffix) if suffix else len(name)
            middle = name[len(stem) + 1 : end]
            if len(middle) == 8 and middle.isdigit():
                daily.append(item)
        for candidate in sorted(daily, key=lambda p: p.name, reverse=True):
            if self._is_valid_backup_file(candidate):
                return candidate

        pre: list[Path] = []
        prefix = f"{stem}.backup-"
        try:
            entries = list(parent.iterdir())
        except OSError:
            entries = []
        for item in entries:
            name = item.name
            if not name.startswith(prefix):
                continue
            if suffix and not name.endswith(suffix):
                continue
            pre.append(item)
        for candidate in sorted(pre, key=lambda p: p.name, reverse=True):
            if self._is_valid_backup_file(candidate):
                return candidate
        return None

    def _move_corrupt_files_aside(self, sidecar_snapshot: dict[Path, bytes]) -> list[Path]:
        """Rename the corrupt DB and any -wal/-shm sidecars to timestamped *.corrupt-* names."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}{self.path.suffix}")
        counter = 1
        while base.exists() or Path(str(base) + "-wal").exists() or Path(str(base) + "-shm").exists():
            base = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}-{counter}{self.path.suffix}")
            counter += 1
        moved: list[Path] = []
        if self.path.exists():
            self.path.replace(base)
            moved.append(base)
        for suffix in ("-wal", "-shm"):
            source = Path(str(self.path) + suffix)
            target = Path(str(base) + suffix)
            if source.exists():
                source.replace(target)
                moved.append(target)
            elif source in sidecar_snapshot:
                target.write_bytes(sidecar_snapshot[source])
                moved.append(target)
        return moved

    def _restore_sidecar_snapshot(self, sidecar_snapshot: dict[Path, bytes]) -> None:
        for path, data in sidecar_snapshot.items():
            try:
                if not path.exists():
                    path.write_bytes(data)
            except OSError:
                pass

    def _recover_or_raise_corrupt_database(
        self, cause: Exception, sidecar_snapshot: dict[Path, bytes]
    ) -> None:
        backup = self._find_valid_backup()
        if backup is None:
            self._restore_sidecar_snapshot(sidecar_snapshot)
            message = (
                f"Database {self.path} is corrupt ({cause}) and no valid backup was found "
                f"in {self.path.parent / BACKUP_DIR_NAME} or pre-migration backups. "
                "The corrupt database was left untouched."
            )
            log_error(message)
            raise DatabaseCorruptionError(message) from cause
        try:
            moved = self._move_corrupt_files_aside(sidecar_snapshot)
        except Exception as move_exc:
            message = (
                f"Database {self.path} is corrupt ({cause}) and the corrupt files could not be "
                f"moved aside: {move_exc}"
            )
            log_error(message)
            raise DatabaseCorruptionError(message) from move_exc
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists():
                raise OSError(f"refusing to overwrite existing database file {self.path}")
            shutil.copy2(backup, self.path)
        except Exception as copy_exc:
            message = (
                f"Database {self.path} is corrupt ({cause}); corrupt files were moved aside to "
                f"{', '.join(str(p) for p in moved)} but restoring backup {backup} failed: {copy_exc}"
            )
            log_error(message)
            raise DatabaseCorruptionError(message) from copy_exc
        self.recovered_from_backup = backup
        self.corrupt_files = moved
        log_error(
            f"Database corruption recovered: {self.path} failed integrity check ({cause}); "
            f"moved corrupt files to {', '.join(str(p) for p in moved)} and restored backup {backup}."
        )

    def add_listener(self, callback: Callable[[], None]) -> None:
        self._listeners.append(callback)

    def _notify(self) -> None:
        for callback in list(self._listeners):
            try:
                callback()
            except Exception:
                pass

    def _init_or_migrate(self) -> None:
        tables = {
            row["name"]
            for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "reminders" not in tables:
            self._create_v2_schema()
            self.conn.commit()
            return

        info = self.conn.execute("PRAGMA table_info(reminders)").fetchall()
        col_map = {row["name"]: row for row in info}
        due_notnull = bool(col_map.get("due_at") and col_map["due_at"]["notnull"])
        missing_recurrence = "recurrence" not in col_map
        missing_ack = "acknowledged_due_at" not in col_map

        if due_notnull or missing_recurrence:
            # Make a safe backup copy before migrating schema
            self._backup_database_file()
            self._migrate_to_v2(col_map)
        elif missing_ack:
            self.conn.execute("ALTER TABLE reminders ADD COLUMN acknowledged_due_at TEXT")
            self.conn.commit()

        self._ensure_indexes()
        self._ensure_state_table()
        self.conn.commit()

    def _backup_database_file(self) -> Optional[Path]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return None
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = self.path.with_name(f"{self.path.stem}.backup-{stamp}{self.path.suffix}")
        self.conn.commit()
        try:
            backup_conn = sqlite3.connect(str(backup_path))
            with backup_conn:
                self.conn.backup(backup_conn)
            backup_conn.close()
            return backup_path
        except Exception:
            try:
                shutil.copy2(self.path, backup_path)
                return backup_path
            except Exception as exc:
                log_error(f"Database backup warning: {exc}")
                return None

    def ensure_daily_backup(
        self,
        now: Optional[datetime] = None,
        backup_dir: Optional[Path] = None,
        keep: int = KEEP_DAILY_BACKUPS,
    ) -> Optional[Path]:
        """Create at most one consistent daily backup in `backups/` and prune older copies."""
        keep = max(1, int(keep))
        now_dt = now or datetime.now()
        target_dir = Path(backup_dir) if backup_dir is not None else self.path.parent / BACKUP_DIR_NAME
        stamp = now_dt.strftime("%Y%m%d")
        backup_name = f"{self.path.stem}-{stamp}{self.path.suffix}"
        backup_path = target_dir / backup_name
        with self.lock:
            try:
                if not self.path.exists() or self.path.stat().st_size == 0:
                    return None
                target_dir.mkdir(parents=True, exist_ok=True)
                if not backup_path.exists():
                    temp_path = target_dir / f".{backup_name}.tmp"
                    try:
                        if temp_path.exists():
                            temp_path.unlink()
                        self.conn.commit()
                        backup_conn = sqlite3.connect(str(temp_path))
                        try:
                            with backup_conn:
                                self.conn.backup(backup_conn)
                        finally:
                            backup_conn.close()
                        temp_path.replace(backup_path)
                    except Exception:
                        try:
                            temp_path.unlink(missing_ok=True)
                        except Exception:
                            pass
                        try:
                            shutil.copy2(self.path, backup_path)
                        except Exception as exc:
                            log_error(f"Daily backup warning: {exc}")
                            return None
                self._prune_daily_backups(target_dir, keep)
                return backup_path if backup_path.exists() else None
            except Exception as exc:
                log_error(f"Daily backup warning: {exc}")
                return None

    def _prune_daily_backups(self, backup_dir: Path, keep: int) -> None:
        prefix = f"{self.path.stem}-"
        suffix = self.path.suffix
        candidates: list[Path] = []
        try:
            entries = list(backup_dir.iterdir())
        except OSError:
            return
        for item in entries:
            try:
                if not item.is_file():
                    continue
            except OSError:
                continue
            name = item.name
            if not name.startswith(prefix):
                continue
            if suffix and not name.endswith(suffix):
                continue
            end = len(name) - len(suffix) if suffix else len(name)
            middle = name[len(prefix):end]
            if len(middle) == 8 and middle.isdigit():
                candidates.append(item)
        candidates.sort(key=lambda path: path.name)
        for old_backup in candidates[:-keep]:
            try:
                old_backup.unlink()
            except OSError as exc:
                log_error(f"Daily backup cleanup warning: {exc}")

    def _create_v2_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                due_at TEXT,
                recurrence TEXT,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                last_alerted_at TEXT,
                acknowledged_due_at TEXT,
                completed_at TEXT
            )
            """
        )
        self._ensure_indexes()
        self._ensure_state_table()

    def _ensure_indexes(self) -> None:
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_reminders_status_due ON reminders(status, due_at)"
        )

    def _ensure_state_table(self) -> None:
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )

    def _migrate_to_v2(self, existing_cols: dict[str, sqlite3.Row]) -> None:
        has_recurrence = "recurrence" in existing_cols
        has_ack = "acknowledged_due_at" in existing_cols
        has_last_alerted = "last_alerted_at" in existing_cols
        has_completed = "completed_at" in existing_cols

        recur_expr = "recurrence" if has_recurrence else "NULL"
        ack_expr = "acknowledged_due_at" if has_ack else "NULL"
        alert_expr = "last_alerted_at" if has_last_alerted else "NULL"
        comp_expr = "completed_at" if has_completed else "NULL"

        # Map legacy 'dismissed' status to 'completed' so no legacy record gets lost or stuck
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                CREATE TABLE reminders_v2 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    due_at TEXT,
                    recurrence TEXT,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    last_alerted_at TEXT,
                    acknowledged_due_at TEXT,
                    completed_at TEXT
                )
                """
            )
            self.conn.execute(
                f"""
                INSERT INTO reminders_v2 (
                    id, title, due_at, recurrence, created_at, status,
                    last_alerted_at, acknowledged_due_at, completed_at
                )
                SELECT
                    id,
                    title,
                    due_at,
                    {recur_expr},
                    created_at,
                    CASE WHEN status = 'dismissed' THEN 'completed' ELSE status END,
                    {alert_expr},
                    {ack_expr},
                    {comp_expr}
                FROM reminders
                """
            )
            self.conn.execute("DROP TABLE reminders")
            self.conn.execute("ALTER TABLE reminders_v2 RENAME TO reminders")
            self._ensure_indexes()
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # --- CRUD & Lifecycle Operations ---

    def add(
        self,
        title: str,
        due: Optional[datetime] = None,
        recurrence: Optional[RecurrenceRule] = None,
        now: Optional[datetime] = None,
    ) -> int:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("Reminder text cannot be empty.")
        created = (now or datetime.now()).isoformat(timespec="seconds")
        due_str = due.isoformat(timespec="seconds") if due is not None else None
        recur_str = recurrence.to_json() if recurrence is not None else None
        with self.lock:
            cur = self.conn.execute(
                """
                INSERT INTO reminders (title, due_at, recurrence, created_at, status)
                VALUES (?, ?, ?, ?, 'pending')
                """,
                (clean_title, due_str, recur_str, created),
            )
            self.conn.commit()
            rid = int(cur.lastrowid)
        self._notify()
        return rid

    def add_parsed(self, entry: ParsedEntry, now: Optional[datetime] = None) -> int:
        return self.add(entry.title, entry.due_at, entry.recurrence, now=now)

    def get(self, reminder_id: int) -> Optional[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone()

    def update_entry(
        self,
        reminder_id: int,
        title: str,
        due: Optional[datetime],
        recurrence: Optional[RecurrenceRule],
    ) -> None:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("Reminder text cannot be empty.")
        due_str = due.isoformat(timespec="seconds") if due is not None else None
        recur_str = recurrence.to_json() if recurrence is not None else None
        with self.lock:
            self.conn.execute(
                """
                UPDATE reminders
                SET title = ?,
                    due_at = ?,
                    recurrence = ?,
                    last_alerted_at = NULL,
                    acknowledged_due_at = NULL
                WHERE id = ?
                """,
                (clean_title, due_str, recur_str, reminder_id),
            )
            self.conn.commit()
        self._notify()

    def delete(self, reminder_id: int) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            self.conn.commit()
        self._notify()

    def restore_entry(self, snapshot: dict[str, Any]) -> int:
        """Reinsert a deleted entry with its original id and every stored field intact."""
        rid = int(snapshot["id"])
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO reminders (
                    id, title, due_at, recurrence, created_at, status,
                    last_alerted_at, acknowledged_due_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    snapshot["title"],
                    snapshot["due_at"],
                    snapshot["recurrence"],
                    snapshot["created_at"],
                    snapshot["status"],
                    snapshot["last_alerted_at"],
                    snapshot["acknowledged_due_at"],
                    snapshot["completed_at"],
                ),
            )
            self.conn.commit()
        self._notify()
        return rid

    def complete(self, reminder_id: int, now: Optional[datetime] = None) -> Optional[datetime]:
        """Complete an entry.

        - Non-recurring entry: marks status='completed'. Returns None.
        - Recurring entry: schedules and saves the next occurrence while keeping status='pending'.
          Returns the newly scheduled next due datetime.
        """
        now_dt = (now or datetime.now()).replace(microsecond=0)
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone()
            if row is None:
                return None

            rule = RecurrenceRule.from_json(row["recurrence"])
            if rule is not None:
                current_due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
                next_due = rule.next_occurrence(current_due, now_dt)
                self.conn.execute(
                    """
                    UPDATE reminders
                    SET due_at = ?,
                        status = 'pending',
                        last_alerted_at = NULL,
                        acknowledged_due_at = NULL,
                        completed_at = NULL
                    WHERE id = ?
                    """,
                    (next_due.isoformat(timespec="seconds"), reminder_id),
                )
                self.conn.commit()
                self._notify()
                return next_due

            self.conn.execute(
                """
                UPDATE reminders
                SET status = 'completed',
                    completed_at = ?
                WHERE id = ?
                """,
                (now_dt.isoformat(timespec="seconds"), reminder_id),
            )
            self.conn.commit()
        self._notify()
        return None

    def uncomplete(self, reminder_id: int) -> None:
        with self.lock:
            self.conn.execute(
                """
                UPDATE reminders
                SET status = 'pending',
                    completed_at = NULL,
                    last_alerted_at = NULL,
                    acknowledged_due_at = NULL
                WHERE id = ?
                """,
                (reminder_id,),
            )
            self.conn.commit()
        self._notify()

    def reschedule(self, reminder_id: int, new_due: datetime) -> datetime:
        """Change the due date of the current occurrence without completing it or losing recurrence."""
        new_due_clean = new_due.replace(microsecond=0)
        with self.lock:
            self.conn.execute(
                """
                UPDATE reminders
                SET due_at = ?,
                    status = 'pending',
                    last_alerted_at = NULL,
                    acknowledged_due_at = NULL
                WHERE id = ?
                """,
                (new_due_clean.isoformat(timespec="seconds"), reminder_id),
            )
            self.conn.commit()
        self._notify()
        return new_due_clean

    def reschedule_preset(
        self,
        reminder_id: int,
        preset: str,
        now: Optional[datetime] = None,
        tz: Optional[tzinfo] = None,
    ) -> Optional[datetime]:
        """Apply a reschedule preset while preserving recurrence.

        Presets: 'snooze'/'snooze_10m' (10 elapsed minutes), 'snooze_1h' (1 elapsed
        hour), 'this_evening' (today 6:00 PM; tomorrow 9:00 AM once that has passed),
        'tomorrow_morning' (tomorrow 9:00 AM), 'tomorrow', and 'next_week'. Elapsed
        snoozes use DST-safe add_elapsed_local.
        """
        now_dt = (now or datetime.now()).replace(microsecond=0)
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone()
            if row is None:
                return None

            current_due = datetime.fromisoformat(row["due_at"]) if row["due_at"] else None
            rule = RecurrenceRule.from_json(row["recurrence"])

            # Preserve the reminder's scheduled time of day for Tomorrow / Next Week when reasonable
            if rule is not None:
                preferred_time = rule.anchor_time
            elif current_due is not None:
                preferred_time = current_due.time()
            else:
                preferred_time = DEFAULT_REMINDER_TIME

            if preset in ("snooze", "snooze_10m"):
                target = add_elapsed_local(now_dt, timedelta(minutes=10), tz=tz)
            elif preset == "snooze_1h":
                target = add_elapsed_local(now_dt, timedelta(hours=1), tz=tz)
            elif preset == "this_evening":
                evening = datetime.combine(now_dt.date(), EVENING_SNOOZE_CUTOFF)
                if evening > now_dt:
                    target = evening
                else:
                    target = datetime.combine(now_dt.date() + timedelta(days=1), DEFAULT_REMINDER_TIME)
            elif preset == "tomorrow_morning":
                target = datetime.combine(now_dt.date() + timedelta(days=1), DEFAULT_REMINDER_TIME)
            elif preset == "tomorrow":
                target = datetime.combine(now_dt.date() + timedelta(days=1), preferred_time)
            elif preset == "next_week":
                base_day = max(now_dt.date(), current_due.date()) if current_due else now_dt.date()
                target = datetime.combine(base_day + timedelta(days=7), preferred_time)
            else:
                raise ValueError(f"Unknown reschedule preset: {preset}")

        return self.reschedule(reminder_id, target)

    def acknowledge_popup_closed(self, reminder_ids: list[int]) -> None:
        """Record that the user closed the popup for these due occurrences so we do not bombard them
        in a tight polling loop, while keeping them pending and overdue in the list (and catching up on
        next startup or resume from sleep).
        """
        if not reminder_ids:
            return
        with self.lock:
            placeholders = ",".join("?" for _ in reminder_ids)
            self.conn.execute(
                f"""
                UPDATE reminders
                SET acknowledged_due_at = due_at
                WHERE id IN ({placeholders}) AND status = 'pending' AND due_at IS NOT NULL
                """,
                tuple(reminder_ids),
            )
            self.conn.commit()

    def due_for_alert(self, now: Optional[datetime] = None, catch_up: bool = False) -> list[sqlite3.Row]:
        """Return overdue/due reminders that should be surfaced in the notification popup.

        - Normal poll (`catch_up=False`): surfaces newly due reminders that haven't been alerted
          or acknowledged for their current `due_at`.
        - Startup / Windows sleep-resume (`catch_up=True`): surfaces ALL pending overdue reminders
          (`due_at <= now`), guaranteeing missed reminders during sleep, crash, or restart are shown.
        """
        now_dt = (now or datetime.now()).replace(microsecond=0)
        stamp = now_dt.isoformat(timespec="seconds")
        with self.lock:
            if catch_up:
                rows = self.conn.execute(
                    """
                    SELECT * FROM reminders
                    WHERE status = 'pending'
                      AND due_at IS NOT NULL
                      AND due_at <= ?
                    ORDER BY due_at ASC, id ASC
                    """,
                    (stamp,),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT * FROM reminders
                    WHERE status = 'pending'
                      AND due_at IS NOT NULL
                      AND due_at <= ?
                      AND (last_alerted_at IS NULL OR last_alerted_at < due_at)
                      AND (acknowledged_due_at IS NULL OR acknowledged_due_at != due_at)
                    ORDER BY due_at ASC, id ASC
                    """,
                    (stamp,),
                ).fetchall()

            if rows:
                ids = [int(r["id"]) for r in rows]
                placeholders = ",".join("?" for _ in ids)
                self.conn.execute(
                    f"""
                    UPDATE reminders
                    SET last_alerted_at = ?,
                        acknowledged_due_at = NULL
                    WHERE id IN ({placeholders})
                    """,
                    (stamp, *ids),
                )
                self.conn.commit()
            return rows

    def get_paused_until(self) -> Optional[datetime]:
        """Persisted pause expiry as a naive local wall-clock datetime, if any."""
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM app_state WHERE key = 'paused_until'"
            ).fetchone()
        if row is None or not row["value"]:
            return None
        try:
            return datetime.fromisoformat(str(row["value"]))
        except ValueError:
            return None

    def set_paused_until(self, paused_until: Optional[datetime]) -> None:
        """Persist (or clear) the reminder pause expiry and notify listeners."""
        with self.lock:
            if paused_until is None:
                self.conn.execute("DELETE FROM app_state WHERE key = 'paused_until'")
            else:
                stamp = paused_until.replace(microsecond=0).isoformat(timespec="seconds")
                self.conn.execute(
                    """
                    INSERT INTO app_state (key, value) VALUES ('paused_until', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (stamp,),
                )
            self.conn.commit()
        self._notify()

    def is_paused(self, now: Optional[datetime] = None) -> bool:
        paused_until = self.get_paused_until()
        if paused_until is None:
            return False
        return paused_until > (now or datetime.now())

    def due_pending(self, now: Optional[datetime] = None) -> list[sqlite3.Row]:
        """All currently due/overdue pending reminders."""
        stamp = (now or datetime.now()).replace(microsecond=0).isoformat(timespec="seconds")
        with self.lock:
            return self.conn.execute(
                """
                SELECT * FROM reminders
                WHERE status = 'pending' AND due_at IS NOT NULL AND due_at <= ?
                ORDER BY due_at ASC, id ASC
                """,
                (stamp,),
            ).fetchall()

    def all_pending(self) -> list[sqlite3.Row]:
        """Single unified list of pending entries: dated entries ordered by due_at, followed by undated entries."""
        with self.lock:
            return self.conn.execute(
                """
                SELECT * FROM reminders
                WHERE status = 'pending'
                ORDER BY CASE WHEN due_at IS NULL THEN 1 ELSE 0 END ASC,
                         due_at ASC,
                         id ASC
                """
            ).fetchall()

    def recent_completed(self, limit: int = 30) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(
                """
                SELECT * FROM reminders
                WHERE status = 'completed'
                ORDER BY completed_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    def clear_completed(self) -> int:
        """Delete only completed entries in one transaction; pending/recurring rows are untouched."""
        with self.lock:
            cur = self.conn.execute("DELETE FROM reminders WHERE status = 'completed'")
            deleted = int(cur.rowcount) if cur.rowcount is not None and cur.rowcount > 0 else 0
            self.conn.commit()
        if deleted:
            self._notify()
        return deleted

    def import_entries(self, entries: list[dict[str, Optional[str]]]) -> int:
        """Insert pre-validated imported entries with fresh ids in one transaction.

        Existing rows are never modified or deleted; callers validate/sanitize each
        entry first (see ``parse_import_document``).
        """
        if not entries:
            return 0
        imported = 0
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for entry in entries:
                    self.conn.execute(
                        """
                        INSERT INTO reminders (
                            title, due_at, recurrence, created_at, status,
                            last_alerted_at, acknowledged_due_at, completed_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            entry["title"],
                            entry["due_at"],
                            entry["recurrence"],
                            entry["created_at"],
                            entry["status"],
                            entry["last_alerted_at"],
                            entry["acknowledged_due_at"],
                            entry["completed_at"],
                        ),
                    )
                    imported += 1
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        if imported:
            self._notify()
        return imported

    def act(
        self,
        reminder_id: int,
        action: str,
        now: Optional[datetime] = None,
        tz: Optional[tzinfo] = None,
    ) -> None:
        """Legacy helper supporting 'done' and reschedule presets."""
        if action == "done":
            self.complete(reminder_id, now=now)
        elif action in (
            "snooze",
            "snooze_10m",
            "snooze_1h",
            "this_evening",
            "tomorrow_morning",
            "tomorrow",
            "next_week",
        ):
            self.reschedule_preset(reminder_id, action, now=now, tz=tz)
        else:
            raise ValueError(f"Unsupported action: {action}")


# --- JSON Export / Import ---

@dataclass(frozen=True)
class ImportResult:
    imported: int
    skipped: int

    def summary(self) -> str:
        plural = "" if self.imported == 1 else "s"
        text = f"Imported {self.imported} reminder{plural}."
        if self.skipped:
            noun = "reminder" if self.skipped == 1 else "reminders"
            text += f" Skipped {self.skipped} malformed {noun}."
        return text


def export_reminders_data(store: "ReminderStore") -> dict[str, Any]:
    """Serialize every reminder row (pending + completed) into a versioned document."""
    with store.lock:
        rows = store.conn.execute("SELECT * FROM reminders ORDER BY id ASC").fetchall()
    reminders: list[dict[str, Any]] = []
    for row in rows:
        raw_recurrence = row["recurrence"]
        recurrence_value: Any = None
        if raw_recurrence:
            try:
                recurrence_value = json.loads(raw_recurrence)
            except Exception:
                recurrence_value = raw_recurrence
        reminders.append(
            {
                "title": row["title"],
                "due_at": row["due_at"],
                "recurrence": recurrence_value,
                "status": row["status"],
                "created_at": row["created_at"],
                "last_alerted_at": row["last_alerted_at"],
                "acknowledged_due_at": row["acknowledged_due_at"],
                "completed_at": row["completed_at"],
            }
        )
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": datetime.now().replace(microsecond=0).isoformat(timespec="seconds"),
        "reminders": reminders,
    }


def export_reminders_to_file(store: "ReminderStore", path: Path) -> int:
    """Write all reminders as pretty-printed UTF-8 JSON; returns the exported count."""
    data = export_reminders_data(store)
    target = Path(path)
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return len(data["reminders"])


_RECURRENCE_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_ALLOWED_RECURRENCE_FREQS = ("daily", "weekdays", "weekly", "monthly", "yearly")


def _validate_import_datetime(value: Any, field_name: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be an ISO datetime string or null")
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field_name} is not a valid ISO datetime") from exc
    if parsed.tzinfo is not None:
        raise ValueError(f"{field_name} must be naive local time (no UTC offset)")
    return text


def _validate_import_recurrence(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception as exc:
            raise ValueError("recurrence is not valid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("recurrence must be an object or null")
    freq = value.get("freq")
    if freq not in _ALLOWED_RECURRENCE_FREQS:
        raise ValueError("recurrence.freq is invalid")
    interval = value.get("interval", 1)
    if isinstance(interval, bool) or not isinstance(interval, int) or interval < 1:
        raise ValueError("recurrence.interval must be a positive integer")
    weekday = value.get("weekday")
    if weekday is not None and (
        isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6
    ):
        raise ValueError("recurrence.weekday must be 0-6")
    day_of_month = value.get("day_of_month")
    if day_of_month is not None and (
        isinstance(day_of_month, bool)
        or not isinstance(day_of_month, int)
        or not 1 <= day_of_month <= 31
    ):
        raise ValueError("recurrence.day_of_month must be 1-31")
    month = value.get("month")
    if month is not None and (
        isinstance(month, bool) or not isinstance(month, int) or not 1 <= month <= 12
    ):
        raise ValueError("recurrence.month must be 1-12")
    time_str = value.get("time", "09:00")
    if not isinstance(time_str, str) or not _RECURRENCE_TIME_RE.match(time_str):
        raise ValueError("recurrence.time must be HH:MM")
    rule = RecurrenceRule(
        freq=freq,
        interval=interval,
        weekday=weekday,
        day_of_month=day_of_month,
        month=month,
        time_str=time_str,
    )
    return rule.to_json()


def _normalize_import_entry(item: Any) -> Optional[dict[str, Optional[str]]]:
    if not isinstance(item, dict):
        return None
    title = item.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    status = item.get("status")
    if status not in ("pending", "completed"):
        return None
    try:
        created_at = _validate_import_datetime(item.get("created_at"), "created_at")
        if created_at is None:
            return None
        due_at = _validate_import_datetime(item.get("due_at"), "due_at")
        last_alerted_at = _validate_import_datetime(
            item.get("last_alerted_at"), "last_alerted_at"
        )
        acknowledged_due_at = _validate_import_datetime(
            item.get("acknowledged_due_at"), "acknowledged_due_at"
        )
        completed_at = _validate_import_datetime(item.get("completed_at"), "completed_at")
        recurrence_json = _validate_import_recurrence(item.get("recurrence"))
    except ValueError:
        return None
    return {
        "title": title.strip(),
        "due_at": due_at,
        "recurrence": recurrence_json,
        "status": status,
        "created_at": created_at,
        "last_alerted_at": last_alerted_at,
        "acknowledged_due_at": acknowledged_due_at,
        "completed_at": completed_at,
    }


def parse_import_document(raw_text: str) -> tuple[list[dict[str, Optional[str]]], int]:
    """Validate an export document; returns (valid normalized entries, skipped count).

    Raises ``ValueError`` for invalid JSON or incompatible document schema/version.
    Individually malformed entries inside a valid document are skipped and counted.
    """
    try:
        data = json.loads(raw_text)
    except Exception as exc:
        raise ValueError(f"Not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Invalid QuickRemind export: expected a JSON object.")
    if data.get("format") != EXPORT_FORMAT:
        raise ValueError("Invalid QuickRemind export: missing or unrecognized format.")
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != EXPORT_VERSION:
        raise ValueError(
            f"Unsupported QuickRemind export version {version!r} (expected {EXPORT_VERSION})."
        )
    raw_reminders = data.get("reminders")
    if not isinstance(raw_reminders, list):
        raise ValueError("Invalid QuickRemind export: 'reminders' must be a list.")
    valid: list[dict[str, Optional[str]]] = []
    skipped = 0
    for item in raw_reminders:
        normalized = _normalize_import_entry(item)
        if normalized is None:
            skipped += 1
        else:
            valid.append(normalized)
    return valid, skipped


def import_reminders_from_file(store: "ReminderStore", path: Path) -> ImportResult:
    """Validate and import reminders from a JSON export without touching existing rows.

    A daily backup is triggered before inserting; valid entries receive fresh ids in one
    transaction and malformed entries are skipped.
    """
    raw_text = Path(path).read_text(encoding="utf-8")
    entries, skipped = parse_import_document(raw_text)
    store.ensure_daily_backup()
    imported = store.import_entries(entries)
    return ImportResult(imported=imported, skipped=skipped)
