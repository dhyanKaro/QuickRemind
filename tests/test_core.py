from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time as time_mod
import unittest
from unittest import mock
from datetime import datetime, time, timedelta
from pathlib import Path

try:
    from zoneinfo import ZoneInfo

    EASTERN = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - missing IANA timezone data
    EASTERN = None

# Use Qt's offscreen backend so automated tests never disturb the desktop or steal focus.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import core  # noqa: E402

APP_PATH = ROOT_DIR / "app.pyw"
loader = importlib.machinery.SourceFileLoader("quickremind_app", str(APP_PATH))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)

# Keep generated checkbox PNGs out of the real %LOCALAPPDATA%\QuickRemind directory.
_TEST_CHECK_IMAGE_DIR = tempfile.TemporaryDirectory(prefix="quickremind-check-")
app._CHECK_IMAGE_DIR = Path(_TEST_CHECK_IMAGE_DIR.name)


def _qapp():
    inst = app.QApplication.instance()
    if inst is None:
        inst = app.QApplication([])
    return inst


def _pump(qapp, predicate, timeout: float = 2.5) -> bool:
    deadline = time_mod.time() + timeout
    while time_mod.time() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time_mod.sleep(0.01)
    qapp.processEvents()
    return predicate()


class NaturalDateParsingTests(unittest.TestCase):
    def setUp(self) -> None:
        # Sunday, Dec 27, 2026 at 4:00 PM local time
        self.now = datetime(2026, 12, 27, 16, 0, 0)

    # --- Relative Dates ---

    def test_in_ten_minutes(self) -> None:
        entry = core.parse_entry("Check the oven in 10 minutes", self.now)
        self.assertEqual(entry.title, "Check the oven")
        self.assertEqual(entry.due_at, datetime(2026, 12, 27, 16, 10, 0))
        self.assertIsNone(entry.recurrence)

    def test_in_two_hours(self) -> None:
        entry = core.parse_entry("Call mom in two hours", self.now)
        self.assertEqual(entry.title, "Call mom")
        self.assertEqual(entry.due_at, datetime(2026, 12, 27, 18, 0, 0))

    def test_compact_hour_abbreviation(self) -> None:
        entry = core.parse_entry("Call mom in 24h", self.now)
        self.assertEqual(entry.title, "Call mom")
        self.assertEqual(entry.due_at, datetime(2026, 12, 28, 16, 0, 0))
        self.assertEqual(entry.matched_spans, ((9, 15),))

        spaced = core.parse_entry("Call mom in 24 h", self.now)
        self.assertEqual(spaced.title, "Call mom")
        self.assertEqual(spaced.due_at, datetime(2026, 12, 28, 16, 0, 0))
        self.assertEqual(spaced.matched_spans, ((9, 16),))

        from_now = core.parse_entry("Check oven 2h from now", self.now)
        self.assertEqual(from_now.title, "Check oven")
        self.assertEqual(from_now.due_at, datetime(2026, 12, 27, 18, 0, 0))

        half = core.parse_entry("Check oven in 2h and a half", self.now)
        self.assertEqual(half.title, "Check oven")
        self.assertEqual(half.due_at, datetime(2026, 12, 27, 18, 30, 0))

        # Elapsed sub-day shorthand is preserved by dialogs instead of using the fallback time.
        self.assertEqual(
            core.parse_date_input("in 24h", now=self.now, fallback_time=time(9, 0)),
            datetime(2026, 12, 28, 16, 0, 0),
        )

    def test_in_ten_days(self) -> None:
        entry = core.parse_entry("Call John in 10 days.", self.now)
        self.assertEqual(entry.title, "Call John")
        self.assertEqual(entry.due_at, datetime(2027, 1, 6, 9, 0, 0))

    def test_after_two_weeks(self) -> None:
        entry = core.parse_entry("Dentist after two weeks.", self.now)
        self.assertEqual(entry.title, "Dentist")
        self.assertEqual(entry.due_at, datetime(2027, 1, 10, 9, 0, 0))

    def test_twenty_one_days(self) -> None:
        entry = core.parse_entry("Send the draft in twenty one days", self.now)
        self.assertEqual(entry.title, "Send the draft")
        self.assertEqual(entry.due_at, datetime(2027, 1, 17, 9, 0, 0))

    def test_in_six_months(self) -> None:
        entry = core.parse_entry("Replace filter in 6 months", self.now)
        self.assertEqual(entry.title, "Replace filter")
        self.assertEqual(entry.due_at, datetime(2027, 6, 27, 9, 0, 0))

    def test_next_year(self) -> None:
        entry = core.parse_entry("Book the trip next year.", self.now)
        self.assertEqual(entry.title, "Book the trip")
        self.assertEqual(entry.due_at, datetime(2027, 1, 1, 9, 0, 0))

    def test_hour_and_a_half_uses_elapsed_time(self) -> None:
        e1 = core.parse_entry("Call mom in an hour and a half", self.now)
        self.assertEqual(e1.title, "Call mom")
        self.assertEqual(e1.due_at, datetime(2026, 12, 27, 17, 30, 0))

        e2 = core.parse_entry("Take pill an hour and a half from now", self.now)
        self.assertEqual(e2.title, "Take pill")
        self.assertEqual(e2.due_at, datetime(2026, 12, 27, 17, 30, 0))

        e3 = core.parse_entry("Water plants after two hours and a half", self.now)
        self.assertEqual(e3.title, "Water plants")
        self.assertEqual(e3.due_at, datetime(2026, 12, 27, 18, 30, 0))

    def test_relative_duration_from_now(self) -> None:
        e1 = core.parse_entry("Call mom 2 hours from now", self.now)
        self.assertEqual(e1.title, "Call mom")
        self.assertEqual(e1.due_at, datetime(2026, 12, 27, 18, 0, 0))

        e2 = core.parse_entry("Check oven in 2 hours from now", self.now)
        self.assertEqual(e2.title, "Check oven")
        self.assertEqual(e2.due_at, datetime(2026, 12, 27, 18, 0, 0))

        # Longer units keep the same calendar-day semantics as "in 3 days".
        e3 = core.parse_entry("Pay rent 3 days from now", self.now)
        self.assertEqual(e3.title, "Pay rent")
        self.assertEqual(e3.due_at, datetime(2026, 12, 30, 9, 0, 0))

    def test_unanchored_duration_phrases_stay_undated(self) -> None:
        entry = core.parse_entry("The film ran an hour and a half", self.now)
        self.assertEqual(entry.title, "The film ran an hour and a half")
        self.assertIsNone(entry.due_at)
        self.assertEqual(entry.matched_spans, ())

    def test_dialog_input_keeps_relative_subday_times(self) -> None:
        # Choose Date / reschedule must not overwrite an elapsed relative time with the old due time.
        self.assertEqual(
            core.parse_date_input("in an hour and a half", now=self.now, fallback_time=time(9, 0)),
            datetime(2026, 12, 27, 17, 30, 0),
        )
        self.assertEqual(
            core.parse_date_input("2 hours from now", now=self.now, fallback_time=time(9, 0)),
            datetime(2026, 12, 27, 18, 0, 0),
        )
        # Calendar-day phrases still keep the fallback time.
        self.assertEqual(
            core.parse_date_input("in 3 days", now=self.now, fallback_time=time(9, 0)),
            datetime(2026, 12, 30, 9, 0, 0),
        )
        self.assertEqual(
            core.parse_date_input("on the 15th", now=self.now, fallback_time=time(14, 30)),
            datetime(2027, 1, 15, 14, 30, 0),
        )
        self.assertEqual(
            core.parse_date_input("end of month", now=self.now, fallback_time=time(14, 30)),
            datetime(2026, 12, 31, 14, 30, 0),
        )

    # --- Calendar Dates ---

    def test_month_day_rolls_to_next_future_occurrence(self) -> None:
        # Dec 3 already passed on Dec 27, 2026 -> rolls to Dec 3, 2027
        entry = core.parse_entry("Renew passport December 3rd.", self.now)
        self.assertEqual(entry.title, "Renew passport")
        self.assertEqual(entry.due_at, datetime(2027, 12, 3, 9, 0, 0))

    def test_month_day_with_explicit_year(self) -> None:
        entry = core.parse_entry("Renew passport December 3rd, 2027", self.now)
        self.assertEqual(entry.title, "Renew passport")
        self.assertEqual(entry.due_at, datetime(2027, 12, 3, 9, 0, 0))

    def test_day_of_month_rolls_to_next_future_occurrence(self) -> None:
        # Dec 27 -> "on the 15th" is next month's 15th at the default 9:00 AM.
        entry = core.parse_entry("Pay bill on the 15th", self.now)
        self.assertEqual(entry.title, "Pay bill")
        self.assertEqual(entry.due_at, datetime(2027, 1, 15, 9, 0, 0))

        with_time = core.parse_entry("Pay bill on the 15th at 6pm", self.now)
        self.assertEqual(with_time.title, "Pay bill")
        self.assertEqual(with_time.due_at, datetime(2027, 1, 15, 18, 0, 0))

        # Same-day 9:00 AM still in the future -> today; already passed -> next month.
        self.assertEqual(
            core.parse_entry("Pay bill on the 15th", datetime(2026, 12, 15, 8, 0)).due_at,
            datetime(2026, 12, 15, 9, 0, 0),
        )
        self.assertEqual(
            core.parse_entry("Pay bill on the 15th", datetime(2026, 12, 15, 10, 0)).due_at,
            datetime(2027, 1, 15, 9, 0, 0),
        )

    def test_day_of_month_skips_months_without_that_day(self) -> None:
        # February has no 31st, so "on the 31st" in February means March 31st.
        entry = core.parse_entry("Report on the 31st", datetime(2027, 2, 10, 10, 0))
        self.assertEqual(entry.title, "Report")
        self.assertEqual(entry.due_at, datetime(2027, 3, 31, 9, 0, 0))

    def test_bare_ordinal_without_on_is_not_a_date(self) -> None:
        for text in ("Ranked 15th overall", "See you the 15th"):
            with self.subTest(text=text):
                entry = core.parse_entry(text, self.now)
                self.assertEqual(entry.title, text)
                self.assertIsNone(entry.due_at)

    def test_end_of_month_uses_last_day_of_current_month(self) -> None:
        entry = core.parse_entry("Review budget end of month", self.now)
        self.assertEqual(entry.title, "Review budget")
        self.assertEqual(entry.due_at, datetime(2026, 12, 31, 9, 0, 0))

        the_end = core.parse_entry("Review budget at the end of the month at 5pm", self.now)
        self.assertEqual(the_end.title, "Review budget")
        self.assertEqual(the_end.due_at, datetime(2026, 12, 31, 17, 0, 0))

    def test_end_of_month_rolls_forward_once_its_time_has_passed(self) -> None:
        # On the last day: 9:00 AM still ahead -> today; already passed -> end of next month.
        self.assertEqual(
            core.parse_entry("Review budget end of month", datetime(2026, 12, 31, 8, 0)).due_at,
            datetime(2026, 12, 31, 9, 0, 0),
        )
        self.assertEqual(
            core.parse_entry("Review budget end of month", datetime(2026, 12, 31, 10, 0)).due_at,
            datetime(2027, 1, 31, 9, 0, 0),
        )
        # February ends on the 28th in 2027.
        self.assertEqual(
            core.parse_entry("Review budget end of month", datetime(2027, 2, 10, 10, 0)).due_at,
            datetime(2027, 2, 28, 9, 0, 0),
        )

    def test_slash_calendar_date(self) -> None:
        entry = core.parse_entry("Submit renewal 12/03/2027", self.now, date_order="MDY")
        self.assertEqual(entry.title, "Submit renewal")
        self.assertEqual(entry.due_at, datetime(2027, 12, 3, 9, 0, 0))
        self.assertIn("Assumes MM/DD", entry.notes)

    def test_slash_dates_follow_injected_locale_order(self) -> None:
        mdy = core.parse_entry("Submit renewal 12/03/2027", self.now, date_order="MDY")
        self.assertEqual(mdy.due_at, datetime(2027, 12, 3, 9, 0, 0))
        self.assertIn("Assumes MM/DD", mdy.notes)

        dmy = core.parse_entry("Submit renewal 12/03/2027", self.now, date_order="DMY")
        self.assertEqual(dmy.due_at, datetime(2027, 3, 12, 9, 0, 0))
        self.assertIn("Assumes DD/MM", dmy.notes)

        # Year-less ambiguous dates use the locale order and roll forward if passed.
        self.assertEqual(
            core.parse_entry("Renew 12/03", self.now, date_order="MDY").due_at,
            datetime(2027, 12, 3, 9, 0, 0),
        )
        self.assertEqual(
            core.parse_entry("Renew 12/03", self.now, date_order="DMY").due_at,
            datetime(2027, 3, 12, 9, 0, 0),
        )
        self.assertEqual(
            core.parse_date_input("12/03/2027", now=self.now, date_order="DMY"),
            datetime(2027, 3, 12, 9, 0, 0),
        )

    def test_slash_unambiguous_and_invalid_dates(self) -> None:
        for order in ("MDY", "DMY"):
            with self.subTest(order=order):
                cross = core.parse_entry("Delivery 25/12/2027", self.now, date_order=order)
                self.assertEqual(cross.due_at, datetime(2027, 12, 25, 9, 0, 0))
                self.assertEqual(cross.notes, ())
                cross2 = core.parse_entry("Delivery 12/25/2027", self.now, date_order=order)
                self.assertEqual(cross2.due_at, datetime(2027, 12, 25, 9, 0, 0))
                self.assertEqual(cross2.notes, ())
                # Unambiguous year-less date rolls to next future occurrence.
                self.assertEqual(
                    core.parse_entry("Delivery 25/12", self.now, date_order=order).due_at,
                    datetime(2027, 12, 25, 9, 0, 0),
                )

        for text in ("Bad 31/02/2027", "Bad 02/31/2027", "Bad 13/13/2027", "Bad 25/25/2027"):
            for order in ("MDY", "DMY"):
                with self.subTest(text=text, order=order):
                    entry = core.parse_entry(text, self.now, date_order=order)
                    self.assertIsNone(entry.due_at)
                    self.assertEqual(entry.matched_spans, ())

    def test_ambiguous_slash_date_preview_note(self) -> None:
        entry = core.parse_entry("Submit renewal 12/03/2027", self.now, date_order="DMY")
        self.assertIn("Assumes DD/MM", entry.preview_text(self.now))
        self.assertEqual(entry.title, "Submit renewal")
        # Unambiguous dates never add an assumption note.
        self.assertEqual(
            core.parse_entry("Delivery 25/12/2027", self.now, date_order="MDY").notes, ()
        )

    def test_second_date_phrase_kept_in_title_with_note(self) -> None:
        entry = core.parse_entry(
            "Submit 12/03/2027 or 12/04/2027", self.now, date_order="MDY"
        )
        self.assertEqual(entry.due_at, datetime(2027, 12, 3, 9, 0, 0))
        self.assertIn("12/04/2027", entry.title)
        self.assertIn("Another date-like phrase was kept in the text", entry.notes)
        self.assertIn("Assumes MM/DD", entry.notes)
        self.assertIn("Another date-like phrase was kept in the text", entry.preview_text(self.now))

        single = core.parse_entry("Submit 12/03/2027", self.now, date_order="MDY")
        self.assertNotIn("Another date-like phrase was kept in the text", single.notes)

    def test_short_date_order_detection_and_cache(self) -> None:
        self.assertEqual(core.infer_short_date_order("dd/MM/yyyy"), "DMY")
        self.assertEqual(core.infer_short_date_order("M/d/yyyy"), "MDY")
        self.assertEqual(core.infer_short_date_order("yyyy-MM-dd"), "MDY")
        self.assertEqual(core.infer_short_date_order("'day' d/M/yyyy"), "DMY")
        self.assertIsNone(core.infer_short_date_order("yyyy"))

        core.reset_short_date_order_cache()
        try:
            with mock.patch.object(core, "_detect_windows_short_date_order", return_value="DMY") as detect:
                self.assertEqual(core.get_short_date_order(), "DMY")
                self.assertEqual(core.get_short_date_order(), "DMY")
                self.assertEqual(detect.call_count, 1)
        finally:
            core.reset_short_date_order_cache()

        core.reset_short_date_order_cache()
        try:
            with mock.patch.object(core, "_read_windows_short_date_pattern", side_effect=OSError("no registry")):
                self.assertEqual(core._detect_windows_short_date_order(), "MDY")
        finally:
            core.reset_short_date_order_cache()

    def test_iso_calendar_date_with_time(self) -> None:
        entry = core.parse_entry("Submit form 2027-01-12 at 3:30pm", self.now)
        self.assertEqual(entry.title, "Submit form")
        self.assertEqual(entry.due_at, datetime(2027, 1, 12, 15, 30, 0))

    def test_tomorrow_and_weekdays(self) -> None:
        e1 = core.parse_entry("Pay rent tomorrow at 9am.", self.now)
        self.assertEqual(e1.title, "Pay rent")
        self.assertEqual(e1.due_at, datetime(2026, 12, 28, 9, 0, 0))

        e2 = core.parse_entry("Pick up the package next Friday.", self.now)
        self.assertEqual(e2.title, "Pick up the package")
        self.assertEqual(e2.due_at, datetime(2027, 1, 1, 9, 0, 0))

        e3 = core.parse_entry("Plan sprint next Monday", self.now)
        self.assertEqual(e3.title, "Plan sprint")
        self.assertEqual(e3.due_at, datetime(2026, 12, 28, 9, 0, 0))

    # --- Times & Time-of-day ---

    def test_weekday_with_minute_time(self) -> None:
        entry = core.parse_entry("Client call Friday at 3:30pm", self.now)
        self.assertEqual(entry.title, "Client call")
        self.assertEqual(entry.due_at, datetime(2027, 1, 1, 15, 30, 0))

    def test_time_of_day_words(self) -> None:
        entry = core.parse_entry("Read article next Tuesday evening", self.now)
        self.assertEqual(entry.title, "Read article")
        self.assertEqual(entry.due_at, datetime(2026, 12, 29, 18, 0, 0))

    def test_time_of_day_qualifies_bare_clock_time(self) -> None:
        # "evening at 8" -> 8 PM (a bare "at 8" alone still means 8 AM), and the
        # qualifier is stripped from the title instead of being left behind.
        e1 = core.parse_entry("Dinner Friday evening at 8", self.now)
        self.assertEqual(e1.title, "Dinner")
        self.assertEqual(e1.due_at, datetime(2027, 1, 1, 20, 0, 0))

        e2 = core.parse_entry("Client call Friday morning at 9", self.now)
        self.assertEqual(e2.title, "Client call")
        self.assertEqual(e2.due_at, datetime(2027, 1, 1, 9, 0, 0))

        e3 = core.parse_entry("Call mom at 8 in the evening", self.now)
        self.assertEqual(e3.title, "Call mom")
        self.assertEqual(e3.due_at, datetime(2026, 12, 27, 20, 0, 0))

        # An explicit am/pm clock is already exact; the qualifier is simply consumed.
        e4 = core.parse_entry("Dinner Friday evening at 8pm", self.now)
        self.assertEqual(e4.title, "Dinner")
        self.assertEqual(e4.due_at, datetime(2027, 1, 1, 20, 0, 0))

    def test_midnight_time_phrase(self) -> None:
        # 4:00 PM now -> "at midnight" means the next midnight (start of tomorrow).
        e1 = core.parse_entry("Submit form at midnight", self.now)
        self.assertEqual(e1.title, "Submit form")
        self.assertEqual(e1.due_at, datetime(2026, 12, 28, 0, 0, 0))

        e2 = core.parse_entry("Pay the invoice tomorrow at midnight", self.now)
        self.assertEqual(e2.title, "Pay the invoice")
        self.assertEqual(e2.due_at, datetime(2026, 12, 28, 0, 0, 0))

    def test_noon_and_tonight(self) -> None:
        e1 = core.parse_entry("Pay the invoice tomorrow at noon", self.now)
        self.assertEqual(e1.title, "Pay the invoice")
        self.assertEqual(e1.due_at, datetime(2026, 12, 28, 12, 0, 0))

        e2 = core.parse_entry("Take out recycling tonight", self.now)
        self.assertEqual(e2.title, "Take out recycling")
        self.assertEqual(e2.due_at, datetime(2026, 12, 27, 20, 0, 0))

    def test_short_am_pm_suffixes(self) -> None:
        # 4:00 PM now -> "at 10p" is today at 10 PM; "at 9a" has passed -> tomorrow at 9 AM.
        e1 = core.parse_entry("Call mom at 10p", self.now)
        self.assertEqual(e1.title, "Call mom")
        self.assertEqual(e1.due_at, datetime(2026, 12, 27, 22, 0, 0))
        self.assertEqual(e1.matched_spans, ((9, 15),))

        e2 = core.parse_entry("Standup at 9a", self.now)
        self.assertEqual(e2.title, "Standup")
        self.assertEqual(e2.due_at, datetime(2026, 12, 28, 9, 0, 0))
        self.assertEqual(e2.matched_spans, ((8, 13),))

        e3 = core.parse_entry("Meeting tomorrow at 10:30p", self.now)
        self.assertEqual(e3.title, "Meeting")
        self.assertEqual(e3.due_at, datetime(2026, 12, 28, 22, 30, 0))

        # Noon/midnight and uppercase suffixes follow the regular 12-hour rules.
        self.assertEqual(
            core.parse_entry("Lunch at 12p", self.now).due_at,
            datetime(2026, 12, 28, 12, 0, 0),
        )
        self.assertEqual(
            core.parse_entry("Reset at 12A", self.now).due_at,
            datetime(2026, 12, 28, 0, 0, 0),
        )
        self.assertEqual(
            core.parse_entry("Dinner Friday evening at 8p", self.now).due_at,
            datetime(2027, 1, 1, 20, 0, 0),
        )

        # Single-letter suffixes must be attached to the time, so plain numbers stay undated.
        plain = core.parse_entry("Call 10 people", self.now)
        self.assertEqual(plain.title, "Call 10 people")
        self.assertIsNone(plain.due_at)

    def test_time_only_today_vs_tomorrow(self) -> None:
        # 4:00 PM now -> "at 6pm" is today at 6pm; "at 9am" has passed -> tomorrow at 9am
        e1 = core.parse_entry("Stretch at 6pm", self.now)
        self.assertEqual(e1.title, "Stretch")
        self.assertEqual(e1.due_at, datetime(2026, 12, 27, 18, 0, 0))

        e2 = core.parse_entry("Standup at 9am", self.now)
        self.assertEqual(e2.title, "Standup")
        self.assertEqual(e2.due_at, datetime(2026, 12, 28, 9, 0, 0))

    # --- Undated Entries & Ambiguity Guards ---

    def test_undated_entries_are_allowed_and_preserved(self) -> None:
        for text in (
            "Call the dentist",
            "“Simplicity is prerequisite for reliability.” \u2014 Edsger Dijkstra",
            "May we live in interesting times",
            "Read Meditations by Marcus Aurelius",
            "Good morning quote idea",
        ):
            entry = core.parse_entry(text, self.now)
            self.assertEqual(entry.title, text)
            self.assertIsNone(entry.due_at)
            self.assertIsNone(entry.recurrence)

    def test_empty_input_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            core.parse_entry("   ", self.now)

    # --- Inline Highlight Spans (for live TickTick-style UI highlighting) ---

    def test_matched_spans_cover_exact_input_substrings(self) -> None:
        cases = [
            ("in 5 minutes go to the dentist", ["in 5 minutes"]),
            ("Pay rent tomorrow at 9am.", ["tomorrow", "at 9am"]),
            ("Review goals every Monday at 10am", ["every Monday", "at 10am"]),
            ("Renew passport December 3rd, 2027", ["December 3rd, 2027"]),
            ("  Book trip next Friday  ", ["next Friday"]),
            ("Submit form 2027-01-12 at 3:30pm", ["2027-01-12", "at 3:30pm"]),
            ("Call mom at 6pm", ["at 6pm"]),
            ("Call mom at 10p", ["at 10p"]),
            ("Standup at 9a", ["at 9a"]),
            ("Call mom in an hour and a half", ["in an hour and a half"]),
            ("Call mom 2 hours from now", ["2 hours from now"]),
            ("Call mom in 24h", ["in 24h"]),
            ("Dinner Friday evening at 8", ["Friday", "evening at 8"]),
            ("Pay the invoice tomorrow at midnight", ["tomorrow", "at midnight"]),
            ("Pay bill on the 15th at 6pm", ["on the 15th", "at 6pm"]),
            ("Review budget end of month", ["end of month"]),
            ("Just a plain note", []),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                entry = core.parse_entry(text, self.now)
                extracted = [text[s:e] for s, e in entry.matched_spans]
                self.assertEqual(extracted, expected)


class RecurrenceParsingAndLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        # Sunday, Dec 27, 2026 at 4:00 PM
        self.now = datetime(2026, 12, 27, 16, 0, 0)

    def test_recurring_expressions(self) -> None:
        e_day = core.parse_entry("Take vitamins every day", self.now)
        self.assertEqual(e_day.title, "Take vitamins")
        self.assertIsNotNone(e_day.recurrence)
        self.assertEqual(e_day.recurrence.freq, "daily")
        self.assertEqual(e_day.due_at, datetime(2026, 12, 28, 9, 0, 0))

        e_week = core.parse_entry("Water plants every week", self.now)
        self.assertEqual(e_week.title, "Water plants")
        self.assertEqual(e_week.recurrence.freq, "weekly")
        self.assertEqual(e_week.due_at, datetime(2027, 1, 3, 9, 0, 0))

        e_weekly = core.parse_entry("Backup photos weekly", self.now)
        self.assertEqual(e_weekly.title, "Backup photos")
        self.assertEqual(e_weekly.recurrence.freq, "weekly")
        self.assertEqual(e_weekly.due_at, datetime(2027, 1, 3, 9, 0, 0))

        e_mon = core.parse_entry("Review this document every Monday at 10am.", self.now)
        self.assertEqual(e_mon.title, "Review this document")
        self.assertEqual(e_mon.recurrence.freq, "weekly")
        self.assertEqual(e_mon.recurrence.weekday, 0)
        self.assertEqual(e_mon.recurrence.anchor_time, time(10, 0))
        self.assertEqual(e_mon.due_at, datetime(2026, 12, 28, 10, 0, 0))

        e_fri = core.parse_entry("Timesheet every Friday at 9am", self.now)
        self.assertEqual(e_fri.title, "Timesheet")
        self.assertEqual(e_fri.recurrence.weekday, 4)
        self.assertEqual(e_fri.due_at, datetime(2027, 1, 1, 9, 0, 0))

        e_sun = core.parse_entry("Read this quote every Sunday.", self.now)
        self.assertEqual(e_sun.title, "Read this quote")
        self.assertEqual(e_sun.recurrence.weekday, 6)
        # Today is Sunday 4pm (past 9am), so first occurrence is next Sunday Jan 3 at 9am
        self.assertEqual(e_sun.due_at, datetime(2027, 1, 3, 9, 0, 0))

        e_month = core.parse_entry("Show me this message every month", self.now)
        self.assertEqual(e_month.title, "Show me this message")
        self.assertEqual(e_month.recurrence.freq, "monthly")
        self.assertEqual(e_month.due_at, datetime(2027, 1, 27, 9, 0, 0))

        e_year = core.parse_entry("Check smoke alarms every year", self.now)
        self.assertEqual(e_year.title, "Check smoke alarms")
        self.assertEqual(e_year.recurrence.freq, "yearly")
        self.assertEqual(e_year.due_at, datetime(2027, 12, 27, 9, 0, 0))

    def test_completing_recurring_schedules_next_and_never_deletes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "recurring.sqlite3")
            try:
                parsed = core.parse_entry("Show me quote every Sunday at 9am", self.now)
                rid = store.add_parsed(parsed, now=self.now)

                # Fast-forward to Sunday Jan 3, 2027 at 10:15 AM (overdue)
                sunday_morning = datetime(2027, 1, 3, 10, 15, 0)
                due_rows = store.due_for_alert(sunday_morning)
                self.assertEqual([int(r["id"]) for r in due_rows], [rid])

                # Mark Done -> must remain pending and advance to Sunday Jan 10, 2027 at 9:00 AM
                next_due = store.complete(rid, now=sunday_morning)
                self.assertEqual(next_due, datetime(2027, 1, 10, 9, 0, 0))

                row = store.get(rid)
                self.assertIsNotNone(row)
                self.assertEqual(row["status"], "pending")
                self.assertEqual(datetime.fromisoformat(row["due_at"]), datetime(2027, 1, 10, 9, 0, 0))
                self.assertIsNotNone(row["recurrence"])
            finally:
                store.close()

    def test_rescheduling_recurring_occurrence_preserves_underlying_schedule(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "resched_recur.sqlite3")
            try:
                # Every Monday at 10:00 AM -> first due Monday Dec 28, 2026 at 10:00 AM
                parsed = core.parse_entry("Review goals every Monday at 10am", self.now)
                rid = store.add_parsed(parsed, now=self.now)

                # On Monday Dec 28 at 10:05 AM, user clicks "Tomorrow" (moves current occurrence to Tue Dec 29 10am)
                mon_due = datetime(2026, 12, 28, 10, 5, 0)
                moved = store.reschedule_preset(rid, "tomorrow", now=mon_due)
                self.assertEqual(moved, datetime(2026, 12, 29, 10, 0, 0))

                row = store.get(rid)
                self.assertEqual(row["status"], "pending")
                rule = core.RecurrenceRule.from_json(row["recurrence"])
                self.assertIsNotNone(rule)
                self.assertEqual(rule.weekday, 0)  # Still Monday!

                # On Tuesday Dec 29 at 11:00 AM, user completes it -> next occurrence returns to Monday Jan 4 at 10am
                tue_done = datetime(2026, 12, 29, 11, 0, 0)
                next_due = store.complete(rid, now=tue_done)
                self.assertEqual(next_due, datetime(2027, 1, 4, 10, 0, 0))
            finally:
                store.close()

    def test_daily_next_week_pauses_until_next_week_then_resumes_daily(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "daily_next_week.sqlite3")
            try:
                # Monday Dec 28, 2026 at 8:00 AM -> first due today at 9:00 AM
                monday_8am = datetime(2026, 12, 28, 8, 0, 0)
                parsed = core.parse_entry("Take vitamins every day at 9am", monday_8am)
                rid = store.add_parsed(parsed, now=monday_8am)
                self.assertEqual(
                    datetime.fromisoformat(store.get(rid)["due_at"]),
                    datetime(2026, 12, 28, 9, 0, 0),
                )

                # Monday 9:05 AM: popup is showing; user clicks "Next Week".
                monday_905 = datetime(2026, 12, 28, 9, 5, 0)
                moved = store.reschedule_preset(rid, "next_week", now=monday_905)
                self.assertEqual(moved, datetime(2027, 1, 4, 9, 0, 0))

                row = store.get(rid)
                self.assertEqual(row["status"], "pending")
                rule = core.RecurrenceRule.from_json(row["recurrence"])
                self.assertIsNotNone(rule)
                self.assertEqual(rule.freq, "daily")
                self.assertEqual(rule.anchor_time, time(9, 0))
                # Still a single entry: rescheduling never duplicates a recurring reminder.
                self.assertEqual(
                    store.conn.execute("SELECT COUNT(*) FROM reminders").fetchone()[0], 1
                )

                # Quiet Tue Dec 29 through Sun Jan 3; fires once on Mon Jan 4.
                self.assertEqual(store.due_for_alert(datetime(2026, 12, 29, 9, 5, 0)), [])
                self.assertEqual(store.due_for_alert(datetime(2027, 1, 3, 9, 5, 0)), [])
                next_monday_905 = datetime(2027, 1, 4, 9, 5, 0)
                self.assertEqual(
                    [int(r["id"]) for r in store.due_for_alert(next_monday_905)], [rid]
                )

                # Done on Mon Jan 4 resumes the daily cadence on Tue Jan 5 at 9:00 AM.
                next_due = store.complete(rid, now=next_monday_905)
                self.assertEqual(next_due, datetime(2027, 1, 5, 9, 0, 0))
                self.assertEqual(store.get(rid)["status"], "pending")
                self.assertEqual(
                    store.conn.execute("SELECT COUNT(*) FROM reminders").fetchone()[0], 1
                )
            finally:
                store.close()


