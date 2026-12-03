import os
import re
import json
import sqlite3
import datetime
import threading
import requests
from requests.adapters import HTTPAdapter
from zoneinfo import ZoneInfo

IST_TZ = ZoneInfo("Asia/Kolkata")


def _ist_now() -> datetime.datetime:
    return datetime.datetime.now(IST_TZ)


def _ist_today() -> datetime.date:
    return _ist_now().date()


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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS preferred_location (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    city TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    source TEXT DEFAULT 'manual',
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS weather_cache (
                    loc_key TEXT PRIMARY KEY,
                    city TEXT,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()


_init_db()


def get_preferred_location():
    """Return saved preferred weather location dict or None."""
    with _DB_LOCK:
        conn = sqlite3.connect(_DB_PATH)
        try:
            row = conn.execute(
                "SELECT city, lat, lon, source, updated_at FROM preferred_location WHERE id = 1"
            ).fetchone()
            if not row:
                return None
            return {
                "city": row[0],
                "lat": float(row[1]),
                "lon": float(row[2]),
                "source": row[3] or "manual",
                "updated_at": row[4],
            }
        finally:
            conn.close()


def save_preferred_location(city: str, lat: float, lon: float, source: str = "manual") -> dict:
    """Persist user's preferred weather location in SQLite."""
    now_iso = _ist_now().isoformat()
    clean_city = (city or "Local Area").strip()
    with _DB_LOCK:
        conn = sqlite3.connect(_DB_PATH)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO preferred_location (id, city, lat, lon, source, updated_at) VALUES (1, ?, ?, ?, ?, ?)",
                (clean_city, float(lat), float(lon), source, now_iso),
            )
            conn.commit()
        finally:
            conn.close()
    return {"city": clean_city, "lat": float(lat), "lon": float(lon), "source": source, "updated_at": now_iso}


def clear_preferred_location():
    with _DB_LOCK:
        conn = sqlite3.connect(_DB_PATH)
        try:
            conn.execute("DELETE FROM preferred_location WHERE id = 1")
            conn.commit()
        finally:
            conn.close()


def _loc_key(lat: float, lon: float) -> str:
    return f"{round(float(lat), 2)}_{round(float(lon), 2)}"


def _geocode_city(city: str):
    if not city:
        return None
    ck = city.strip().lower()
    if ck in _GEOCODE_CACHE:
        return _GEOCODE_CACHE[ck]
    aliases = {"bangalore": "Bengaluru", "bombay": "Mumbai", "madras": "Chennai", "calcutta": "Kolkata", "mysore": "Mysuru"}
    query_name = aliases.get(ck, city.strip())
    try:
        r = _WEATHER_SESSION.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": query_name, "count": 8, "language": "en", "format": "json"},
            timeout=5
        )
        if r.status_code == 200:
            results = r.json().get("results") or []
            if results:
                results.sort(
                    key=lambda item: (1 if (item.get("country_code") or "").upper() == "IN" else 0, item.get("population") or 0),
                    reverse=True,
                )
                first = results[0]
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

    today = _ist_today()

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

    # 3. Current weather / today's rain / temperature check
    return "current", today.isoformat(), today.isoformat(), "today"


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


WMO_ICONS = {
    0: "☀️", 1: "🌤️", 2: "⛅", 3: "☁️",
    45: "🌫️", 48: "🌫️",
    51: "🌦️", 53: "🌦️", 55: "🌧️",
    61: "🌧️", 63: "🌧️", 65: "🌧️",
    71: "🌨️", 73: "🌨️", 75: "❄️",
    80: "🌦️", 81: "🌧️", 82: "⛈️",
    95: "⛈️", 96: "⛈️", 99: "⛈️"
}


def geocode_city_name(city: str):
    """Public wrapper to geocode a city name to (lat, lon, formatted_city)."""
    return _geocode_city(city)


def _save_weather_cache(lk: str, city: str, payload: dict):
    now_iso = _ist_now().isoformat()
    with _DB_LOCK:
        conn = sqlite3.connect(_DB_PATH)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO weather_cache (loc_key, city, payload_json, updated_at) VALUES (?, ?, ?, ?)",
                (lk, city, json.dumps(payload), now_iso),
            )
            conn.commit()
        finally:
            conn.close()


def _load_weather_cache(lk: str):
    with _DB_LOCK:
        conn = sqlite3.connect(_DB_PATH)
        try:
            row = conn.execute(
                "SELECT payload_json, updated_at FROM weather_cache WHERE loc_key = ?",
                (lk,),
            ).fetchone()
            if not row:
                return None
            data = json.loads(row[0])
            data["cached"] = True
            data["cached_at"] = row[1]
            return data
        except Exception:
            return None
        finally:
            conn.close()


