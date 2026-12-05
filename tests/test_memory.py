import os
import sys
import sqlite3
import requests

BASE_URL = "http://127.0.0.1:5000"
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)
import services.memory as mem


def test_long_term_memory_lifecycle_and_sensitive_guard():
    # 1. Remember preference via /api/agent/chat
    r1 = requests.post(
        f"{BASE_URL}/api/agent/chat",
        json={"message": "Remember that my favorite programming language is Python", "session_id": "pytest_mem"},
        timeout=10,
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1.get("intent") == "MEMORY_SAVE" and d1.get("memory"), d1
    mid = d1["memory"]["id"]

    try:
        # 2. Verify directly in SQLite
        conn = sqlite3.connect(mem._DB_PATH)
        row = conn.execute("SELECT content FROM user_memories WHERE id = ?", (mid,)).fetchone()
        conn.close()
        assert row and "Python" in row[0], row

        # 3. Ask what JARVIS remembers
        r2 = requests.post(
            f"{BASE_URL}/api/agent/chat",
            json={"message": "What do you remember about me?", "session_id": "pytest_mem"},
            timeout=10,
        )
        assert r2.status_code == 200 and "Python" in r2.json().get("answer", "")

        # 4. Sensitive info asks confirmation first
        r_sens = requests.post(
            f"{BASE_URL}/api/agent/chat",
            json={"message": "Remember my ATM PIN is 1234", "session_id": "pytest_mem_sens"},
            timeout=10,
        )
        assert r_sens.status_code == 200 and r_sens.json().get("intent") == "MEMORY_CLARIFY"

        # 5. Forget preference & verify deletion from SQLite
        r3 = requests.post(
            f"{BASE_URL}/api/agent/chat",
            json={"message": "Forget my Python preference", "session_id": "pytest_mem"},
            timeout=10,
        )
        assert r3.status_code == 200 and r3.json().get("intent") == "MEMORY_DELETE"
        conn = sqlite3.connect(mem._DB_PATH)
        gone = conn.execute("SELECT 1 FROM user_memories WHERE id = ?", (mid,)).fetchone()
        conn.close()
        assert gone is None
    finally:
        mem.delete_memory(memory_id=mid)
