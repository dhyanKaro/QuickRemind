# Export/Import JSON format

Right-click the QuickRemind tray icon and choose **Export reminders...** or **Import reminders...**.

Exports are UTF-8 JSON documents with format version 1:

```json
{
  "format": "quickremind-reminders",
  "version": 1,
  "exported_at": "2026-12-29T12:00:00",
  "reminders": [
    {
      "title": "Pay rent",
      "due_at": "2027-01-01T09:00:00",
      "recurrence": {
        "freq": "monthly",
        "interval": 1,
        "day_of_month": 1,
        "time": "09:00"
      },
      "status": "pending",
      "created_at": "2026-12-29T12:00:00",
      "last_alerted_at": null,
      "acknowledged_due_at": null,
      "completed_at": null
    }
  ]
}
```

## Fields

- `format` must be `"quickremind-reminders"`.
- `version` must be `1`.
- `exported_at` is an optional local ISO datetime written by QuickRemind; it is not imported into the list.
- `reminders` is a list of reminder objects. Both pending and completed reminders are exported.

Each reminder object has:

| Field | Type | Meaning |
| --- | --- | --- |
| `title` | string | Reminder text. |
| `due_at` | local ISO datetime or `null` | Due time. |
| `recurrence` | object or `null` | Repeating schedule. |
| `status` | `"pending"` or `"completed"` | Current state. |
| `created_at` | local ISO datetime or `null` | When the reminder was created. |
| `last_alerted_at` | local ISO datetime or `null` | When the due popup last alerted for the current due time. |
| `acknowledged_due_at` | local ISO datetime or `null` | Due time whose popup was dismissed or handled. |
| `completed_at` | local ISO datetime or `null` | When the reminder was completed. |

Datetimes are naive local wall-clock values (`YYYY-MM-DDTHH:MM:SS`, with no UTC offset).

A recurrence object may contain:

- `freq`: `daily`, `weekdays`, `weekly`, `monthly`, or `yearly`
- `interval`: positive integer
- `time`: local 24-hour `HH:MM`
- `weekday`: optional `0`-`6` (Monday = 0) for weekly schedules
- `day_of_month`: optional `1`-`31` for monthly or yearly schedules
- `month`: optional `1`-`12` for yearly schedules

## Import behavior

- Import merges into the existing list and never deletes or modifies existing reminders.
- A daily backup is taken before any reminders are inserted.
- Invalid JSON, an unknown format, an unsupported version, or an invalid top-level structure rejects the whole file with an error.
- Individually malformed reminders are skipped and counted in the result summary; valid reminders are inserted with fresh numeric ids in one transaction.
- Canceling the file dialog changes nothing.
