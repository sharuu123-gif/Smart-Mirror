import time
import requests

BASE_URL = "http://127.0.0.1:5000"


def test_live_news_topics_and_newest_sorting():
    topics = [
        "Latest cricket news",
        "Latest IPL news",
        "Latest Indian politics",
        "Latest Karnataka news",
        "Latest technology news",
        "Latest world news",
    ]
    for q in topics:
        r = requests.post(f"{BASE_URL}/api/news/query", json={"query": q, "lang": "en", "session_id": "pytest_news"}, timeout=20)
        assert r.status_code == 200
        d = r.json()
        assert d.get("status") == "success", (q, d)
        hls = d.get("headlines") or []
        assert len(hls) >= 1, (q, d)
        isos = [h["published_iso"] for h in hls]
        assert isos == sorted(isos, reverse=True), f"Not sorted newest-first for {q}: {isos}"
        for h in hls:
            assert h.get("title") and h.get("publisher") and h.get("url") and h.get("published_human")


def test_news_followup_and_fresh_fetch():
    r1 = requests.post(f"{BASE_URL}/api/news/query", json={"query": "Latest cricket news", "lang": "en", "session_id": "pytest_follow"}, timeout=20).json()
    f1 = requests.post(f"{BASE_URL}/api/news/query", json={"query": "Tell me more about the first headline", "lang": "en", "session_id": "pytest_follow"}, timeout=20).json()
    assert f1.get("intent") == "NEWS_EXPLAIN" and f1.get("answer")

    time.sleep(1.2)
    r2 = requests.post(f"{BASE_URL}/api/news/query", json={"query": "Latest cricket news", "lang": "en", "session_id": "pytest_follow2"}, timeout=20).json()
    assert r2["fetched_at"] > r1["fetched_at"]