def fetch_current_and_forecast_weather(lat: float, lon: float, city: str = None, days: int = 5) -> dict:
    """
    Fetch live current weather + daily min/max/rain probability + multi-day forecast.
    Uses OpenWeatherMap if OPENWEATHER_API_KEY is set, otherwise Open-Meteo (zero-key).
    Falls back to SQLite cache ONLY on network failure and marks cached=True.
    Never fabricates weather data.
    """
    lk = _loc_key(lat, lon)
    city_label = (city or "Local Area").strip()
    now_ist = _ist_now()
    updated_display = now_ist.strftime("%I:%M %p IST")
    updated_iso = now_ist.isoformat()
    owm_key = os.getenv("OPENWEATHER_API_KEY", "").strip()

    try:
        if owm_key and not owm_key.startswith("your_"):
            cur_r = _WEATHER_SESSION.get(
                "https://api.openweathermap.org/data/2.5/weather",
                params={"lat": lat, "lon": lon, "appid": owm_key, "units": "metric"},
                timeout=6,
            )
            cur_r.raise_for_status()
            cur_j = cur_r.json()
            fc_r = _WEATHER_SESSION.get(
                "https://api.openweathermap.org/data/2.5/forecast",
                params={"lat": lat, "lon": lon, "appid": owm_key, "units": "metric"},
                timeout=6,
            )
            fc_r.raise_for_status()
            fc_j = fc_r.json()
            by_day = {}
            for item in fc_j.get("list") or []:
                dt_txt = (item.get("dt_txt") or "")[:10]
                if not dt_txt:
                    continue
                d = by_day.setdefault(dt_txt, {"tmax": [], "tmin": [], "pop": [], "desc": []})
                main_d = item.get("main") or {}
                if main_d.get("temp_max") is not None:
                    d["tmax"].append(main_d["temp_max"])
                if main_d.get("temp_min") is not None:
                    d["tmin"].append(main_d["temp_min"])
                if item.get("pop") is not None:
                    d["pop"].append(round(float(item["pop"]) * 100))
                w0 = (item.get("weather") or [{}])[0]
                if w0.get("description"):
                    d["desc"].append(w0["description"].title())

            forecast = []
            for d_str in sorted(by_day.keys())[:days]:
                info = by_day[d_str]
                forecast.append({
                    "date": d_str,
                    "temp_max": round(max(info["tmax"]), 1) if info["tmax"] else None,
                    "temp_min": round(min(info["tmin"]), 1) if info["tmin"] else None,
                    "rain_prob_pct": max(info["pop"]) if info["pop"] else 0,
                    "weather": info["desc"][0] if info["desc"] else "Clear",
                })
            today_fc = forecast[0] if forecast else {}
            w_main = (cur_j.get("weather") or [{}])[0]
            m_data = cur_j.get("main") or {}
            wind_ms = (cur_j.get("wind") or {}).get("speed")
            payload = {
                "city": city_label,
                "lat": float(lat),
                "lon": float(lon),
                "temp": round(float(m_data["temp"]), 1),
                "feels_like": round(float(m_data.get("feels_like", m_data["temp"])), 1),
                "humidity": int(m_data.get("humidity", 0)),
                "wind_speed": round(float(wind_ms) * 3.6, 1) if wind_ms is not None else None,
                "condition": (w_main.get("description") or "Clear").upper(),
                "icon": "🌤️",
                "temp_min": today_fc.get("temp_min", m_data.get("temp_min")),
                "temp_max": today_fc.get("temp_max", m_data.get("temp_max")),
                "rain_probability": today_fc.get("rain_prob_pct", 0),
                "forecast": forecast,
                "updated_at": updated_iso,
                "updated_display": updated_display,
                "cached": False,
                "source": "OpenWeatherMap Live",
            }
            _save_weather_cache(lk, city_label, payload)
            return payload

        # Default zero-key provider: Open-Meteo
        r = _WEATHER_SESSION.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,wind_speed_10m,weathercode,precipitation",
                "daily": "weathercode,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max",
                "forecast_days": max(1, min(14, int(days))),
                "timezone": "Asia/Kolkata",
            },
            timeout=7,
        )
        r.raise_for_status()
        j = r.json()
        cur = j.get("current") or {}
        daily = j.get("daily") or {}
        dates = daily.get("time") or []
        tmax = daily.get("temperature_2m_max") or []
        tmin = daily.get("temperature_2m_min") or []
        pprob = daily.get("precipitation_probability_max") or []
        wcodes = daily.get("weathercode") or []

        forecast = []
        for i, d_str in enumerate(dates):
            wc_i = int(wcodes[i]) if i < len(wcodes) and wcodes[i] is not None else 0
            forecast.append({
                "date": d_str,
                "temp_max": round(float(tmax[i]), 1) if i < len(tmax) and tmax[i] is not None else None,
                "temp_min": round(float(tmin[i]), 1) if i < len(tmin) and tmin[i] is not None else None,
                "rain_prob_pct": int(pprob[i]) if i < len(pprob) and pprob[i] is not None else 0,
                "weather": WMO_DESC.get(wc_i, "Clear/Cloudy"),
                "icon": WMO_ICONS.get(wc_i, "🌡️"),
            })

        cur_wc = int(cur.get("weathercode", 0) or 0)
        today_fc = forecast[0] if forecast else {}
        payload = {
            "city": city_label,
            "lat": float(lat),
            "lon": float(lon),
            "temp": round(float(cur["temperature_2m"]), 1),
            "feels_like": round(float(cur.get("apparent_temperature", cur["temperature_2m"])), 1),
            "humidity": int(cur["relative_humidity_2m"]) if cur.get("relative_humidity_2m") is not None else None,
            "wind_speed": round(float(cur["wind_speed_10m"]), 1) if cur.get("wind_speed_10m") is not None else None,
            "condition": WMO_DESC.get(cur_wc, "WEATHER").upper(),
            "weather_code": cur_wc,
            "icon": WMO_ICONS.get(cur_wc, "🌡️"),
            "temp_min": today_fc.get("temp_min"),
            "temp_max": today_fc.get("temp_max"),
            "rain_probability": today_fc.get("rain_prob_pct"),
            "forecast": forecast,
            "updated_at": updated_iso,
            "updated_display": updated_display,
            "cached": False,
            "source": "Open-Meteo Live",
        }
        _save_weather_cache(lk, city_label, payload)
        return payload
    except Exception as exc:
        cached = _load_weather_cache(lk)
        if cached:
            cached["warning"] = f"Live weather unavailable ({exc}); showing cached data."
            return cached
        raise


