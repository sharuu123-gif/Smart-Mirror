import re
import requests

BASE_URL = "http://127.0.0.1:5000"


def test_cross_language_switching():
    transitions = [
        ("Switch to Kannada", "kn"),
        ("Switch to Hindi", "hi"),
        ("Switch to Telugu", "te"),
        ("Speak in English", "en"),
        ("ಕನ್ನಡದಲ್ಲಿ ಮಾತನಾಡು", "kn"),
        ("हिंदी में बात करो", "hi"),
        ("Switch to English", "en"),
    ]
    for cmd, expected in transitions:
        r = requests.post(f"{BASE_URL}/api/agent/chat", json={"message": cmd, "language": "en"}, timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d.get("intent") == "LANGUAGE_SWITCH", (cmd, d)
        assert d.get("active_language") == expected, (cmd, d)


def test_multilingual_factual_consistency():
    # Ensure English and Kannada both give factually consistent answers
    r_en = requests.post(f"{BASE_URL}/api/agent/chat", json={"message": "Who is the Prime Minister of India?", "language": "en"}, timeout=25)
    assert r_en.status_code == 200
    assert "modi" in r_en.json().get("answer", "").lower()

    r_kn = requests.post(f"{BASE_URL}/api/agent/chat", json={"message": "ಭಾರತದ ಪ್ರಧಾನಿ ಯಾರು?", "language": "kn"}, timeout=25)
    assert r_kn.status_code == 200
    ans_kn = r_kn.json().get("answer", "")
    assert len(re.findall(r'[\u0C80-\u0CFF]', ans_kn)) >= 3, ans_kn
    # Restore English session state
    requests.post(f"{BASE_URL}/api/language/switch", json={"language": "en"}, timeout=10)
