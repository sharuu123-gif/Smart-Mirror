import requests

BASE_URL = "http://127.0.0.1:5000"


def _chat(msg, lang="en", history=None):
    payload = {"message": msg, "language": lang}
    if history is not None:
        payload["history"] = history
    r = requests.post(f"{BASE_URL}/api/agent/chat", json=payload, timeout=25)
    assert r.status_code == 200
    return r.json()


def test_simple_factual_and_coding():
    d = _chat("What is the capital of France?")
    assert "paris" in d.get("answer", "").lower(), d

    d_code = _chat("Write a one-line Python function to square a number.")
    ans = d_code.get("answer", "")
    assert "def" in ans or "lambda" in ans, d_code


def test_multi_turn_context_retention():
    h = []
    r1 = _chat("What is machine learning?", history=h)
    assert len(r1.get("answer", "")) > 20
    h.append({"role": "user", "content": "What is machine learning?"})
    h.append({"role": "assistant", "content": r1["answer"]})

    r2 = _chat("What are its main types?", history=h)
    ans2 = r2.get("answer", "").lower()
    assert any(k in ans2 for k in ("supervised", "unsupervised", "reinforcement")), r2


def test_current_affairs_grounding():
    d = _chat("Who is the current Prime Minister of India?")
    ans = d.get("answer", "").lower()
    assert "modi" in ans, d


def test_weather_aware_clothing_advice():
    r = requests.post(
        f"{BASE_URL}/api/agent/chat",
        json={"message": "What should I wear today?", "language": "en", "city": "Bengaluru"},
        timeout=25,
    )
    assert r.status_code == 200
    ans = r.json().get("answer", "").lower()
    assert any(w in ans for w in ("wear", "jacket", "shirt", "light", "cotton", "umbrella", "layer", "comfortable", "weather")), ans
