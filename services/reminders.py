import os
import re
import sqlite3
import datetime
import threading
import atexit
from zoneinfo import ZoneInfo

try:
    from apscheduler.schedulers.background import BackgroundScheduler
except Exception:
    BackgroundScheduler = None

IST_TZ = ZoneInfo("Asia/Kolkata")
_DB_LOCK = threading.RLock()
_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER = None

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH = os.path.join(_BASE_DIR, "smartmirror_reminders.db")
try:
    with open(_DB_PATH, "a"):
        pass
except Exception:
    _DB_PATH = "/tmp/smartmirror_reminders.db"

# Pending clarification/confirmation drafts keyed by session_id
_PENDING_DRAFTS = {}
# Last created/updated reminder id per session for contextual follow-ups ("Move it to 8 PM")
_LAST_REMINDER_BY_SESSION = {}


def ist_now() -> datetime.datetime:
    return datetime.datetime.now(IST_TZ)


def ist_today() -> datetime.date:
    return ist_now().date()


def _get_conn():
    conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_reminders_db():
    with _DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    reminder_date TEXT NOT NULL,
                    reminder_time TEXT NOT NULL,
                    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    is_completed INTEGER NOT NULL DEFAULT 0,
                    notified INTEGER NOT NULL DEFAULT 0,
                    recurrence TEXT NOT NULL DEFAULT 'none',
                    notification_status TEXT NOT NULL DEFAULT 'pending',
                    notified_at TEXT DEFAULT NULL,
                    last_notified_at TEXT DEFAULT NULL
                )
                """
            )
            # Safe non-destructive migrations for existing databases
            existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(reminders)").fetchall()}
            if "timezone" not in existing_cols:
                conn.execute("ALTER TABLE reminders ADD COLUMN timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata'")
            if "notified" not in existing_cols:
                conn.execute("ALTER TABLE reminders ADD COLUMN notified INTEGER NOT NULL DEFAULT 0")
            if "last_notified_at" not in existing_cols:
                conn.execute("ALTER TABLE reminders ADD COLUMN last_notified_at TEXT DEFAULT NULL")

            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_reminders_date_status
                ON reminders (reminder_date, status, reminder_time)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminder_notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reminder_id INTEGER NOT NULL,
                    occurrence_key TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    reminder_date TEXT NOT NULL,
                    reminder_time TEXT NOT NULL,
                    is_missed INTEGER NOT NULL DEFAULT 0,
                    delivered INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()


init_reminders_db()


def validate_date_time(reminder_date: str, reminder_time: str) -> tuple[bool, str]:
    """Validate YYYY-MM-DD date and HH:MM 24-hour time."""
    try:
        datetime.date.fromisoformat(reminder_date)
    except Exception:
        return False, "Invalid date format. Please use YYYY-MM-DD."
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', (reminder_time or "").strip()):
        return False, "Invalid time format. Please use HH:MM (00:00 to 23:59)."
    return True, ""


def _format_time_12h(hhmm: str) -> str:
    try:
        dt = datetime.datetime.strptime(hhmm, "%H:%M")
        return dt.strftime("%I:%M %p").lstrip("0")
    except Exception:
        return hhmm


def _format_date_human(date_str: str) -> str:
    try:
        d = datetime.date.fromisoformat(date_str)
        today = ist_today()
        if d == today:
            return "today"
        if d == today + datetime.timedelta(days=1):
            return "tomorrow"
        if d == today - datetime.timedelta(days=1):
            return "yesterday"
        return d.strftime("%A, %b %d")
    except Exception:
        return date_str


def _row_to_dict(row) -> dict:
    d = dict(row)
    d["time_12h"] = _format_time_12h(d.get("reminder_time", ""))
    d["date_human"] = _format_date_human(d.get("reminder_date", ""))
    return d


def create_reminder(
    title: str,
    reminder_date: str,
    reminder_time: str,
    description: str = "",
    recurrence: str = "none",
    timezone: str = "Asia/Kolkata",
) -> dict:
    """Insert a persistent reminder into SQLite with validation and transaction safety."""
    ok, err = validate_date_time(reminder_date, reminder_time)
    if not ok:
        raise ValueError(err)
    rec_val = (recurrence or "none").lower()
    if rec_val not in ("none", "daily", "weekly", "weekdays", "monthly"):
        rec_val = "none"
    now_dt = ist_now()
    sched_dt = datetime.datetime.fromisoformat(f"{reminder_date}T{reminder_time}:00").replace(tzinfo=IST_TZ)
    if sched_dt < (now_dt - datetime.timedelta(minutes=1)):
        raise ValueError("Cannot schedule a reminder in the past. Please choose a future date and time.")
    now_iso = now_dt.isoformat()
    clean_title = (title or "Reminder").strip().rstrip(".")
    with _DB_LOCK:
        conn = _get_conn()
        try:
            # Prevent accidental duplicate pending reminders with identical title, date, and time
            dup = conn.execute(
                """
                SELECT * FROM reminders
                WHERE status = 'pending' AND LOWER(title) = LOWER(?) AND reminder_date = ? AND reminder_time = ?
                LIMIT 1
                """,
                (clean_title, reminder_date, reminder_time),
            ).fetchone()
            if dup:
                out = _row_to_dict(dup)
                out["already_exists"] = True
                return out

            cur = conn.execute(
                """
                INSERT INTO reminders (
                    title, description, reminder_date, reminder_time, timezone,
                    created_at, updated_at, status, is_completed, notified,
                    recurrence, notification_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 0, 0, ?, 'pending')
                """,
                (clean_title, (description or "").strip(), reminder_date, reminder_time, timezone, now_iso, now_iso, rec_val),
            )
            conn.commit()
            rid = cur.lastrowid
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (rid,)).fetchone()
            if not row:
                raise RuntimeError("Database verification failed: reminder was not saved.")
            return _row_to_dict(row)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def list_reminders(scope: str = "pending", target_date: str = None) -> list:
    """Query reminders from SQLite sorted chronologically in Asia/Kolkata."""
    now = ist_now()
    today = now.date()
    now_hhmm = now.strftime("%H:%M")
    with _DB_LOCK:
        conn = _get_conn()
        try:
            if scope == "today":
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_date = ? ORDER BY reminder_time ASC, id ASC",
                    (today.isoformat(),),
                ).fetchall()
            elif scope == "today_all":
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status IN ('pending', 'completed') AND reminder_date = ? ORDER BY reminder_time ASC, id ASC",
                    (today.isoformat(),),
                ).fetchall()
            elif scope == "tomorrow":
                tmr = (today + datetime.timedelta(days=1)).isoformat()
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_date = ? ORDER BY reminder_time ASC, id ASC",
                    (tmr,),
                ).fetchall()
            elif scope == "next":
                rows = conn.execute(
                    """
                    SELECT * FROM reminders
                    WHERE status = 'pending'
                      AND (reminder_date > ? OR (reminder_date = ? AND reminder_time >= ?))
                    ORDER BY reminder_date ASC, reminder_time ASC, id ASC
                    LIMIT 1
                    """,
                    (today.isoformat(), today.isoformat(), now_hhmm),
                ).fetchall()
            elif scope == "upcoming":
                rows = conn.execute(
                    """
                    SELECT * FROM reminders
                    WHERE status = 'pending'
                      AND (reminder_date > ? OR (reminder_date = ? AND reminder_time >= ?))
                    ORDER BY reminder_date ASC, reminder_time ASC, id ASC
                    """,
                    (today.isoformat(), today.isoformat(), now_hhmm),
                ).fetchall()
            elif scope == "this_week":
                days_until_sunday = 6 - today.weekday()
                end_week = (today + datetime.timedelta(days=days_until_sunday)).isoformat()
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_date BETWEEN ? AND ? ORDER BY reminder_date ASC, reminder_time ASC",
                    (today.isoformat(), end_week),
                ).fetchall()
            elif scope == "next_week":
                days_until_next_mon = 7 - today.weekday()
                start_nw = today + datetime.timedelta(days=days_until_next_mon)
                end_nw = start_nw + datetime.timedelta(days=6)
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_date BETWEEN ? AND ? ORDER BY reminder_date ASC, reminder_time ASC",
                    (start_nw.isoformat(), end_nw.isoformat()),
                ).fetchall()
            elif scope == "date" and target_date:
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_date = ? ORDER BY reminder_time ASC, id ASC",
                    (target_date,),
                ).fetchall()
            elif scope == "all":
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status != 'deleted' ORDER BY reminder_date ASC, reminder_time ASC, id ASC"
                ).fetchall()
            else:  # 'pending'
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' ORDER BY reminder_date ASC, reminder_time ASC, id ASC"
                ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()


def check_schedule_conflict(reminder_date: str, reminder_time: str, exclude_id: int = None) -> tuple[dict | None, str | None]:
    """
    Detect any pending reminder on reminder_date within +/- 15 minutes of reminder_time.
    Returns (conflicting_reminder_dict_or_None, suggested_alt_hhmm_12h_or_None).
    """
    try:
        target_min = int(reminder_time[:2]) * 60 + int(reminder_time[3:5])
    except Exception:
        return None, None
    with _DB_LOCK:
        conn = _get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status = 'pending' AND reminder_date = ? ORDER BY reminder_time ASC",
                (reminder_date,),
            ).fetchall()
            occupied = set()
            conflict = None
            for r in rows:
                if exclude_id is not None and r["id"] == exclude_id:
                    continue
                try:
                    rm = int(r["reminder_time"][:2]) * 60 + int(r["reminder_time"][3:5])
                    occupied.add(rm)
                    if abs(rm - target_min) <= 15 and conflict is None:
                        conflict = _row_to_dict(r)
                except Exception:
                    pass
            if not conflict:
                return None, None
            # Find nearest free +30 min slot
            alt_min = target_min + 30
            while any(abs(o - alt_min) <= 15 for o in occupied) and alt_min < 23 * 60 + 30:
                alt_min += 30
            alt_hhmm = f"{(alt_min // 60) % 24:02d}:{alt_min % 60:02d}"
            return conflict, _format_time_12h(alt_hhmm)
        finally:
            conn.close()


def _find_matching_reminders(keyword: str, include_completed: bool = False) -> list:
    if not keyword:
        return []
    kw_clean = keyword.strip().lower()
    kw = f"%{kw_clean}%"
    with _DB_LOCK:
        conn = _get_conn()
        try:
            status_sql = "status IN ('pending', 'completed')" if include_completed else "status = 'pending'"
            rows = conn.execute(
                f"SELECT * FROM reminders WHERE {status_sql} AND LOWER(title) LIKE ? ORDER BY reminder_date ASC, reminder_time ASC",
                (kw,),
            ).fetchall()
            if not rows:
                tokens = [t for t in re.findall(r'[a-z0-9]+', kw_clean) if len(t) >= 2]
                if tokens:
                    all_rows = conn.execute(
                        f"SELECT * FROM reminders WHERE {status_sql} ORDER BY reminder_date ASC, reminder_time ASC"
                    ).fetchall()
                    rows = [r for r in all_rows if all(t in (r["title"] or "").lower() for t in tokens)]
                    if not rows and len(tokens) > 1:
                        rows = [r for r in all_rows if any(t in (r["title"] or "").lower() for t in tokens)]
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()


def complete_reminder(reminder_id: int = None, keyword: str = None) -> dict | None:
    now_iso = ist_now().isoformat()
    with _DB_LOCK:
        conn = _get_conn()
        try:
            row = None
            if reminder_id is not None:
                row = conn.execute("SELECT * FROM reminders WHERE id = ? AND status != 'deleted'", (reminder_id,)).fetchone()
            elif keyword:
                kw = f"%{keyword.strip().lower()}%"
                row = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND LOWER(title) LIKE ? ORDER BY reminder_date ASC, reminder_time ASC LIMIT 1",
                    (kw,),
                ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE reminders SET status = 'completed', is_completed = 1, updated_at = ? WHERE id = ?",
                (now_iso, row["id"]),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM reminders WHERE id = ?", (row["id"],)).fetchone()
            if not updated or updated["status"] != 'completed' or updated["is_completed"] != 1:
                raise RuntimeError("Database verification failed: reminder completion could not be confirmed.")
            return _row_to_dict(updated)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def delete_reminder(reminder_id: int = None, keyword: str = None) -> dict | None:
    now_iso = ist_now().isoformat()
    with _DB_LOCK:
        conn = _get_conn()
        try:
            row = None
            if reminder_id is not None:
                row = conn.execute("SELECT * FROM reminders WHERE id = ? AND status != 'deleted'", (reminder_id,)).fetchone()
            elif keyword:
                kw = f"%{keyword.strip().lower()}%"
                row = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND LOWER(title) LIKE ? ORDER BY reminder_date ASC, reminder_time ASC LIMIT 1",
                    (kw,),
                ).fetchone()
                if not row:
                    row = conn.execute(
                        "SELECT * FROM reminders WHERE status != 'deleted' AND LOWER(title) LIKE ? ORDER BY id DESC LIMIT 1",
                        (kw,),
                    ).fetchone()
            if not row:
                return None
            rid_del = row["id"]
            deleted_dict = _row_to_dict(row)
            conn.execute("DELETE FROM reminder_notifications WHERE reminder_id = ?", (rid_del,))
            conn.execute("DELETE FROM reminders WHERE id = ?", (rid_del,))
            conn.commit()
            still_there = conn.execute("SELECT 1 FROM reminders WHERE id = ?", (rid_del,)).fetchone()
            if still_there is not None:
                raise RuntimeError("Database verification failed: reminder could not be deleted.")
            return deleted_dict
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def delete_completed_reminders() -> int:
    now_iso = ist_now().isoformat()
    with _DB_LOCK:
        conn = _get_conn()
        try:
            cur = conn.execute(
                "UPDATE reminders SET status = 'deleted', updated_at = ? WHERE status = 'completed'",
                (now_iso,),
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()


def delete_all_reminders() -> int:
    """Delete all active/pending/completed reminders inside a verified transaction."""
    with _DB_LOCK:
        conn = _get_conn()
        try:
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM reminders WHERE status != 'deleted'"
            ).fetchone()
            total = int(cnt_row["cnt"]) if cnt_row else 0
            if total == 0:
                return 0
            conn.execute(
                "DELETE FROM reminder_notifications WHERE reminder_id IN (SELECT id FROM reminders WHERE status != 'deleted')"
            )
            conn.execute("DELETE FROM reminders WHERE status != 'deleted'")
            conn.commit()
            rem = conn.execute(
                "SELECT COUNT(*) AS cnt FROM reminders WHERE status != 'deleted'"
            ).fetchone()
            if rem and int(rem["cnt"]) > 0:
                raise RuntimeError("Database verification failed: not all reminders were deleted.")
            return total
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def count_active_reminders() -> int:
    with _DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM reminders WHERE status != 'deleted'").fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            conn.close()


def _find_reminders_by_time(hhmm: str, target_date: str = None) -> list:
    if not hhmm:
        return []
    with _DB_LOCK:
        conn = _get_conn()
        try:
            if target_date:
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_time = ? AND reminder_date = ? ORDER BY id ASC",
                    (hhmm, target_date),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_time = ? ORDER BY reminder_date ASC, id ASC",
                    (hhmm,),
                ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()


def count_completed_reminders() -> int:
    with _DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM reminders WHERE status = 'completed'").fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            conn.close()


def reschedule_reminder(
    reminder_id: int = None,
    keyword: str = None,
    new_date: str = None,
    new_time: str = None,
    new_title: str = None,
) -> dict | None:
    now_iso = ist_now().isoformat()
    with _DB_LOCK:
        conn = _get_conn()
        try:
            row = None
            if reminder_id is not None:
                row = conn.execute("SELECT * FROM reminders WHERE id = ? AND status != 'deleted'", (reminder_id,)).fetchone()
            elif keyword:
                kw = f"%{keyword.strip().lower()}%"
                row = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND LOWER(title) LIKE ? ORDER BY reminder_date ASC, reminder_time ASC LIMIT 1",
                    (kw,),
                ).fetchone()
            if not row:
                return None
            target_date = new_date or row["reminder_date"]
            target_time = new_time or row["reminder_time"]
            target_title = (new_title or row["title"]).strip()
            ok, err = validate_date_time(target_date, target_time)
            if not ok:
                raise ValueError(err)
            conn.execute(
                """
                UPDATE reminders
                SET title = ?, reminder_date = ?, reminder_time = ?, status = 'pending', is_completed = 0,
                    notified = 0, notification_status = 'pending', notified_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (target_title, target_date, target_time, now_iso, row["id"]),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM reminders WHERE id = ?", (row["id"],)).fetchone()
            if not updated or updated["reminder_date"] != target_date or updated["reminder_time"] != target_time:
                raise RuntimeError("Database verification failed: reminder update could not be confirmed.")
            return _row_to_dict(updated)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def cancel_reminders_for_date(target_date: str = None) -> int:
    d_str = target_date or ist_today().isoformat()
    now_iso = ist_now().isoformat()
    with _DB_LOCK:
        conn = _get_conn()
        try:
            cur = conn.execute(
                "UPDATE reminders SET status = 'cancelled', updated_at = ? WHERE status = 'pending' AND reminder_date = ?",
                (now_iso, d_str),
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()


# ============================================================
# Natural-Language Date, Time & Recurrence Parsing (Asia/Kolkata)
# ============================================================
_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}

