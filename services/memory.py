import os
import re
import sqlite3
import datetime
import threading
from zoneinfo import ZoneInfo

IST_TZ = ZoneInfo("Asia/Kolkata")
_MEM_LOCK = threading.RLock()

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH = os.path.join(_BASE_DIR, "smartmirror_reminders.db")
try:
    with open(_DB_PATH, "a"):
        pass
except Exception:
    _DB_PATH = "/tmp/smartmirror_reminders.db"

_PENDING_MEM_DRAFTS = {}

_SENSITIVE_RX = re.compile(
    r'\b(password|passcode|pin\b|otp|cvv|aadhaar|aadhar|pan\s+card|bank\s+account|credit\s+card|debit\s+card|secret\s+key|ssn)\b',
    re.I,
)


def _get_conn():
    conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_memory_db():
    with _MEM_LOCK:
        conn = _get_conn()
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'preference',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()


init_memory_db()


def save_memory(content: str, category: str = "preference") -> dict:
    clean = re.sub(r'\s+', ' ', (content or "").strip()).rstrip(".")
    if not clean:
        raise ValueError("Empty memory content.")
    now_iso = datetime.datetime.now(IST_TZ).isoformat()
    with _MEM_LOCK:
        conn = _get_conn()
        try:
            dup = conn.execute(
                "SELECT * FROM user_memories WHERE LOWER(content) = LOWER(?) LIMIT 1",
                (clean,),
            ).fetchone()
            if dup:
                out = dict(dup)
                out["already_exists"] = True
                return out
            cur = conn.execute(
                "INSERT INTO user_memories (category, content, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (category, clean, now_iso, now_iso),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM user_memories WHERE id = ?", (cur.lastrowid,)).fetchone()
            if not row:
                raise RuntimeError("Database verification failed: memory was not saved.")
            return dict(row)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def list_memories(limit: int = 20) -> list:
    with _MEM_LOCK:
        conn = _get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM user_memories ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def delete_memory(keyword: str = None, memory_id: int = None) -> dict | None:
    with _MEM_LOCK:
        conn = _get_conn()
        try:
            row = None
            if memory_id is not None:
                row = conn.execute("SELECT * FROM user_memories WHERE id = ?", (memory_id,)).fetchone()
            elif keyword:
                kw = f"%{keyword.strip().lower()}%"
                row = conn.execute(
                    "SELECT * FROM user_memories WHERE LOWER(content) LIKE ? ORDER BY id DESC LIMIT 1",
                    (kw,),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM user_memories ORDER BY id DESC LIMIT 1").fetchone()
            if not row:
                return None
            mid = row["id"]
            deleted = dict(row)
            conn.execute("DELETE FROM user_memories WHERE id = ?", (mid,))
            conn.commit()
            still = conn.execute("SELECT 1 FROM user_memories WHERE id = ?", (mid,)).fetchone()
            if still is not None:
                raise RuntimeError("Database verification failed: memory could not be deleted.")
            return deleted
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def get_memory_context_string() -> str:
    items = list_memories(limit=12)
    if not items:
        return ""
    return "User Long-Term Preferences & Facts: " + "; ".join(m["content"] for m in items)


def handle_memory_nl_command(message: str, session_id: str = "default") -> dict | None:
    if not message or not message.strip():
        return None
    raw = message.strip()
    q = raw.lower()

    # Check pending sensitive-memory confirmation
    draft = _PENDING_MEM_DRAFTS.get(session_id)
    if draft:
        _PENDING_MEM_DRAFTS.pop(session_id, None)
        if any(w in q for w in ("yes", "confirm", "sure", "ok", "okay", "save it")):
            rec = save_memory(draft["content"], category="personal")
            return {
                "handled": True,
                "intent": "MEMORY_SAVE",
                "memory": rec,
                "answer": f"Saved to your memory: '{rec['content']}'.",
            }
        return {"handled": True, "intent": "MEMORY_CANCELLED", "answer": "Okay, I did not save that."}

    # 1. Retrieve what JARVIS remembers
    if re.search(r'\b(what do you remember|what you remember|show my memories|what do you know about me|list my preferences)\b', q):
        items = list_memories(limit=10)
        if not items:
            return {"handled": True, "intent": "MEMORY_LIST", "memories": [], "answer": "I don't have any saved preferences or personal notes yet."}
        summary = "; ".join(f"{i}. {m['content']}" for i, m in enumerate(items, 1))
        return {"handled": True, "intent": "MEMORY_LIST", "memories": items, "answer": f"Here is what I remember about you: {summary}."}

    # 2. Forget / delete memory
    m_forget = re.match(r'^\s*(?:please\s+)?(?:forget|delete|remove)\s+(?:that\s+preference|that\s+memory|that|my\s+preference(?:\s+for|\s+about)?|about)?\s*(.*)$', raw, re.I)
    if m_forget and any(w in q for w in ("forget", "preference", "memory")):
        kw = re.sub(r'\b(preference|memory|that|about me|my)\b', '', m_forget.group(1) or "", flags=re.I).strip(" .?!")
        deleted = delete_memory(keyword=kw if kw else None)
        if not deleted:
            return {"handled": True, "intent": "MEMORY_DELETE", "answer": "I couldn't find any matching saved preference to forget."}
        return {"handled": True, "intent": "MEMORY_DELETE", "memory": deleted, "answer": f"I've forgotten: '{deleted['content']}'."}

    # 3. Remember this / Remember that ...
    m_rem = re.match(r'^\s*(?:please\s+)?remember\s+(?:this|that)?\s*[:,\-]?\s*(.+)$', raw, re.I)
    if m_rem:
        content = m_rem.group(1).strip()
        if len(content) < 3:
            return None
        if _SENSITIVE_RX.search(content):
            _PENDING_MEM_DRAFTS[session_id] = {"content": content}
            return {
                "handled": True,
                "intent": "MEMORY_CLARIFY",
                "answer": "That looks like sensitive personal information. Are you sure you want me to save it? Say yes to confirm.",
            }
        rec = save_memory(content, category="preference")
        return {
            "handled": True,
            "intent": "MEMORY_SAVE",
            "memory": rec,
            "answer": f"Got it, I'll remember: '{rec['content']}'.",
        }

    return None
