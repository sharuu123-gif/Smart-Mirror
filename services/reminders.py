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

# Pending clarification drafts keyed by session_id (e.g. "default")
_PENDING_DRAFTS = {}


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
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    is_completed INTEGER NOT NULL DEFAULT 0,
                    recurrence TEXT NOT NULL DEFAULT 'none',
                    notification_status TEXT NOT NULL DEFAULT 'pending',
                    notified_at TEXT DEFAULT NULL
                )
                """
            )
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
) -> dict:
    """Insert a persistent reminder into SQLite."""
    now_iso = ist_now().isoformat()
    clean_title = (title or "Reminder").strip().rstrip(".")
    with _DB_LOCK:
        conn = _get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO reminders (
                    title, description, reminder_date, reminder_time,
                    created_at, updated_at, status, is_completed,
                    recurrence, notification_status
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, 'pending')
                """,
                (clean_title, description.strip(), reminder_date, reminder_time, now_iso, now_iso, recurrence or "none"),
            )
            conn.commit()
            rid = cur.lastrowid
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (rid,)).fetchone()
            return _row_to_dict(row)
        finally:
            conn.close()


def list_reminders(scope: str = "pending", target_date: str = None) -> list:
    """Query reminders from SQLite sorted by date and time."""
    today = ist_today()
    with _DB_LOCK:
        conn = _get_conn()
        try:
            if scope == "today":
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_date = ? ORDER BY reminder_time ASC, id ASC",
                    (today.isoformat(),),
                ).fetchall()
            elif scope == "tomorrow":
                tmr = (today + datetime.timedelta(days=1)).isoformat()
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = 'pending' AND reminder_date = ? ORDER BY reminder_time ASC, id ASC",
                    (tmr,),
                ).fetchall()
            elif scope == "yesterday":
                yst = (today - datetime.timedelta(days=1)).isoformat()
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status != 'deleted' AND reminder_date = ? ORDER BY reminder_time ASC, id ASC",
                    (yst,),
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
                start_nw = (today + datetime.timedelta(days=days_until_next_mon))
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
            return _row_to_dict(updated)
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
            conn.execute(
                "UPDATE reminders SET status = 'deleted', updated_at = ? WHERE id = ?",
                (now_iso, row["id"]),
            )
            conn.commit()
            return _row_to_dict(row)
        finally:
            conn.close()