class PersistenceAndRecoveryTests(unittest.TestCase):
    def test_sleep_and_restart_missed_reminder_recovery_and_duplicate_protection(self) -> None:
        """Simulates the exact laptop sleep scenario:
        1. Reminder scheduled for 2:00 PM.
        2. Laptop closes at 1:00 PM and sleeps past 2:00 PM.
        3. Laptop reopens at 4:00 PM -> reminder appears as overdue notification.
        4. No duplicate bombardment on normal subsequent polls.
        5. Closing popup without action keeps entry pending in list and recovers on next restart/resume.
        """
        with tempfile.TemporaryDirectory() as temp:
            db_file = Path(temp) / "sleep.sqlite3"
            store = core.ReminderStore(db_file)
            try:
                t_1pm = datetime(2026, 12, 27, 13, 0, 0)
                t_2pm = datetime(2026, 12, 27, 14, 0, 0)
                t_4pm = datetime(2026, 12, 27, 16, 0, 0)

                rid = store.add("Call the dentist", due=t_2pm, now=t_1pm)

                # At 1:00 PM, nothing is due
                self.assertEqual(store.due_for_alert(t_1pm), [])

                # Laptop sleeps from 1 PM -> 4 PM; Windows resumes at 4 PM (catch_up=True)
                woke_rows = store.due_for_alert(t_4pm, catch_up=True)
                self.assertEqual([int(r["id"]) for r in woke_rows], [rid])

                # 2 seconds later on normal background poll -> must NOT trigger duplicate notification
                poll_rows = store.due_for_alert(t_4pm + timedelta(seconds=2), catch_up=False)
                self.assertEqual(poll_rows, [])

                # User closes the popup without clicking Done or reschedule
                store.acknowledge_popup_closed([rid])
                # Entry MUST remain pending and overdue in the list
                self.assertEqual([int(r["id"]) for r in store.due_pending(t_4pm)], [rid])
                self.assertEqual([int(r["id"]) for r in store.all_pending()], [rid])
                # Must not bombard user on the very next poll tick
                self.assertEqual(store.due_for_alert(t_4pm + timedelta(minutes=1), catch_up=False), [])
            finally:
                store.close()

            # Now simulate application restart (or another sleep/resume cycle) at 5:00 PM
            t_5pm = datetime(2026, 12, 27, 17, 0, 0)
            restarted_store = core.ReminderStore(db_file)
            try:
                startup_catchup = restarted_store.due_for_alert(t_5pm, catch_up=True)
                self.assertEqual([int(r["id"]) for r in startup_catchup], [rid])

                # User clicks "Tomorrow" -> moves to Dec 28 at 2:00 PM, no longer overdue
                new_due = restarted_store.reschedule_preset(rid, "tomorrow", now=t_5pm)
                self.assertEqual(new_due, datetime(2026, 12, 28, 14, 0, 0))
                self.assertEqual(restarted_store.due_pending(t_5pm), [])

                # Next day at 2:01 PM, it alerts again properly
                next_day_due = datetime(2026, 12, 28, 14, 1, 0)
                alerted_again = restarted_store.due_for_alert(next_day_due, catch_up=False)
                self.assertEqual([int(r["id"]) for r in alerted_again], [rid])

                # User clicks "Done" -> completed
                restarted_store.complete(rid, now=next_day_due)
                self.assertEqual(restarted_store.all_pending(), [])
                self.assertEqual(len(restarted_store.recent_completed()), 1)
            finally:
                restarted_store.close()

    def test_reschedule_actions_and_choose_date(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "actions.sqlite3")
            try:
                now = datetime(2026, 12, 27, 14, 0, 0)
                rid = store.add("Pay electricity bill", due=now, now=now)

                # Snooze 10m
                d1 = store.reschedule_preset(rid, "snooze_10m", now=now)
                self.assertEqual(d1, datetime(2026, 12, 27, 14, 10, 0))

                # Next week (+7 days from the current 2:10 PM due time)
                d2 = store.reschedule_preset(rid, "next_week", now=now)
                self.assertEqual(d2, datetime(2027, 1, 3, 14, 10, 0))

                # Snooze 1 hour is elapsed from now, independent of the current due time
                d1h = store.reschedule_preset(rid, "snooze_1h", now=now)
                self.assertEqual(d1h, datetime(2026, 12, 27, 15, 0, 0))

                # Choose custom date via parse_date_input
                chosen = core.parse_date_input("2027-02-14 16:45", now=now)
                d3 = store.reschedule(rid, chosen)
                self.assertEqual(d3, datetime(2027, 2, 14, 16, 45, 0))
            finally:
                store.close()

    def test_this_evening_preset_time_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "evening.sqlite3", auto_backup=False)
            try:
                before = datetime(2026, 12, 27, 17, 59, 59)
                rid = store.add("Evening check", due=before, now=before)
                # Before 6:00 PM -> today at 6:00 PM
                self.assertEqual(
                    store.reschedule_preset(rid, "this_evening", now=before),
                    datetime(2026, 12, 27, 18, 0, 0),
                )
                # At or after 6:00 PM -> tomorrow at 9:00 AM
                at_6pm = datetime(2026, 12, 27, 18, 0, 0)
                self.assertEqual(
                    store.reschedule_preset(rid, "this_evening", now=at_6pm),
                    datetime(2026, 12, 28, 9, 0, 0),
                )
                after = datetime(2026, 12, 27, 18, 0, 1)
                self.assertEqual(
                    store.reschedule_preset(rid, "this_evening", now=after),
                    datetime(2026, 12, 28, 9, 0, 0),
                )
            finally:
                store.close()

    def test_snooze_menu_switches_to_tomorrow_morning_in_evening(self) -> None:
        before_evening = datetime(2026, 12, 27, 17, 59, 59)
        self.assertEqual(
            core.snooze_menu_presets(before_evening),
            (
                ("10 Minutes", "snooze_10m"),
                ("1 Hour", "snooze_1h"),
                ("This Evening", "this_evening"),
                ("Next Week", "next_week"),
            ),
        )
        for evening_time in (
            datetime(2026, 12, 27, 18, 0, 0),
            datetime(2026, 12, 27, 21, 30, 0),
        ):
            self.assertEqual(
                core.snooze_menu_presets(evening_time),
                (
                    ("10 Minutes", "snooze_10m"),
                    ("1 Hour", "snooze_1h"),
                    ("Tomorrow Morning", "tomorrow_morning"),
                    ("Next Week", "next_week"),
                ),
            )
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "tomorrow_morning.sqlite3", auto_backup=False)
            try:
                now = datetime(2026, 12, 27, 21, 30, 0)
                rid = store.add("Evening check", due=now, now=now)
                self.assertEqual(
                    store.reschedule_preset(rid, "tomorrow_morning", now=now),
                    datetime(2026, 12, 28, 9, 0, 0),
                )
                store.act(rid, "tomorrow_morning", now=now)
                self.assertEqual(store.get(rid)["due_at"], "2026-12-28T09:00:00")
            finally:
                store.close()

    def test_new_snooze_presets_preserve_recurrence_and_clear_alert_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "recur_snooze.sqlite3", auto_backup=False)
            try:
                early = datetime(2026, 12, 28, 8, 0, 0)
                parsed = core.parse_entry("Take medicine every day at 10am", early)
                rid = store.add_parsed(parsed, now=early)
                original_recurrence = store.get(rid)["recurrence"]
                self.assertIsNotNone(original_recurrence)

                # Alert fires and popup is dismissed -> alert/ack state set.
                due_time = datetime(2026, 12, 28, 10, 5, 0)
                self.assertEqual(
                    [int(r["id"]) for r in store.due_for_alert(due_time, catch_up=False)], [rid]
                )
                store.acknowledge_popup_closed([rid])
                alerted_row = store.get(rid)
                self.assertIsNotNone(alerted_row["last_alerted_at"])
                self.assertEqual(alerted_row["acknowledged_due_at"], alerted_row["due_at"])

                # 1 hour snooze clears alert/ack state and keeps recurrence unchanged.
                moved_1h = store.reschedule_preset(rid, "snooze_1h", now=due_time)
                self.assertEqual(moved_1h, datetime(2026, 12, 28, 11, 5, 0))
                row = store.get(rid)
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["due_at"], "2026-12-28T11:05:00")
                self.assertEqual(row["recurrence"], original_recurrence)
                self.assertIsNone(row["last_alerted_at"])
                self.assertIsNone(row["acknowledged_due_at"])
                rule = core.RecurrenceRule.from_json(row["recurrence"])
                self.assertEqual(rule.freq, "daily")
                self.assertEqual(rule.anchor_time, time(10, 0))
                # Done afterwards resumes the daily cadence at the anchored time.
                self.assertEqual(
                    store.complete(rid, now=datetime(2026, 12, 28, 11, 10, 0)),
                    datetime(2026, 12, 29, 10, 0, 0),
                )
            finally:
                store.close()

            # Weekly recurrence: This Evening preserves weekday/anchor and clears alert state.
            store = core.ReminderStore(Path(temp) / "weekly_evening.sqlite3", auto_backup=False)
            try:
                monday_early = datetime(2026, 12, 28, 8, 0, 0)  # Monday
                parsed = core.parse_entry("Review goals every Monday at 10am", monday_early)
                rid = store.add_parsed(parsed, now=monday_early)
                original_recurrence = store.get(rid)["recurrence"]
                due_time = datetime(2026, 12, 28, 10, 5, 0)
                store.due_for_alert(due_time, catch_up=False)
                store.acknowledge_popup_closed([rid])

                moved_evening = store.reschedule_preset(rid, "this_evening", now=due_time)
                self.assertEqual(moved_evening, datetime(2026, 12, 28, 18, 0, 0))
                row = store.get(rid)
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["recurrence"], original_recurrence)
                self.assertIsNone(row["last_alerted_at"])
                self.assertIsNone(row["acknowledged_due_at"])
                rule = core.RecurrenceRule.from_json(row["recurrence"])
                self.assertEqual(rule.weekday, 0)
                self.assertEqual(rule.anchor_time, time(10, 0))
                # Next Done returns to the weekly Monday 10am cadence.
                self.assertEqual(
                    store.complete(rid, now=datetime(2026, 12, 28, 18, 30, 0)),
                    datetime(2027, 1, 4, 10, 0, 0),
                )
            finally:
                store.close()

    def test_unified_list_ordering_and_crud(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "list.sqlite3")
            try:
                now = datetime(2026, 12, 27, 12, 0, 0)
                id_undated = store.add("Interesting quote to remember", due=None, now=now)
                id_later = store.add("Future item", due=now + timedelta(days=3), now=now)
                id_overdue = store.add("Overdue item", due=now - timedelta(hours=2), now=now)

                ordered_ids = [int(r["id"]) for r in store.all_pending()]
                # Overdue first, then upcoming chronologically, then undated
                self.assertEqual(ordered_ids, [id_overdue, id_later, id_undated])

                # Edit text and assign a date to undated item
                store.update_entry(id_undated, "Edited quote", now + timedelta(days=1), None)
                updated = store.get(id_undated)
                self.assertEqual(updated["title"], "Edited quote")
                self.assertEqual(
                    [int(r["id"]) for r in store.all_pending()],
                    [id_overdue, id_undated, id_later],
                )

                # Delete entry
                store.delete(id_later)
                self.assertIsNone(store.get(id_later))
            finally:
                store.close()

    def test_delete_and_restore_entry_preserves_exact_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "restore.sqlite3", auto_backup=False)
            try:
                t0 = datetime(2026, 12, 27, 12, 0, 0)
                due = datetime(2026, 12, 28, 9, 0, 0)
                rule = core.RecurrenceRule(freq="daily", time_str="09:00")
                rid = store.add("Exact restore", due=due, recurrence=rule, now=t0)
                store.due_for_alert(datetime(2026, 12, 29, 10, 0, 0), catch_up=True)
                store.acknowledge_popup_closed([rid])
                before = dict(store.get(rid))
                self.assertEqual(before["status"], "pending")
                self.assertIsNotNone(before["last_alerted_at"])
                self.assertEqual(before["acknowledged_due_at"], before["due_at"])

                store.delete(rid)
                self.assertIsNone(store.get(rid))
                self.assertEqual(store.restore_entry(before), rid)
                self.assertEqual(dict(store.get(rid)), before)

                done_id = store.add("Completed restore", due=due, now=t0)
                store.complete(done_id, now=datetime(2026, 12, 28, 9, 30, 0))
                done_before = dict(store.get(done_id))
                self.assertEqual(done_before["status"], "completed")
                self.assertIsNotNone(done_before["completed_at"])
                store.delete(done_id)
                self.assertEqual(store.restore_entry(done_before), done_id)
                self.assertEqual(dict(store.get(done_id)), done_before)
            finally:
                store.close()

    def test_clear_completed_deletes_only_completed_entries(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "clear_completed.sqlite3", auto_backup=False)
            try:
                t0 = datetime(2026, 12, 27, 12, 0, 0)
                pending_dated = store.add("Pending dated", due=t0 + timedelta(hours=1), now=t0)
                pending_undated = store.add("Pending undated", due=None, now=t0)
                rule = core.RecurrenceRule(freq="daily", time_str="09:00")
                recurring = store.add("Recurring daily", due=t0, recurrence=rule, now=t0)
                # Completing a recurring entry keeps it pending; clear must never touch it.
                store.complete(recurring, now=t0)
                done_a = store.add("Done A", due=t0, now=t0)
                done_b = store.add("Done B", due=t0 + timedelta(hours=2), now=t0)
                store.complete(done_a, now=t0 + timedelta(minutes=5))
                store.complete(done_b, now=t0 + timedelta(hours=3))
                self.assertEqual(len(store.recent_completed()), 2)

                calls: list[int] = []
                store.add_listener(lambda: calls.append(1))
                self.assertEqual(store.clear_completed(), 2)
                self.assertEqual(len(calls), 1)
                self.assertEqual(store.recent_completed(), [])
                self.assertIsNone(store.get(done_a))
                self.assertIsNone(store.get(done_b))
                remaining = {int(r["id"]) for r in store.all_pending()}
                self.assertEqual(remaining, {pending_dated, pending_undated, recurring})
                recurring_row = store.get(recurring)
                self.assertEqual(recurring_row["status"], "pending")
                self.assertEqual(recurring_row["recurrence"], rule.to_json())
                self.assertIsNotNone(recurring_row["due_at"])
                # Empty state is a no-op and does not notify listeners again.
                self.assertEqual(store.clear_completed(), 0)
                self.assertEqual(len(calls), 1)
            finally:
                store.close()

    def test_v1_schema_migration_preserves_data_and_creates_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "legacy.sqlite3"
            # Create exact v0.1.0 schema (with due_at NOT NULL and a 'dismissed' row)
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                """
                CREATE TABLE reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    last_alerted_at TEXT,
                    completed_at TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO reminders (title, due_at, created_at, status) VALUES (?, ?, ?, ?)",
                ("Legacy pending reminder", "2026-12-28T09:00:00", "2026-12-20T10:00:00", "pending"),
            )
            conn.execute(
                "INSERT INTO reminders (title, due_at, created_at, status, completed_at) VALUES (?, ?, ?, ?, ?)",
                ("Legacy dismissed reminder", "2026-12-21T09:00:00", "2026-12-20T10:00:00", "dismissed", "2026-12-21T09:05:00"),
            )
            conn.commit()
            conn.close()

            # Open with upgraded ReminderStore
            store = core.ReminderStore(db_path)
            try:
                backups = list(Path(temp).glob("legacy.backup-*.sqlite3"))
                self.assertEqual(len(backups), 1, "Expected automatic backup before schema migration")

                pending = store.all_pending()
                self.assertEqual(len(pending), 1)
                self.assertEqual(pending[0]["title"], "Legacy pending reminder")

                completed = store.recent_completed()
                self.assertEqual(len(completed), 1)
                self.assertEqual(completed[0]["title"], "Legacy dismissed reminder")

                # Verify undated entries now insert cleanly into migrated table
                undated_id = store.add("New undated thought after upgrade", due=None)
                self.assertIsNotNone(store.get(undated_id))
            finally:
                store.close()

    def test_daily_backup_creates_restorable_copy_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "daily.sqlite3"
            store = core.ReminderStore(db_path, auto_backup=False)
            try:
                store.add("Backup me", due=datetime(2026, 12, 30, 9, 0))
                backup = store.ensure_daily_backup(now=datetime(2026, 12, 28, 12, 0, 0))
                self.assertIsNotNone(backup)
                assert backup is not None
                self.assertEqual(backup.parent, Path(temp) / "backups")
                self.assertEqual(backup.name, "daily-20261228.sqlite3")
                self.assertTrue(backup.exists())

                check_conn = sqlite3.connect(str(backup))
                try:
                    rows = check_conn.execute("SELECT title FROM reminders").fetchall()
                finally:
                    check_conn.close()
                self.assertEqual([row[0] for row in rows], ["Backup me"])

                mtime = backup.stat().st_mtime_ns
                store.add("Added later same day")
                again = store.ensure_daily_backup(now=datetime(2026, 12, 28, 23, 59, 0))
                self.assertEqual(again, backup)
                self.assertEqual(backup.stat().st_mtime_ns, mtime)
                backup_files = list((Path(temp) / "backups").glob("daily-????????.sqlite3"))
                self.assertEqual(len(backup_files), 1)
            finally:
                store.close()

    def test_daily_backup_rotation_keeps_latest_seven_and_preserves_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "rotating.sqlite3"
            store = core.ReminderStore(db_path, auto_backup=False)
            try:
                store.add("Rotate me")
                backup_dir = Path(temp) / "backups"
                backup_dir.mkdir(parents=True, exist_ok=True)
                unrelated = backup_dir / "notes.txt"
                unrelated.write_text("keep", encoding="utf-8")
                migration_backup = backup_dir / "rotating.backup-20261201-120000.sqlite3"
                migration_backup.write_bytes(b"legacy")
                for day_num in range(1, 10):
                    result = store.ensure_daily_backup(now=datetime(2026, 12, day_num, 12, 0, 0))
                    self.assertIsNotNone(result)
                names = sorted(p.name for p in backup_dir.glob("rotating-????????.sqlite3"))
                self.assertEqual(
                    names,
                    [f"rotating-2026120{day}.sqlite3" for day in range(3, 10)],
                )
                self.assertTrue(unrelated.exists())
                self.assertTrue(migration_backup.exists())
            finally:
                store.close()

    def test_store_open_creates_todays_daily_backup_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "auto.sqlite3"
            store = core.ReminderStore(db_path)
            try:
                stamp = datetime.now().strftime("%Y%m%d")
                backup = Path(temp) / "backups" / f"auto-{stamp}.sqlite3"
                self.assertTrue(backup.exists())
                conn = sqlite3.connect(str(backup))
                try:
                    tables = {
                        row[0]
                        for row in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                finally:
                    conn.close()
                self.assertIn("reminders", tables)
            finally:
                store.close()

    def test_corrupt_database_restored_from_valid_daily_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "recover.sqlite3"
            store = core.ReminderStore(db_path, auto_backup=False)
            try:
                store.add("Keep pending", due=datetime(2026, 12, 30, 9, 0))
                done_id = store.add("Keep completed")
                store.complete(done_id, now=datetime(2026, 12, 28, 10, 0))
                store.add(
                    "Recurring task",
                    due=datetime(2027, 1, 1, 9, 0),
                    recurrence=core.RecurrenceRule(freq="daily", time_str="09:00"),
                )
                backup = store.ensure_daily_backup(now=datetime(2027, 1, 1, 12, 0, 0))
                self.assertIsNotNone(backup)
                assert backup is not None
            finally:
                store.close()

            corrupt_bytes = b"this is not a sqlite database\n" * 32
            db_path.write_bytes(corrupt_bytes)
            wal_path = Path(str(db_path) + "-wal")
            shm_path = Path(str(db_path) + "-shm")
            wal_path.write_bytes(b"garbage-wal")
            shm_path.write_bytes(b"garbage-shm")

            with mock.patch.object(core, "log_error") as log_mock:
                recovered = core.ReminderStore(db_path, auto_backup=False)
            try:
                self.assertEqual(recovered.recovered_from_backup, backup)
                pending = {row["title"] for row in recovered.all_pending()}
                self.assertEqual(pending, {"Keep pending", "Recurring task"})
                completed = [row["title"] for row in recovered.recent_completed()]
                self.assertEqual(completed, ["Keep completed"])
                recurring = next(r for r in recovered.all_pending() if r["title"] == "Recurring task")
                self.assertIsNotNone(core.RecurrenceRule.from_json(recurring["recurrence"]))

                # Corrupt main DB plus sidecars are preserved under timestamped .corrupt-* names.
                corrupt_files = sorted(Path(temp).glob("recover.corrupt-*"))
                self.assertEqual(len(corrupt_files), 3)
                corrupt_main = next(p for p in corrupt_files if p.name.endswith(".sqlite3"))
                self.assertEqual(corrupt_main.read_bytes(), corrupt_bytes)
                corrupt_wal = next(p for p in corrupt_files if p.name.endswith("-wal"))
                corrupt_shm = next(p for p in corrupt_files if p.name.endswith("-shm"))
                self.assertEqual(corrupt_wal.read_bytes(), b"garbage-wal")
                self.assertGreater(corrupt_shm.stat().st_size, 0)
                self.assertEqual(sorted(recovered.corrupt_files), corrupt_files)

                self.assertTrue(log_mock.called)
                message = str(log_mock.call_args.args[0])
                self.assertIn("recovered", message.lower())
                self.assertIn(str(backup), message)
            finally:
                recovered.close()

    def test_corrupt_database_falls_back_to_pre_migration_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "fallback.sqlite3"
            store = core.ReminderStore(db_path, auto_backup=False)
            try:
                store.add("From pre-migration backup", due=datetime(2027, 2, 1, 9, 0))
            finally:
                store.close()
            valid_pre = db_path.with_name("fallback.backup-20261227-120000.sqlite3")
            valid_pre.write_bytes(db_path.read_bytes())
            # A newer daily backup exists but is itself corrupt, so it must be skipped.
            backup_dir = Path(temp) / "backups"
            backup_dir.mkdir()
            invalid_daily = backup_dir / "fallback-20261228.sqlite3"
            invalid_daily.write_bytes(b"corrupt daily backup")

            db_path.write_bytes(b"corrupt main db")
            with mock.patch.object(core, "log_error") as log_mock:
                recovered = core.ReminderStore(db_path, auto_backup=False)
            try:
                self.assertEqual(recovered.recovered_from_backup, valid_pre)
                self.assertEqual(
                    [row["title"] for row in recovered.all_pending()],
                    ["From pre-migration backup"],
                )
                self.assertEqual(len(list(Path(temp).glob("fallback.corrupt-*.sqlite3"))), 1)
                self.assertTrue(invalid_daily.exists())
                self.assertIn("fallback.backup-20261227-120000", str(log_mock.call_args.args[0]))
            finally:
                recovered.close()

    def test_corrupt_database_without_valid_backup_raises_and_keeps_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "broken.sqlite3"
            store = core.ReminderStore(db_path, auto_backup=False)
            try:
                store.add("Will be inaccessible")
            finally:
                store.close()
            corrupt_bytes = b"corrupt-data-kept-intact" * 10
            db_path.write_bytes(corrupt_bytes)
            wal_path = Path(str(db_path) + "-wal")
            shm_path = Path(str(db_path) + "-shm")
            wal_path.write_bytes(b"keep-wal")
            shm_path.write_bytes(b"keep-shm")
            backup_dir = Path(temp) / "backups"
            backup_dir.mkdir()
            (backup_dir / "broken-20261228.sqlite3").write_bytes(b"also corrupt")

            with mock.patch.object(core, "log_error") as log_mock:
                with self.assertRaises(core.DatabaseCorruptionError) as ctx:
                    core.ReminderStore(db_path, auto_backup=False)

            self.assertIn("corrupt", str(ctx.exception).lower())
            self.assertIn("no valid backup", str(ctx.exception).lower())
            self.assertEqual(db_path.read_bytes(), corrupt_bytes)
            self.assertEqual(wal_path.read_bytes(), b"keep-wal")
            self.assertTrue(shm_path.exists())
            self.assertEqual(list(Path(temp).glob("broken.corrupt-*")), [])
            self.assertTrue(log_mock.called)
            self.assertIn("no valid backup", str(log_mock.call_args.args[0]).lower())

    def test_export_import_round_trip_preserves_all_fields_and_recurrence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            source_path = Path(temp) / "source.sqlite3"
            export_path = Path(temp) / "export.json"
            target_path = Path(temp) / "target.sqlite3"
            export_fields = {
                "title",
                "due_at",
                "recurrence",
                "status",
                "created_at",
                "last_alerted_at",
                "acknowledged_due_at",
                "completed_at",
            }
            source = core.ReminderStore(source_path, auto_backup=False)
            try:
                created = datetime(2026, 12, 29, 12, 0, 0)
                dated_id = source.add(
                    "Pending dated", due=datetime(2027, 1, 5, 9, 0), now=created
                )
                source.add(
                    "Recurring weekly",
                    due=datetime(2027, 2, 1, 10, 30),
                    recurrence=core.RecurrenceRule(
                        freq="weekly", interval=2, weekday=0, time_str="10:30"
                    ),
                    now=created,
                )
                done_id = source.add(
                    "Completed item", due=datetime(2026, 12, 20, 9, 0), now=created
                )
                source.complete(done_id, now=datetime(2026, 12, 21, 8, 15))
                source.add("Undated note", due=None, now=created)
                # Give the pending entry non-null alert/ack state to prove every field round-trips.
                alerted = source.due_for_alert(datetime(2027, 1, 5, 10, 0))
                self.assertEqual([int(r["id"]) for r in alerted], [dated_id])
                source.acknowledge_popup_closed([dated_id])
                with source.lock:
                    source_rows = [
                        dict(row)
                        for row in source.conn.execute("SELECT * FROM reminders ORDER BY id").fetchall()
                    ]
                count = core.export_reminders_to_file(source, export_path)
                self.assertEqual(count, 4)
            finally:
                source.close()

            document = json.loads(export_path.read_text(encoding="utf-8"))
            self.assertEqual(document["format"], core.EXPORT_FORMAT)
            self.assertEqual(document["version"], core.EXPORT_VERSION)
            self.assertIn("exported_at", document)
            self.assertEqual(len(document["reminders"]), 4)
            for item in document["reminders"]:
                self.assertEqual(set(item.keys()), export_fields)

            target = core.ReminderStore(target_path, auto_backup=False)
            try:
                result = core.import_reminders_from_file(target, export_path)
                self.assertEqual((result.imported, result.skipped), (4, 0))
                self.assertEqual(result.summary(), "Imported 4 reminders.")
                with target.lock:
                    imported_rows = [
                        dict(row)
                        for row in target.conn.execute("SELECT * FROM reminders ORDER BY id").fetchall()
                    ]
                self.assertEqual(len(imported_rows), 4)
                fields = [
                    "title",
                    "due_at",
                    "recurrence",
                    "status",
                    "created_at",
                    "last_alerted_at",
                    "acknowledged_due_at",
                    "completed_at",
                ]
                for source_row, imported_row in zip(source_rows, imported_rows):
                    for field in fields:
                        self.assertEqual(imported_row[field], source_row[field], field)
                recurring = next(r for r in imported_rows if r["title"] == "Recurring weekly")
                rule = core.RecurrenceRule.from_json(recurring["recurrence"])
                self.assertEqual(rule.freq, "weekly")
                self.assertEqual(rule.interval, 2)
                self.assertEqual(rule.weekday, 0)
                self.assertEqual(rule.time_str, "10:30")
                # Import triggered a daily backup first.
                backups = list((Path(temp) / "backups").glob("target-????????.sqlite3"))
                self.assertEqual(len(backups), 1)
            finally:
                target.close()

    def test_import_merges_with_existing_rows_using_fresh_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            source_path = Path(temp) / "merge_source.sqlite3"
            export_path = Path(temp) / "merge.json"
            target_path = Path(temp) / "merge_target.sqlite3"
            source = core.ReminderStore(source_path, auto_backup=False)
            try:
                source.add("Imported one", due=datetime(2027, 3, 1, 9, 0))
                source.add("Imported two")
                core.export_reminders_to_file(source, export_path)
            finally:
                source.close()

            target = core.ReminderStore(target_path, auto_backup=False)
            try:
                existing_id = target.add("Existing keep", due=datetime(2027, 2, 1, 8, 0))
                with target.lock:
                    existing_before = dict(
                        target.conn.execute(
                            "SELECT * FROM reminders WHERE id = ?", (existing_id,)
                        ).fetchone()
                    )
                result = core.import_reminders_from_file(target, export_path)
                self.assertEqual((result.imported, result.skipped), (2, 0))
                with target.lock:
                    rows = [
                        dict(row)
                        for row in target.conn.execute("SELECT * FROM reminders ORDER BY id").fetchall()
                    ]
                    existing_after = dict(
                        target.conn.execute(
                            "SELECT * FROM reminders WHERE id = ?", (existing_id,)
                        ).fetchone()
                    )
                self.assertEqual(existing_after, existing_before)
                self.assertEqual(len(rows), 3)
                self.assertEqual(rows[0]["title"], "Existing keep")
                imported = rows[1:]
                self.assertEqual([r["title"] for r in imported], ["Imported one", "Imported two"])
                self.assertTrue(all(int(r["id"]) > existing_id for r in imported))
                self.assertEqual(len({int(r["id"]) for r in rows}), 3)
            finally:
                target.close()

    def test_import_rejects_invalid_json_and_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            target = core.ReminderStore(Path(temp) / "reject.sqlite3", auto_backup=False)
            try:
                target.add("Keep me")
                bad_documents = [
                    "{not valid json",
                    "[]",
                    '{"format": "something-else", "version": 1, "reminders": []}',
                    '{"format": "quickremind-reminders", "version": 2, "reminders": []}',
                    '{"format": "quickremind-reminders", "version": 1, "reminders": {}}',
                    '{"format": "quickremind-reminders", "version": true, "reminders": []}',
                ]
                for index, content in enumerate(bad_documents):
                    bad_path = Path(temp) / f"bad-{index}.json"
                    bad_path.write_text(content, encoding="utf-8")
                    with self.subTest(content=content):
                        with self.assertRaises(ValueError):
                            core.import_reminders_from_file(target, bad_path)
                with self.assertRaises(ValueError):
                    core.parse_import_document("not json")
                self.assertEqual([r["title"] for r in target.all_pending()], ["Keep me"])
            finally:
                target.close()

    def test_import_skips_malformed_entries_and_reports_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            source_path = Path(temp) / "malformed_source.sqlite3"
            export_path = Path(temp) / "malformed.json"
            target_path = Path(temp) / "malformed_target.sqlite3"
            source = core.ReminderStore(source_path, auto_backup=False)
            try:
                source.add("Valid first", due=datetime(2027, 4, 1, 9, 0))
                document = core.export_reminders_data(source)
            finally:
                source.close()

            valid_first = document["reminders"][0]
            valid_second = {
                "title": "Valid second",
                "due_at": None,
                "recurrence": {"freq": "monthly", "interval": 1, "day_of_month": 15, "time": "07:45"},
                "status": "completed",
                "created_at": "2026-12-01T09:00:00",
                "last_alerted_at": None,
                "acknowledged_due_at": None,
                "completed_at": "2026-12-02T10:00:00",
            }
            bad_entries = [
                "not an object",
                {"title": "", "status": "pending", "created_at": "2026-12-01T09:00:00"},
                {"title": 123, "status": "pending", "created_at": "2026-12-01T09:00:00"},
                {"title": "Bad status", "status": "dismissed", "created_at": "2026-12-01T09:00:00"},
                {"title": "Missing created", "status": "pending"},
                {"title": "Bad created", "status": "pending", "created_at": "not-a-date"},
                {
                    "title": "Bad due",
                    "status": "pending",
                    "created_at": "2026-12-01T09:00:00",
                    "due_at": "tomorrow-ish",
                },
                {
                    "title": "Aware due",
                    "status": "pending",
                    "created_at": "2026-12-01T09:00:00",
                    "due_at": "2027-01-01T09:00:00+00:00",
                },
                {
                    "title": "Bad recurrence",
                    "status": "pending",
                    "created_at": "2026-12-01T09:00:00",
                    "recurrence": {"freq": "hourly", "interval": 1, "time": "09:00"},
                },
                {
                    "title": "Bad recurrence time",
                    "status": "pending",
                    "created_at": "2026-12-01T09:00:00",
                    "recurrence": {"freq": "daily", "interval": 1, "time": "25:00"},
                },
            ]
            document["reminders"] = [valid_first, *bad_entries, valid_second]
            export_path.write_text(json.dumps(document), encoding="utf-8")
            valid_entries, skipped = core.parse_import_document(export_path.read_text(encoding="utf-8"))
            self.assertEqual(len(valid_entries), 2)
            self.assertEqual(skipped, len(bad_entries))

            target = core.ReminderStore(target_path, auto_backup=False)
            try:
                result = core.import_reminders_from_file(target, export_path)
                self.assertEqual((result.imported, result.skipped), (2, len(bad_entries)))
                self.assertEqual(
                    result.summary(),
                    f"Imported 2 reminders. Skipped {len(bad_entries)} malformed reminders.",
                )
                pending = target.all_pending()
                self.assertEqual([r["title"] for r in pending], ["Valid first"])
                completed = target.recent_completed()
                self.assertEqual([r["title"] for r in completed], ["Valid second"])
                rule = core.RecurrenceRule.from_json(completed[0]["recurrence"])
                self.assertEqual((rule.freq, rule.day_of_month, rule.time_str), ("monthly", 15, "07:45"))
            finally:
                target.close()

    def test_paused_until_persists_across_restart(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "pause.sqlite3"
            until = datetime(2026, 1, 15, 15, 30, 0)
            store = core.ReminderStore(db_path)
            try:
                self.assertIsNone(store.get_paused_until())
                self.assertFalse(store.is_paused(until - timedelta(hours=1)))
                store.set_paused_until(until)
                self.assertEqual(store.get_paused_until(), until)
                self.assertTrue(store.is_paused(until - timedelta(seconds=1)))
                self.assertFalse(store.is_paused(until))
            finally:
                store.close()

            restarted = core.ReminderStore(db_path)
            try:
                self.assertEqual(restarted.get_paused_until(), until)
                self.assertTrue(restarted.is_paused(until - timedelta(minutes=1)))
                restarted.set_paused_until(None)
                self.assertIsNone(restarted.get_paused_until())
            finally:
                restarted.close()

            reopened = core.ReminderStore(db_path)
            try:
                self.assertIsNone(reopened.get_paused_until())
                self.assertFalse(reopened.is_paused(until - timedelta(minutes=1)))
            finally:
                reopened.close()

    def test_new_database_flag_marks_only_the_first_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "first_run.sqlite3"
            store = core.ReminderStore(db_path, auto_backup=False)
            try:
                self.assertTrue(store.is_new_database)
                store.add("First reminder")
            finally:
                store.close()

            reopened = core.ReminderStore(db_path, auto_backup=False)
            try:
                self.assertFalse(reopened.is_new_database)
            finally:
                reopened.close()

            empty_path = Path(temp) / "empty.sqlite3"
            empty_path.touch()
            empty_store = core.ReminderStore(empty_path, auto_backup=False)
            try:
                self.assertTrue(empty_store.is_new_database)
            finally:
                empty_store.close()


class LocalTimeAndDstTests(unittest.TestCase):
    """Pins the naive local wall-clock storage contract documented in README/AGENTS."""

    def test_due_times_are_stored_as_naive_local_wall_clock_strings(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "local.sqlite3", auto_backup=False)
            try:
                # Day of the US spring-forward transition (2026-03-08).
                parsed = core.parse_entry(
                    "Pay rent tomorrow at 9am", now=datetime(2026, 3, 7, 16, 0, 0)
                )
                rid = store.add_parsed(parsed, now=datetime(2026, 3, 7, 16, 0, 0))
                row = store.get(rid)
                assert row is not None
                self.assertEqual(row["due_at"], "2026-03-08T09:00:00")
                self.assertIsNone(datetime.fromisoformat(row["due_at"]).tzinfo)
                self.assertIsNotNone(parsed.due_at)
                assert parsed.due_at is not None
                self.assertIsNone(parsed.due_at.tzinfo)
                self.assertEqual(row["created_at"], "2026-03-07T16:00:00")
            finally:
                store.close()

    def test_date_only_reminders_keep_local_nine_am_across_dst_changes(self) -> None:
        # Spring-forward weekend (2026-03-08) and fall-back weekend (2026-11-01) in US zones.
        spring = core.parse_entry("Pay rent tomorrow", datetime(2026, 3, 7, 16, 0, 0))
        self.assertEqual(spring.due_at, datetime(2026, 3, 8, 9, 0, 0))
        assert spring.due_at is not None
        self.assertIsNone(spring.due_at.tzinfo)

        fall = core.parse_entry("Pay rent tomorrow", datetime(2026, 10, 31, 16, 0, 0))
        self.assertEqual(fall.due_at, datetime(2026, 11, 1, 9, 0, 0))
        assert fall.due_at is not None
        self.assertIsNone(fall.due_at.tzinfo)

    def test_recurring_reminder_preserves_wall_clock_time_across_dst(self) -> None:
        rule = core.RecurrenceRule(freq="daily", time_str="09:00")
        spring_next = rule.next_occurrence(
            datetime(2026, 3, 7, 9, 0, 0), datetime(2026, 3, 7, 9, 5, 0)
        )
        self.assertEqual(spring_next, datetime(2026, 3, 8, 9, 0, 0))
        self.assertIsNone(spring_next.tzinfo)

        fall_next = rule.next_occurrence(
            datetime(2026, 10, 31, 9, 0, 0), datetime(2026, 10, 31, 9, 5, 0)
        )
        self.assertEqual(fall_next, datetime(2026, 11, 1, 9, 0, 0))
        self.assertIsNone(fall_next.tzinfo)

    @unittest.skipIf(EASTERN is None, "IANA timezone data unavailable")
    def test_relative_hours_use_elapsed_time_across_spring_forward(self) -> None:
        # 2026-03-08 02:00 EST jumps to 03:00 EDT. 00:30 EST + 2 real hours = 03:30 EDT.
        entry = core.parse_entry(
            "Check oven in 2 hours", datetime(2026, 3, 8, 0, 30, 0), tz=EASTERN
        )
        self.assertEqual(entry.title, "Check oven")
        self.assertEqual(entry.due_at, datetime(2026, 3, 8, 3, 30, 0))
        assert entry.due_at is not None
        self.assertIsNone(entry.due_at.tzinfo)

    @unittest.skipIf(EASTERN is None, "IANA timezone data unavailable")
    def test_new_relative_phrases_use_elapsed_time_across_spring_forward(self) -> None:
        # 2026-03-08 02:00 EST jumps to 03:00 EDT.
        # 00:30 EST + 90 real minutes = 02:00 EST = 03:00 EDT.
        half = core.parse_entry(
            "Check oven in an hour and a half", datetime(2026, 3, 8, 0, 30, 0), tz=EASTERN
        )
        self.assertEqual(half.title, "Check oven")
        self.assertEqual(half.due_at, datetime(2026, 3, 8, 3, 0, 0))

        # 00:30 EST + 2 real hours = 02:30 EST = 03:30 EDT.
        from_now = core.parse_entry(
            "Check oven 2 hours from now", datetime(2026, 3, 8, 0, 30, 0), tz=EASTERN
        )
        self.assertEqual(from_now.title, "Check oven")
        self.assertEqual(from_now.due_at, datetime(2026, 3, 8, 3, 30, 0))

    @unittest.skipIf(EASTERN is None, "IANA timezone data unavailable")
    def test_relative_hours_use_elapsed_time_across_fall_back(self) -> None:
        # 2026-11-01 02:00 EDT falls back to 01:00 EST.
        # 01:30 EDT (fold=0) + 2 real hours = 02:30 EST.
        entry = core.parse_entry(
            "Check oven in 2 hours", datetime(2026, 11, 1, 1, 30, 0), tz=EASTERN
        )
        self.assertEqual(entry.due_at, datetime(2026, 11, 1, 2, 30, 0))

    @unittest.skipIf(EASTERN is None, "IANA timezone data unavailable")
    def test_calendar_day_phrases_keep_local_wall_clock_across_dst(self) -> None:
        # "in 1 day" is calendar-day arithmetic, not 24 elapsed hours.
        entry = core.parse_entry(
            "Pay rent in 1 day at 9am", datetime(2026, 3, 7, 16, 0, 0), tz=EASTERN
        )
        self.assertEqual(entry.due_at, datetime(2026, 3, 8, 9, 0, 0))

    @unittest.skipIf(EASTERN is None, "IANA timezone data unavailable")
    def test_snooze_ten_minutes_uses_elapsed_time_across_spring_forward(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "snooze.sqlite3", auto_backup=False)
            try:
                now = datetime(2026, 3, 8, 1, 55, 0)
                rid = store.add("Snooze across DST", due=now, now=now)
                target = store.reschedule_preset(rid, "snooze_10m", now=now, tz=EASTERN)
                # 01:55 EST + 10 real minutes = 03:05 EDT.
                self.assertEqual(target, datetime(2026, 3, 8, 3, 5, 0))
                row = store.get(rid)
                assert row is not None
                self.assertEqual(row["due_at"], "2026-03-08T03:05:00")
            finally:
                store.close()

    @unittest.skipIf(EASTERN is None, "IANA timezone data unavailable")
    def test_snooze_one_hour_uses_elapsed_time_across_spring_forward(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "snooze1h.sqlite3", auto_backup=False)
            try:
                now = datetime(2026, 3, 8, 1, 30, 0)
                rid = store.add("Snooze 1h across DST", due=now, now=now)
                target = store.reschedule_preset(rid, "snooze_1h", now=now, tz=EASTERN)
                # 01:30 EST + 1 real hour = 03:30 EDT (the 02:00 hour does not exist).
                self.assertEqual(target, datetime(2026, 3, 8, 3, 30, 0))
                row = store.get(rid)
                assert row is not None
                self.assertEqual(row["due_at"], "2026-03-08T03:30:00")
            finally:
                store.close()


class ConfigAndDefaultTimeTests(unittest.TestCase):
    def test_missing_config_uses_defaults_silently(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(core, "log_error") as log_mock:
                cfg = core.load_config(Path(temp) / "missing.json")
            self.assertEqual(cfg.hotkey_modifiers, ("ctrl", "alt"))
            self.assertEqual(cfg.hotkey_key, "Space")
            self.assertEqual(cfg.default_time, time(9, 0))
            self.assertEqual(log_mock.call_count, 0)

    def test_valid_config_loads_normalized_hotkey_and_default_time(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(
                '{"hotkey": {"modifiers": ["Shift", "win", "CTRL", "shift"], "key": "f9"}, '
                '"default_time": "07:45"}',
                encoding="utf-8",
            )
            with mock.patch.object(core, "log_error") as log_mock:
                cfg = core.load_config(path)
            self.assertEqual(cfg.hotkey_modifiers, ("shift", "win", "ctrl"))
            self.assertEqual(cfg.hotkey_key, "F9")
            self.assertEqual(cfg.default_time, time(7, 45))
            self.assertEqual(log_mock.call_count, 0)
            # Empty modifier subset and letter/digit keys are valid too.
            for modifiers, key, expected_key in (([], "a", "A"), (["alt"], "0", "0"), (["ctrl"], "F24", "F24")):
                path.write_text(
                    f'{{"hotkey": {{"modifiers": {core.json.dumps(modifiers)}, "key": "{key}"}}}}',
                    encoding="utf-8",
                )
                cfg = core.load_config(path)
                self.assertEqual(list(cfg.hotkey_modifiers), modifiers)
                self.assertEqual(cfg.hotkey_key, expected_key)

    def test_invalid_json_or_non_object_falls_back_with_warning(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            for text in ("{not json", "[1, 2, 3]", '"just a string"'):
                path.write_text(text, encoding="utf-8")
                with mock.patch.object(core, "log_error") as log_mock:
                    cfg = core.load_config(path)
                self.assertEqual(cfg, core.AppConfig())
                self.assertEqual(log_mock.call_count, 1)

    def test_invalid_hotkey_fields_fall_back_while_other_fields_load(self) -> None:
        bad_hotkeys = [
            {"modifiers": ["ctrl"], "key": "Enter"},
            {"modifiers": ["ctrl"], "key": "F25"},
            {"modifiers": ["ctrl", "meta"], "key": "Space"},
            {"modifiers": "ctrl", "key": "Space"},
            {"key": "Space"},
            {"modifiers": ["ctrl"]},
            "ctrl+alt+space",
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            for bad in bad_hotkeys:
                path.write_text(
                    core.json.dumps({"hotkey": bad, "default_time": "08:15"}),
                    encoding="utf-8",
                )
                with mock.patch.object(core, "log_error") as log_mock:
                    cfg = core.load_config(path)
                self.assertEqual(cfg.hotkey_modifiers, ("ctrl", "alt"))
                self.assertEqual(cfg.hotkey_key, "Space")
                self.assertEqual(cfg.default_time, time(8, 15))
                self.assertEqual(log_mock.call_count, 1, f"no warning for {bad}")

    def test_invalid_default_time_falls_back_with_warning(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            for bad in ("25:00", "9:00", "09:60", "noon", 930, None):
                path.write_text(core.json.dumps({"default_time": bad}), encoding="utf-8")
                with mock.patch.object(core, "log_error") as log_mock:
                    cfg = core.load_config(path)
                self.assertEqual(cfg.default_time, time(9, 0))
                self.assertEqual(log_mock.call_count, 1)

    def test_keep_capture_open_config_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            with mock.patch.object(core, "log_error") as log_mock:
                self.assertFalse(core.load_config(path).keep_capture_open)
            self.assertEqual(log_mock.call_count, 0)
            path.write_text('{"keep_capture_open": true}', encoding="utf-8")
            with mock.patch.object(core, "log_error") as log_mock:
                self.assertTrue(core.load_config(path).keep_capture_open)
            self.assertEqual(log_mock.call_count, 0)
            for bad in ("true", 1, None, []):
                path.write_text(core.json.dumps({"keep_capture_open": bad}), encoding="utf-8")
                with mock.patch.object(core, "log_error") as log_mock:
                    cfg = core.load_config(path)
                self.assertFalse(cfg.keep_capture_open)
                self.assertEqual(log_mock.call_count, 1)

    def test_hotkey_modifier_and_virtual_key_mapping(self) -> None:
        self.assertEqual(
            app.hotkey_modifier_flags(["ctrl", "alt"]),
            app.MOD_CONTROL | app.MOD_ALT | app.MOD_NOREPEAT,
        )
        self.assertEqual(
            app.hotkey_modifier_flags(["shift", "win"]),
            app.MOD_SHIFT | app.MOD_WIN | app.MOD_NOREPEAT,
        )
        self.assertEqual(app.hotkey_modifier_flags([]), app.MOD_NOREPEAT)
        self.assertEqual(app.hotkey_virtual_key("Space"), 0x20)
        self.assertEqual(app.hotkey_virtual_key("F1"), 0x70)
        self.assertEqual(app.hotkey_virtual_key("F12"), 0x7B)
        self.assertEqual(app.hotkey_virtual_key("F24"), 0x87)
        self.assertEqual(app.hotkey_virtual_key("A"), 0x41)
        self.assertEqual(app.hotkey_virtual_key("z"), 0x5A)
        self.assertEqual(app.hotkey_virtual_key("0"), 0x30)
        self.assertEqual(app.hotkey_virtual_key("9"), 0x39)
        self.assertEqual(app.format_hotkey_label(["ctrl", "alt"], "Space"), "Ctrl+Alt+Space")
        self.assertEqual(app.format_hotkey_label(["shift", "win"], "F9"), "Shift+Win+F9")

    def test_parse_entry_and_parse_date_input_use_configured_default_time(self) -> None:
        now = datetime(2026, 12, 27, 16, 0, 0)
        seven_thirty = time(7, 30)
        self.assertEqual(
            core.parse_entry("Pay rent tomorrow", now, default_time=seven_thirty).due_at,
            datetime(2026, 12, 28, 7, 30, 0),
        )
        recurring = core.parse_entry(
            "Review goals every Monday", now, default_time=seven_thirty
        )
        self.assertEqual(recurring.due_at, datetime(2026, 12, 28, 7, 30, 0))
        self.assertEqual(recurring.recurrence.time_str, "07:30")
        self.assertEqual(
            core.parse_entry("Pay bill on the 15th", now, default_time=seven_thirty).due_at,
            datetime(2027, 1, 15, 7, 30, 0),
        )
        self.assertEqual(
            core.parse_entry(
                "Submit renewal 12/03/2027", now, default_time=seven_thirty
            ).due_at,
            datetime(2027, 12, 3, 7, 30, 0),
        )
        # Explicit times still win, and omitting default_time keeps 9:00 AM.
        self.assertEqual(
            core.parse_entry(
                "Pay rent tomorrow at 6pm", now, default_time=seven_thirty
            ).due_at,
            datetime(2026, 12, 28, 18, 0, 0),
        )
        self.assertEqual(
            core.parse_entry("Pay rent tomorrow", now).due_at,
            datetime(2026, 12, 28, 9, 0, 0),
        )
        # Date-only dialog input uses default_time unless an explicit fallback is passed.
        self.assertEqual(
            core.parse_date_input("tomorrow", now=now, default_time=time(6, 15)),
            datetime(2026, 12, 28, 6, 15, 0),
        )
        self.assertEqual(
            core.parse_date_input(
                "tomorrow", now=now, fallback_time=time(14, 0), default_time=time(6, 15)
            ),
            datetime(2026, 12, 28, 14, 0, 0),
        )
        self.assertEqual(
            core.parse_date_input("2027-01-15", now=now, default_time=time(6, 15)),
            datetime(2027, 1, 15, 6, 15, 0),
        )


class LogRotationTests(unittest.TestCase):
    def test_appends_without_rotating_below_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            log_path = Path(temp) / "quickremind.log"
            core.log_error("first", log_path=log_path, max_bytes=512)
            core.log_error("second", log_path=log_path, max_bytes=512)
            self.assertFalse((Path(temp) / "quickremind.log.1").exists())
            content = log_path.read_text(encoding="utf-8")
            self.assertIn("first", content)
            self.assertIn("second", content)
            self.assertLess(len(content.encode("utf-8")), 512)

    def test_rotates_at_threshold_and_keeps_one_previous_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            log_path = Path(temp) / "quickremind.log"
            backup_path = Path(temp) / "quickremind.log.1"
            unrelated = Path(temp) / "other.log"
            unrelated.write_text("keep me", encoding="utf-8")
            log_path.write_text("old-entry\n" * 40, encoding="utf-8")
            self.assertGreaterEqual(log_path.stat().st_size, 300)

            core.log_error("new-entry", log_path=log_path, max_bytes=300)
            self.assertTrue(backup_path.exists())
            self.assertIn("old-entry", backup_path.read_text(encoding="utf-8"))
            active = log_path.read_text(encoding="utf-8")
            self.assertIn("new-entry", active)
            self.assertNotIn("old-entry", active)
            self.assertLess(log_path.stat().st_size, 300)

            # Exceeding the threshold again overwrites the single .1 backup.
            log_path.write_text("second-generation\n" * 30, encoding="utf-8")
            core.log_error("third-entry", log_path=log_path, max_bytes=300)
            backup_text = backup_path.read_text(encoding="utf-8")
            self.assertIn("second-generation", backup_text)
            self.assertNotIn("old-entry", backup_text)
            self.assertEqual([p.name for p in sorted(Path(temp).iterdir())], [
                "other.log", "quickremind.log", "quickremind.log.1"
            ])
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep me")

    def test_default_rotation_threshold_is_256kb(self) -> None:
        self.assertEqual(core.LOG_MAX_BYTES, 256 * 1024)

    def test_logging_errors_are_swallowed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            blocker = Path(temp) / "not-a-directory"
            blocker.write_text("file", encoding="utf-8")
            # Parent path is a file, so open() fails; log_error must not raise.
            core.log_error("boom", log_path=blocker / "quickremind.log")


class ListBucketClassificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 27, 16, 0, 0)
        self.now = datetime(2026, 12, 27, 16, 0, 0)

    def test_classify_due_bucket_boundaries(self) -> None:
        # due <= now is overdue, including the exact boundary and earlier same day.
        self.assertEqual(core.classify_due_bucket(self.now, self.now), "overdue")
        self.assertEqual(
            core.classify_due_bucket(self.now - timedelta(seconds=1), self.now), "overdue"
        )
        self.assertEqual(
            core.classify_due_bucket(datetime(2026, 12, 27, 0, 0, 0), self.now), "overdue"
        )
        # Future same calendar day is Today, beginning one second after now.
        self.assertEqual(
            core.classify_due_bucket(self.now + timedelta(seconds=1), self.now), "today"
        )
        self.assertEqual(
            core.classify_due_bucket(datetime(2026, 12, 27, 23, 59, 59), self.now), "today"
        )
        # Next calendar day, regardless of clock time, is Tomorrow.
        self.assertEqual(
            core.classify_due_bucket(datetime(2026, 12, 28, 0, 0, 0), self.now), "tomorrow"
        )
        self.assertEqual(
            core.classify_due_bucket(datetime(2026, 12, 28, 23, 59, 59), self.now), "tomorrow"
        )
        # Later calendar days and undated entries.
        self.assertEqual(
            core.classify_due_bucket(datetime(2026, 12, 29, 0, 0, 0), self.now), "upcoming"
        )
        self.assertEqual(core.classify_due_bucket(None, self.now), "no_date")
        self.assertEqual(
            core.LIST_BUCKETS, ("overdue", "today", "tomorrow", "upcoming", "no_date")
        )


class ListWindowGeometryTests(unittest.TestCase):
    def test_save_and_load_roundtrip_and_invalid_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "list_window_state.json"
            self.assertIsNone(app.load_list_window_geometry(path))
            rect = app.QRect(120, 80, 900, 680)
            app.save_list_window_geometry(path, rect)
            self.assertEqual(app.load_list_window_geometry(path).getRect(), rect.getRect())
            path.write_text("{not json", encoding="utf-8")
            self.assertIsNone(app.load_list_window_geometry(path))
            path.write_text('{"x": 0, "y": 0, "width": 0, "height": 500}', encoding="utf-8")
            self.assertIsNone(app.load_list_window_geometry(path))

    def test_clamp_falls_back_to_default_centered_when_offscreen_or_missing(self) -> None:
        screen = app.QRect(0, 0, 1920, 1040)
        expected = app.QRect(570, 210, 780, 620)
        self.assertEqual(app.clamp_list_window_geometry(None, [screen]).getRect(), expected.getRect())
        offscreen = app.QRect(5000, 5000, 900, 700)
        self.assertEqual(app.clamp_list_window_geometry(offscreen, [screen]).getRect(), expected.getRect())
        self.assertEqual(app.clamp_list_window_geometry(app.QRect(0, 0, 0, 0), [screen]).getRect(), expected.getRect())
        # Multi-monitor secondary screen fallback centers on the primary (first) screen.
        secondary = app.QRect(1920, 0, 1280, 1024)
        self.assertEqual(
            app.clamp_list_window_geometry(app.QRect(-3000, 3000, 780, 620), [screen, secondary]).getRect(),
            expected.getRect(),
        )

    def test_clamp_keeps_window_on_screen_and_handles_edges(self) -> None:
        screen = app.QRect(0, 0, 1920, 1040)
        # Partially off top-left clamps to origin while keeping size.
        self.assertEqual(
            app.clamp_list_window_geometry(app.QRect(-100, -80, 1000, 700), [screen]).getRect(),
            app.QRect(0, 0, 1000, 700).getRect(),
        )
        # Overflowing bottom-right pulls back fully inside the screen.
        self.assertEqual(
            app.clamp_list_window_geometry(app.QRect(1900, 1000, 900, 600), [screen]).getRect(),
            app.QRect(1020, 440, 900, 600).getRect(),
        )
        # Oversized window shrinks to available screen size.
        self.assertEqual(
            app.clamp_list_window_geometry(app.QRect(10, 10, 3000, 2000), [screen]).getRect(),
            app.QRect(0, 0, 1920, 1040).getRect(),
        )
        # A window on the secondary monitor stays on that monitor.
        secondary = app.QRect(1920, 0, 1280, 1024)
        self.assertEqual(
            app.clamp_list_window_geometry(app.QRect(2100, 100, 800, 600), [screen, secondary]).getRect(),
            app.QRect(2100, 100, 800, 600).getRect(),
        )

    def test_clamp_rect_helpers_handle_multi_monitor_negative_and_oversized(self) -> None:
        primary = app.QRect(0, 0, 1920, 1040)
        secondary = app.QRect(1920, 0, 1280, 1024)
        left = app.QRect(-1920, -120, 1920, 1040)
        screens = [primary, secondary, left]

        # Cursor/point selects the monitor containing it; unknown points fall back to primary.
        self.assertEqual(
            app.screen_rect_for_point(app.QPoint(2100, 100), screens).getRect(), secondary.getRect()
        )
        self.assertEqual(
            app.screen_rect_for_point(app.QPoint(-100, 50), screens).getRect(), left.getRect()
        )
        self.assertEqual(
            app.screen_rect_for_point(app.QPoint(99999, 99999), screens).getRect(), primary.getRect()
        )
        self.assertEqual(app.screen_rect_for_point(app.QPoint(0, 0), []).getRect(), app.QRect().getRect())

        # Rect fully inside a monitor stays put.
        inside = app.QRect(-1800, -100, 700, 500)
        self.assertEqual(
            app.clamp_rect_to_monitor(inside, app.QPoint(-100, 50), screens).getRect(),
            inside.getRect(),
        )

        # Rect hanging off a negative-origin monitor is pulled fully inside (with margin).
        clamped = app.clamp_rect_to_monitor(
            app.QRect(-2500, -400, 900, 600), app.QPoint(-1500, 100), screens, margin=8
        )
        self.assertEqual(
            clamped.getRect(),
            app.QRect(left.x() + 8, left.y() + 8, 900, 600).getRect(),
        )
        self.assertTrue((left.adjusted(8, 8, -8, -8)).contains(clamped))

        # Oversized window shrinks to the available area of the cursor monitor.
        oversized = app.clamp_rect_to_monitor(
            app.QRect(-100, -100, 5000, 4000), app.QPoint(-100, 50), screens, margin=8
        )
        self.assertEqual(
            oversized.getRect(),
            app.QRect(left.x() + 8, left.y() + 8, left.width() - 16, left.height() - 16).getRect(),
        )

        # Minimum sizes are respected when they fit, and capped at the monitor size.
        tiny = app.clamp_rect_to_screen(
            app.QRect(5000, 5000, 100, 50), primary, min_width=700, min_height=250, margin=8
        )
        self.assertEqual(tiny.getRect(), app.QRect(primary.width() - 8 - 700, primary.height() - 8 - 250, 700, 250).getRect())
        capped = app.clamp_rect_to_screen(
            app.QRect(0, 0, 100, 50), app.QRect(0, 0, 500, 400), min_width=700, min_height=500
        )
        self.assertEqual(capped.getRect(), app.QRect(0, 0, 500, 400).getRect())
        # Invalid screen rect is a no-op.
        same = app.clamp_rect_to_screen(inside, app.QRect())
        self.assertEqual(same.getRect(), inside.getRect())

    def test_restore_uses_default_on_first_run_and_clamps_saved_state(self) -> None:
        screen = app.QRect(0, 0, 1920, 1040)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "list_window_state.json"
            self.assertEqual(
                app.restore_list_window_geometry(path, [screen]).getRect(),
                app.QRect(570, 210, 780, 620).getRect(),
            )
            app.save_list_window_geometry(path, app.QRect(4000, 4000, 900, 700))
            self.assertEqual(
                app.restore_list_window_geometry(path, [screen]).getRect(),
                app.QRect(570, 210, 780, 620).getRect(),
            )
            app.save_list_window_geometry(path, app.QRect(300, 200, 900, 700))
            self.assertEqual(
                app.restore_list_window_geometry(path, [screen]).getRect(),
                app.QRect(300, 200, 900, 700).getRect(),
            )


class StartupShortcutTests(unittest.TestCase):
    def test_spec_builds_link_path_target_arguments_and_workdir(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            startup = root / "Startup"
            interpreter = root / "venv" / "Scripts" / "pythonw.exe"
            script = root / "repo" / "app.pyw"
            spec = app.startup_shortcut_spec(startup, interpreter, script)
            self.assertEqual(spec.link_path, startup / "QuickRemind.lnk")
            self.assertEqual(spec.target, interpreter)
            self.assertEqual(spec.arguments, f'"{script}"')
            self.assertEqual(spec.working_dir, script.parent)

        default = app.startup_shortcut_spec()
        self.assertEqual(default.link_path.name, "QuickRemind.lnk")
        self.assertEqual(default.link_path.parent, app.default_startup_dir())
        self.assertEqual(default.link_path.parent.name, "Startup")
        self.assertEqual(default.target, app._HERE / ".venv" / "Scripts" / "pythonw.exe")
        self.assertEqual(default.arguments, f'"{app._HERE / "app.pyw"}"')
        self.assertEqual(default.working_dir, app._HERE)

        # Frozen builds point the shortcut directly at QuickRemind.exe with no arguments.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / "Programs" / "QuickRemind" / "QuickRemind.exe"
            frozen = app.startup_shortcut_spec(
                startup_dir=root / "Startup", frozen_exe=exe
            )
            self.assertEqual(frozen.link_path, root / "Startup" / "QuickRemind.lnk")
            self.assertEqual(frozen.target, exe)
            self.assertEqual(frozen.arguments, "")
            self.assertEqual(frozen.working_dir, exe.parent)
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
                sys, "executable", str(exe)
            ):
                detected = app.startup_shortcut_spec(startup_dir=root / "Startup")
            self.assertEqual(detected.target, exe)
            self.assertEqual(detected.arguments, "")
            self.assertEqual(detected.working_dir, exe.parent)

        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.dict(os.environ, {"APPDATA": temp}):
                expected = (
                    Path(temp) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
                )
                self.assertEqual(app.default_startup_dir(), expected)
                self.assertEqual(app.startup_shortcut_spec().link_path, expected / "QuickRemind.lnk")

    @unittest.skipUnless(sys.platform == "win32", "Windows startup shortcut test")
    def test_create_and_remove_shortcut_in_temp_startup_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            startup = root / "Startup"
            interpreter = root / "pythonw.exe"
            script = root / "app.pyw"
            self.assertFalse(app.startup_shortcut_exists(startup))

            link = app.create_startup_shortcut(startup, interpreter, script)
            self.assertEqual(link, startup / "QuickRemind.lnk")
            self.assertTrue(link.exists())
            self.assertTrue(app.startup_shortcut_exists(startup))

            env = os.environ.copy()
            env["QR_LNK_PATH"] = str(link)
            result = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "$w=New-Object -ComObject WScript.Shell; "
                    "$s=$w.CreateShortcut($env:QR_LNK_PATH); "
                    "Write-Output $s.TargetPath; "
                    "Write-Output $s.Arguments; "
                    "Write-Output $s.WorkingDirectory",
                ],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
                check=True,
            )
            lines = result.stdout.splitlines()
            self.assertEqual(lines[0], str(interpreter))
            self.assertEqual(lines[1], f'"{script}"')
            self.assertEqual(lines[2], str(script.parent))

            self.assertTrue(app.remove_startup_shortcut(startup))
            self.assertFalse(link.exists())
            self.assertFalse(app.startup_shortcut_exists(startup))
            # Removing again is a harmless no-op.
            self.assertFalse(app.remove_startup_shortcut(startup))

    @unittest.skipUnless(sys.platform == "win32", "Windows startup shortcut test")
    def test_create_frozen_shortcut_points_directly_at_exe(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            startup = root / "Startup"
            exe = root / "Programs" / "QuickRemind" / "QuickRemind.exe"
            link = app.create_startup_shortcut(startup_dir=startup, frozen_exe=exe)
            self.assertEqual(link, startup / "QuickRemind.lnk")
            self.assertTrue(link.exists())

            env = os.environ.copy()
            env["QR_LNK_PATH"] = str(link)
            result = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "$w=New-Object -ComObject WScript.Shell; "
                    "$s=$w.CreateShortcut($env:QR_LNK_PATH); "
                    "Write-Output $s.TargetPath; "
                    "Write-Output $s.Arguments; "
                    "Write-Output $s.WorkingDirectory",
                ],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
                check=True,
            )
            lines = result.stdout.splitlines()
            self.assertEqual(lines[0], str(exe))
            self.assertEqual(lines[1], "")
            self.assertEqual(lines[2], str(exe.parent))

    def test_startup_failure_messages_mention_log_and_cause(self) -> None:
        corruption = app.startup_failure_message(
            core.DatabaseCorruptionError("no valid backup found")
        )
        self.assertIn("damaged", corruption)
        self.assertIn("no valid backup found", corruption)
        self.assertIn(str(core.LOG_PATH), corruption)
        self.assertIn("left untouched", corruption)

        generic = app.startup_failure_message(RuntimeError("tray unavailable"))
        self.assertIn("could not start", generic)
        self.assertIn("tray unavailable", generic)
        self.assertIn(str(core.LOG_PATH), generic)

    @unittest.skipUnless(sys.platform == "win32", "Windows startup shortcut test")
    def test_tray_toggle_action_and_menu_open_refresh(self) -> None:
        qapp = _qapp()
        with tempfile.TemporaryDirectory() as temp:
            startup = Path(temp) / "Startup"
            store = core.ReminderStore(Path(temp) / "startup_ui.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False, startup_dir=startup)
            try:
                menu = qr._build_tray_menu()
                action = qr._start_with_windows_action
                self.assertIsNotNone(action)
                self.assertEqual(action.text(), "Start with Windows")
                self.assertTrue(action.isCheckable())
                self.assertFalse(action.isChecked())
                self.assertIn(action, menu.actions())

                action.trigger()
                qapp.processEvents()
                self.assertTrue(app.startup_shortcut_exists(startup))
                self.assertTrue(action.isChecked())

                # A change made outside the app is reflected whenever the menu reopens.
                (startup / "QuickRemind.lnk").unlink()
                menu.aboutToShow.emit()
                self.assertFalse(action.isChecked())
                app.create_startup_shortcut(startup_dir=startup)
                menu.aboutToShow.emit()
                self.assertTrue(action.isChecked())

                action.trigger()
                qapp.processEvents()
                self.assertFalse(app.startup_shortcut_exists(startup))
                self.assertFalse(action.isChecked())
            finally:
                qr.shutdown()
                qapp.processEvents()

    def test_toggle_failure_logs_notifies_and_resets_check_state(self) -> None:
        qapp = _qapp()
        messages: list[tuple[str, str]] = []

        class _FakeTray:
            def showMessage(self, title, message, icon, duration) -> None:
                messages.append((title, message))

        with tempfile.TemporaryDirectory() as temp:
            startup = Path(temp) / "Startup"
            store = core.ReminderStore(Path(temp) / "startup_fail_ui.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False, startup_dir=startup)
            try:
                qr._build_tray_menu()
                action = qr._start_with_windows_action
                qr.tray_icon = _FakeTray()
                with mock.patch.object(
                    app, "create_startup_shortcut", side_effect=RuntimeError("boom")
                ), mock.patch.object(app, "log_error") as log_mock:
                    action.trigger()
                    qapp.processEvents()
                self.assertFalse(action.isChecked())
                self.assertTrue(messages)
                self.assertIn("Start with Windows", messages[0][1])
                self.assertEqual(log_mock.call_count, 1)
                self.assertIn("boom", str(log_mock.call_args.args[0]))
            finally:
                qr.shutdown()
                qapp.processEvents()


class QtUiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = _qapp()
        app.apply_theme_to_app(cls.qapp, "light")

    def test_check_image_uses_injected_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "check-images"
            first = app._ensure_check_image(target)
            self.assertEqual(Path(first), target / "qt-check.png")
            self.assertTrue((target / "qt-check.png").exists())
            second = app._ensure_check_image(target)
            self.assertEqual(first, second)

    def test_qt_capture_highlight_popup_and_list_flows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "ui.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                # 1. Quick capture flow + live inline date highlighting
                qr.show_capture()
                self.qapp.processEvents()
                self.assertIsNotNone(qr.capture_window)
                capture_input = qr.capture_window.input
                # Empty capture shows a hint, never a premature "Saved" message.
                self.assertEqual(qr.capture_window.preview_label.text(), app.CAPTURE_IDLE_HINT)
                self.assertNotIn("Saved", qr.capture_window.preview_label.text())
                capture_hints = [
                    lbl
                    for lbl in qr.capture_window.findChildren(app.QLabel)
                    if lbl.objectName() == "hint"
                ]
                self.assertEqual(len(capture_hints), 1)
                self.assertEqual(
                    capture_hints[0].text(), "Enter to add  ·  Esc to close  ·  Ctrl+L: open list"
                )
                self.assertGreater(capture_hints[0].width(), 40)
                capture_input.setPlainText("Call the dentist in two weeks.")
                self.qapp.processEvents()

                text = capture_input.toPlainText()
                highlighted = [text[s:e] for s, e in capture_input.matched_spans]
                self.assertEqual(highlighted, ["in two weeks"])
                preview = qr.capture_window.preview_label.text()
                self.assertIn("Call the dentist", preview)
                self.assertIn("Due", preview)
                self.assertIn("Will be saved as", preview)
                self.assertNotIn("  Saved as", preview)

                qr.save_capture()
                self.qapp.processEvents()
                self.assertEqual(len(store.all_pending()), 1)
                self.assertIsNone(qr.capture_window)

                # 2. Overdue popup flow: all five action buttons exist and fit
                popup_now = datetime.combine(datetime.now().date(), time(17, 0, 0))
                overdue_id = store.add(
                    "Overdue popup test",
                    due=popup_now - timedelta(minutes=10),
                    now=popup_now,
                )
                due_rows = store.due_for_alert(popup_now, catch_up=True)
                qr.present_due_reminders(due_rows, now=popup_now)
                self.qapp.processEvents()
                self.assertIsNotNone(qr.due_window)
                self.assertIn(overdue_id, qr.displayed_due_ids)
                self.assertGreaterEqual(qr.due_window.minimumWidth(), app.DUE_POPUP_MIN_WIDTH)
                self.assertLess(qr.due_window.minimumHeight(), 245)
                # Regression: due window must not apply a local QWidget stylesheet that overrides button colors
                self.assertEqual(qr.due_window.styleSheet(), "")
                self.assertEqual(qr.due_window.objectName(), "pageRoot")

                button_texts = [btn.text() for btn in qr.due_window.findChildren(app.QPushButton)]
                for expected_label in ("Done", "Tomorrow", "Next Week", "Snooze", "Choose Date…"):
                    self.assertIn(expected_label, button_texts)
                snooze_btn = next(
                    btn for btn in qr.due_window.findChildren(app.QPushButton) if btn.text() == "Snooze"
                )
                snooze_menu = snooze_btn.menu()
                self.assertIsNotNone(snooze_menu)
                self.assertEqual(
                    [action.text() for action in snooze_menu.actions()],
                    ["10 Minutes", "1 Hour", "This Evening", "Next Week"],
                )
                # Menu relies on global themed QMenu QSS, not a local stylesheet override.
                self.assertEqual(snooze_menu.styleSheet(), "")
                # All five actions must sit on one row and stay inside the window width
                action_buttons = [
                    btn
                    for btn in qr.due_window.findChildren(app.QPushButton)
                    if btn.text() in ("Done", "Tomorrow", "Next Week", "Snooze", "Choose Date…")
                ]
                self.assertEqual(len(action_buttons), 5)
                row_tops = {
                    btn.mapTo(qr.due_window, app.QPoint(0, 0)).y() for btn in action_buttons
                }
                self.assertEqual(len(row_tops), 1, f"Actions wrapped onto multiple rows: {row_tops}")
                right_edge = max(
                    btn.mapTo(qr.due_window, btn.rect().topRight()).x() for btn in action_buttons
                )
                self.assertLessEqual(right_edge, qr.due_window.width())

                # Reschedule via Tomorrow: popup closes and reminder stays pending with new due date
                qr._handle_due_action(overdue_id, "tomorrow")
                self.qapp.processEvents()
                self.assertIsNone(qr.due_window)
                rescheduled_row = store.get(overdue_id)
                self.assertEqual(rescheduled_row["status"], "pending")
                self.assertGreater(datetime.fromisoformat(rescheduled_row["due_at"]), datetime.now())

                # Closing popup without acting must leave reminder pending
                overdue_id2 = store.add("Second overdue test", due=datetime.now() - timedelta(minutes=5))
                more_due = store.due_for_alert(datetime.now(), catch_up=True)
                qr.present_due_reminders(more_due)
                self.qapp.processEvents()
                self.assertIn(overdue_id2, qr.displayed_due_ids)
                qr._user_dismiss_due_popup()
                self.qapp.processEvents()
                self.assertIsNone(qr.due_window)
                self.assertEqual(store.get(overdue_id2)["status"], "pending")

                # 3. Unified list window flow + highlighted add bar + wrapping preview
                qr.show_list_window()
                self.qapp.processEvents()
                self.assertIsNotNone(qr.list_window)
                self.assertTrue(qr.list_window.isVisible())
                self.assertTrue(qr.list_preview_label.wordWrap())
                add_input = qr.list_add_input
                add_input.setPlainText("Review goals every Monday at 10am")
                self.qapp.processEvents()
                add_text = add_input.toPlainText()
                add_highlighted = [add_text[s:e] for s, e in add_input.matched_spans]
                self.assertEqual(add_highlighted, ["every Monday", "at 10am"])

                qr._add_from_list_window()
                self.qapp.processEvents()
                self.assertEqual(add_input.toPlainText(), "")
                pending = store.all_pending()
                self.assertEqual(len(pending), 4)
                recurring_row = next(r for r in pending if r["recurrence"])
                self.assertEqual(recurring_row["title"], "Review goals")

                # Completing a recurring entry keeps it pending and advances to next occurrence
                before_due = datetime.fromisoformat(recurring_row["due_at"])
                qr._complete_from_list(int(recurring_row["id"]))
                self.qapp.processEvents()
                updated = store.get(int(recurring_row["id"]))
                self.assertEqual(updated["status"], "pending")
                self.assertGreater(datetime.fromisoformat(updated["due_at"]), before_due)

                # Closing the list window hides it (keeps app running in tray)
                qr.list_window.close()
                self.qapp.processEvents()
                self.assertFalse(qr.list_window.isVisible())
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_overdue_meta_uses_plain_due_wording_in_popup_and_list(self) -> None:
        fixed_now = datetime(2026, 12, 27, 16, 15, 0)

        class _FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "overdue_meta.sqlite3", auto_backup=False)
            overdue_id = store.add(
                "Overdue meta", due=datetime(2026, 12, 27, 14, 0, 0), now=fixed_now
            )
            upcoming_id = store.add(
                "Upcoming meta", due=datetime(2026, 12, 27, 18, 0, 0), now=fixed_now
            )
            undated_id = store.add("Undated meta", due=None, now=fixed_now)
            recurring_id = store.add(
                "Recurring meta",
                due=datetime(2026, 12, 27, 18, 0, 0),
                recurrence=core.RecurrenceRule(freq="daily", interval=1, time_str="18:00"),
                now=fixed_now,
            )
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                with mock.patch.object(app, "datetime", _FixedDateTime):
                    qr.present_due_reminders(
                        store.due_for_alert(fixed_now, catch_up=True), now=fixed_now
                    )
                    self.qapp.processEvents()
                    popup_overdue_metas = [
                        lbl
                        for lbl in qr.due_window.findChildren(app.QLabel)
                        if lbl.objectName() == "cardMetaOverdue"
                    ]
                    self.assertEqual(len(popup_overdue_metas), 1)
                    self.assertEqual(popup_overdue_metas[0].text(), "Due · Today · 2:00 PM")
                    self.assertEqual(popup_overdue_metas[0].parent().objectName(), "overdueCard")
                    popup_title = next(
                        lbl
                        for lbl in qr.due_window.findChildren(app.QLabel)
                        if lbl.text() == "Overdue meta"
                    )
                    self.assertEqual(popup_title.objectName(), "cardTitleOverdue")
                    # Non-overdue, undated, and recurring due-popup wording stays plain.
                    for row_id, expected_text in (
                        (upcoming_id, "Due · Today · 6:00 PM"),
                        (undated_id, "No due date"),
                        (
                            recurring_id,
                            "Due · Today · 6:00 PM   ·   ↻ Every day at 6:00 PM",
                        ),
                    ):
                        card = qr._build_due_card(store.get(row_id), fixed_now)
                        card_meta = next(
                            lbl
                            for lbl in card.findChildren(app.QLabel)
                            if lbl.objectName() == "cardMeta"
                        )
                        self.assertEqual(card_meta.text(), expected_text)
                    qr._user_dismiss_due_popup()
                    self.qapp.processEvents()

                    qr.show_list_window()
                    self.qapp.processEvents()
                    list_overdue_metas = [
                        lbl
                        for lbl in qr.list_window.findChildren(app.QLabel)
                        if lbl.objectName() == "cardMetaOverdue"
                    ]
                    self.assertEqual(len(list_overdue_metas), 1)
                    self.assertEqual(list_overdue_metas[0].text(), "Due · Today · 2:00 PM")
                    overdue_card = next(
                        card
                        for card in qr.list_window.findChildren(app.ListCard)
                        if card.property("reminderId") == overdue_id
                    )
                    self.assertEqual(overdue_card.objectName(), "overdueCard")
                    list_normal_metas = [
                        lbl.text()
                        for lbl in qr.list_window.findChildren(app.QLabel)
                        if lbl.objectName() in ("cardMeta", "cardMetaRecur")
                    ]
                    self.assertIn("Due · Today · 6:00 PM", list_normal_metas)
                    self.assertIn("No due date", list_normal_metas)
                    self.assertIn(
                        "Due · Today · 6:00 PM   ·   ↻ Every day at 6:00 PM",
                        list_normal_metas,
                    )
                    section_headers = [
                        lbl.text()
                        for lbl in qr.list_window.findChildren(app.QLabel)
                        if lbl.objectName() == "listSectionHeader"
                    ]
                    self.assertIn("Overdue", section_headers)
                    self.assertEqual(store.get(overdue_id)["status"], "pending")
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_due_popup_compact_height_and_actions_fit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "due_compact.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                now = datetime.now()
                store.add("Short due reminder", due=now - timedelta(minutes=10), now=now)
                qr.present_due_reminders(store.due_for_alert(now, catch_up=True), now=now)
                self.qapp.processEvents()
                win = qr.due_window
                self.assertIsNotNone(win)
                self.assertEqual(win.windowTitle(), "QuickRemind - Due")
                self.assertEqual(win.objectName(), "pageRoot")
                self.assertEqual(win.styleSheet(), "")
                self.assertEqual(qr.due_header_label.objectName(), "dueTitle")
                self.assertEqual(qr.due_header_label.text(), "Reminder due")
                self.assertGreaterEqual(win.minimumWidth(), app.DUE_POPUP_MIN_WIDTH)
                self.assertLess(win.minimumHeight(), 245)

                # Single short reminder: height comes from actual header/card/footer content.
                content_h = qr.due_cards_layout.sizeHint().height()
                header_h = qr.due_header_layout.sizeHint().height()
                footer_h = qr.due_footer_layout.sizeHint().height()
                margins = qr.due_root_layout.contentsMargins()
                spacing = qr.due_root_layout.spacing()
                natural_h = (
                    margins.top()
                    + header_h
                    + spacing
                    + content_h
                    + spacing
                    + footer_h
                    + margins.bottom()
                )
                self.assertEqual(win.height(), natural_h)
                self.assertEqual(qr.due_scroll.height(), content_h)
                self.assertLess(win.height(), 245)
                self.assertGreaterEqual(win.height(), 120)

                action_buttons = [
                    btn
                    for btn in win.findChildren(app.QPushButton)
                    if btn.text() in ("Done", "Tomorrow", "Next Week", "Snooze", "Choose Date…")
                ]
                self.assertEqual(len(action_buttons), 5)
                row_tops = {
                    btn.mapTo(win, app.QPoint(0, 0)).y() for btn in action_buttons
                }
                self.assertEqual(len(row_tops), 1, f"Actions wrapped onto multiple rows: {row_tops}")
                right_edge = max(
                    btn.mapTo(win, btn.rect().topRight()).x() for btn in action_buttons
                )
                bottom_edge = max(
                    btn.mapTo(win, btn.rect().bottomRight()).y() for btn in action_buttons
                )
                self.assertLessEqual(right_edge, win.width())
                self.assertLessEqual(bottom_edge, win.height())

                # Many due items: cap height and let the scroll area scroll.
                for i in range(8):
                    store.add(f"Extra due {i}", due=now - timedelta(minutes=20 + i), now=now)
                qr.present_due_reminders(store.due_for_alert(now, catch_up=True), now=now)
                self.qapp.processEvents()
                self.assertLessEqual(win.height(), app.DUE_POPUP_MAX_HEIGHT)
                self.assertGreater(qr.due_cards_layout.sizeHint().height(), win.height())
                self.assertGreater(qr.due_scroll.verticalScrollBar().maximum(), 0)
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_due_popup_preserves_position_and_width_across_rebuilds(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "due_anchor.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                now = datetime.now()
                first_id = store.add("First due", due=now - timedelta(minutes=10), now=now)
                second_id = store.add("Second due", due=now - timedelta(minutes=5), now=now)
                qr.present_due_reminders(store.due_for_alert(now, catch_up=True), now=now)
                self.qapp.processEvents()
                win = qr.due_window
                self.assertIsNotNone(win)
                self.assertEqual(len(qr.displayed_due_ids), 2)
                initial_pos = win.pos()
                initial_width = win.width()
                initial_height = win.height()

                # Done on one of multiple reminders keeps position/width and shrinks height.
                qr._handle_due_action(first_id, "done")
                self.qapp.processEvents()
                self.assertIsNotNone(qr.due_window)
                self.assertEqual(win.pos(), initial_pos)
                self.assertEqual(win.width(), initial_width)
                self.assertLess(win.height(), initial_height)
                remaining = store.due_pending(datetime.now())
                self.assertEqual([int(r["id"]) for r in remaining], [second_id])

                # Manual user move must survive a rebuild.
                moved = app.QPoint(45, 70)
                win.move(moved)
                self.qapp.processEvents()
                self.assertEqual(win.pos(), moved)
                width_before = win.width()
                height_before = win.height()
                qr._populate_due_window(remaining)
                self.qapp.processEvents()
                self.assertEqual(win.pos(), moved)
                self.assertEqual(win.width(), width_before)
                self.assertEqual(win.height(), height_before)

                # Another reminder becoming due while open also keeps the anchor.
                store.add("Third due", due=now - timedelta(minutes=2), now=now)
                qr.present_due_reminders(store.due_for_alert(datetime.now(), catch_up=True))
                self.qapp.processEvents()
                self.assertEqual(win.pos(), moved)
                self.assertEqual(win.width(), width_before)
                self.assertEqual(len(qr.displayed_due_ids), 2)
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_due_popup_snooze_menu_triggers_one_hour_preset(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "snooze_menu.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                before = datetime.now()
                rid = store.add("Snooze menu action", due=before - timedelta(minutes=5), now=before)
                qr.present_due_reminders(store.due_for_alert(before, catch_up=True), now=before)
                self.qapp.processEvents()
                self.assertIsNotNone(qr.due_window)
                snooze_btn = next(
                    b for b in qr.due_window.findChildren(app.QPushButton) if b.text() == "Snooze"
                )
                menu = snooze_btn.menu()
                self.assertIsNotNone(menu)
                self.assertEqual(menu.objectName(), "dueSnoozeMenu")
                actions = {a.text(): a for a in menu.actions()}
                expected_labels = [label for label, _ in core.snooze_menu_presets(before)]
                self.assertEqual([a.text() for a in menu.actions()], expected_labels)
                # The menu inherits the global themed QMenu QSS instead of a local override.
                self.assertEqual(menu.styleSheet(), "")
                self.assertIn("QMenu", self.qapp.styleSheet())

                actions["1 Hour"].trigger()
                self.qapp.processEvents()
                self.assertIsNone(qr.due_window)
                row = store.get(rid)
                self.assertEqual(row["status"], "pending")
                due_after = datetime.fromisoformat(row["due_at"])
                self.assertGreaterEqual(due_after, before + timedelta(minutes=59))
                self.assertLessEqual(due_after, datetime.now() + timedelta(minutes=61))
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_due_popup_snooze_menu_next_week_triggers_preset(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "snooze_next_week.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                now = datetime(2026, 12, 28, 10, 15, 0)
                rid = store.add("Snooze menu next week", due=now, now=now)
                qr.present_due_reminders(store.due_for_alert(now, catch_up=True), now=now)
                self.qapp.processEvents()
                snooze_btn = next(
                    b for b in qr.due_window.findChildren(app.QPushButton) if b.text() == "Snooze"
                )
                actions = {a.text(): a for a in snooze_btn.menu().actions()}
                self.assertIn("Next Week", actions)

                actions["Next Week"].trigger()
                self.qapp.processEvents()
                self.assertIsNone(qr.due_window)
                row = store.get(rid)
                self.assertEqual(row["status"], "pending")
                due_after = datetime.fromisoformat(row["due_at"])
                expected_day = datetime.now().date() + timedelta(days=7)
                self.assertEqual(due_after.date(), expected_day)
                self.assertEqual(due_after.time(), time(10, 15, 0))
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_due_popup_snooze_menu_offers_next_morning_in_evening(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "evening_snooze_menu.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                today = datetime.now().date()
                before_evening = datetime.combine(today, time(17, 59, 59))
                rid = store.add(
                    "Evening snooze menu",
                    due=before_evening - timedelta(minutes=5),
                    now=before_evening,
                )
                qr.present_due_reminders(
                    store.due_for_alert(before_evening, catch_up=True), now=before_evening
                )
                self.qapp.processEvents()
                snooze_btn = next(
                    b for b in qr.due_window.findChildren(app.QPushButton) if b.text() == "Snooze"
                )
                self.assertEqual(
                    [a.text() for a in snooze_btn.menu().actions()],
                    ["10 Minutes", "1 Hour", "This Evening", "Next Week"],
                )

                qr._destroy_due_window()
                self.qapp.processEvents()
                evening = datetime.combine(today, time(18, 0, 0))
                qr.present_due_reminders(
                    store.due_for_alert(evening, catch_up=True), now=evening
                )
                self.qapp.processEvents()
                snooze_btn = next(
                    b for b in qr.due_window.findChildren(app.QPushButton) if b.text() == "Snooze"
                )
                actions = {a.text(): a for a in snooze_btn.menu().actions()}
                self.assertEqual(
                    list(actions),
                    ["10 Minutes", "1 Hour", "Tomorrow Morning", "Next Week"],
                )
                self.assertNotIn("This Evening", actions)

                actions["Tomorrow Morning"].trigger()
                self.qapp.processEvents()
                self.assertIsNone(qr.due_window)
                row = store.get(rid)
                self.assertEqual(row["status"], "pending")
                due_after = datetime.fromisoformat(row["due_at"])
                self.assertEqual(due_after.time(), time(9, 0, 0))
                self.assertGreater(due_after, evening)
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_startup_opens_list_only_on_first_run_or_explicit_flag(self) -> None:
        # Subsequent launches (no flags) stay minimized to the tray.
        self.assertIsNone(app.startup_window_purpose(False, False, False))
        # Very first run opens the list, as does an explicit --list.
        self.assertEqual(app.startup_window_purpose(True, False, False), "list")
        self.assertEqual(app.startup_window_purpose(False, True, False), "list")
        self.assertEqual(app.startup_window_purpose(True, True, False), "list")
        # --capture still takes precedence, including on the first run.
        self.assertEqual(app.startup_window_purpose(False, False, True), "capture")
        self.assertEqual(app.startup_window_purpose(True, True, True), "capture")

        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "first_run_ui.sqlite3"
            store = core.ReminderStore(db_path, auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                self.assertTrue(qr.is_first_run)
            finally:
                qr.shutdown()
                self.qapp.processEvents()

            reopened = core.ReminderStore(db_path, auto_backup=False)
            qr2 = app.QuickRemindApp(store=reopened, start_services=False)
            try:
                self.assertFalse(qr2.is_first_run)
            finally:
                qr2.shutdown()
                self.qapp.processEvents()

    def test_tray_pause_options_tooltip_expiry_and_resume_catch_up(self) -> None:
        class _FakeTray:
            def __init__(self) -> None:
                self.tooltip = ""
                self.icon = None

            def setToolTip(self, text: str) -> None:
                self.tooltip = text

            def setIcon(self, icon) -> None:
                self.icon = icon

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "pause_ui.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                qr._build_tray_menu()
                qr.tray_icon = _FakeTray()
                t0 = datetime(2026, 1, 15, 10, 0, 0)
                rid = store.add(
                    "Missed while paused",
                    due=t0 - timedelta(minutes=5),
                    now=t0 - timedelta(minutes=10),
                )

                qr._refresh_tray_state(t0)
                self.assertIsNotNone(qr._pause_1h_action)
                self.assertIsNotNone(qr._pause_tomorrow_action)
                self.assertIsNotNone(qr._resume_action)
                self.assertEqual(qr._pause_1h_action.text(), "Pause reminders for 1 hour")
                self.assertEqual(qr._pause_tomorrow_action.text(), "Pause until tomorrow (9:00 AM)")
                self.assertEqual(qr._resume_action.text(), "Resume reminders")
                self.assertTrue(qr._pause_1h_action.isEnabled())
                self.assertTrue(qr._pause_tomorrow_action.isEnabled())
                self.assertFalse(qr._resume_action.isEnabled())
                self.assertIn("1 due", qr.tray_icon.tooltip)

                # Pause for one hour: persists, updates tooltip/menu, suppresses due popups.
                until = qr.pause_reminders_for_one_hour(now=t0)
                self.assertEqual(until, t0 + timedelta(hours=1))
                self.assertEqual(store.get_paused_until(), until)
                self.assertFalse(qr._pause_1h_action.isEnabled())
                self.assertFalse(qr._pause_tomorrow_action.isEnabled())
                self.assertTrue(qr._resume_action.isEnabled())
                self.assertIn("paused", qr.tray_icon.tooltip.lower())
                for offset in (timedelta(minutes=10), timedelta(minutes=30)):
                    qr._check_due(catch_up=False, now=t0 + offset)
                    qr._check_due(catch_up=True, now=t0 + offset)
                    self.qapp.processEvents()
                    self.assertIsNone(qr.due_window)
                self.assertEqual(
                    [int(r["id"]) for r in store.all_pending()], [rid]
                )
                self.assertEqual(store.get(rid)["status"], "pending")
                self.assertEqual(store.due_pending(t0 + timedelta(minutes=30))[0]["id"], rid)

                # Expiry triggers one catch-up pass; overdue reminder appears once.
                qr._check_due(catch_up=False, now=until)
                self.qapp.processEvents()
                self.assertIsNotNone(qr.due_window)
                self.assertEqual(qr.displayed_due_ids, {rid})
                self.assertIsNone(store.get_paused_until())
                self.assertTrue(qr._pause_1h_action.isEnabled())
                self.assertFalse(qr._resume_action.isEnabled())
                qr._check_due(catch_up=False, now=until + timedelta(seconds=2))
                self.qapp.processEvents()
                self.assertEqual(qr.displayed_due_ids, {rid})
                self.assertEqual(len(store.due_for_alert(until + timedelta(seconds=3))), 0)

                # Dismissing acknowledges (no spam), then pause until tomorrow 9 AM.
                qr._user_dismiss_due_popup()
                self.qapp.processEvents()
                self.assertIsNone(qr.due_window)
                tomorrow_until = qr.pause_until_tomorrow(now=t0 + timedelta(hours=2))
                self.assertEqual(tomorrow_until, datetime(2026, 1, 16, 9, 0, 0))
                self.assertEqual(store.get_paused_until(), tomorrow_until)
                qr._check_due(catch_up=False, now=t0 + timedelta(hours=2, minutes=5))
                self.qapp.processEvents()
                self.assertIsNone(qr.due_window)

                # Resume clears pause and runs a single catch-up pass (even though acknowledged).
                qr.resume_reminders(now=t0 + timedelta(hours=2, minutes=10))
                self.qapp.processEvents()
                self.assertIsNotNone(qr.due_window)
                self.assertEqual(qr.displayed_due_ids, {rid})
                self.assertIsNone(store.get_paused_until())
                self.assertTrue(qr._pause_1h_action.isEnabled())
                self.assertFalse(qr._resume_action.isEnabled())
                qr._check_due(catch_up=False, now=t0 + timedelta(hours=2, minutes=11))
                self.qapp.processEvents()
                self.assertEqual(qr.displayed_due_ids, {rid})
                self.assertEqual(
                    len(store.due_for_alert(t0 + timedelta(hours=2, minutes=12))), 0
                )
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_tray_left_click_toggles_list_window(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "tray.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                trigger = app.QSystemTrayIcon.ActivationReason.Trigger
                double_click = app.QSystemTrayIcon.ActivationReason.DoubleClick

                qr._on_tray_activated(trigger)
                self.qapp.processEvents()
                self.assertIsNotNone(qr.list_window)
                self.assertTrue(qr.list_window.isVisible())

                qr._on_tray_activated(trigger)
                self.qapp.processEvents()
                self.assertFalse(qr.list_window.isVisible())

                qr._on_tray_activated(trigger)
                self.qapp.processEvents()
                self.assertTrue(qr.list_window.isVisible())

                qr._on_tray_activated(double_click)
                self.qapp.processEvents()
                self.assertTrue(qr.list_window.isVisible())
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_delete_key_on_focused_list_card_uses_undo_path(self) -> None:
        from PySide6.QtGui import QKeyEvent

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "delete-key.sqlite3", auto_backup=False)
            first_id = store.add("First delete-key entry")
            second_id = store.add("Second delete-key entry")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                qr.show_list_window()
                self.qapp.processEvents()

                def _card_for(reminder_id: int):
                    for i in range(qr.list_cards_layout.count()):
                        widget = qr.list_cards_layout.itemAt(i).widget()
                        if widget is not None and widget.property("reminderId") == reminder_id:
                            return widget
                    return None

                def _press_delete(card) -> None:
                    card.setFocus()
                    self.qapp.processEvents()
                    delete_key = QKeyEvent(
                        app.QEvent.Type.KeyPress,
                        app.Qt.Key.Key_Delete,
                        app.Qt.KeyboardModifier.NoModifier,
                    )
                    app.QApplication.sendEvent(card, delete_key)
                    self.qapp.processEvents()

                # Delete key removes immediately and exposes the same Undo toast as the button.
                first_card = _card_for(first_id)
                self.assertIsNotNone(first_card)
                self.assertEqual(first_card.focusPolicy(), app.Qt.FocusPolicy.StrongFocus)
                _press_delete(first_card)
                self.assertIsNone(store.get(first_id))
                self.assertIsNotNone(store.get(second_id))
                self.assertIsNotNone(qr.toast_window)
                undo_btn = next(
                    b for b in qr.toast_window.findChildren(app.QPushButton) if b.text() == "Undo"
                )
                undo_btn.click()
                self.qapp.processEvents()
                self.assertIsNotNone(store.get(first_id))
                self.assertEqual(store.get(first_id)["title"], "First delete-key entry")

                # Deleting the other card leaves the first entry untouched.
                second_card = _card_for(second_id)
                self.assertIsNotNone(second_card)
                _press_delete(second_card)
                self.assertIsNone(store.get(second_id))
                self.assertIsNotNone(store.get(first_id))
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_list_keyboard_navigation_space_toggle_and_enter_edit(self) -> None:
        from PySide6.QtGui import QKeyEvent

        def _press(widget, key, text: str = "") -> None:
            app.QApplication.sendEvent(
                widget,
                QKeyEvent(
                    app.QEvent.Type.KeyPress,
                    key,
                    app.Qt.KeyboardModifier.NoModifier,
                    text,
                ),
            )
            self.qapp.processEvents()

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "keyboard_nav.sqlite3", auto_backup=False)
            future_due = (datetime.now() + timedelta(days=2)).replace(second=0, microsecond=0)
            recurring_id = store.add(
                "Nav recurring",
                due=future_due,
                recurrence=core.RecurrenceRule(freq="daily", time_str="09:00"),
            )
            entry_ids = [store.add(f"Nav entry {i:02d}") for i in range(20)]
            completed_id = store.add("Nav completed", due=datetime.now() + timedelta(days=3))
            store.complete(completed_id)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                qr.show_list_window()
                self.qapp.processEvents()
                qr.show_completed_checkbox.setChecked(True)
                self.qapp.processEvents()

                def _card(reminder_id: int):
                    for i in range(qr.list_cards_layout.count()):
                        widget = qr.list_cards_layout.itemAt(i).widget()
                        if (
                            isinstance(widget, app.ListCard)
                            and widget.property("reminderId") == reminder_id
                        ):
                            return widget
                    return None

                first = _card(recurring_id)
                self.assertIsNotNone(first)
                first.setFocus()
                self.qapp.processEvents()
                self.assertIs(self.qapp.focusWidget(), first)

                # Up on the first card stays put; Down moves in display order.
                _press(first, app.Qt.Key.Key_Up)
                self.assertIs(self.qapp.focusWidget(), first)
                _press(first, app.Qt.Key.Key_Down)
                self.assertIs(self.qapp.focusWidget(), _card(entry_ids[0]))
                _press(self.qapp.focusWidget(), app.Qt.Key.Key_Up)
                self.assertIs(self.qapp.focusWidget(), first)

                # Walk far down: focus follows the visible cards and scrolls into view.
                for _ in range(16):
                    _press(self.qapp.focusWidget(), app.Qt.Key.Key_Down)
                focused = self.qapp.focusWidget()
                self.assertIs(focused, _card(entry_ids[15]))
                by_text = {b.text(): b for b in focused.findChildren(app.QPushButton)}
                self.assertTrue(by_text["Edit"].isVisible(), "focused row should reveal secondary actions")
                bar = qr.list_scroll.verticalScrollBar()
                self.assertGreater(bar.value(), 0)
                _press(focused, app.Qt.Key.Key_Up)
                self.assertIs(self.qapp.focusWidget(), _card(entry_ids[14]))

                # Space toggles Done on a pending non-recurring card.
                target = _card(entry_ids[2])
                target.setFocus()
                self.qapp.processEvents()
                _press(target, app.Qt.Key.Key_Space)
                self.assertEqual(store.get(entry_ids[2])["status"], "completed")
                self.assertIsNotNone(store.get(entry_ids[2])["completed_at"])

                # Space on a recurring card advances to its next occurrence and keeps it pending.
                rec_card = _card(recurring_id)
                before = datetime.fromisoformat(store.get(recurring_id)["due_at"])
                rec_card.setFocus()
                self.qapp.processEvents()
                _press(rec_card, app.Qt.Key.Key_Space)
                row = store.get(recurring_id)
                self.assertEqual(row["status"], "pending")
                self.assertGreater(datetime.fromisoformat(row["due_at"]), before)

                # Space on a completed card acts as Undo.
                completed_card = _card(completed_id)
                self.assertIsNotNone(completed_card)
                completed_card.setFocus()
                self.qapp.processEvents()
                _press(completed_card, app.Qt.Key.Key_Space)
                self.assertEqual(store.get(completed_id)["status"], "pending")

                opened: list[int] = []

                class _FakeEditDialog:
                    def __init__(self, parent, row, on_save, default_time=None):
                        opened.append(int(row["id"]))

                    def exec(self):
                        return app.QDialog.DialogCode.Rejected

                with mock.patch.object(app, "EditEntryDialog", _FakeEditDialog):
                    # Enter on a pending card requests Edit for that entry.
                    edit_card = _card(entry_ids[4])
                    edit_card.setFocus()
                    self.qapp.processEvents()
                    _press(edit_card, app.Qt.Key.Key_Return)
                    self.assertEqual(opened, [entry_ids[4]])

                    # Enter on a completed card does not request Edit.
                    store.complete(entry_ids[5])
                    qr.refresh_list_window()
                    self.qapp.processEvents()
                    done_card = _card(entry_ids[5])
                    self.assertIsNotNone(done_card)
                    done_card.setFocus()
                    self.qapp.processEvents()
                    _press(done_card, app.Qt.Key.Key_Return)
                    self.assertEqual(opened, [entry_ids[4]])

                # Typing in the quick-add input is never hijacked by list navigation.
                pending_before = {
                    int(r["id"]): r["status"] for r in store.all_pending()
                }
                add_input = qr.list_add_input
                # Recurring Done showed a non-activating toast; in offscreen Qt it can take
                # activation, so bring the list back to front before testing add-bar typing.
                if qr.toast_window is not None:
                    qr._close_toast(qr.toast_window)
                qr.list_window.raise_()
                qr.list_window.activateWindow()
                add_input.setFocus()
                self.qapp.processEvents()
                self.assertIs(self.qapp.focusWidget(), add_input)
                for ch in ("a", "b", "c", " "):
                    key = app.Qt.Key.Key_Space if ch == " " else app.Qt.Key.Key_A
                    _press(add_input, key, ch)
                self.assertEqual(add_input.toPlainText(), "abc ")
                self.assertIs(self.qapp.focusWidget(), add_input)
                _press(add_input, app.Qt.Key.Key_Up)
                self.assertIs(self.qapp.focusWidget(), add_input)
                self.assertEqual(
                    {int(r["id"]): r["status"] for r in store.all_pending()},
                    pending_before,
                )

                # Space on the Show completed checkbox toggles it, not a focused card action.
                add_input.setPlainText("")
                checkbox = qr.show_completed_checkbox
                checkbox.setFocus()
                self.qapp.processEvents()
                checked_before = checkbox.isChecked()
                for event_type in (app.QEvent.Type.KeyPress, app.QEvent.Type.KeyRelease):
                    app.QApplication.sendEvent(
                        checkbox,
                        QKeyEvent(
                            event_type,
                            app.Qt.Key.Key_Space,
                            app.Qt.KeyboardModifier.NoModifier,
                            " ",
                        ),
                    )
                self.qapp.processEvents()
                self.assertNotEqual(checkbox.isChecked(), checked_before)
                self.assertEqual(
                    {int(r["id"]): r["status"] for r in store.all_pending()},
                    pending_before,
                )
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_delete_undo_round_trip_and_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "undo.sqlite3", auto_backup=False)
            due = datetime.now() + timedelta(days=2)
            rule = core.RecurrenceRule(freq="weekly", time_str="09:30")
            rid = store.add(
                "Undo round trip",
                due=due,
                recurrence=rule,
                now=datetime(2026, 12, 27, 12, 0, 0),
            )
            completed_id = store.add(
                "Undo completed",
                due=due,
                now=datetime(2026, 12, 27, 12, 0, 0),
            )
            store.complete(completed_id, now=datetime(2026, 12, 27, 12, 5, 0))
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                qr.show_list_window()
                self.qapp.processEvents()

                def _undo_button():
                    self.assertIsNotNone(qr.toast_window)
                    return next(
                        b
                        for b in qr.toast_window.findChildren(app.QPushButton)
                        if b.text() == "Undo"
                    )

                before = dict(store.get(rid))
                qr._delete_from_list(store.get(rid))
                self.qapp.processEvents()
                self.assertIsNone(store.get(rid))
                _undo_button().click()
                self.qapp.processEvents()
                self.assertEqual(dict(store.get(rid)), before)
                self.assertIsNone(qr.toast_window)
                self.assertIsNone(qr._pending_undo)

                completed_before = dict(store.get(completed_id))
                qr._delete_from_list(store.get(completed_id))
                self.qapp.processEvents()
                self.assertIsNone(store.get(completed_id))
                _undo_button().click()
                self.qapp.processEvents()
                self.assertEqual(dict(store.get(completed_id)), completed_before)
                self.assertEqual(store.get(completed_id)["status"], "completed")
                self.assertIsNotNone(store.get(completed_id)["completed_at"])

                # Once the toast expires, the undo snapshot is discarded and stale callbacks no-op.
                with mock.patch.object(app, "UNDO_TOAST_DURATION_MS", 80):
                    qr._delete_from_list(store.get(rid))
                    self.qapp.processEvents()
                    self.assertIsNone(store.get(rid))
                    self.assertIsNotNone(qr._pending_undo)
                    token = qr._pending_undo[0]
                    self.assertTrue(
                        _pump(self.qapp, lambda: qr.toast_window is None, timeout=1.5),
                        "Undo toast did not auto-close",
                    )
                    self.assertIsNone(qr._pending_undo)
                    qr._undo_delete(token)
                    self.qapp.processEvents()
                    self.assertIsNone(store.get(rid))
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_key_controls_have_accessible_names(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "a11y.sqlite3", auto_backup=False)
            pending_id = store.add("Pending a11y entry", due=datetime.now() + timedelta(hours=1))
            completed_id = store.add("Completed a11y entry")
            store.complete(completed_id)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                # Tray actions
                menu = qr._build_tray_menu()
                tray_actions = [a for a in menu.actions() if not a.isSeparator()]
                self.assertGreaterEqual(len(tray_actions), 6)
                for action in tray_actions:
                    # QAction has no accessibleName in Qt 6; clear text + tooltips serve as its accessible labels.
                    self.assertTrue(action.text().strip())
                    self.assertTrue(action.toolTip().strip(), f"Missing tooltip: {action.text()}")

                # Quick capture
                qr.show_capture()
                self.qapp.processEvents()
                cap = qr.capture_window
                self.assertTrue(cap.input.accessibleName().strip())
                self.assertTrue(cap.add_btn.accessibleName().strip())
                self.assertTrue(cap.preview_label.accessibleName().strip())
                self.assertTrue(cap.input.accessibleDescription().strip())
                qr.hide_capture()
                self.qapp.processEvents()

                # Due popup buttons + snooze menu actions
                store.reschedule(pending_id, datetime.now() - timedelta(minutes=5))
                qr.present_due_reminders(store.due_for_alert(datetime.now(), catch_up=True))
                self.qapp.processEvents()
                self.assertIsNotNone(qr.due_window)
                due_buttons = qr.due_window.findChildren(app.QPushButton)
                for btn in due_buttons:
                    self.assertTrue(btn.accessibleName().strip(), f"Missing a11y name: {btn.text()}")
                snooze_btn = next(b for b in due_buttons if b.text() == "Snooze")
                for action in snooze_btn.menu().actions():
                    self.assertTrue(action.text().strip())
                    self.assertTrue(action.toolTip().strip())
                # Popup fits fully inside the available screen geometry.
                self.assertTrue(
                    app._current_screen_geometries()[0].contains(qr.due_window.geometry()),
                    f"Due popup outside screen: {qr.due_window.geometry()}",
                )
                qr._user_dismiss_due_popup()
                self.qapp.processEvents()

                # List window controls and row action buttons
                qr.show_list_window()
                qr.show_completed_checkbox.setChecked(True)
                self.qapp.processEvents()
                for widget in (
                    qr.list_add_input,
                    qr.list_add_btn,
                    qr.show_completed_checkbox,
                ):
                    self.assertTrue(widget.accessibleName().strip())
                cards = [
                    qr.list_cards_layout.itemAt(i).widget()
                    for i in range(qr.list_cards_layout.count())
                    if isinstance(qr.list_cards_layout.itemAt(i).widget(), app.ListCard)
                ]
                self.assertGreaterEqual(len(cards), 2)
                for card in cards:
                    for btn in card.findChildren(app.QPushButton):
                        self.assertTrue(
                            btn.accessibleName().strip(), f"Missing a11y name: {btn.text()}"
                        )
                clear_btn = next(
                    b
                    for i in range(qr.list_cards_layout.count())
                    for b in (
                        qr.list_cards_layout.itemAt(i).widget().findChildren(app.QPushButton)
                        if qr.list_cards_layout.itemAt(i).widget() is not None
                        else []
                    )
                    if b.text() == "Clear completed"
                )
                self.assertTrue(clear_btn.accessibleName().strip())

                # Capture window stays inside the current screen's available geometry.
                qr.show_capture()
                self.qapp.processEvents()
                cap = qr.capture_window
                self.assertTrue(
                    app._current_screen_geometries()[0].contains(cap.geometry()),
                    f"Capture outside screen: {cap.geometry()}",
                )
                qr.hide_capture()
                self.qapp.processEvents()

                # Dialogs: inputs and buttons
                row = {
                    "title": "Dialog a11y",
                    "due_at": (datetime.now() + timedelta(days=1)).isoformat(),
                    "recurrence": None,
                }
                choose = app.ChooseDateDialog(None, row, lambda _dt: None)
                try:
                    self.assertTrue(choose.entry.accessibleName().strip())
                    self.assertTrue(choose.ok_btn.accessibleName().strip())
                    for btn in choose.findChildren(app.QPushButton):
                        self.assertTrue(btn.accessibleName().strip())
                finally:
                    choose.deleteLater()
                    self.qapp.processEvents()
                edit = app.EditEntryDialog(None, row, lambda *_args: None)
                try:
                    self.assertTrue(edit.title_entry.accessibleName().strip())
                    self.assertTrue(edit.sched_entry.accessibleName().strip())
                    for btn in edit.findChildren(app.QPushButton):
                        self.assertTrue(btn.accessibleName().strip())
                finally:
                    edit.deleteLater()
                    self.qapp.processEvents()
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_app_uses_configured_hotkey_label_and_default_time(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            cfg_path = Path(temp) / "config.json"
            cfg_path.write_text(
                '{"hotkey": {"modifiers": ["ctrl", "shift"], "key": "K"}, '
                '"default_time": "06:30"}',
                encoding="utf-8",
            )
            store = core.ReminderStore(Path(temp) / "cfg_ui.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(
                store=store, start_services=False, config_path=cfg_path
            )
            try:
                self.assertEqual(qr.hotkey_label, "Ctrl+Shift+K")
                self.assertEqual(qr.default_time, time(6, 30))
                menu = qr._build_tray_menu()
                capture_action = next(a for a in menu.actions() if "Quick Capture" in a.text())
                self.assertIn("Ctrl+Shift+K", capture_action.text())
                self.assertEqual(capture_action.text(), "Quick Capture (Ctrl+Shift+K)")

                # Empty list hint names the configured hotkey, never the default.
                qr.show_list_window()
                self.qapp.processEvents()
                empty_labels = [
                    lbl.text() for lbl in qr.list_window.findChildren(app.QLabel)
                ]
                self.assertIn(
                    "Press Ctrl+Shift+K to capture a reminder from any app.", empty_labels
                )
                self.assertFalse(any("Ctrl + Alt + Space" in text for text in empty_labels))
                self.assertIn("0 reminders", empty_labels)
                qr.list_window.hide()
                self.qapp.processEvents()

                qr.show_capture()
                self.qapp.processEvents()
                cap = qr.capture_window
                cap.input.setPlainText("Tomorrow standup")
                self.qapp.processEvents()
                self.assertIn("6:30 AM", cap.preview_label.text())
                qr.save_capture()
                self.qapp.processEvents()
                saved = store.all_pending()
                self.assertEqual(len(saved), 1)
                self.assertEqual(
                    datetime.fromisoformat(saved[0]["due_at"]).strftime("%H:%M"), "06:30"
                )

                # Conflict warning names the configured combo, not the hardcoded default.
                with mock.patch.object(app, "log_error") as log_mock:
                    qr._show_hotkey_warning()
                self.assertIn("Ctrl+Shift+K", str(log_mock.call_args.args[0]))
                box = getattr(qr, "_hotkey_warning_box", None)
                if box is not None:
                    self.assertIn("Ctrl+Shift+K", box.text())
                    box.close()
                self.qapp.processEvents()
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_keep_capture_open_flag_both_states_and_empty_input(self) -> None:
        from PySide6.QtGui import QKeyEvent

        def _press_key(widget, key) -> None:
            app.QApplication.sendEvent(
                widget,
                QKeyEvent(app.QEvent.Type.KeyPress, key, app.Qt.KeyboardModifier.NoModifier),
            )
            self.qapp.processEvents()

        with tempfile.TemporaryDirectory() as temp:
            # Default/false: save closes the capture window (unchanged behavior).
            cfg_false = Path(temp) / "config_false.json"
            cfg_false.write_text('{"keep_capture_open": false}', encoding="utf-8")
            store_false = core.ReminderStore(Path(temp) / "close_mode.sqlite3", auto_backup=False)
            qr_false = app.QuickRemindApp(
                store=store_false, start_services=False, config_path=cfg_false
            )
            try:
                qr_false.show_capture()
                self.qapp.processEvents()
                qr_false.capture_window.input.setPlainText("Close mode entry")
                _press_key(qr_false.capture_window.input, app.Qt.Key.Key_Return)
                self.assertEqual(len(store_false.all_pending()), 1)
                self.assertIsNone(qr_false.capture_window)
                # Empty Enter still closes without saving.
                qr_false.show_capture()
                self.qapp.processEvents()
                _press_key(qr_false.capture_window.input, app.Qt.Key.Key_Return)
                self.assertEqual(len(store_false.all_pending()), 1)
                self.assertIsNone(qr_false.capture_window)
            finally:
                qr_false.shutdown()
                self.qapp.processEvents()

            # True: save clears input/preview and keeps the same window open and focused.
            cfg_true = Path(temp) / "config_true.json"
            cfg_true.write_text('{"keep_capture_open": true}', encoding="utf-8")
            store_true = core.ReminderStore(Path(temp) / "open_mode.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(
                store=store_true, start_services=False, config_path=cfg_true
            )
            try:
                qr.show_capture()
                self.qapp.processEvents()
                cap = qr.capture_window
                self.assertIsNotNone(cap)
                cap.input.setPlainText("Stay open entry one")
                self.qapp.processEvents()
                self.assertTrue(cap.input.matched_spans == ())
                _press_key(cap.input, app.Qt.Key.Key_Return)
                self.assertEqual(len(store_true.all_pending()), 1)
                self.assertIs(qr.capture_window, cap)
                self.assertTrue(cap.isVisible())
                self.assertEqual(cap.input.toPlainText(), "")
                self.assertEqual(cap.input.matched_spans, ())
                self.assertEqual(cap.preview_label.text(), app.CAPTURE_IDLE_HINT)
                self.assertEqual(cap.preview_label.objectName(), "previewMuted")
                self.assertIs(self.qapp.focusWidget(), cap.input)

                # Clicking Add saves another entry and stays open too.
                cap.input.setPlainText("Stay open entry two")
                self.qapp.processEvents()
                cap.add_btn.click()
                self.qapp.processEvents()
                self.assertEqual(len(store_true.all_pending()), 2)
                self.assertIs(qr.capture_window, cap)
                self.assertEqual(cap.input.toPlainText(), "")
                self.assertIs(self.qapp.focusWidget(), cap.input)

                # Enter on an empty input closes even in keep-open mode.
                _press_key(cap.input, app.Qt.Key.Key_Return)
                self.assertEqual(len(store_true.all_pending()), 2)
                self.assertIsNone(qr.capture_window)

                # Escape still closes without saving.
                qr.show_capture()
                self.qapp.processEvents()
                cap = qr.capture_window
                cap.input.setPlainText("Draft to discard")
                self.qapp.processEvents()
                _press_key(cap.input, app.Qt.Key.Key_Escape)
                self.assertEqual(len(store_true.all_pending()), 2)
                self.assertIsNone(qr.capture_window)
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_native_segoe_ui_variable_font_stack(self) -> None:
        font = app.app_font(app.FONT_SIZE_BODY)
        self.assertEqual(font.family(), "Segoe UI Variable")
        self.assertEqual(list(font.families()), ["Segoe UI Variable", "Segoe UI"])
        self.assertEqual(font.pixelSize(), app.FONT_SIZE_BODY)
        self.assertEqual(font.weight(), app.QFont.Weight.Normal)
        title_font = app.app_font(app.FONT_SIZE_TITLE, app.QFont.Weight.DemiBold)
        self.assertEqual(title_font.pixelSize(), app.FONT_SIZE_TITLE)
        self.assertEqual(title_font.weight(), app.QFont.Weight.DemiBold)
        self.assertEqual(list(title_font.families()), ["Segoe UI Variable", "Segoe UI"])
        # The theme requests the native Windows 11 stack in QSS and on the app font.
        css = app.build_stylesheet("light")
        self.assertIn('font-family: "Segoe UI Variable", "Segoe UI";', css)
        app_font = self.qapp.font()
        self.assertEqual(app_font.family(), "Segoe UI Variable")
        self.assertEqual(list(app_font.families()), ["Segoe UI Variable", "Segoe UI"])
        self.assertEqual(app_font.pixelSize(), app.FONT_SIZE_BODY)

    def test_list_row_secondary_actions_reveal_on_focus_and_hover(self) -> None:
        from PySide6.QtCore import QEvent

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "reveal.sqlite3")
            store.add("Reveal entry")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                qr.show_list_window()
                self.qapp.processEvents()
                cards = [
                    qr.list_cards_layout.itemAt(i).widget()
                    for i in range(qr.list_cards_layout.count())
                ]
                card = next(c for c in cards if isinstance(c, app.ListCard))
                by_text = {b.text(): b for b in card.findChildren(app.QPushButton)}
                self.assertTrue(by_text["Done"].isVisible())
                self.assertTrue(by_text["Delete"].isVisible())
                secondary = [by_text["Tomorrow"], by_text["Date…"], by_text["Edit"]]
                for btn in secondary:
                    self.assertFalse(btn.isVisible(), f"{btn.text()} should be hidden at rest")

                # Keyboard focus inside the row reveals the secondary actions.
                card.setFocus()
                self.qapp.processEvents()
                self.assertTrue(card.hasFocus())
                for btn in secondary:
                    self.assertTrue(btn.isVisible(), f"{btn.text()} should show on row focus")

                # Moving focus to an action inside the row keeps them visible.
                by_text["Done"].setFocus()
                self.qapp.processEvents()
                self.assertTrue(by_text["Done"].hasFocus())
                for btn in secondary:
                    self.assertTrue(btn.isVisible(), f"{btn.text()} should stay while a row button is focused")

                # Moving focus away hides them again.
                qr.list_add_input.setFocus()
                self.qapp.processEvents()
                for btn in secondary:
                    self.assertFalse(btn.isVisible(), f"{btn.text()} should hide when focus leaves")

                # Pointer enter/leave on the row toggles them too.
                app.QApplication.sendEvent(card, QEvent(QEvent.Type.Enter))
                self.qapp.processEvents()
                for btn in secondary:
                    self.assertTrue(btn.isVisible(), f"{btn.text()} should show on hover")
                app.QApplication.sendEvent(card, QEvent(QEvent.Type.Leave))
                self.qapp.processEvents()
                for btn in secondary:
                    self.assertFalse(btn.isVisible(), f"{btn.text()} should hide after hover leaves")
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_list_add_bar_keeps_focus_after_adding(self) -> None:
        from PySide6.QtGui import QKeyEvent

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "add-focus.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                qr.show_list_window()
                self.qapp.processEvents()
                add_input = qr.list_add_input
                self.assertIs(self.qapp.focusWidget(), add_input)

                def _press_enter() -> None:
                    event = QKeyEvent(
                        app.QEvent.Type.KeyPress,
                        app.Qt.Key.Key_Return,
                        app.Qt.KeyboardModifier.NoModifier,
                    )
                    app.QApplication.sendEvent(add_input, event)
                    self.qapp.processEvents()

                # Enter-submit path keeps focus on the add bar for the next entry.
                add_input.setPlainText("First focus entry")
                self.qapp.processEvents()
                _press_enter()
                self.assertEqual(add_input.toPlainText(), "")
                self.assertIs(self.qapp.focusWidget(), add_input)
                self.assertTrue(add_input.hasFocus())

                # Add-button path (with the button holding focus as after a click).
                add_input.setPlainText("Second focus entry")
                self.qapp.processEvents()
                qr.list_add_btn.setFocus()
                self.qapp.processEvents()
                self.assertIs(self.qapp.focusWidget(), qr.list_add_btn)
                qr.list_add_btn.click()
                self.qapp.processEvents()
                self.assertEqual(add_input.toPlainText(), "")
                self.assertIs(self.qapp.focusWidget(), add_input)

                # Consecutive typing continues immediately after adding.
                add_input.setPlainText("Third focus entry")
                self.qapp.processEvents()
                _press_enter()
                self.assertIs(self.qapp.focusWidget(), add_input)
                self.assertEqual(len(store.all_pending()), 3)

                # Clicking Add with an empty bar also returns focus to the bar.
                qr.list_add_btn.setFocus()
                self.qapp.processEvents()
                qr.list_add_btn.click()
                self.qapp.processEvents()
                self.assertEqual(len(store.all_pending()), 3)
                self.assertIs(self.qapp.focusWidget(), add_input)
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_list_section_headers_group_pending_entries_in_order(self) -> None:
        fixed_now = datetime(2026, 12, 27, 16, 0, 0)

        class _FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "sections.sqlite3", auto_backup=False)
            store.add("Later entry", due=datetime(2026, 12, 30, 9, 0, 0), now=fixed_now)
            store.add("Undated entry", due=None, now=fixed_now)
            store.add("Today entry", due=datetime(2026, 12, 27, 17, 0, 0), now=fixed_now)
            store.add("Overdue later", due=datetime(2026, 12, 27, 15, 0, 0), now=fixed_now)
            store.add("Tomorrow entry", due=datetime(2026, 12, 28, 10, 0, 0), now=fixed_now)
            store.add("Overdue earlier", due=datetime(2026, 12, 27, 14, 0, 0), now=fixed_now)
            completed_id = store.add(
                "Completed entry", due=datetime(2026, 12, 27, 12, 0, 0), now=fixed_now
            )
            store.complete(completed_id, now=fixed_now)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                with mock.patch.object(app, "datetime", _FixedDateTime):
                    qr.show_list_window()
                    self.qapp.processEvents()

                    def _layout_tokens() -> list[str]:
                        tokens: list[str] = []
                        for i in range(qr.list_cards_layout.count()):
                            widget = qr.list_cards_layout.itemAt(i).widget()
                            if widget is None:
                                continue
                            if isinstance(widget, app.ListCard):
                                title_label = next(
                                    lbl
                                    for lbl in widget.findChildren(app.QLabel)
                                    if lbl.objectName()
                                    in ("cardTitle", "cardTitleOverdue", "completedTitle")
                                )
                                tokens.append(f"card:{title_label.text()}")
                            elif isinstance(widget, app.QLabel):
                                tokens.append(f"label:{widget.objectName()}:{widget.text()}")
                            else:
                                for lbl in widget.findChildren(app.QLabel):
                                    tokens.append(f"label:{lbl.objectName()}:{lbl.text()}")
                        return tokens

                    self.assertEqual(
                        _layout_tokens(),
                        [
                            "label:listSectionHeader:Overdue",
                            "card:Overdue earlier",
                            "card:Overdue later",
                            "label:listSectionHeader:Today",
                            "card:Today entry",
                            "label:listSectionHeader:Tomorrow",
                            "card:Tomorrow entry",
                            "label:listSectionHeader:Upcoming",
                            "card:Later entry",
                            "label:listSectionHeader:No date",
                            "card:Undated entry",
                        ],
                    )
                    headers = [
                        qr.list_cards_layout.itemAt(i).widget()
                        for i in range(qr.list_cards_layout.count())
                        if qr.list_cards_layout.itemAt(i).widget() is not None
                        and qr.list_cards_layout.itemAt(i).widget().objectName()
                        == "listSectionHeader"
                    ]
                    for header in headers:
                        self.assertEqual(header.focusPolicy(), app.Qt.FocusPolicy.NoFocus)
                        self.assertTrue(
                            header.testAttribute(app.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                        )

                    # Showing completed keeps the existing Recently completed header.
                    qr.show_completed_checkbox.setChecked(True)
                    self.qapp.processEvents()
                    # The header lives in a small row container alongside Clear completed.
                    header_row = qr.list_cards_layout.itemAt(
                        qr.list_cards_layout.count() - 2
                    ).widget()
                    self.assertIsNotNone(header_row)
                    header_labels = [
                        lbl for lbl in header_row.findChildren(app.QLabel)
                        if lbl.text() == "Recently completed"
                    ]
                    self.assertEqual(len(header_labels), 1)
                    self.assertEqual(header_labels[0].objectName(), "muted")
                    clear_buttons = [
                        btn for btn in header_row.findChildren(app.QPushButton)
                        if btn.text() == "Clear completed"
                    ]
                    self.assertEqual(len(clear_buttons), 1)

                    # Empty buckets omit their headers (remove Today and Upcoming entries).
                    for row in store.all_pending():
                        if row["title"] in ("Today entry", "Later entry"):
                            store.delete(int(row["id"]))
                    qr.refresh_list_window()
                    self.qapp.processEvents()
                    labels = [token for token in _layout_tokens() if token.startswith("label:")]
                    self.assertEqual(
                        labels,
                        [
                            "label:listSectionHeader:Overdue",
                            "label:listSectionHeader:Tomorrow",
                            "label:listSectionHeader:No date",
                            "label:muted:Recently completed",
                        ],
                    )
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_clear_completed_button_visibility_confirmation_and_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "clear_ui.sqlite3", auto_backup=False)
            pending_id = store.add("Still pending")
            done_ids = [store.add(f"Done {i}") for i in range(2)]
            for rid in done_ids:
                store.complete(rid)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                qr.show_list_window()
                self.qapp.processEvents()

                def _layout_widgets():
                    widgets = []
                    for i in range(qr.list_cards_layout.count()):
                        w = qr.list_cards_layout.itemAt(i).widget()
                        if w is not None:
                            widgets.append(w)
                    return widgets

                def _clear_buttons():
                    found = []
                    for w in _layout_widgets():
                        found.extend(
                            btn
                            for btn in w.findChildren(app.QPushButton)
                            if btn.text() == "Clear completed"
                        )
                    return found

                def _completed_headers():
                    found = []
                    for w in _layout_widgets():
                        if isinstance(w, app.QLabel) and w.text() == "Recently completed":
                            found.append(w)
                        elif not isinstance(w, app.ListCard):
                            found.extend(
                                lbl
                                for lbl in w.findChildren(app.QLabel)
                                if lbl.text() == "Recently completed"
                            )
                    return found

                # Hidden while Show completed is unchecked.
                self.assertEqual(_clear_buttons(), [])
                self.assertEqual(_completed_headers(), [])

                qr.show_completed_checkbox.setChecked(True)
                self.qapp.processEvents()
                buttons = _clear_buttons()
                self.assertEqual(len(buttons), 1)
                btn = buttons[0]
                self.assertEqual(btn.objectName(), "rowAction")
                self.assertEqual(len(_completed_headers()), 1)

                # Answering No deletes nothing.
                with mock.patch.object(qr, "_confirm_clear_completed", return_value=False):
                    btn.click()
                    self.qapp.processEvents()
                self.assertEqual(len(store.recent_completed()), 2)
                self.assertIsNotNone(store.get(pending_id))
                self.assertEqual(len(_clear_buttons()), 1)

                # Answering Yes clears only completed rows, refreshes list/tray, hides the action.
                with mock.patch.object(
                    qr, "_confirm_clear_completed", return_value=True
                ), mock.patch.object(
                    qr, "_refresh_tray_state", wraps=qr._refresh_tray_state
                ) as tray_refresh:
                    btn.click()
                    self.qapp.processEvents()
                self.assertGreaterEqual(tray_refresh.call_count, 1)
                self.assertEqual(store.recent_completed(), [])
                self.assertIsNotNone(store.get(pending_id))
                self.assertEqual(_clear_buttons(), [])
                self.assertEqual(_completed_headers(), [])
                self.assertTrue(qr.show_completed_checkbox.isChecked())

                # With no completed rows the action stays hidden even when toggled on.
                qr.show_completed_checkbox.setChecked(False)
                qr.show_completed_checkbox.setChecked(True)
                self.qapp.processEvents()
                self.assertEqual(_clear_buttons(), [])
                self.assertEqual(_completed_headers(), [])
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_list_scroll_position_preserved_across_row_actions(self) -> None:
        class _FakeEditDialog:
            def __init__(self, parent, row, on_save, default_time=None):
                self.on_save = on_save

            def exec(self):
                self.on_save("Edited entry", None, None)
                return app.QDialog.DialogCode.Accepted

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "scroll.sqlite3")
            ids = [store.add(f"Scroll entry {i:02d}") for i in range(40)]
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                qr.show_list_window()
                self.qapp.processEvents()
                bar = qr.list_scroll.verticalScrollBar()
                self.assertGreater(bar.maximum(), 600)
                bar.setValue(300)
                self.qapp.processEvents()
                self.assertEqual(bar.value(), 300)

                # Done removes a non-recurring row from the pending list.
                qr._complete_from_list(ids[25])
                self.qapp.processEvents()
                self.assertEqual(bar.value(), 300)

                # Tomorrow keeps the row pending but triggers a rebuild.
                qr._reschedule_from_list(ids[26], "tomorrow")
                self.qapp.processEvents()
                self.assertEqual(bar.value(), 300)

                # Edit saves and rebuilds the list.
                with mock.patch.object(app, "EditEntryDialog", _FakeEditDialog):
                    qr._edit_from_list(store.get(ids[27]))
                self.qapp.processEvents()
                self.assertEqual(store.get(ids[27])["title"], "Edited entry")
                self.assertEqual(bar.value(), 300)

                # Delete removes the entry immediately and keeps the scroll offset.
                row = store.get(ids[28])
                qr._delete_from_list(row)
                self.qapp.processEvents()
                self.assertIsNone(store.get(ids[28]))
                self.assertEqual(bar.value(), 300)
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_choose_date_dialog_rejects_past_times(self) -> None:
        selected: list[datetime] = []
        row = {
            "title": "Past date validation",
            "due_at": (datetime.now() + timedelta(days=1)).isoformat(),
        }
        dialog = app.ChooseDateDialog(None, row, selected.append)
        try:
            dialog.entry.setText("2020-01-01 09:00")
            self.qapp.processEvents()
            self.assertIn("That time has already passed", dialog.preview_label.text())
            self.assertEqual(dialog.preview_label.objectName(), "previewError")
            self.assertFalse(dialog.ok_btn.isEnabled())
            dialog._confirm()
            self.qapp.processEvents()
            self.assertEqual(selected, [])
            self.assertNotEqual(dialog.result(), app.QDialog.DialogCode.Accepted)

            future = (datetime.now() + timedelta(days=2)).replace(second=0, microsecond=0)
            dialog.entry.setText(future.strftime("%Y-%m-%d %H:%M"))
            self.qapp.processEvents()
            self.assertEqual(dialog.preview_label.objectName(), "previewOk")
            self.assertTrue(dialog.ok_btn.isEnabled())
            dialog._confirm()
            self.qapp.processEvents()
            self.assertEqual(selected, [future])
            self.assertEqual(dialog.result(), app.QDialog.DialogCode.Accepted)
        finally:
            dialog.deleteLater()
            self.qapp.processEvents()

    def test_edit_entry_dialog_rejects_past_times_for_changed_schedule(self) -> None:
        saved: list[tuple] = []
        overdue_due = (datetime.now() - timedelta(hours=2)).replace(second=0, microsecond=0)
        row = {"title": "Overdue item", "due_at": overdue_due.isoformat(), "recurrence": None}

        dialog = app.EditEntryDialog(None, row, lambda *args: saved.append(args))
        try:
            # Editing only the title keeps the untouched past schedule saveable.
            self.assertEqual(dialog.preview_label.objectName(), "previewOk")
            self.assertTrue(dialog.ok_btn.isEnabled())
            dialog.title_entry.setText("Renamed overdue item")
            dialog._save()
            self.qapp.processEvents()
            self.assertEqual(saved, [("Renamed overdue item", overdue_due, None)])
        finally:
            dialog.deleteLater()
            self.qapp.processEvents()

        saved.clear()
        dialog = app.EditEntryDialog(None, row, lambda *args: saved.append(args))
        try:
            dialog_buttons = [b.text() for b in dialog.findChildren(app.QPushButton)]
            self.assertIn("Clear schedule", dialog_buttons)
            self.assertNotIn("Clear date", dialog_buttons)
            self.assertEqual(dialog.windowTitle(), "Edit reminder")
            dialog.sched_entry.setText("")
            self.qapp.processEvents()
            self.assertIn("will be saved to your list", dialog.preview_label.text())
            dialog.sched_entry.setText("2020-01-01 09:00")
            self.qapp.processEvents()
            self.assertIn("That time has already passed", dialog.preview_label.text())
            self.assertEqual(dialog.preview_label.objectName(), "previewError")
            self.assertFalse(dialog.ok_btn.isEnabled())
            dialog._save()
            self.qapp.processEvents()
            self.assertEqual(saved, [])

            future = (datetime.now() + timedelta(days=2)).replace(second=0, microsecond=0)
            dialog.sched_entry.setText(future.strftime("%Y-%m-%d %H:%M"))
            self.qapp.processEvents()
            self.assertEqual(dialog.preview_label.objectName(), "previewOk")
            self.assertTrue(dialog.ok_btn.isEnabled())
            dialog._save()
            self.qapp.processEvents()
            self.assertEqual(saved, [("Overdue item", future, None)])
        finally:
            dialog.deleteLater()
            self.qapp.processEvents()

    def test_dismissed_overdue_reminder_stays_dismissed_when_another_fires(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "dismissed.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                first_id = store.add("First overdue reminder", due=datetime.now() - timedelta(minutes=10))
                qr.present_due_reminders(store.due_for_alert(datetime.now(), catch_up=True))
                self.qapp.processEvents()
                self.assertEqual(qr.displayed_due_ids, {first_id})

                # Closing the popup acknowledges the reminder but leaves it pending.
                qr._user_dismiss_due_popup()
                self.qapp.processEvents()
                self.assertIsNone(qr.due_window)
                self.assertEqual(store.get(first_id)["status"], "pending")

                # A later reminder firing must not resurrect the dismissed one.
                second_id = store.add("Second overdue reminder", due=datetime.now() - timedelta(minutes=1))
                new_rows = store.due_for_alert(datetime.now(), catch_up=False)
                self.assertEqual([int(r["id"]) for r in new_rows], [second_id])
                qr.present_due_reminders(new_rows)
                self.qapp.processEvents()
                self.assertEqual(qr.displayed_due_ids, {second_id})

                # Startup / wake-from-sleep catch-up still delivers every overdue pending row.
                qr._user_dismiss_due_popup()
                self.qapp.processEvents()
                catch_up_rows = store.due_for_alert(datetime.now(), catch_up=True)
                qr.present_due_reminders(catch_up_rows)
                self.qapp.processEvents()
                self.assertEqual(qr.displayed_due_ids, {first_id, second_id})
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    def test_system_theme_light_dark_follow_and_due_done_contrast(self) -> None:
        light_css = app.build_stylesheet("light")
        dark_css = app.build_stylesheet("dark")
        self.assertNotEqual(light_css, dark_css)
        self.assertIn(app.THEMES["light"]["window_bg"], light_css)
        self.assertIn(app.THEMES["dark"]["window_bg"], dark_css)
        self.assertIn(app.detect_system_theme(), ("light", "dark"))

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "theme.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                app.apply_theme_to_app(self.qapp, "light")
                qr.theme = "light"
                qr._theme_applied = True
                self.qapp.processEvents()

                overdue_id = store.add("Pay electricity bill", due=datetime.now() - timedelta(minutes=5))
                qr.present_due_reminders(store.due_for_alert(datetime.now(), catch_up=True))
                self.qapp.processEvents()

                done_btn = next(
                    b for b in qr.due_window.findChildren(app.QPushButton) if b.text() == "Done"
                )
                self.assertEqual(done_btn.objectName(), "primary")
                # Render the Done button: its background must be accent blue, never white-on-white
                btn_img = done_btn.grab().toImage()
                self.assertGreater(btn_img.width(), 10)
                self.assertGreater(btn_img.height(), 10)
                sample = btn_img.pixelColor(4, btn_img.height() // 2)
                self.assertLess(sample.red(), 120, f"Done button background looks white: {sample.name()}")
                self.assertGreater(sample.blue(), sample.red() + 60)

                # Switch to dark theme: app palette/stylesheet + inline highlight colors update
                qr.set_theme("dark")
                self.qapp.processEvents()
                self.assertEqual(qr.theme, "dark")
                self.assertIn(app.THEMES["dark"]["window_bg"], self.qapp.styleSheet())
                self.assertEqual(
                    self.qapp.palette().color(app.QPalette.ColorRole.Window).name().upper(),
                    app.THEMES["dark"]["window_bg"].upper(),
                )
                # Open due window repaints dark too
                due_img = qr.due_window.grab().toImage()
                bg_px = due_img.pixelColor(2, 2).name().upper()
                self.assertEqual(bg_px, app.THEMES["dark"]["window_bg"].upper(), f"Due window bg was {bg_px}")
                qr._destroy_due_window()
                self.qapp.processEvents()

                qr.show_capture()
                self.qapp.processEvents()
                cap = qr.capture_window
                cap.input.setPlainText("Check oven in 5 minutes")
                self.qapp.processEvents()
                self.assertEqual([cap.input.toPlainText()[s:e] for s, e in cap.input.matched_spans], ["in 5 minutes"])
                selections = cap.input.extraSelections()
                self.assertTrue(selections)
                hl = selections[0].format.background().color().name().upper()
                self.assertEqual(hl, app.THEMES["dark"]["highlight_bg"].upper())
                qr.hide_capture()

                # Switch back to light theme
                qr.set_theme("light")
                self.qapp.processEvents()
                self.assertEqual(qr.theme, "light")
                self.assertIn(app.THEMES["light"]["window_bg"], self.qapp.styleSheet())
            finally:
                qr.set_theme("light")
                qr.shutdown()
                self.qapp.processEvents()

    def test_highlighted_line_edit_single_line_invariants(self) -> None:
        from PySide6.QtCore import QEvent, QMimeData
        from PySide6.QtGui import QKeyEvent

        widget = app.HighlightedLineEdit(placeholder="test")
        submitted: list[str] = []
        widget.submitted.connect(lambda: submitted.append("submitted"))

        # Shift+Enter must submit rather than inserting a newline
        event = QKeyEvent(
            QEvent.Type.KeyPress, app.Qt.Key.Key_Return, app.Qt.KeyboardModifier.ShiftModifier
        )
        widget.keyPressEvent(event)
        self.assertEqual(submitted, ["submitted"])
        self.assertEqual(widget.toPlainText(), "")

        # Multi-line paste is flattened onto a single line
        mime = QMimeData()
        mime.setText("line one\nline two\r\nline three")
        widget.insertFromMimeData(mime)
        self.assertEqual(widget.toPlainText(), "line one line two line three")

        widget.setPlainText("Call mom in two hours")
        self.qapp.processEvents()
        text = widget.toPlainText()
        self.assertEqual([text[s:e] for s, e in widget.matched_spans], ["in two hours"])
        widget.deleteLater()

    def test_poll_runs_daily_backup_at_most_once_per_day(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "pollbackup.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                with mock.patch.object(store, "ensure_daily_backup", return_value=None) as backup_mock:
                    qr._poll()
                    qr._poll()
                    self.assertEqual(backup_mock.call_count, 1)
                    qr._last_daily_backup_check = None
                    qr._poll()
                    self.assertEqual(backup_mock.call_count, 2)
            finally:
                qr.set_theme("light")
                qr.shutdown()
                self.qapp.processEvents()

    @unittest.skipUnless(sys.platform == "win32", "Windows-only Win32 signature test")
    def test_win32_api_signatures_are_64bit_safe(self) -> None:
        import ctypes
        from ctypes import wintypes

        api = app.get_win32()
        self.assertIs(api.kernel32.CreateMutexW.restype, wintypes.HANDLE)
        self.assertEqual(list(api.kernel32.CloseHandle.argtypes), [wintypes.HANDLE])
        self.assertEqual(api.user32.PostMessageW.argtypes[0], wintypes.HWND)
        self.assertIs(api.user32.PostMessageW.restype, wintypes.BOOL)
        self.assertEqual(getattr(api.user32.GetWindowThreadProcessId.argtypes[1], "_type_", None), wintypes.DWORD)
        self.assertIs(api.user32.CreateWindowExW.restype, wintypes.HWND)
        self.assertIs(api.user32.RegisterHotKey.restype, wintypes.BOOL)
        self.assertEqual(api.shell32.SetCurrentProcessExplicitAppUserModelID.argtypes, [wintypes.LPCWSTR])
        self.assertEqual(list(api.user32.PostThreadMessageW.argtypes), [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM])
        # Zero/None handles must be handled safely without raising
        app.force_foreground_hwnd(0)

    def test_list_window_geometry_persists_on_close_and_restores(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            state_path = Path(temp) / "list_window_state.json"
            store = core.ReminderStore(Path(temp) / "geom.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False, list_window_state_path=state_path)
            qr2 = None
            try:
                screens = app._current_screen_geometries()
                self.assertTrue(screens)
                primary = screens[0]
                qr.show_list_window()
                self.qapp.processEvents()
                win = qr.list_window
                self.assertIsNotNone(win)
                # First run keeps the 780x620 default, centered on the current screen.
                expected_default = app.clamp_list_window_geometry(None, screens)
                self.assertEqual((win.width(), win.height()), (780, 620))
                self.assertEqual(
                    (win.geometry().x(), win.geometry().y()),
                    (expected_default.x(), expected_default.y()),
                )

                new_rect = app.QRect(
                    primary.x() + 22,
                    primary.y() + 18,
                    min(744, max(700, primary.width() - 44)),
                    min(580, max(540, primary.height() - 36)),
                )
                win.setGeometry(new_rect)
                self.qapp.processEvents()
                win.close()
                self.qapp.processEvents()
                saved = app.load_list_window_geometry(state_path)
                self.assertIsNotNone(saved)
                self.assertEqual(saved.getRect(), new_rect.getRect())

                qr.shutdown()
                self.qapp.processEvents()
                store2 = core.ReminderStore(Path(temp) / "geom2.sqlite3")
                qr2 = app.QuickRemindApp(store=store2, start_services=False, list_window_state_path=state_path)
                qr2.show_list_window()
                self.qapp.processEvents()
                win2 = qr2.list_window
                self.assertIsNotNone(win2)
                expected_restored = app.clamp_list_window_geometry(saved, screens)
                self.assertEqual(win2.geometry().getRect(), expected_restored.getRect())
            finally:
                if qr2 is not None:
                    qr2.shutdown()
                qr.shutdown()
                self.qapp.processEvents()

    def test_export_import_actions_cancel_noop_and_tray_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "ui_io.sqlite3", auto_backup=False)
            qr = app.QuickRemindApp(store=store, start_services=False)
            try:
                store.add("Existing UI entry", due=datetime(2027, 5, 1, 9, 0))
                menu = qr._build_tray_menu()
                action_texts = [action.text() for action in menu.actions()]
                self.assertIn("Export reminders...", action_texts)
                self.assertIn("Import reminders...", action_texts)
                export_action = next(
                    action for action in menu.actions() if action.text() == "Export reminders..."
                )
                import_action = next(
                    action for action in menu.actions() if action.text() == "Import reminders..."
                )

                export_path = Path(temp) / "ui-export.json"
                # Cancel export: no file, no toast.
                with mock.patch.object(
                    app.QFileDialog, "getSaveFileName", return_value=("", "")
                ):
                    export_action.trigger()
                    self.qapp.processEvents()
                self.assertFalse(export_path.exists())
                self.assertIsNone(qr.toast_window)

                with mock.patch.object(
                    app.QFileDialog,
                    "getSaveFileName",
                    return_value=(str(export_path.with_suffix("")), ""),
                ):
                    export_action.trigger()
                    self.qapp.processEvents()
                self.assertTrue(export_path.exists())
                self.assertIsNotNone(qr.toast_window)
                toast_texts = [lbl.text() for lbl in qr.toast_window.findChildren(app.QLabel)]
                self.assertTrue(any("Exported 1 reminder" in text for text in toast_texts))
                qr._close_toast(qr.toast_window)
                self.qapp.processEvents()

                # Cancel import: no-op (no backup triggered, no rows added).
                with mock.patch.object(
                    app.QFileDialog, "getOpenFileName", return_value=("", "")
                ):
                    import_action.trigger()
                    self.qapp.processEvents()
                self.assertEqual([r["title"] for r in store.all_pending()], ["Existing UI entry"])
                self.assertFalse((Path(temp) / "backups").exists())

                with mock.patch.object(
                    app.QFileDialog, "getOpenFileName", return_value=(str(export_path), "")
                ):
                    import_action.trigger()
                    self.qapp.processEvents()
                self.assertEqual(
                    sorted(r["title"] for r in store.all_pending()),
                    ["Existing UI entry", "Existing UI entry"],
                )
                backups = list((Path(temp) / "backups").glob("ui_io-????????.sqlite3"))
                self.assertEqual(len(backups), 1)
                self.assertIsNotNone(qr.toast_window)
                toast_texts = [lbl.text() for lbl in qr.toast_window.findChildren(app.QLabel)]
                self.assertTrue(any("Imported 1 reminder" in text for text in toast_texts))
            finally:
                qr.shutdown()
                self.qapp.processEvents()

    @unittest.skipUnless(sys.platform == "win32", "Windows-only Win32 message loop test")
    def test_win32_message_host_power_resume_and_ipc(self) -> None:
        import ctypes

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "win32.sqlite3")
            qr = app.QuickRemindApp(store=store, start_services=False)
            # register_hotkey=False avoids conflicting with a live QuickRemind instance during tests
            qr._start_win32_message_host(register_hotkey=False)
            try:
                deadline = time_mod.time() + 2.0
                while qr.win32_hwnd is None and time_mod.time() < deadline:
                    time_mod.sleep(0.03)
                self.assertIsNotNone(qr.win32_hwnd)
                self.assertNotEqual(qr.win32_hwnd, 0)

                user32 = ctypes.windll.user32
                found = user32.FindWindowW(app.MSG_WINDOW_CLASS, app.APP_NAME)
                self.assertNotEqual(found, 0)

                user32.PostMessageW(qr.win32_hwnd, app.WM_POWERBROADCAST, app.PBT_APMRESUMEAUTOMATIC, 0)
                user32.PostMessageW(qr.win32_hwnd, app.WM_APP_SHOW_LIST, 0, 0)

                ok = _pump(
                    self.qapp,
                    lambda: "system-resume" in qr.native_events_log and "show-list" in qr.native_events_log,
                )
                self.assertTrue(ok, f"Events received: {qr.native_events_log}")
            finally:
                qr.shutdown()
                self.qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