def get_weather_grounding_for_query(query: str, lat: float = None, lon: float = None, city: str = None) -> str:
    """Build verified current, historical, or forecast weather grounding text for the conversation engine."""
    kind, start_d, end_d, label = parse_weather_timeframe(query)
    if not kind:
        return ""

    # Check if user named a specific city in the query (case-insensitive, e.g. "weather in bangalore")
    m_city = re.search(
        r'\b(?:in|at|for)\s+([a-zA-Z][a-zA-Z\s]{1,28}?)(?=\s+(?:last|yesterday|tomorrow|next|today|this|in|on|at)\b|[?.!]|$)',
        query,
        flags=re.IGNORECASE,
    )
    if m_city:
        cand = m_city.group(1).strip()
        skip_words = {
            "january", "february", "march", "april", "may", "june", "july", "august",
            "september", "october", "november", "december", "the", "my location", "my city",
            "location", "here", "today", "tomorrow", "yesterday"
        }
        if cand.lower() not in skip_words:
            geo = _geocode_city(cand)
            if geo:
                lat, lon, city = geo

    if lat is None or lon is None:
        pref = get_preferred_location()
        if pref:
            lat, lon, city = pref["lat"], pref["lon"], pref["city"]
        else:
            return (
                "NO WEATHER LOCATION SAVED: Ask the user to allow location access or tell you their preferred city "
                "(for example, 'Set my location to Bangalore') before giving local weather."
            )
    city_label = city or "your location"

    try:
        if kind == "current":
            cur = fetch_current_and_forecast_weather(lat, lon, city=city_label, days=3)
            cache_note = " [CACHED - LIVE API UNAVAILABLE]" if cur.get("cached") else ""
            return (
                f"REAL-TIME VERIFIED CURRENT WEATHER ({cur['city']}{cache_note}, Updated: {cur.get('updated_display')}, Source: {cur.get('source')}):\n"
                f"- Current Temp: {cur['temp']}°C (Feels like {cur.get('feels_like')}°C), Condition: {cur.get('condition')}\n"
                f"- Today's Min/Max: {cur.get('temp_min')}°C / {cur.get('temp_max')}°C | Rain Probability: {cur.get('rain_probability', 0)}%\n"
                f"- Humidity: {cur.get('humidity')}% | Wind Speed: {cur.get('wind_speed')} km/h"
            )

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