_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}


def parse_relative_datetime_from_text(text: str) -> tuple[str | None, str | None]:
    """
    Parse relative offsets like 'after 30 minutes', 'in 15 mins', 'after 2 hours',
    'in half an hour' in Asia/Kolkata time. Returns (date_str, time_str) or (None, None).
    """
    q = (text or "").lower()
    if re.search(r'\b(?:after|in)\s+(?:half\s+an\s+hour|30\s*mins?)\b', q):
        dt = ist_now() + datetime.timedelta(minutes=30)
        return dt.date().isoformat(), dt.strftime("%H:%M")

    m_rel = re.search(
        r'\b(?:after|in)\s+(?:an?|(\d+(?:\.\d+)?))\s*(minutes?|mins?|min|hours?|hrs?|hr)\b',
        q,
    )
    if m_rel:
        val = float(m_rel.group(1)) if m_rel.group(1) else 1.0
        unit = m_rel.group(2)
        if unit.startswith("h"):
            dt = ist_now() + datetime.timedelta(minutes=int(round(val * 60)))
        else:
            dt = ist_now() + datetime.timedelta(minutes=int(round(val)))
        return dt.date().isoformat(), dt.strftime("%H:%M")

    return None, None


def parse_time_from_text(text: str) -> tuple[str | None, bool, str | None]:
    """
    Extract HH:MM (24h) from natural language text.
    Returns (hhmm_or_None, am_pm_was_ambiguous, invalid_reason_or_None).
    """
    q = (text or "").lower()
    # Normalize spaced colons from STT/typos like "6: 00 pm" -> "6:00 pm" or "6 : pm" -> "6:pm"
    q = re.sub(r'(\d{1,2})\s*:\s*(?=\d{1,2}|a\.?m\.?|p\.?m\.?)', r'\1:', q)
    if re.search(r'\bnoon\b', q):
        return "12:00", False, None
    if re.search(r'\bmidnight\b', q):
        return "00:00", False, None

    # Check invalid 24h-like pattern e.g. "25:99" or "24:30"
    m_any_colon = re.search(r'\b(\d{1,2}):(\d{2})\s*(a\.?m\.?|p\.?m\.?)?\b', q)
    if m_any_colon:
        hr = int(m_any_colon.group(1))
        mn = int(m_any_colon.group(2))
        ampm = (m_any_colon.group(3) or "").replace(".", "")
        if mn > 59 or hr > 23 or (ampm and (hr < 1 or hr > 12)):
            return None, False, f"'{m_any_colon.group(0).strip()}' is not a valid time. Please specify a valid time like 9 AM or 5:30 PM."

    # 1. Explicit AM/PM: e.g. "9 AM", "9:30 pm", "6:pm", "10.15am"
    m_ampm = re.search(r'\b(\d{1,2})(?:[:.](\d{1,2})?)?\s*(a\.?m\.?|p\.?m\.?)\b', q)
    if m_ampm:
        hr = int(m_ampm.group(1))
        mn = int(m_ampm.group(2) or 0)
        ampm = m_ampm.group(3).replace(".", "")
        if 1 <= hr <= 12 and 0 <= mn <= 59:
            if ampm == "pm" and hr != 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            return f"{hr:02d}:{mn:02d}", False, None
        return None, False, f"'{m_ampm.group(0).strip()}' is not a valid time."

    # 2. 24-hour explicit HH:MM (e.g. "17:30", "09:00")
    m_24 = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', q)
    if m_24:
        return f"{int(m_24.group(1)):02d}:{int(m_24.group(2)):02d}", False, None

    # 3. Hour with period-of-day ("8 in the morning", "7 in the evening", "3 afternoon", "10 at night")
    m_tod = re.search(r'\b(\d{1,2})(?::(\d{2}))?\s*(?:in the\s+|at\s+)?(morning|afternoon|evening|night)\b', q)
    if m_tod:
        hr = int(m_tod.group(1))
        mn = int(m_tod.group(2) or 0)
        tod = m_tod.group(3)
        if 1 <= hr <= 12 and 0 <= mn <= 59:
            if tod in ("afternoon", "evening", "night") and hr < 12:
                hr += 12
            elif tod == "morning" and hr == 12:
                hr = 0
            return f"{hr:02d}:{mn:02d}", False, None

    # 4. "at 8" without AM/PM -> ambiguous!
    m_bare = re.search(r'\bat\s+(\d{1,2})\b', q)
    if m_bare:
        return None, True, None

    # 5. Standalone period-of-day without hour
    if re.search(r'\b(this\s+)?morning\b', q):
        return "09:00", False, None
    if re.search(r'\b(this\s+)?afternoon\b', q):
        return "14:00", False, None
    if re.search(r'\b(this\s+)?evening\b', q):
        return "18:00", False, None
    if re.search(r'\b(tonight|at\s+night)\b', q):
        return "21:00", False, None

    return None, False, None


