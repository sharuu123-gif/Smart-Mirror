import os
import sys
import sqlite3
import datetime
import requests

BASE_URL = "http://127.0.0.1:5000"
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)
import services.reminders as rem


def test_reminder_full_lifecycle_and_sqlite_verification():
    # 1. Create via HTTP NL API ("in 2 minutes")
    r_add = requests.post(
        f"{BASE_URL}/api/reminders",
        json={"text": "Remind me to study Python in 2 minutes", "session_id": "pytest_rem"},
        timeout=10,
    )
    assert r_add.status_code == 200
    d_add = r_add.json()
    assert d_add.get("intent") == "REMINDER_ADD", d_add
    rid = d_add["reminder"]["id"]

    try:
        # 2. Verify directly in SQLite
        conn = sqlite3.connect(rem._DB_PATH)
        row = conn.execute("SELECT title, status FROM reminders WHERE id = ?", (rid,)).fetchone()
        conn.close()
        assert row and "python" in row[0].lower() and row[1] == "pending", row

        # 3. Update/Reschedule to 8 PM via HTTP
        r_upd = requests.post(
            f"{BASE_URL}/api/reminders",
            json={"text": "Change my Python reminder to 8 PM", "session_id": "pytest_rem"},
            timeout=10,
        )
        assert r_upd.status_code == 200 and r_upd.json()["reminder"]["reminder_time"] == "20:00"

        # 4. Complete via HTTP
        r_comp = requests.post(f"{BASE_URL}/api/reminders/{rid}/complete", json={}, timeout=10)
        assert r_comp.status_code == 200 and r_comp.json()["reminder"]["status"] == "completed"

        # 5. Delete via HTTP & verify absence in SQLite
        r_del = requests.delete(f"{BASE_URL}/api/reminders/{rid}", timeout=10)
        assert r_del.status_code == 200
        conn = sqlite3.connect(rem._DB_PATH)
        gone = conn.execute("SELECT 1 FROM reminders WHERE id = ?", (rid,)).fetchone()
        conn.close()
        assert gone is None
    finally:
        rem.delete_reminder(reminder_id=rid)


def test_invalid_time_and_6pm_colon_variants():
    r_inv = requests.post(
        f"{BASE_URL}/api/reminders",
        json={"text": "Remind me to test at 25:99", "session_id": "pytest_rem2"},
        timeout=10,
    )
    assert r_inv.status_code == 200 and r_inv.json()["intent"] == "REMINDER_CLARIFY"

    t_val, _, err = rem.parse_time_from_text("remind me to study at 6:pm")
    assert t_val == "18:00" and err is None


def test_contextual_move_it_and_conflict_detection():
    r1 = requests.post(
        f"{BASE_URL}/api/reminders",
        json={"text": "Remind me to study Python tomorrow at 7 PM", "session_id": "pytest_ctx"},
        timeout=10,
    )
    assert r1.status_code == 200 and r1.json().get("intent") == "REMINDER_ADD"
    rid1 = r1.json()["reminder"]["id"]

    rid2 = None
    try:
        # Conflict check at same time tomorrow (7 PM)
        r_conf = requests.post(
            f"{BASE_URL}/api/reminders",
            json={"text": "Remind me to call friend tomorrow at 7:05 PM", "session_id": "pytest_ctx2"},
            timeout=10,
        )
        assert r_conf.status_code == 200 and r_conf.json().get("conflict") is not None
        rid2 = r_conf.json()["reminder"]["id"]

        # Contextual "Move it to 8 PM" updates rid1 without creating a duplicate
        r_move = requests.post(
            f"{BASE_URL}/api/reminders",
            json={"text": "Move it to 8 PM", "session_id": "pytest_ctx"},
            timeout=10,
        )
        assert r_move.status_code == 200
        d_move = r_move.json()
        assert d_move.get("intent") == "REMINDER_RESCHEDULE" and d_move["reminder"]["id"] == rid1
        assert d_move["reminder"]["reminder_time"] == "20:00"
    finally:
        rem.delete_reminder(reminder_id=rid1)
        if rid2:
            rem.delete_reminder(reminder_id=rid2)


def test_implicit_commitments_past_guard_and_due_completion():
    # 1. Implicit commitment: "I have to study at 6 PM tomorrow" -> Yes -> saved
    r_imp = requests.post(
        f"{BASE_URL}/api/reminders",
        json={"text": "I have to study at 6 PM tomorrow", "session_id": "pytest_imp"},
        timeout=10,
    )
    assert r_imp.status_code == 200 and r_imp.json().get("intent") == "REMINDER_CLARIFY"
    assert "should i remind you to study" in r_imp.json().get("answer", "").lower()

    r_yes = requests.post(
        f"{BASE_URL}/api/reminders",
        json={"text": "Yes", "session_id": "pytest_imp"},
        timeout=10,
    )
    assert r_yes.status_code == 200 and r_yes.json().get("intent") == "REMINDER_ADD"
    imp_id = r_yes.json()["reminder"]["id"]
    assert r_yes.json()["reminder"]["reminder_time"] == "18:00"

    # 2. Past date rejection
    r_past = requests.post(
        f"{BASE_URL}/api/reminders",
        json={"text": "Remind me to study yesterday at 5 PM", "session_id": "pytest_past"},
        timeout=10,
    )
    assert r_past.status_code == 200 and r_past.json().get("intent") == "REMINDER_CLARIFY"
    assert "past" in r_past.json().get("answer", "").lower()

    # 3. Period-of-day parsing
    t_morn, _, _ = rem.parse_time_from_text("Remind me at 8 in the morning")
    t_eve, _, _ = rem.parse_time_from_text("Remind me at 7 in the evening")
    assert t_morn == "08:00" and t_eve == "19:00"

    # 4. Due notification triggers once and marks one-time reminder completed
    now_ist = rem.ist_now()
    due = rem.create_reminder("Live Trigger Check", now_ist.date().isoformat(), now_ist.strftime("%H:%M"))
    due_id = due["id"]
    try:
        notifs = requests.get(f"{BASE_URL}/api/reminders/notifications", timeout=10).json().get("notifications") or []
        matched = [n for n in notifs if n.get("reminder_id") == due_id]
        assert len(matched) == 1 and "Reminder: It's time to live trigger check" in matched[0]["message"]
        # Verify one-time reminder was marked completed in SQLite
        conn = sqlite3.connect(rem._DB_PATH)
        row = conn.execute("SELECT status, is_completed, notified FROM reminders WHERE id = ?", (due_id,)).fetchone()
        conn.close()
        assert row and row[0] == "completed" and row[1] == 1 and row[2] == 1, row
    finally:
        rem.delete_reminder(reminder_id=imp_id)
        rem.delete_reminder(reminder_id=due_id)
