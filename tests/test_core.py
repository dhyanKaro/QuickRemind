from __future__ import annotations

import importlib.machinery
import importlib.util
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import core  # noqa: E402

APP_PATH = ROOT_DIR / "app.pyw"
loader = importlib.machinery.SourceFileLoader("quickremind_app", str(APP_PATH))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)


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

    def test_slash_calendar_date(self) -> None:
        entry = core.parse_entry("Submit renewal 12/03/2027", self.now)
        self.assertEqual(entry.title, "Submit renewal")
        self.assertEqual(entry.due_at, datetime(2027, 12, 3, 9, 0, 0))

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

    def test_noon_and_tonight(self) -> None:
        e1 = core.parse_entry("Pay the invoice tomorrow at noon", self.now)
        self.assertEqual(e1.title, "Pay the invoice")
        self.assertEqual(e1.due_at, datetime(2026, 12, 28, 12, 0, 0))

        e2 = core.parse_entry("Take out recycling tonight", self.now)
        self.assertEqual(e2.title, "Take out recycling")
        self.assertEqual(e2.due_at, datetime(2026, 12, 27, 20, 0, 0))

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
            "“Simplicity is prerequisite for reliability.” — Edsger Dijkstra",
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

                # Next week (+7 days)
                d2 = store.reschedule_preset(rid, "next_week", now=now)
                self.assertEqual(d2, datetime(2027, 1, 3, 14, 10, 0))

                # Choose custom date via parse_date_input
                chosen = core.parse_date_input("2027-02-14 16:45", now=now)
                d3 = store.reschedule(rid, chosen)
                self.assertEqual(d3, datetime(2027, 2, 14, 16, 45, 0))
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


class WindowsUiSmokeTests(unittest.TestCase):
    def test_tkinter_windows_instantiate_and_operate_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "ui.sqlite3")
            root = app.tk.Tk()
            root.withdraw()
            qr = app.QuickRemindApp(root, store=store, start_services=False)
            try:
                # 1. Quick capture flow
                qr.show_capture()
                self.assertIsNotNone(qr.capture_entry)
                qr.capture_entry.insert(0, "Call the dentist in two weeks")
                qr._update_capture_preview()
                self.assertIn("Call the dentist", qr.capture_preview_var.get())
                qr.save_capture()
                self.assertEqual(len(store.all_pending()), 1)

                # 2. Overdue popup flow
                overdue_id = store.add("Overdue popup test", due=datetime.now() - timedelta(minutes=10))
                due_rows = store.due_for_alert(datetime.now(), catch_up=True)
                qr.present_due_reminders(due_rows)
                self.assertIn(overdue_id, qr.displayed_due_ids)
                # Closing popup must not complete or delete the reminder
                qr._user_dismiss_due_popup()
                self.assertEqual(store.get(overdue_id)["status"], "pending")

                # 3. Unified list window flow
                qr.show_list_window()
                self.assertIsNotNone(qr.list_add_entry)
                qr.list_add_entry.insert(0, "Read weekly quote every Sunday")
                qr._add_from_list_window()
                self.assertEqual(len(store.all_pending()), 3)
                qr.hide_list_window()
            finally:
                qr.shutdown()

    @unittest.skipUnless(sys.platform == "win32", "Windows-only Win32 message loop test")
    def test_win32_message_host_power_resume_and_ipc(self) -> None:
        import ctypes
        import time as time_mod

        with tempfile.TemporaryDirectory() as temp:
            store = core.ReminderStore(Path(temp) / "win32.sqlite3")
            root = app.tk.Tk()
            root.withdraw()
            qr = app.QuickRemindApp(root, store=store, start_services=False)
            qr._start_win32_message_host()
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
                time_mod.sleep(0.1)

                events = []
                while not qr.event_queue.empty():
                    events.append(qr.event_queue.get_nowait())
                self.assertIn("system-resume", events)
                self.assertIn("show-list", events)
            finally:
                qr.shutdown()


if __name__ == "__main__":
    unittest.main()