def parse_date_from_text(text: str) -> tuple[str | None, str | None]:
    """
    Extract YYYY-MM-DD (IST) and optional scope label from natural language text.
    Returns (date_str_or_None, explicit_phrase_or_None).
    """
    q = (text or "").lower()
    today = ist_today()

    if re.search(r'\bday after tomorrow\b', q):
        return (today + datetime.timedelta(days=2)).isoformat(), "day after tomorrow"
    if re.search(r'\btoday\b|\btonight\b|\bthis evening\b|\bthis afternoon\b|\bthis morning\b', q):
        return today.isoformat(), "today"
    if re.search(r'\btomorrow\b', q):
        return (today + datetime.timedelta(days=1)).isoformat(), "tomorrow"
    if re.search(r'\byesterday\b', q):
        return (today - datetime.timedelta(days=1)).isoformat(), "yesterday"
    if re.search(r'\bnext week\b', q):
        days_until_next_mon = 7 - today.weekday()
        return (today + datetime.timedelta(days=days_until_next_mon)).isoformat(), "next week"

    # Explicit YYYY-MM-DD
    m_iso = re.search(r'\b(20\d{2})-(\d{1,2})-(\d{1,2})\b', q)
    if m_iso:
        try:
            d = datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return d.isoformat(), m_iso.group(0)
        except ValueError:
            pass

    # Explicit DD/MM/YYYY or DD-MM-YYYY
    m_dmy = re.search(r'\b(\d{1,2})[/-](\d{1,2})(?:[/-](20\d{2}))?\b', q)
    if m_dmy:
        try:
            day = int(m_dmy.group(1))
            mon = int(m_dmy.group(2))
            yr = int(m_dmy.group(3)) if m_dmy.group(3) else today.year
            d = datetime.date(yr, mon, day)
            if not m_dmy.group(3) and d < today:
                d = datetime.date(yr + 1, mon, day)
            return d.isoformat(), m_dmy.group(0)
        except ValueError:
            pass

    # Month name + day: "December 10" or "10 Dec"
    for m_name, m_num in _MONTHS.items():
        m1 = re.search(rf'\b{m_name}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b', q)
        m2 = re.search(rf'\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{m_name}\b', q)
        m_hit = m1 or m2
        if m_hit:
            try:
                day = int(m_hit.group(1))
                yr = today.year
                d = datetime.date(yr, m_num, day)
                if d < today:
                    d = datetime.date(yr + 1, m_num, day)
                return d.isoformat(), m_hit.group(0)
            except ValueError:
                pass

    # Weekday: "Monday" .. "Sunday"
    for wd_name, wd_idx in _WEEKDAYS.items():
        if re.search(rf'\b{wd_name}\b', q):
            delta = (wd_idx - today.weekday()) % 7
            if delta == 0 and "next" in q:
                delta = 7
            return (today + datetime.timedelta(days=delta)).isoformat(), wd_name

    return None, None


