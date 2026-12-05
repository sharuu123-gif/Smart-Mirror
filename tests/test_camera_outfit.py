import os
import base64
import numpy as np
import cv2
import requests

BASE_URL = "http://127.0.0.1:5000"
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _encode_blank_black_b64():
    img = np.zeros((120, 120, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def _sample_real_image_b64():
    sample = os.path.join(ROOT_DIR, "static", "test_face_preserved_tryon.jpg")
    if os.path.exists(sample):
        with open(sample, "rb") as f:
            return "data:image/jpeg;base64," + base64.b64encode(f.read()).decode("ascii")
    img = np.full((240, 240, 3), 180, dtype=np.uint8)
    cv2.rectangle(img, (60, 60), (180, 180), (40, 120, 220), -1)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def test_vision_identify_guards_and_valid_frame():
    r_empty = requests.post(f"{BASE_URL}/api/vision/identify", json={}, timeout=10)
    assert r_empty.status_code == 400

    r_bad = requests.post(f"{BASE_URL}/api/vision/identify", json={"image": "not_valid_base64!!!"}, timeout=10)
    assert r_bad.status_code == 400

    r_dark = requests.post(f"{BASE_URL}/api/vision/identify", json={"image": _encode_blank_black_b64()}, timeout=10)
    assert r_dark.status_code == 400

    r_ok = requests.post(
        f"{BASE_URL}/api/vision/identify",
        json={"image": _sample_real_image_b64(), "question": "What do you see in this frame?", "language": "en"},
        timeout=25,
    )
    assert r_ok.status_code == 200
    d = r_ok.json()
    assert d.get("answer") or d.get("label"), d


def test_outfit_analyze_image_guards_and_valid_frame():
    r_empty = requests.post(f"{BASE_URL}/api/analyze-image", json={}, timeout=10)
    assert r_empty.status_code == 400

    r_bad = requests.post(f"{BASE_URL}/api/analyze-image", json={"image": "bad_data"}, timeout=10)
    assert r_bad.status_code == 400

    r_ok = requests.post(
        f"{BASE_URL}/api/analyze-image",
        json={"image": _sample_real_image_b64(), "question": "How is my outfit?", "language": "en"},
        timeout=25,
    )
    assert r_ok.status_code == 200
    d = r_ok.json()
    assert d.get("success") is True and (d.get("analysis") or d.get("recommendations") or d.get("message")), d
