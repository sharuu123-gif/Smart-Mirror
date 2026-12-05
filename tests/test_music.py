import requests

BASE_URL = "http://127.0.0.1:5000"


def test_music_search_multilingual():
    for q, lang in [("belageddu", "kn"), ("Arijit Singh", "hi"), ("Believer", "en")]:
        r = requests.get(f"{BASE_URL}/api/music/search", params={"q": q, "lang": lang}, timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d.get("status") == "success" and len(d.get("tracks") or []) >= 1, (q, d)
        t0 = d["tracks"][0]
        assert t0.get("title") and t0.get("url"), t0


def test_music_empty_query():
    r = requests.get(f"{BASE_URL}/api/music/search", params={"q": ""}, timeout=10)
    assert r.status_code in (200, 400)