def reschedule_reminder(reminder_id: int = None, keyword: str = None, new_date: str = None, new_time: str = None) -> dict | None:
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
            conn.execute(
                """
                UPDATE reminders
                SET reminder_date = ?, reminder_time = ?, status = 'pending', is_completed = 0,
                    notification_status = 'pending', notified_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (target_date, target_time, now_iso, row["id"]),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM reminders WHERE id = ?", (row["id"],)).fetchone()
            return _row_to_dict(updated)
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


def parse_time_from_text(text: str) -> tuple[str | None, bool]:
    """
    Extract HH:MM (24h) from natural language text.
    Returns (hhmm_or_None, am_pm_was_ambiguous).
    """
    q = (text or "").lower()
    if re.search(r'\bnoon\b', q):
        return "12:00", False
    if re.search(r'\bmidnight\b', q):
        return "00:00", False

    # 1. Explicit AM/PM: e.g. "9 AM", "9:30 pm", "10.15am"
    m_ampm = re.search(r'\b(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b', q)
    if m_ampm:
        hr = int(m_ampm.group(1))
        mn = int(m_ampm.group(2) or 0)
        ampm = m_ampm.group(3).replace(".", "")
        if 1 <= hr <= 12 and 0 <= mn <= 59:
            if ampm == "pm" and hr != 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            return f"{hr:02d}:{mn:02d}", False

    # 2. 24-hour explicit HH:MM (e.g. "17:30", "09:00")
    m_24 = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', q)
    if m_24:
        hr = int(m_24.group(1))
        mn = int(m_24.group(2))
        return f"{hr:02d}:{mn:02d}", False

    # 3. "at 8" without AM/PM -> ambiguous!
    m_bare = re.search(r'\bat\s+(\d{1,2})\b', q)
    if m_bare:
        return None, True

    return None, False


def parse_date_from_text(text: str) -> tuple[str | None, str | None]:
    """
    Extract YYYY-MM-DD (IST) and optional scope label from natural language text.
    Returns (date_str_or_None, explicit_phrase_or_None).
    """
    q = (text or "").lower()
    today = ist_today()

    if re.search(r'\btoday\b|\btonight\b|\bthis evening\b|\bthis afternoon\b|\bthis morning\b', q):
        return today.isoformat(), "today"
    if re.search(r'\btomorrow\b', q):
        return (today + datetime.timedelta(days=1)).isoformat(), "tomorrow"
    if re.search(r'\byesterday\b', q):
        return (today - datetime.timedelta(days=1)).isoformat(), "yesterday"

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

    # Month name + day: "December 15" or "15 Dec"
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
            elif delta == 0 and "today" not in q:
                # "on Monday" when today is Monday -> next Monday if user says "next", else today
                delta = 0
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
        r'^(?:please\s+)?(?:can you\s+)?(?:remind me to|remind me about|remind me|set a reminder to|set a reminder for|set reminder for|set reminder to|add a reminder to|add reminder to|add reminder for|create a reminder to|create reminder to)\s+',
        '',
        s,
        flags=re.IGNORECASE,
    )
    # Remove trailing/embedded date/time/recurrence phrases
    s = re.sub(r'\b(?:every day|everyday|daily|weekly|monthly|every week|every month|weekdays|every (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:today|tomorrow|tonight|this evening|this afternoon|this morning)\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:on\s+)?(?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:at\s+)?\d{1,2}(?:[:.]\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\bat\s+(?:[01]?\d|2[0-3]):[0-5]\d\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\bat\s+(?:noon|midnight)\b', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:for|my)\s*$', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\s+', ' ', s).strip(' .,-')
    if s.lower().startswith("to "):
        s = s[3:].strip()
    if s.lower().startswith("my "):
        pass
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
        s = re.sub(r'^(?:please\s+)?(?:reschedule|move|change|postpone)\s+(?:my\s+|the\s+)?', '', s, flags=re.IGNORECASE)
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
        return "You don't have any pending reminders."
    parts = []
    for idx, r in enumerate(items, 1):
        t_str = r.get("time_12h") or _format_time_12h(r["reminder_time"])
        if label in ("today", "tomorrow"):
            parts.append(f"{idx}. {r['title']} at {t_str}")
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
    rescheduling, or clarification follow-up against SQLite.
    Returns dict response if handled, else None.
    """
    if not message or not message.strip():
        return None
    raw = message.strip()
    q = raw.lower()

    # 0. Check if user is answering a pending clarification for a reminder draft
    draft = _PENDING_DRAFTS.get(session_id)
    if draft:
        parsed_time, ambig_t = parse_time_from_text(raw)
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
                "answer": f"Got it! I saved your reminder '{rec['title']}' for {rec['date_human']} at {rec['time_12h']}.",
            }
        # Clear stale draft if user moved on to another topic
        _PENDING_DRAFTS.pop(session_id, None)

    has_rem_word = any(w in q for w in ("reminder", "reminders", "remind me", "important task", "important tasks"))
    if not has_rem_word:
        return None

    # 1. Cancel all reminders for today
    if re.search(r'\b(cancel|clear|delete|remove)\s+all\b.*\breminders?\b', q) and "today" in q:
        cnt = cancel_reminders_for_date(ist_today().isoformat())
        ans = f"Cancelled {cnt} reminder{'s' if cnt != 1 else ''} for today." if cnt else "You don't have any pending reminders for today to cancel."
        return {"handled": True, "intent": "REMINDER_CANCEL_ALL", "count": cnt, "answer": ans}

    # 2. Delete a specific reminder
    if re.search(r'^\s*(?:please\s+)?(?:delete|remove|cancel)\b', q) or re.search(r'\b(?:delete|remove)\s+(?:my|the)\b.*\breminder\b', q):
        kw = _extract_keyword_from_manage(raw, "delete")
        deleted = delete_reminder(keyword=kw)
        if deleted:
            return {
                "handled": True,
                "intent": "REMINDER_DELETE",
                "reminder": deleted,
                "answer": f"Deleted your reminder '{deleted['title']}'.",
            }
        return {"handled": True, "intent": "REMINDER_DELETE", "answer": f"I couldn't find a pending reminder matching '{kw}'."}

    # 3. Mark reminder as completed
    if re.search(r'\b(mark|complete|completed|finish|finished|done)\b', q) and not re.search(r'\bwhat\b|\bshow\b|\bdo i have\b', q):
        kw = _extract_keyword_from_manage(raw, "complete")
        comp = complete_reminder(keyword=kw)
        if comp:
            return {
                "handled": True,
                "intent": "REMINDER_COMPLETE",
                "reminder": comp,
                "answer": f"Marked '{comp['title']}' as completed!",
            }
        return {"handled": True, "intent": "REMINDER_COMPLETE", "answer": f"I couldn't find a pending reminder matching '{kw}'."}

    # 4. Reschedule reminder
    if re.search(r'\b(reschedule|move|postpone|change)\b', q):
        kw = _extract_keyword_from_manage(raw, "reschedule")
        new_t, ambig_t = parse_time_from_text(raw)
        new_d, _ = parse_date_from_text(raw)
        if not new_t and not new_d:
            return {
                "handled": True,
                "intent": "REMINDER_CLARIFY",
                "answer": "What new date or time should I reschedule that reminder to? Please include AM or PM.",
            }
        res = reschedule_reminder(keyword=kw, new_date=new_d, new_time=new_t)
        if res:
            return {
                "handled": True,
                "intent": "REMINDER_RESCHEDULE",
                "reminder": res,
                "answer": f"Rescheduled '{res['title']}' to {res['date_human']} at {res['time_12h']}.",
            }
        return {"handled": True, "intent": "REMINDER_RESCHEDULE", "answer": f"I couldn't find a pending reminder matching '{kw}'."}

    # 5. Retrieve reminders (today / tomorrow / this week / pending / all)
    is_query = any(p in q for p in (
        "what are my", "what reminders", "do i have", "any reminders", "show all",
        "show my", "list my", "check my", "my reminders", "pending reminders", "important tasks"
    ))
    if is_query and not any(c in q for c in ("remind me to", "set a reminder", "add a reminder", "create a reminder")):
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

    # 6. Create reminder
    if any(p in q for p in ("remind me", "set a reminder", "set reminder", "add a reminder", "add reminder", "create a reminder", "create reminder")):
        parsed_date, date_phrase = parse_date_from_text(raw)
        parsed_time, ambig_time = parse_time_from_text(raw)
        recurrence = parse_recurrence_from_text(raw)
        title = _clean_reminder_title(raw)

        now_ist = ist_now()
        today_str = now_ist.date().isoformat()

        # If time is missing or AM/PM is ambiguous -> ask ONE clarification
        if not parsed_time:
            _PENDING_DRAFTS[session_id] = {
                "title": title,
                "reminder_date": parsed_date or today_str,
                "recurrence": recurrence,
            }
            d_label = _format_date_human(parsed_date) if parsed_date else "today"
            if ambig_time:
                return {
                    "handled": True,
                    "intent": "REMINDER_CLARIFY",
                    "answer": f"Should I set '{title}' for AM or PM on {d_label}?",
                }
            return {
                "handled": True,
                "intent": "REMINDER_CLARIFY",
                "answer": f"What time on {d_label} should I set your reminder for '{title}'?",
            }

        # Default date to today (or tomorrow if time already passed today and no explicit date was given)
        if not parsed_date:
            hh, mm = map(int, parsed_time.split(":"))
            candidate_dt = now_ist.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if candidate_dt <= now_ist:
                # Clarify whether they mean tomorrow since the time already passed today
                _PENDING_DRAFTS[session_id] = {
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

        rec = create_reminder(
            title=title,
            reminder_date=parsed_date,
            reminder_time=parsed_time,
            recurrence=recurrence,
        )
        rec_note = f" ({recurrence})" if recurrence != "none" else ""
        return {
            "handled": True,
            "intent": "REMINDER_ADD",
            "reminder": rec,
            "answer": f"Got it! I saved your reminder '{rec['title']}' for {rec['date_human']} at {rec['time_12h']}{rec_note}.",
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
    Creates deduplicated entries in reminder_notifications and advances recurring reminders.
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
                  AND notification_status = 'pending'
                  AND (reminder_date < ? OR (reminder_date = ? AND reminder_time <= ?))
                ORDER BY reminder_date ASC, reminder_time ASC
                """,
                (today_str, today_str, now_hhmm),
            ).fetchall()

            for r in due_rows:
                occ_key = f"{r['id']}:{r['reminder_date']}:{r['reminder_time']}"
                sched_dt = datetime.datetime.fromisoformat(f"{r['reminder_date']}T{r['reminder_time']}:00").replace(tzinfo=IST_TZ)
                is_missed = 1 if (now - sched_dt).total_seconds() > 120 else 0
                t12 = _format_time_12h(r["reminder_time"])
                msg = (
                    f"Missed reminder from {_format_date_human(r['reminder_date'])} at {t12}: {r['title']}."
                    if is_missed
                    else f"Reminder: {r['title']} (scheduled for {t12})."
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

                # Advance recurring reminder or mark notified
                nxt_date = _advance_recurrence_date(r["reminder_date"], r["recurrence"]) if r["recurrence"] != "none" else None
                if nxt_date:
                    conn.execute(
                        """
                        UPDATE reminders
                        SET reminder_date = ?, notification_status = 'pending', notified_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (nxt_date, now_iso, now_iso, r["id"]),
                    )
                else:
                    new_nstat = "missed_delivered" if is_missed else "notified"
                    conn.execute(
                        """
                        UPDATE reminders
                        SET notification_status = ?, notified_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (new_nstat, now_iso, now_iso, r["id"]),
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
    # Prevent duplicate scheduler in Werkzeug reloader parent process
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
        # Immediately check for any missed reminders from while app was closed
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