def parse_recurrence_from_text(text: str) -> str:
    q = (text or "").lower()
    if any(p in q for p in ("every day", "everyday", "daily")):
        return "daily"
    if any(p in q for p in ("every weekday", "weekdays", "on weekdays")):
        return "weekdays"
    if any(p in q for p in ("every week", "weekly")):
        return "weekly"
    if any(p in q for p in ("every month", "monthly")):
        return "monthly"
    for wd in _WEEKDAYS:
        if f"every {wd}" in q:
            return "weekly"
    return "none"


def _clean_reminder_title(raw_text: str) -> str:
    s = (raw_text or "").strip()
    s = re.sub(r'^(?:hey\s+)?(?:jarvis|lisa)[,\s]+', '', s, flags=re.IGNORECASE)
    s = re.sub(
        r'^(?:please\s+)?(?:can you\s+)?(?:set a daily reminder to|set daily reminder to|remind me to|remind me about|remind me|set a reminder to|set a reminder for|set reminder for|set reminder to|add a reminder to|add reminder to|add reminder for|create a reminder to|create reminder to|(?:(?:today|tomorrow)\s+)?i\s+(?:have\s+to|need\s+to|must|have\s+an?|got\s+to))\s+',
        '',
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r'\b(?:every day|everyday|daily|weekly|monthly|every week|every month|weekdays|every (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:day after tomorrow|today|tomorrow|tonight|this evening|this afternoon|this morning|next week)\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:on\s+)?(?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:on\s+)?(?:january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sep|sept|october|oct|november|nov|december|dec)\s+\d{1,2}(?:st|nd|rd|th)?\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:after|in)\s+(?:half\s+an\s+hour|(?:an?|\d+(?:\.\d+)?)\s*(?:minutes?|mins?|min|hours?|hrs?|hr))\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:at\s+)?\d{1,2}(?:\s*[:.]\s*\d{0,2})?\s*(?:a\.?m\.?|p\.?m\.?)\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\bat\s+(?:[01]?\d|2[0-3]):[0-5]\d\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\bat\s+(?:noon|midnight)\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:for|my|on|at)\s*$', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\s+', ' ', s).strip(' .,-')
    if s.lower().startswith("to "):
        s = s[3:].strip()
    return s.capitalize() if s else "Reminder"


def _extract_keyword_from_manage(text: str, action: str) -> str:
    s = (text or "").strip()
    s = re.sub(r'^(?:hey\s+)?(?:jarvis|lisa)[,\s]+', '', s, flags=re.IGNORECASE)
    if action == "delete":
        s = re.sub(r'^(?:please\s+)?(?:delete|remove|cancel)\s+(?:my\s+|the\s+)?', '', s, flags=re.IGNORECASE)
    elif action == "complete":
        s = re.sub(r'^(?:please\s+)?(?:mark|set|complete|finish|done)\s+(?:my\s+|the\s+)?', '', s, flags=re.IGNORECASE)
        s = re.sub(r'\s+(?:as\s+)?(?:completed|complete|done|finished)\b.*$', '', s, flags=re.IGNORECASE)
    elif action == "reschedule":
        s = re.sub(r'^(?:please\s+)?(?:reschedule|move|postpone|change)\s+(?:my\s+|the\s+)?', '', s, flags=re.IGNORECASE)
        s = re.sub(r'\s+to\s+.*$', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\breminders?\b', '', s, flags=re.IGNORECASE)
    return re.sub(r'\s+', ' ', s).strip(' .,-?')


def format_reminders_speech(items: list, label: str = "today") -> str:
    if not items:
        if label == "today":
            return "You don't have any pending reminders for today."
        if label == "tomorrow":
            return "You don't have any pending reminders for tomorrow."
        if label == "this week":
            return "You don't have any pending reminders for this week."
        if label == "next":
            return "You don't have any upcoming reminders."
        return "You don't have any pending reminders."
    if label == "next":
        r = items[0]
        t_str = r.get("time_12h") or _format_time_12h(r["reminder_time"])
        d_str = r.get("date_human") or r["reminder_date"]
        return f"Your next reminder is '{r['title']}' for {d_str} at {t_str}."
    parts = []
    for idx, r in enumerate(items, 1):
        t_str = r.get("time_12h") or _format_time_12h(r["reminder_time"])
        if label in ("today", "tomorrow"):
            parts.append(f"{idx}. {t_str} - {r['title']}")
        else:
            d_str = r.get("date_human") or r["reminder_date"]
            parts.append(f"{idx}. {r['title']} ({d_str} at {t_str})")
    count = len(items)
    noun = "reminder" if count == 1 else "reminders"
    if label in ("today", "tomorrow", "this week"):
        return f"You have {count} pending {noun} for {label}: " + "; ".join(parts) + "."
    return f"You have {count} pending {noun}: " + "; ".join(parts) + "."


def handle_reminder_nl_command(message: str, session_id: str = "default") -> dict | None:
    """
    Detect and execute reminder creation, retrieval, completion, deletion,
    rescheduling, disambiguation, or bulk-delete confirmation against SQLite.
    """
    if not message or not message.strip():
        return None
    raw = message.strip()
    q = raw.lower()

    # 0. Check pending clarification or confirmation draft
    draft = _PENDING_DRAFTS.get(session_id)
    if draft:
        mode = draft.get("mode", "create")
        if mode == "bulk_delete_all":
            _PENDING_DRAFTS.pop(session_id, None)
            if any(w in q for w in ("yes", "confirm", "sure", "ok", "okay", "do it", "delete", "हाँ", "ಹೌದು", "అవును")):
                cnt = delete_all_reminders()
                return {
                    "handled": True,
                    "intent": "REMINDER_DELETE_ALL",
                    "count": cnt,
                    "answer": f"Deleted all {cnt} reminder{'s' if cnt != 1 else ''} from the database.",
                }
            return {"handled": True, "intent": "REMINDER_CANCELLED_OP", "answer": "Okay, I kept all your reminders."}

        if mode == "bulk_delete_completed":
            _PENDING_DRAFTS.pop(session_id, None)
            if any(w in q for w in ("yes", "confirm", "sure", "ok", "okay", "do it", "delete")):
                cnt = delete_completed_reminders()
                return {
                    "handled": True,
                    "intent": "REMINDER_DELETE_COMPLETED",
                    "count": cnt,
                    "answer": f"Deleted {cnt} completed reminder{'s' if cnt != 1 else ''}.",
                }
            return {"handled": True, "intent": "REMINDER_CANCELLED_OP", "answer": "Okay, I kept your completed reminders."}

        if mode == "disambiguate":
            matches = draft.get("matches", [])
            chosen = None
            m_num = re.search(r'\b([1-9])\b', q)
            if m_num:
                idx = int(m_num.group(1)) - 1
                if 0 <= idx < len(matches):
                    chosen = matches[idx]
            if not chosen:
                for m_item in matches:
                    if m_item["title"].lower() in q or m_item["time_12h"].lower() in q:
                        chosen = m_item
                        break
            if chosen:
                _PENDING_DRAFTS.pop(session_id, None)
                act = draft["action"]
                if act == "delete":
                    del_r = delete_reminder(reminder_id=chosen["id"])
                    return {"handled": True, "intent": "REMINDER_DELETE", "reminder": del_r, "answer": f"Deleted your reminder '{del_r['title']}'."}
                if act == "complete":
                    comp_r = complete_reminder(reminder_id=chosen["id"])
                    return {"handled": True, "intent": "REMINDER_COMPLETE", "reminder": comp_r, "answer": f"Marked '{comp_r['title']}' as completed!"}
                if act == "reschedule":
                    res_r = reschedule_reminder(reminder_id=chosen["id"], new_date=draft.get("new_date"), new_time=draft.get("new_time"))
                    return {"handled": True, "intent": "REMINDER_RESCHEDULE", "reminder": res_r, "answer": f"Rescheduled '{res_r['title']}' to {res_r['date_human']} at {res_r['time_12h']}."}
            _PENDING_DRAFTS.pop(session_id, None)

        if mode == "confirm_implicit":
            _PENDING_DRAFTS.pop(session_id, None)
            if any(w in q for w in ("yes", "confirm", "sure", "ok", "okay", "yeah", "yep", "do it", "please")):
                rec = create_reminder(
                    title=draft["title"],
                    reminder_date=draft["reminder_date"],
                    reminder_time=draft["reminder_time"],
                    recurrence=draft.get("recurrence", "none"),
                )
                _LAST_REMINDER_BY_SESSION[session_id] = rec["id"]
                return {
                    "handled": True,
                    "intent": "REMINDER_ADD",
                    "reminder": rec,
                    "answer": f"Your {rec['title'].lower()} reminder has been saved for {rec['date_human']} at {rec['time_12h']}.",
                }
            return {"handled": True, "intent": "REMINDER_CANCELLED_OP", "answer": "Okay, I won't set that reminder."}

        if mode == "create":
            parsed_time, ambig_t, inv_err = parse_time_from_text(raw)
            if inv_err:
                return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": inv_err}
            parsed_date, _ = parse_date_from_text(raw)
            if parsed_time or parsed_date:
                final_date = parsed_date or draft.get("reminder_date") or ist_today().isoformat()
                final_time = parsed_time or draft.get("reminder_time")
                if not final_time:
                    draft["reminder_date"] = final_date
                    return {
                        "handled": True,
                        "intent": "REMINDER_CLARIFY",
                        "answer": f"What time on {_format_date_human(final_date)} should I set '{draft['title']}' for?",
                    }
                _PENDING_DRAFTS.pop(session_id, None)
                rec = create_reminder(
                    title=draft["title"],
                    reminder_date=final_date,
                    reminder_time=final_time,
                    recurrence=draft.get("recurrence", "none"),
                )
                return {
                    "handled": True,
                    "intent": "REMINDER_ADD",
                    "reminder": rec,
                    "answer": f"Your {rec['title'].lower()} reminder has been saved for {rec['date_human']} at {rec['time_12h']}.",
                }
            _PENDING_DRAFTS.pop(session_id, None)

    last_rid = _LAST_REMINDER_BY_SESSION.get(session_id)
    is_contextual_ref = bool(last_rid and re.search(r'\b(it|that|this)\b', q) and re.search(r'\b(move|reschedule|change|postpone|delete|cancel|remove|complete|mark)\b', q))
    is_implicit_commitment = bool(
        re.search(r'\b(i have to|i need to|i must|i have a|i have an|don\'?t let me forget)\b', q)
        and re.search(r'\b(\d{1,2}(:\d{2})?\s*(am|pm)|morning|afternoon|evening|night|tonight|today|tomorrow|day after tomorrow|after\s+\d+|in\s+\d+|every\s+)\b', q)
    )
    has_rem_word = is_contextual_ref or is_implicit_commitment or any(w in q for w in ("reminder", "reminders", "remind me", "important task", "important tasks", "all my tasks"))
    if not has_rem_word:
        return None

    # 1. Delete all completed reminders (require confirmation)
    if re.search(r'\b(delete|clear|remove)\s+all\s+completed\b', q):
        cnt = count_completed_reminders()
        if cnt == 0:
            return {"handled": True, "intent": "REMINDER_DELETE_COMPLETED", "answer": "You don't have any completed reminders to delete."}
        _PENDING_DRAFTS[session_id] = {"mode": "bulk_delete_completed"}
        return {
            "handled": True,
            "intent": "REMINDER_CLARIFY",
            "answer": f"Are you sure you want to delete all {cnt} completed reminder{'s' if cnt != 1 else ''}? Say yes to confirm.",
        }

    # 2. Cancel all reminders for today, or delete all reminders (with confirmation)
    if re.search(r'\b(cancel|clear|delete|remove)\s+all\b.*\breminders?\b', q) and "today" in q:
        cnt = cancel_reminders_for_date(ist_today().isoformat())
        ans = f"Cancelled {cnt} reminder{'s' if cnt != 1 else ''} for today." if cnt else "You don't have any pending reminders for today to cancel."
        return {"handled": True, "intent": "REMINDER_CANCEL_ALL", "count": cnt, "answer": ans}

    if re.search(r'\b(cancel|clear|delete|remove)\s+all\b.*\breminders?\b', q):
        cnt = count_active_reminders()
        if cnt == 0:
            return {"handled": True, "intent": "REMINDER_DELETE_ALL", "count": 0, "answer": "You don't have any reminders to delete."}
        _PENDING_DRAFTS[session_id] = {"mode": "bulk_delete_all"}
        return {
            "handled": True,
            "intent": "REMINDER_CLARIFY",
            "answer": f"Are you sure you want to delete all {cnt} reminder{'s' if cnt != 1 else ''}? Say yes to confirm.",
        }

    # 3. Have I completed all my tasks?
    if re.search(r'\b(completed all|finished all|done with all)\b', q):
        today_pending = list_reminders("today")
        if not today_pending:
            return {"handled": True, "intent": "REMINDER_LIST", "reminders": [], "answer": "Yes! You have no pending reminders left for today."}
        return {
            "handled": True,
            "intent": "REMINDER_LIST",
            "reminders": today_pending,
            "answer": f"Not yet — you still have {len(today_pending)} pending reminder{'s' if len(today_pending) != 1 else ''} today: " + format_reminders_speech(today_pending, "today"),
        }

    is_create_phrase = any(c in q for c in (
        "remind me", "set a reminder", "set a daily reminder", "set daily reminder",
        "set reminder", "add a reminder", "add reminder", "create a reminder", "create reminder"
    ))

    # 4. Delete / Cancel a specific reminder (supports title, date, or time like "cancel my 6 PM reminder")
    if not is_create_phrase and (re.search(r'^\s*(?:please\s+)?(?:delete|remove|cancel)\b', q) or re.search(r'\b(?:delete|remove|cancel)\s+(?:my|the|this|that|today\'?s|tomorrow\'?s)?\b.*\breminder\b', q)):
        kw = _extract_keyword_from_manage(raw, "delete")
        kw_clean = re.sub(r"^(?:today'?s|tomorrow'?s|the|my|this|that)\s*", "", kw, flags=re.IGNORECASE).strip()
        del_date, _ = parse_date_from_text(raw)
        del_time, _, _ = parse_time_from_text(raw)
        kw_no_time = re.sub(r'\b(?:at\s+)?\d{1,2}(?:[:.]\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\b', '', kw_clean, flags=re.IGNORECASE).strip()
        if del_time and not kw_no_time:
            matches = _find_reminders_by_time(del_time, target_date=del_date)
        elif del_date and (not kw_clean or kw_clean.lower() in ("today", "tomorrow", "today's", "tomorrow's")):
            matches = list_reminders("date", target_date=del_date)
        elif not kw_clean:
            matches = list_reminders("pending")
        else:
            matches = _find_matching_reminders(kw_clean)
            if not matches and del_time:
                matches = _find_reminders_by_time(del_time, target_date=del_date)
        if len(matches) > 1:
            _PENDING_DRAFTS[session_id] = {"mode": "disambiguate", "action": "delete", "matches": matches[:5]}
            opts = "; ".join(f"{i}. {m['title']} ({m['date_human']} at {m['time_12h']})" for i, m in enumerate(matches[:5], 1))
            return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": f"I found {len(matches)} matching reminders: {opts}. Which number should I delete?"}
        if len(matches) == 1:
            deleted = delete_reminder(reminder_id=matches[0]["id"])
            if deleted:
                if _LAST_REMINDER_BY_SESSION.get(session_id) == deleted["id"]:
                    _LAST_REMINDER_BY_SESSION.pop(session_id, None)
                return {"handled": True, "intent": "REMINDER_DELETE", "reminder": deleted, "answer": "Your reminder has been deleted."}
        if is_contextual_ref and last_rid:
            deleted = delete_reminder(reminder_id=last_rid)
            if deleted:
                _LAST_REMINDER_BY_SESSION.pop(session_id, None)
                return {"handled": True, "intent": "REMINDER_DELETE", "reminder": deleted, "answer": f"Deleted your '{deleted['title']}' reminder."}
        if not kw_clean:
            return {"handled": True, "intent": "REMINDER_DELETE", "answer": "You don't have any pending reminders to delete."}
        return {"handled": True, "intent": "REMINDER_DELETE", "answer": f"I couldn't find a pending reminder matching '{kw_clean}'."}

    # 5. Mark reminder as completed (with disambiguation)
    if not is_create_phrase and re.search(r'\b(mark|complete|completed|finish|finished|done)\b', q) and not re.search(r'\bwhat\b|\bshow\b|\bdo i have\b|\bhave i\b', q):
        kw = _extract_keyword_from_manage(raw, "complete")
        matches = _find_matching_reminders(kw)
        if not matches and is_contextual_ref and last_rid:
            res = reschedule_reminder(reminder_id=last_rid, new_date=new_d, new_time=new_t)
            if res:
                _LAST_REMINDER_BY_SESSION[session_id] = res["id"]
                return {"handled": True, "intent": "REMINDER_RESCHEDULE", "reminder": res, "answer": f"Rescheduled '{res['title']}' to {res['date_human']} at {res['time_12h']}."}
        if len(matches) > 1:
            _PENDING_DRAFTS[session_id] = {"mode": "disambiguate", "action": "complete", "matches": matches[:5]}
            opts = "; ".join(f"{i}. {m['title']} ({m['date_human']} at {m['time_12h']})" for i, m in enumerate(matches[:5], 1))
            return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": f"I found {len(matches)} matching reminders: {opts}. Which number should I mark as completed?"}
        comp = complete_reminder(reminder_id=matches[0]["id"]) if len(matches) == 1 else complete_reminder(keyword=kw)
        if comp:
            return {"handled": True, "intent": "REMINDER_COMPLETE", "reminder": comp, "answer": f"Marked '{comp['title']}' as completed!"}
        return {"handled": True, "intent": "REMINDER_COMPLETE", "answer": f"I couldn't find a pending reminder matching '{kw}'."}

    # 6. Reschedule / Change reminder (with disambiguation)
    if not is_create_phrase and re.search(r'\b(reschedule|move|postpone|change|update|shift)\b', q):
        kw = _extract_keyword_from_manage(raw, "reschedule")
        rel_d, rel_t = parse_relative_datetime_from_text(raw)
        new_t, ambig_t, inv_err = parse_time_from_text(raw)
        if inv_err:
            return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": inv_err}
        new_d, _ = parse_date_from_text(raw)
        new_d = rel_d or new_d
        new_t = rel_t or new_t
        if not new_t and not new_d:
            return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": "What new date or time should I reschedule that reminder to? Please include AM or PM."}
        matches = _find_matching_reminders(kw)
        if not matches and is_contextual_ref and last_rid:
            res = reschedule_reminder(reminder_id=last_rid, new_date=new_d, new_time=new_t)
            if res:
                _LAST_REMINDER_BY_SESSION[session_id] = res["id"]
                return {"handled": True, "intent": "REMINDER_RESCHEDULE", "reminder": res, "answer": f"Rescheduled '{res['title']}' to {res['date_human']} at {res['time_12h']}."}
        if len(matches) > 1:
            _PENDING_DRAFTS[session_id] = {"mode": "disambiguate", "action": "reschedule", "matches": matches[:5], "new_date": new_d, "new_time": new_t}
            opts = "; ".join(f"{i}. {m['title']} ({m['date_human']} at {m['time_12h']})" for i, m in enumerate(matches[:5], 1))
            return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": f"I found {len(matches)} matching reminders: {opts}. Which number should I reschedule?"}
        res = reschedule_reminder(reminder_id=matches[0]["id"], new_date=new_d, new_time=new_t) if len(matches) == 1 else reschedule_reminder(keyword=kw, new_date=new_d, new_time=new_t)
        if res:
            return {"handled": True, "intent": "REMINDER_RESCHEDULE", "reminder": res, "answer": f"Rescheduled '{res['title']}' to {res['date_human']} at {res['time_12h']}."}
        return {"handled": True, "intent": "REMINDER_RESCHEDULE", "answer": f"I couldn't find a pending reminder matching '{kw}'."}

    # 7. Retrieve reminders (next / today / tomorrow / this week / pending)
    is_query = any(p in q for p in (
        "what are my", "what reminders", "what is my next", "what's my next", "next reminder",
        "do i have", "any reminders", "show all", "show my", "list all", "list my",
        "check my", "my reminders", "pending reminders", "important tasks"
    ))
    if is_query and not any(c in q for c in ("remind me to", "set a reminder", "set a daily reminder", "add a reminder", "create a reminder")):
        if "next reminder" in q:
            items = list_reminders("next")
            return {"handled": True, "intent": "REMINDER_LIST", "reminders": items, "answer": format_reminders_speech(items, "next")}
        if "tomorrow" in q:
            items = list_reminders("tomorrow")
            return {"handled": True, "intent": "REMINDER_LIST", "reminders": items, "answer": format_reminders_speech(items, "tomorrow")}
        if "this week" in q:
            items = list_reminders("this_week")
            return {"handled": True, "intent": "REMINDER_LIST", "reminders": items, "answer": format_reminders_speech(items, "this week")}
        if "today" in q:
            items = list_reminders("today")
            return {"handled": True, "intent": "REMINDER_LIST", "reminders": items, "answer": format_reminders_speech(items, "today")}
        items = list_reminders("pending")
        return {"handled": True, "intent": "REMINDER_LIST", "reminders": items, "answer": format_reminders_speech(items, "pending")}

    # 8. Create reminder (explicit or implicit natural commitment)
    if is_implicit_commitment or any(p in q for p in ("remind me", "set a reminder", "set a daily reminder", "set daily reminder", "set reminder", "add a reminder", "add reminder", "create a reminder", "create reminder")):
        rel_date, rel_time = parse_relative_datetime_from_text(raw)
        parsed_date, _ = parse_date_from_text(raw)
        parsed_time, ambig_time, inv_err = parse_time_from_text(raw)
        if inv_err:
            return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": inv_err}
        parsed_date = rel_date or parsed_date
        parsed_time = rel_time or parsed_time
        recurrence = parse_recurrence_from_text(raw)
        title = _clean_reminder_title(raw)

        now_ist = ist_now()
        today_str = now_ist.date().isoformat()

        if not parsed_time:
            _PENDING_DRAFTS[session_id] = {
                "mode": "create",
                "title": title,
                "reminder_date": parsed_date or today_str,
                "recurrence": recurrence,
            }
            d_label = _format_date_human(parsed_date) if parsed_date else "today"
            if ambig_time:
                return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": f"Should I set '{title}' for AM or PM on {d_label}?"}
            return {"handled": True, "intent": "REMINDER_CLARIFY", "answer": f"What time on {d_label} should I set your reminder for '{title}'?"}

        if not parsed_date:
            hh, mm = map(int, parsed_time.split(":"))
            candidate_dt = now_ist.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if candidate_dt <= now_ist:
                _PENDING_DRAFTS[session_id] = {
                    "mode": "create",
                    "title": title,
                    "reminder_time": parsed_time,
                    "recurrence": recurrence,
                }
                return {
                    "handled": True,
                    "intent": "REMINDER_CLARIFY",
                    "answer": f"{_format_time_12h(parsed_time)} has already passed today. Should I set '{title}' for tomorrow at {_format_time_12h(parsed_time)}?",
                }
            parsed_date = today_str

        if parsed_date:
            try:
                hh, mm = map(int, parsed_time.split(":"))
                sched_dt = datetime.datetime.fromisoformat(f"{parsed_date}T{parsed_time}:00").replace(tzinfo=IST_TZ)
                if sched_dt < (now_ist - datetime.timedelta(minutes=1)):
                    return {
                        "handled": True,
                        "intent": "REMINDER_CLARIFY",
                        "answer": f"{_format_date_human(parsed_date).capitalize()} at {_format_time_12h(parsed_time)} is in the past. Please choose a future date and time.",
                    }
            except Exception:
                pass

        if is_implicit_commitment and not any(p in q for p in ("remind me", "reminder")):
            _PENDING_DRAFTS[session_id] = {
                "mode": "confirm_implicit",
                "title": title,
                "reminder_date": parsed_date,
                "reminder_time": parsed_time,
                "recurrence": recurrence,
            }
            return {
                "handled": True,
                "intent": "REMINDER_CLARIFY",
                "answer": f"Should I remind you to {title.lower()} {_format_date_human(parsed_date)} at {_format_time_12h(parsed_time)}?",
            }

        conflict, alt_time = check_schedule_conflict(parsed_date, parsed_time)
        rec = create_reminder(
            title=title,
            reminder_date=parsed_date,
            reminder_time=parsed_time,
            recurrence=recurrence,
        )
        _LAST_REMINDER_BY_SESSION[session_id] = rec["id"]
        rec_note = f" ({recurrence})" if recurrence != "none" else ""
        conflict_note = ""
        if conflict and not rec.get("already_exists"):
            conflict_note = f" Note: you also have '{conflict['title']}' at {conflict['time_12h']} — say 'move it to {alt_time}' if you prefer."
        return {
            "handled": True,
            "intent": "REMINDER_ADD",
            "reminder": rec,
            "conflict": conflict,
            "answer": f"Your {rec['title'].lower()} reminder has been saved for {rec['date_human']} at {rec['time_12h']}{rec_note}.{conflict_note}",
        }

    return None


# ============================================================
# Background Due-Reminder Detection & APScheduler
# ============================================================
def _advance_recurrence_date(date_str: str, recurrence: str) -> str | None:
    d = datetime.date.fromisoformat(date_str)
    if recurrence == "daily":
        return (d + datetime.timedelta(days=1)).isoformat()
    if recurrence == "weekly":
        return (d + datetime.timedelta(days=7)).isoformat()
    if recurrence == "weekdays":
        nxt = d + datetime.timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += datetime.timedelta(days=1)
        return nxt.isoformat()
    if recurrence == "monthly":
        m = d.month + 1
        y = d.year + (1 if m > 12 else 0)
        m = 1 if m > 12 else m
        day = min(d.day, 28)
        return datetime.date(y, m, day).isoformat()
    return None


def check_due_reminders() -> list:
    """
    Scan SQLite for pending reminders whose scheduled IST date+time <= now_ist.
    Policy:
      - Overdue <= 2 min: live due notification ("Hey! Your <title> reminder is due now.")
      - Overdue 2 min..24 hours: missed reminder recovery notification
      - Overdue > 24 hours: marked expired_skipped without spamming old TTS
    """
    now = ist_now()
    today_str = now.date().isoformat()
    now_hhmm = now.strftime("%H:%M")
    now_iso = now.isoformat()
    created_notifs = []

    with _DB_LOCK:
        conn = _get_conn()
        try:
            due_rows = conn.execute(
                """
                SELECT * FROM reminders
                WHERE status = 'pending'
                  AND notified = 0
                  AND notification_status = 'pending'
                  AND (reminder_date < ? OR (reminder_date = ? AND reminder_time <= ?))
                ORDER BY reminder_date ASC, reminder_time ASC
                """,
                (today_str, today_str, now_hhmm),
            ).fetchall()

            for r in due_rows:
                occ_key = f"{r['id']}:{r['reminder_date']}:{r['reminder_time']}"
                sched_dt = datetime.datetime.fromisoformat(f"{r['reminder_date']}T{r['reminder_time']}:00").replace(tzinfo=IST_TZ)
                age_sec = (now - sched_dt).total_seconds()
                t12 = _format_time_12h(r["reminder_time"])

                # Policy: preserve overdue reminders up to 7 days as missed notifications; expire only > 7 days old
                if age_sec > 604800:
                    nxt_date = _advance_recurrence_date(r["reminder_date"], r["recurrence"]) if r["recurrence"] != "none" else None
                    if nxt_date:
                        conn.execute(
                            "UPDATE reminders SET reminder_date = ?, notified = 0, notification_status = 'pending', updated_at = ? WHERE id = ?",
                            (nxt_date, now_iso, r["id"]),
                        )
                    else:
                        conn.execute(
                            "UPDATE reminders SET notified = 1, notification_status = 'expired_skipped', updated_at = ? WHERE id = ?",
                            (now_iso, r["id"]),
                        )
                    continue

                is_missed = 1 if age_sec > 120 else 0
                msg = (
                    f"Missed reminder from {_format_date_human(r['reminder_date'])} at {t12}: {r['title']}."
                    if is_missed
                    else f"Reminder: It's time to {r['title'].lower()}."
                )
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO reminder_notifications (
                        reminder_id, occurrence_key, title, message,
                        reminder_date, reminder_time, is_missed, delivered, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (r["id"], occ_key, r["title"], msg, r["reminder_date"], r["reminder_time"], is_missed, now_iso),
                )
                if cur.rowcount > 0:
                    created_notifs.append(occ_key)

                nxt_date = _advance_recurrence_date(r["reminder_date"], r["recurrence"]) if r["recurrence"] != "none" else None
                if nxt_date:
                    conn.execute(
                        """
                        UPDATE reminders
                        SET reminder_date = ?, notified = 0, notification_status = 'pending',
                            notified_at = ?, last_notified_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (nxt_date, now_iso, now_iso, now_iso, r["id"]),
                    )
                else:
                    new_nstat = "missed_delivered" if is_missed else "notified"
                    conn.execute(
                        """
                        UPDATE reminders
                        SET status = 'completed', is_completed = 1, notified = 1, notification_status = ?, notified_at = ?,
                            last_notified_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (new_nstat, now_iso, now_iso, now_iso, r["id"]),
                    )
            conn.commit()
        finally:
            conn.close()
    return created_notifs


def pop_undelivered_notifications() -> list:
    """Return undelivered reminder notifications and mark them delivered atomically."""
    check_due_reminders()
    with _DB_LOCK:
        conn = _get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM reminder_notifications WHERE delivered = 0 ORDER BY id ASC"
            ).fetchall()
            if not rows:
                return []
            ids = [r["id"] for r in rows]
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE reminder_notifications SET delivered = 1 WHERE id IN ({placeholders})",
                ids,
            )
            conn.commit()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def start_reminder_scheduler():
    """Start singleton APScheduler background job safely without duplicate jobs on reload."""
    global _SCHEDULER
    if BackgroundScheduler is None:
        return None
    if os.environ.get("WERKZEUG_RUN_MAIN") == "false":
        return None
    with _SCHEDULER_LOCK:
        if _SCHEDULER is not None and _SCHEDULER.running:
            return _SCHEDULER
        sched = BackgroundScheduler(timezone=IST_TZ)
        sched.add_job(
            check_due_reminders,
            "interval",
            seconds=15,
            id="jarvis_due_reminder_checker",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        sched.start()
        _SCHEDULER = sched
        try:
            check_due_reminders()
        except Exception as e:
            print("[Reminders] Startup due check notice:", e)
        atexit.register(shutdown_reminder_scheduler)
        return _SCHEDULER


def shutdown_reminder_scheduler():
    global _SCHEDULER
    with _SCHEDULER_LOCK:
        if _SCHEDULER is not None:
            try:
                _SCHEDULER.shutdown(wait=False)
            except Exception:
                pass
            _SCHEDULER = None
