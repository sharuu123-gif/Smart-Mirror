import os
import re
import json
import sqlite3
import datetime
import threading
import requests
from requests.adapters import HTTPAdapter

_WEATHER_SESSION = requests.Session()
_WEATHER_SESSION.mount("https://", HTTPAdapter(pool_connections=6, pool_maxsize=12))
_DB_LOCK = threading.RLock()

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH = os.path.join(_BASE_DIR, "weather_history.db")
try:
    with open(_DB_PATH, "a"):
        pass
except Exception:
    _DB_PATH = "/tmp/weather_history.db"

WMO_DESC = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Foggy", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow",
    80: "Rain showers", 81: "Moderate showers", 82: "Violent showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Severe thunderstorm"
}


_GEOCODE_CACHE = {}
_FORECAST_CACHE = {}
_FORECAST_TTL_SEC = 600


def _init_db():
    with _DB_LOCK:
        conn = sqlite3.connect(_DB_PATH)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_weather (
                    loc_key TEXT NOT NULL,
                    date TEXT NOT NULL,
                    city TEXT,
                    temp_max REAL,
                    temp_min REAL,
                    temp_mean REAL,
                    precip_mm REAL,
                    weather_code INTEGER,
                    updated_at TEXT,
                    PRIMARY KEY (loc_key, date)
                )
                """
            )
            conn.commit()
        finally:
            conn.close()


_init_db()


def _loc_key(lat: float, lon: float) -> str:
    return f"{round(float(lat), 2)}_{round(float(lon), 2)}"


def _geocode_city(city: str):
    if not city:
        return None
    ck = city.strip().lower()
    if ck in _GEOCODE_CACHE:
        return _GEOCODE_CACHE[ck]
    try:
        r = _WEATHER_SESSION.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": "en", "format": "json"},
            timeout=5
        )
        if r.status_code == 200:
            first = (r.json().get("results") or [None])[0]
            if first:
                val = (float(first["latitude"]), float(first["longitude"]), f"{first['name']}, {first.get('country_code', '')}".strip(" ,"))
                _GEOCODE_CACHE[ck] = val
                return val
    except Exception:
        pass
    return None


def parse_weather_timeframe(query: str):
    """
    Detect if a query asks about historical weather or future forecast.
    Returns ('history'|'forecast'|'current'|None, start_date, end_date, label)
    """
    if not query:
        return None, None, None, ""
    q = query.lower().strip()
    weather_words = ("weather", "temperature", "rain", "climate", "forecast", "hot", "cold", "humid", "celsius", "degrees")
    if not any(w in q for w in weather_words):
        return None, None, None, ""

    today = datetime.date.today()

    # 1. Historical checks
    if "yesterday" in q:
        d = (today - datetime.timedelta(days=1)).isoformat()
        return "history", d, d, "yesterday"
    if "last week" in q or "past week" in q or "previous week" in q:
        end_d = today - datetime.timedelta(days=1)
        start_d = today - datetime.timedelta(days=7)
        return "history", start_d.isoformat(), end_d.isoformat(), "last week"
    if "last month" in q or "past month" in q:
        end_d = today - datetime.timedelta(days=1)
        start_d = today - datetime.timedelta(days=30)
        return "history", start_d.isoformat(), end_d.isoformat(), "the past 30 days"

    months = {
        "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
        "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12
    }
    for m_name, m_num in months.items():
        if re.search(rf'\b{m_name}\b', q) and any(p in q for p in ("was", "were", "last", "in ", "history", "past")):
            yr = today.year if m_num < today.month else today.year - 1
            start_d = datetime.date(yr, m_num, 1)
            if m_num == 12:
                end_d = datetime.date(yr, 12, 31)
            else:
                end_d = datetime.date(yr, m_num + 1, 1) - datetime.timedelta(days=1)
            return "history", start_d.isoformat(), end_d.isoformat(), f"{m_name.title()} {yr}"

    # 2. Forecast / Future Climate checks
    if any(k in q for k in ("tomorrow", "next week", "forecast", "upcoming", "weekend", "future", "will it rain", "going to rain", "climate change", "next few days", "next 7 days")):
        days = 7
        if "tomorrow" in q:
            days = 2
        elif "14" in q or "two weeks" in q:
            days = 14
        return "forecast", today.isoformat(), (today + datetime.timedelta(days=days - 1)).isoformat(), f"the next {days} days"

    return None, None, None, ""


def fetch_and_store_historical_weather(lat: float, lon: float, start_date: str, end_date: str, city: str = "Local Area") -> dict:
    """Retrieve historical weather from SQLite cache or Open-Meteo Archive API and persist to SQLite."""
    lk = _loc_key(lat, lon)
    start_dt = datetime.date.fromisoformat(start_date)
    end_dt = datetime.date.fromisoformat(end_date)
    expected_days = (end_dt - start_dt).days + 1

    with _DB_LOCK:
        conn = sqlite3.connect(_DB_PATH)
        try:
            rows = conn.execute(
                "SELECT date, temp_max, temp_min, temp_mean, precip_mm, weather_code FROM daily_weather "
                "WHERE loc_key=? AND date BETWEEN ? AND ? ORDER BY date ASC",
                (lk, start_date, end_date)
            ).fetchall()
        finally:
            conn.close()

    if len(rows) >= max(1, expected_days - 1):
        records = [
            {"date": r[0], "temp_max": r[1], "temp_min": r[2], "temp_mean": r[3], "precip_mm": r[4], "weather": WMO_DESC.get(r[5], "Clear/Cloudy")}
            for r in rows
        ]
        return {"source": "SQLite Cache + Open-Meteo Archive", "city": city, "records": records}

    # Fetch missing range from Open-Meteo Archive
    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": start_date,
        "end_date": end_date,
        "daily": "weathercode,temperature_2m_max,temperature_2m_min,temperature_2m_mean,precipitation_sum",
        "timezone": "auto"
    }
    r = _WEATHER_SESSION.get(url, params=params, timeout=8)
    r.raise_for_status()
    daily = r.json().get("daily") or {}
    dates = daily.get("time") or []
    tmax = daily.get("temperature_2m_max") or []
    tmin = daily.get("temperature_2m_min") or []
    tmean = daily.get("temperature_2m_mean") or []
    precip = daily.get("precipitation_sum") or []
    wcode = daily.get("weathercode") or []

    records = []
    now_iso = datetime.datetime.now().isoformat()
    with _DB_LOCK:
        conn = sqlite3.connect(_DB_PATH)
        try:
            for i, d_str in enumerate(dates):
                mx = tmax[i] if i < len(tmax) else None
                mn = tmin[i] if i < len(tmin) else None
                mm = tmean[i] if i < len(tmean) else None
                pr = precip[i] if i < len(precip) else 0.0
                wc = int(wcode[i]) if i < len(wcode) and wcode[i] is not None else 0
                conn.execute(
                    "INSERT OR REPLACE INTO daily_weather (loc_key, date, city, temp_max, temp_min, temp_mean, precip_mm, weather_code, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (lk, d_str, city, mx, mn, mm, pr, wc, now_iso)
                )
                records.append({
                    "date": d_str, "temp_max": mx, "temp_min": mn,
                    "temp_mean": mm, "precip_mm": pr, "weather": WMO_DESC.get(wc, "Clear/Cloudy")
                })
            conn.commit()
        finally:
            conn.close()

    return {"source": "Open-Meteo Archive (Cached to SQLite)", "city": city, "records": records}


def fetch_forecast_weather(lat: float, lon: float, days: int = 7, city: str = "Local Area") -> dict:
    """Fetch upcoming 1-14 day weather forecast from Open-Meteo with 10-min in-memory cache."""
    days = max(1, min(14, int(days)))
    fk = f"{_loc_key(lat, lon)}_{days}"
    now_ts = datetime.datetime.now().timestamp()
    if fk in _FORECAST_CACHE and (now_ts - _FORECAST_CACHE[fk]["ts"] < _FORECAST_TTL_SEC):
        return _FORECAST_CACHE[fk]["data"]
    r = _WEATHER_SESSION.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": lat,
            "longitude": lon,
            "daily": "weathercode,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max",
            "forecast_days": days,
            "timezone": "auto"
        },
        timeout=7
    )
    r.raise_for_status()
    daily = r.json().get("daily") or {}
    dates = daily.get("time") or []
    tmax = daily.get("temperature_2m_max") or []
    tmin = daily.get("temperature_2m_min") or []
    precip = daily.get("precipitation_sum") or []
    pprob = daily.get("precipitation_probability_max") or []
    wcode = daily.get("weathercode") or []

    records = []
    for i, d_str in enumerate(dates):
        wc = int(wcode[i]) if i < len(wcode) and wcode[i] is not None else 0
        records.append({
            "date": d_str,
            "temp_max": tmax[i] if i < len(tmax) else None,
            "temp_min": tmin[i] if i < len(tmin) else None,
            "precip_mm": precip[i] if i < len(precip) else 0.0,
            "rain_prob_pct": pprob[i] if i < len(pprob) else None,
            "weather": WMO_DESC.get(wc, "Clear/Cloudy")
        })
    out = {"source": "Open-Meteo Forecast", "city": city, "records": records}
    _FORECAST_CACHE[fk] = {"ts": now_ts, "data": out}
    return out


def get_weather_grounding_for_query(query: str, lat: float = None, lon: float = None, city: str = None) -> str:
    """Build verified historical or forecast weather grounding text for the conversation engine."""
    kind, start_d, end_d, label = parse_weather_timeframe(query)
    if not kind:
        return ""

    # Check if user named a specific city in the query (e.g. "weather in Mysuru last week")
    m_city = re.search(r'\b(?:in|at|for)\s+([A-Z][a-zA-Z\s]{2,25})(?:\s+(?:last|yesterday|tomorrow|next|in)|[?.!]|$)', query)
    if m_city:
        cand = m_city.group(1).strip()
        if cand.lower() not in ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december", "the"):
            geo = _geocode_city(cand)
            if geo:
                lat, lon, city = geo

    if lat is None or lon is None:
        lat, lon, city = 12.9716, 77.5946, city or "Bengaluru, IN"
    city_label = city or "your location"

    try:
        if kind == "history":
            res = fetch_and_store_historical_weather(lat, lon, start_d, end_d, city=city_label)
            recs = [r for r in res.get("records", []) if r.get("temp_max") is not None]
            if not recs:
                return ""
            avg_max = round(sum(r["temp_max"] for r in recs) / len(recs), 1)
            avg_min = round(sum(r["temp_min"] for r in recs) / len(recs), 1)
            total_rain = round(sum((r.get("precip_mm") or 0.0) for r in recs), 1)
            warmest = max(recs, key=lambda x: x["temp_max"])
            coolest = min(recs, key=lambda x: x["temp_min"])
            return (
                f"REAL-TIME VERIFIED HISTORICAL WEATHER ({city_label}, {label}: {start_d} to {end_d}, Source: {res['source']}):\n"
                f"- Average High: {avg_max}°C | Average Low: {avg_min}°C | Total Rainfall: {total_rain} mm\n"
                f"- Warmest Day: {warmest['date']} ({warmest['temp_max']}°C, {warmest['weather']})\n"
                f"- Coolest Day: {coolest['date']} ({coolest['temp_min']}°C, {coolest['weather']})"
            )

        if kind == "forecast":
            days = (datetime.date.fromisoformat(end_d) - datetime.date.fromisoformat(start_d)).days + 1
            res = fetch_forecast_weather(lat, lon, days=days, city=city_label)
            recs = res.get("records", [])
            if not recs:
                return ""
            lines = [f"- {r['date']}: {r['weather']}, High {r['temp_max']}°C / Low {r['temp_min']}°C, Rain chance {r.get('rain_prob_pct', 0)}%" for r in recs[:7]]
            return (
                f"REAL-TIME VERIFIED WEATHER FORECAST ({city_label}, {label}, Source: {res['source']}):\n"
                + "\n".join(lines)
            )
    except Exception as e:
        print("[WeatherHistory] Grounding error:", e)
    return ""
