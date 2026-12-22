import os
import time
import subprocess
import requests

BASE_URL = "http://127.0.0.1:5000"
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_health_and_latency():
    t0 = time.perf_counter()
    r = requests.get(f"{BASE_URL}/api/health", timeout=5)
    ms = (time.perf_counter() - t0) * 1000
    assert r.status_code == 200
    d = r.json()
    assert d.get("status") == "healthy"
    assert ms < 500, f"/api/health too slow: {ms:.1f}ms"


def test_startup_script_and_git_security():
    bat = os.path.join(ROOT_DIR, "start_jarvis.bat")
    assert os.path.exists(bat)
    txt = open(bat, "r", encoding="utf-8", errors="ignore").read()
    assert "http://127.0.0.1:5000" in txt and "app.py" in txt

    # Ensure .env is NOT tracked in git
    res = subprocess.run(["git", "ls-files", ".env"], cwd=ROOT_DIR, capture_output=True, text=True)
    assert res.stdout.strip() == "", f".env must not be tracked in git: {res.stdout}"


def test_trip_planner_completely_removed_and_no_buddy():
    r = requests.post(f"{BASE_URL}/api/trip/plan", json={"destination": "Coorg"}, timeout=5)
    assert r.status_code in (404, 405), f"Trip planner route still active: {r.status_code}"

    html = open(os.path.join(ROOT_DIR, "index.html"), "r", encoding="utf-8").read()
    for forbidden in ("trip-planner-modal", "openTripPlanner", "/api/trip/plan", "leaflet", "ಬಡ್ಡಿ", "బడ్డీ"):
        assert forbidden not in html, f"Forbidden leftover found in index.html: {forbidden}"
    assert "splitSpeechChunks" in html
