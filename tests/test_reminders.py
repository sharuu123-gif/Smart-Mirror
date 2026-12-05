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
