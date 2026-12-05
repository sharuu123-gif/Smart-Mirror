import requests

BASE_URL = "http://127.0.0.1:5000"


def test_weather_current_cities_and_fields():
    for city in ("Bengaluru", "Mysuru"):
        r = requests.get(f"{BASE_URL}/api/weather/current", params={"city": city}, timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert "temp" in d and "feels_like" in d and "humidity" in d and "wind_speed" in d and "condition" in d, d
        assert isinstance(d.get("forecast"), list) and len(d["forecast"]) >= 1, d


def test_weather_invalid_city_handled():
    r = requests.get(f"{BASE_URL}/api/weather/current", params={"city": "ZzzInvalidCity99999"}, timeout=15)
    assert r.status_code in (200, 400, 404)
