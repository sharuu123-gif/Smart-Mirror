import os
import re
import html
import time
import json
import datetime
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

IST_TZ = ZoneInfo("Asia/Kolkata")
_HTTP = requests.Session()
_HEADERS = {"User-Agent": "SmartMirror-Vox/2.0 (Live News Assistant)"}

# Short-lived cache keyed by (search_query, geo, hl) -> {"ts": float, "articles": list}
_QUERY_CACHE = {}
_QUERY_CACHE_TTL = 120

# Per-session conversational news context
_NEWS_SESSIONS = {}

_CATEGORY_MAP = {
    "cricket": {
        "keywords": ("cricket", "ipl", "bcci", "t20", "odi", "test match", "virat", "kohli", "rohit", "dhoni", "rcb", "csk", "wpl", "world cup"),
        "query": "cricket OR IPL OR BCCI",
        "label": "cricket",
        "fallbacks": [
            "https://indianexpress.com/section/sports/cricket/feed/",
            "https://feeds.feedburner.com/ndtvsports-cricket",
        ],
    },
    "sports": {
        "keywords": ("sports", "sport", "football", "soccer", "badminton", "hockey", "tennis", "olympics", "f1", "formula 1", "kabaddi", "athletics"),
        "query": "sports India OR cricket OR football",
        "label": "sports",
        "fallbacks": [
            "https://indianexpress.com/section/sports/feed/",
            "https://feeds.feedburner.com/ndtvsports-latest",
        ],
    },
    "politics": {
        "keywords": ("politics", "political", "election", "elections", "parliament", "minister", "government", "bjp", "congress", "lok sabha", "rajya sabha", "assembly", "mla", "mp", "chief minister", "prime minister"),
        "query": "India politics OR government",
        "label": "political",
        "fallbacks": [
            "https://indianexpress.com/section/political-pulse/feed/",
            "https://feeds.feedburner.com/ndtvnews-india-news",
        ],
    },
    "technology": {
        "keywords": ("technology", "tech", "ai", "artificial intelligence", "software", "semiconductor", "startup", "startups", "cyber", "smartphone", "openai", "google", "microsoft", "apple", "nvidia"),
        "query": "technology OR artificial intelligence",
        "label": "technology",
        "fallbacks": [
            "https://indianexpress.com/section/technology/feed/",
            "https://feeds.bbci.co.uk/news/technology/rss.xml",
        ],
    },
    "business": {
        "keywords": ("business", "finance", "economy", "stock", "stocks", "market", "markets", "sensex", "nifty", "rbi", "banking", "rupee", "inflation", "ipo"),
        "query": "India business economy stock market",
        "label": "business and finance",
        "fallbacks": [
            "https://indianexpress.com/section/business/feed/",
            "https://feeds.feedburner.com/ndtvprofit-latest",
        ],
    },
    "education": {
        "keywords": ("education", "placement", "placements", "exam", "exams", "university", "college", "vtu", "cbse", "upsc", "jee", "neet", "scholarship", "campus"),
        "query": "India education OR university OR placements OR exams",
        "label": "education",
        "fallbacks": [
            "https://indianexpress.com/section/education/feed/",
        ],
    },
    "entertainment": {
        "keywords": ("entertainment", "cinema", "movie", "movies", "film", "films", "bollywood", "sandalwood", "tollywood", "kollywood", "actor", "actress", "box office"),
        "query": "Indian cinema entertainment movies",
        "label": "entertainment",
        "fallbacks": [
            "https://indianexpress.com/section/entertainment/feed/",
        ],
    },
    "science": {
        "keywords": ("science", "space", "isro", "nasa", "astronomy", "rocket", "satellite", "mission", "quantum", "physics"),
        "query": "science OR ISRO OR space",
        "label": "science and space",
        "fallbacks": [
            "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
        ],
    },
    "health": {
        "keywords": ("health", "medical", "hospital", "medicine", "vaccine", "disease", "wellness", "mental health", "who"),
        "query": "health medical news India",
        "label": "health",
        "fallbacks": [
            "https://indianexpress.com/section/lifestyle/health/feed/",
        ],
    },
    "local": {
        "keywords": ("bengaluru", "bangalore", "karnataka", "mysuru", "mysore", "mangaluru", "hubballi", "bbmp", "namma metro"),
        "query": "Karnataka Bengaluru",
        "label": "Karnataka and Bengaluru",
        "fallbacks": [
            "https://indianexpress.com/section/cities/bangalore/feed/",
        ],
    },
    "world": {
        "keywords": ("world", "international", "global", "foreign", "usa", "us ", "europe", "uk ", "china", "russia", "ukraine", "middle east", "un "),
        "query": "world international news",
        "label": "international",
        "fallbacks": [
            "https://feeds.bbci.co.uk/news/world/rss.xml",
            "https://feeds.feedburner.com/ndtvnews-world-news",
        ],
    },
}

_ORDINALS = {
    "first": 1, "1st": 1, "one": 1, "1": 1,
    "second": 2, "2nd": 2, "two": 2, "2": 2,
    "third": 3, "3rd": 3, "three": 3, "3": 3,
    "fourth": 4, "4th": 4, "four": 4, "4": 4,
    "fifth": 5, "5th": 5, "five": 5, "5": 5,
}


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    txt = html.unescape(raw)
    txt = re.sub(r'<[^>]+>', ' ', txt)
    txt = re.sub(r'\s+', ' ', txt).strip()
    return txt


def _parse_pub_dt(pub_str: str) -> datetime.datetime | None:
    if not pub_str:
        return None
    try:
        dt = parsedate_to_datetime(pub_str.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(IST_TZ)
    except Exception:
        return None


def _is_stale_or_invalid_article(title: str, dt: datetime.datetime | None, now_dt: datetime.datetime) -> bool:
    if dt is None:
        return True
    # Reject future-dated articles (> 5 min ahead of current IST clock)
    if dt > (now_dt + datetime.timedelta(minutes=5)):
        return True
    # Reject old republished archive pages whose title explicitly references a past year (e.g. "28 Feb 2011")
    for m in re.finditer(r'\b(19\d{2}|20\d{2})\b', title or ""):
        yr = int(m.group(1))
        if yr < now_dt.year:
            return True
    return False


def _format_pub_human(dt: datetime.datetime) -> str:
    now = datetime.datetime.now(IST_TZ)
    diff = max(0, int((now - dt).total_seconds()))
    if diff < 3600:
        mins = max(1, diff // 60)
        return f"{mins} minute{'s' if mins != 1 else ''} ago"
    if diff < 86400:
        hrs = diff // 3600
        return f"{hrs} hour{'s' if hrs != 1 else ''} ago"
    if dt.date() == (now.date() - datetime.timedelta(days=1)):
        return f"Yesterday, {dt.strftime('%I:%M %p').lstrip('0')}"
    return dt.strftime("%b %d, %I:%M %p").lstrip("0")


def _norm_title_key(title: str) -> str:
    return re.sub(r'[^a-z0-9]+', ' ', (title or "").lower()).strip()


def _is_duplicate_article(cand_title: str, seen_titles: set) -> bool:
    nk = _norm_title_key(cand_title)
    if not nk:
        return True
    if nk in seen_titles:
        return True
    c_words = set(w for w in nk.split() if len(w) > 2)
    if not c_words:
        return False
    for st in seen_titles:
        s_words = set(w for w in st.split() if len(w) > 2)
        if not s_words:
            continue
        overlap = len(c_words & s_words) / max(1, min(len(c_words), len(s_words)))
        if overlap >= 0.72:
            return True
    return False


def _fetch_rss_url(url: str, default_pub: str = "News", timeout: int = 5) -> list:
    items = []
    try:
        resp = _HTTP.get(url, headers=_HEADERS, timeout=timeout)
        if resp.status_code != 200 or not resp.content:
            return []
        root = ET.fromstring(resp.content)
        for it in root.findall("./channel/item")[:25]:
            raw_title = (it.findtext("title") or "").strip()
            if not raw_title:
                continue
            link = (it.findtext("link") or "").strip()
            pub_raw = (it.findtext("pubDate") or "").strip()
            desc_raw = (it.findtext("description") or "").strip()
            source_el = it.find("source")
            pub_name = (source_el.text.strip() if source_el is not None and source_el.text else "")

            title_clean = raw_title
            if " - " in raw_title:
                parts = raw_title.rsplit(" - ", 1)
                if len(parts[1].strip()) <= 45:
                    title_clean = parts[0].strip()
                    if not pub_name:
                        pub_name = parts[1].strip()
            if not pub_name:
                pub_name = default_pub

            desc_clean = _strip_html(desc_raw)
            # Google News RSS description often repeats the title + publisher; trim redundancy
            if desc_clean.lower().startswith(title_clean.lower()[:30]):
                desc_clean = desc_clean[len(title_clean):].strip(" -–|")
            if pub_name and desc_clean.lower() == pub_name.lower():
                desc_clean = ""

            dt = _parse_pub_dt(pub_raw)
            if dt is None:
                continue
            items.append({
                "title": title_clean,
                "publisher": pub_name,
                "url": link,
                "description": desc_clean[:260] if desc_clean else f"Reported by {pub_name}.",
                "published_dt": dt,
                "published_iso": dt.isoformat(),
                "published_human": _format_pub_human(dt),
            })
    except Exception as e:
        print(f"[News] RSS fetch notice ({url[:60]}): {e}")
    return items


def _fetch_newsapi(query: str, geo: str = "IN", hours_back: int = 48) -> list:
    api_key = os.getenv("NEWS_API_KEY", "").strip()
    if not api_key:
        return []
    try:
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        from_utc = now_utc - datetime.timedelta(hours=hours_back)
        if query:
            url = "https://newsapi.org/v2/everything"
            params = {
                "q": query,
                "sortBy": "publishedAt",
                "from": from_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "to": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "language": "en",
                "page": 1,
                "pageSize": 15,
                "apiKey": api_key,
            }
        else:
            url = "https://newsapi.org/v2/top-headlines"
            params = {
                "country": "in" if geo == "IN" else "us",
                "page": 1,
                "pageSize": 15,
                "apiKey": api_key,
            }
        r = _HTTP.get(url, params=params, headers=_HEADERS, timeout=5)
        if r.status_code != 200:
            return []
        data = r.json()
        if data.get("status") != "ok" or not data.get("totalResults"):
            return []
        out = []
        for art in (data.get("articles") or [])[:15]:
            title = (art.get("title") or "").split(" - ")[0].strip()
            if not title or title == "[Removed]":
                continue
            pub = ((art.get("source") or {}).get("name") or "News").strip()
            dt = _parse_pub_dt(art.get("publishedAt") or "")
            if dt is None:
                continue
            out.append({
                "title": title,
                "publisher": pub,
                "url": art.get("url") or "",
                "description": _strip_html(art.get("description") or "")[:260] or f"Reported by {pub}.",
                "published_dt": dt,
                "published_iso": dt.isoformat(),
                "published_human": _format_pub_human(dt),
            })
        return out
    except Exception as e:
        print("[News] NewsAPI notice:", e)
        return []


def fetch_articles(search_query: str = "", geo: str = "IN", fallback_urls: list = None, max_age_days: int = 7, force_refresh: bool = True) -> list:
    """Fetch fresh real-time articles from Google News RSS (when:1d/when:3d) + credible RSS/NewsAPI sources."""
    cache_key = (search_query.lower().strip(), geo, max_age_days)
    now_ts = time.time()
    if not force_refresh and cache_key in _QUERY_CACHE:
        entry = _QUERY_CACHE[cache_key]
        if now_ts - entry["ts"] < 30:
            return entry["articles"]

    hl, gl, ceid = ("en-US", "US", "US:en") if geo == "WORLD" else ("en-IN", "IN", "IN:en")

    def _build_gnews_url(when_op: str = "1d") -> str:
        if search_query:
            q_with_time = f"({search_query}) when:{when_op}" if when_op else search_query
            return f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q_with_time)}&hl={hl}&gl={gl}&ceid={ceid}"
        return f"https://news.google.com/rss?hl={hl}&gl={gl}&ceid={ceid}"

    fb_list = list(fallback_urls or [])
    if not fb_list:
        fb_list = (
            ["https://feeds.bbci.co.uk/news/world/rss.xml"]
            if geo == "WORLD"
            else ["https://indianexpress.com/feed/", "https://feeds.feedburner.com/ndtvnews-top-stories"]
        )

    # Always fetch primary Google News (when:1d) + credible publisher RSS (+ NewsAPI if configured) in parallel
    raw_pool = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(_fetch_rss_url, _build_gnews_url("1d"), "Google News", 5)]
        for u in fb_list[:2]:
            # Only mix topic-specific fallback feeds when query matches that category (skip generic feeds on custom queries)
            if search_query and not fallback_urls:
                continue
            futs.append(ex.submit(_fetch_rss_url, u, "News", 5))
        if os.getenv("NEWS_API_KEY"):
            futs.append(ex.submit(_fetch_newsapi, search_query, geo, 24))
        for fut in as_completed(futs):
            try:
                raw_pool.extend(fut.result() or [])
            except Exception:
                pass

    now_dt = datetime.datetime.now(IST_TZ)
    noise_rx = re.compile(r'\b(horoscope|astrology|zodiac|crossword|wordle|sudoku|sponsored)\b|^opinion\s*:', re.I)

    def _filter_and_dedup(pool: list, hours_limit: int) -> list:
        cutoff = now_dt - datetime.timedelta(hours=hours_limit)
        valid = [
            a for a in pool
            if not _is_stale_or_invalid_article(a["title"], a.get("published_dt"), now_dt)
            and a["published_dt"] >= cutoff
            and not noise_rx.search(a["title"])
        ]
        valid.sort(key=lambda a: a["published_dt"], reverse=True)
        out = []
        s_titles = set()
        s_urls = set()
        for a in valid:
            u = a.get("url") or ""
            if u and u in s_urls:
                continue
            if _is_duplicate_article(a["title"], s_titles):
                continue
            s_titles.add(_norm_title_key(a["title"]))
            if u:
                s_urls.add(u)
            item = {k: v for k, v in a.items() if k != "published_dt"}
            item["age_minutes"] = max(0, int((now_dt - a["published_dt"]).total_seconds() // 60))
            out.append(item)
        return out

    # Progressive freshness window: 24h -> 72h (with when:3d expansion) -> max_age_days
    deduped = _filter_and_dedup(raw_pool, 24)
    if len(deduped) < 3 and search_query:
        raw_pool.extend(_fetch_rss_url(_build_gnews_url("3d"), "Google News", 5))
        deduped = _filter_and_dedup(raw_pool, 72)
    if len(deduped) < 1:
        deduped = _filter_and_dedup(raw_pool, max_age_days * 24)

    return deduped


def _extract_topic_and_geo(q_en: str, prev_ctx: dict = None) -> tuple[str, str, str, list, int]:
    """
    Determine (search_query, topic_label, geo, fallback_urls, max_age_days) from natural English text.
    """
    low = q_en.lower().strip()
    geo = "IN"
    if any(w in low for w in ("international", "world", "global", "foreign", "abroad")):
        geo = "WORLD"
    elif any(w in low for w in ("india", "indian", "national")):
        geo = "IN"
    elif prev_ctx and ("only " in low or "switch to" in low):
        geo = prev_ctx.get("geo", "IN")

    max_age = 3 if any(w in low for w in ("today", "breaking", "latest", "now", "right now")) else 10

    # Check regional modifiers first (e.g., "Karnataka politics", "Bengaluru local news")
    has_karnataka = any(w in low for w in ("karnataka", "bengaluru", "bangalore", "mysuru", "mysore"))
    has_ipl = "ipl" in low

    matched_cat = None
    for cat_name, cfg in _CATEGORY_MAP.items():
        if cat_name == "local":
            continue
        if any(kw in low for kw in cfg["keywords"]):
            matched_cat = (cat_name, cfg)
            break

    if matched_cat:
        cat_name, cfg = matched_cat
        sq = cfg["query"]
        lbl = cfg["label"]
        fbs = list(cfg["fallbacks"])
        if has_ipl:
            sq = "IPL cricket"
            lbl = "IPL cricket"
        elif has_karnataka and cat_name == "politics":
            sq = "Karnataka politics"
            lbl = "Karnataka politics"
        elif has_karnataka:
            sq = f"Karnataka {lbl}"
            lbl = f"Karnataka {lbl}"
        elif geo == "WORLD" and cat_name == "politics":
            sq = "world international politics"
            lbl = "international politics"
        elif geo == "IN" and cat_name == "politics":
            sq = "Indian politics"
            lbl = "Indian politics"
        return sq, lbl, geo, fbs, max_age

    if has_karnataka:
        cfg = _CATEGORY_MAP["local"]
        return cfg["query"], cfg["label"], "IN", cfg["fallbacks"], max_age

    if geo == "WORLD":
        cfg = _CATEGORY_MAP["world"]
        return cfg["query"], cfg["label"], "WORLD", cfg["fallbacks"], max_age

    # Specific person, team, tournament, or subject query (e.g. "ISRO news", "Virat Kohli news", "AI chip news")
    cleaned = re.sub(
        r'\b(what\'?s|what is|tell me|tell|give me|give|show me|show|get me|get|fetch|latest|today\'?s|today|current|recent|breaking|top|headlines?|news|updates?|about|on|in|for|the|only|more|switch to)\b',
        ' ',
        low,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(' ?.,!')
    if cleaned and len(cleaned) >= 2:
        return cleaned, cleaned, geo, [], max_age

    return "", "top", geo, [], max_age


def _format_voice_briefing(articles: list, topic_label: str, llm_fn=None) -> str:
    if not articles:
        return f"I couldn't find any recent verified {topic_label} news right now. Please try again in a moment."

    ord_words = ["First", "Second", "Third", "Fourth", "Fifth"]
    selected = articles[:5]

    # Try concise LLM summarization grounded strictly in fetched articles
    if llm_fn and len(selected) >= 1:
        facts_block = "\n".join(
            f"{i}. Title: {a['title']} | Publisher: {a['publisher']} | Published: {a['published_human']} | Snippet: {a['description']}"
            for i, a in enumerate(selected, 1)
        )
        prompt = (
            f"Summarize these verified {topic_label} news articles into a natural spoken briefing in English.\n"
            "Rules:\n"
            "- Start with: 'Here are the latest " + topic_label + " headlines.'\n"
            "- Present each item with 'First,', 'Second,', 'Third,', etc.\n"
            "- Keep each item 1-2 short sentences, mentioning the publisher and when it was published.\n"
            "- End with: 'Would you like more " + topic_label + " updates?'\n"
            "- STRICT: Use ONLY the facts, names, dates, and numbers provided below. Do NOT invent anything.\n\n"
            f"{facts_block}"
        )
        try:
            resp = llm_fn(prompt)
            if resp and len(resp.strip()) > 30:
                return resp.strip()
        except Exception:
            pass

    lines = [f"Here are the latest {topic_label} headlines."]
    for idx, a in enumerate(selected):
        ow = ord_words[idx] if idx < len(ord_words) else f"Number {idx + 1}"
        desc = a.get("description", "")
        if desc and desc.lower() != f"reported by {a['publisher'].lower()}.":
            lines.append(f"{ow}, {a['title']}, reported by {a['publisher']} {a['published_human']}. {desc}")
        else:
            lines.append(f"{ow}, {a['title']}, reported by {a['publisher']} {a['published_human']}.")
    lines.append(f"Would you like more {topic_label} updates?")
    return " ".join(lines)


def handle_news_query(
    query: str,
    lang: str = "en",
    session_id: str = "default",
    normalize_fn=None,
    translate_fn=None,
    summarize_fn=None,
) -> dict:
    """
    Intelligent live news handler supporting topic/geo detection, pagination ("more news"),
    headline drilldown ("first headline"), and multilingual responses.
    """
    raw_q = (query or "").strip()
    norm_q = raw_q
    if raw_q and any(ord(c) > 127 for c in raw_q) and normalize_fn:
        try:
            norm_q = normalize_fn(raw_q) or raw_q
        except Exception:
            norm_q = raw_q

    low = norm_q.lower().strip()
    ctx = _NEWS_SESSIONS.get(session_id) or {
        "search_query": "",
        "topic_label": "top",
        "geo": "IN",
        "fallbacks": [],
        "max_age": 7,
        "articles": [],
        "seen_urls": set(),
        "seen_titles": set(),
    }

    # 1. Follow-up: Explain / read a specific headline ("tell me more about the first headline", "read the second headline")
    m_ord = re.search(r'\b(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|headline\s*\d+|number\s*\d+)\b', low)
    if ctx["articles"] and (m_ord or any(p in low for p in ("tell me more about it", "what happened next", "more details on that", "explain that headline"))):
        target_idx = 0
        if m_ord:
            tok = m_ord.group(1)
            m_d = re.search(r'(\d+)', tok)
            if m_d:
                target_idx = max(0, int(m_d.group(1)) - 1)
            else:
                target_idx = max(0, _ORDINALS.get(tok, 1) - 1)
        if target_idx >= len(ctx["articles"]):
            target_idx = 0
        art = ctx["articles"][target_idx]
        detail_en = (
            f"Headline {target_idx + 1}: {art['title']}, published by {art['publisher']} {art['published_human']}. "
            f"{art['description']}"
        )
        if summarize_fn:
            try:
                llm_det = summarize_fn(
                    f"Explain this verified news headline concisely in 2-3 sentences in English. "
                    f"Mention publisher ({art['publisher']}) and time ({art['published_human']}). "
                    f"Do NOT invent any facts.\nTitle: {art['title']}\nSnippet: {art['description']}"
                )
                if llm_det:
                    detail_en = llm_det.strip()
            except Exception:
                pass
        answer = translate_fn(detail_en, lang) if (lang != "en" and translate_fn) else detail_en
        return {
            "status": "success",
            "intent": "NEWS_EXPLAIN",
            "topic": ctx["topic_label"],
            "geo": ctx["geo"],
            "answer": answer,
            "headlines": ctx["articles"],
            "article": art,
        }

    # 2. Follow-up: "More cricket news" / "Give me more news"
    is_more = bool(re.search(r'\b(more|next|additional|another)\b', low)) and bool(ctx["articles"])
    if is_more and not any(w in low for w in ("switch to", "only indian", "international")):
        sq, lbl, geo, fbs, max_age = _extract_topic_and_geo(norm_q, prev_ctx=ctx)
        if not sq and ctx["search_query"]:
            sq, lbl, geo, fbs, max_age = ctx["search_query"], ctx["topic_label"], ctx["geo"], ctx["fallbacks"], ctx["max_age"]
        all_arts = fetch_articles(sq, geo=geo, fallback_urls=fbs, max_age_days=max_age, force_refresh=True)
        fresh_unseen = [
            a for a in all_arts
            if (not a.get("url") or a["url"] not in ctx["seen_urls"])
            and not _is_duplicate_article(a["title"], ctx["seen_titles"])
        ]
        if not fresh_unseen:
            msg_en = f"There are no additional {lbl} headlines right now beyond the ones I just shared."
            ans = translate_fn(msg_en, lang) if (lang != "en" and translate_fn) else msg_en
            return {"status": "success", "intent": "NEWS_MORE", "topic": lbl, "geo": geo, "answer": ans, "headlines": ctx["articles"], "has_more": False}
        batch = fresh_unseen[:5]
        for idx, a in enumerate(batch, 1):
            a["id"] = idx
            if a.get("url"):
                ctx["seen_urls"].add(a["url"])
            ctx["seen_titles"].add(_norm_title_key(a["title"]))
        ctx["articles"] = batch
        _NEWS_SESSIONS[session_id] = ctx
        ans_en = _format_voice_briefing(batch, lbl, llm_fn=summarize_fn)
        ans = translate_fn(ans_en, lang) if (lang != "en" and translate_fn) else ans_en
        disp_batch = _translate_articles_for_display(batch, lang, translate_fn)
        return {"status": "success", "intent": "NEWS_MORE", "topic": lbl, "geo": geo, "answer": ans, "headlines": disp_batch, "has_more": len(fresh_unseen) > 5}

    # 3. Standard or switched/filtered topic query
    sq, lbl, geo, fbs, max_age = _extract_topic_and_geo(norm_q, prev_ctx=ctx)
    if ("only indian" in low or "only india" in low) and ctx["search_query"] and not sq:
        sq, lbl = ctx["search_query"], ctx["topic_label"]

    all_arts = fetch_articles(sq, geo=geo, fallback_urls=fbs, max_age_days=max_age, force_refresh=True)
    batch = all_arts[:5]
    for idx, a in enumerate(batch, 1):
        a["id"] = idx
    fetched_at_iso = datetime.datetime.now(IST_TZ).isoformat()

    ctx = {
        "search_query": sq,
        "topic_label": lbl,
        "geo": geo,
        "fallbacks": fbs,
        "max_age": max_age,
        "articles": batch,
        "seen_urls": {a["url"] for a in batch if a.get("url")},
        "seen_titles": {_norm_title_key(a["title"]) for a in batch},
    }
    _NEWS_SESSIONS[session_id] = ctx

    if not batch:
        err_en = f"I couldn't retrieve live {lbl} news right now because the news feeds are unavailable or returned no recent articles."
        ans = translate_fn(err_en, lang) if (lang != "en" and translate_fn) else err_en
        return {"status": "error", "intent": "NEWS_LIVE", "topic": lbl, "geo": geo, "answer": ans, "headlines": [], "has_more": False}

    ans_en = _format_voice_briefing(batch, lbl, llm_fn=summarize_fn)
    ans = translate_fn(ans_en, lang) if (lang != "en" and translate_fn) else ans_en
    disp_batch = _translate_articles_for_display(batch, lang, translate_fn)
    return {
        "status": "success",
        "intent": "NEWS_LIVE",
        "topic": lbl,
        "geo": geo,
        "fetched_at": fetched_at_iso,
        "answer": ans,
        "headlines": disp_batch,
        "has_more": len(all_arts) > 5,
    }


def _translate_articles_for_display(articles: list, lang: str, translate_fn) -> list:
    if lang == "en" or not translate_fn or not articles:
        return articles
    try:
        titles_json = json.dumps([a["title"] for a in articles], ensure_ascii=False)
        tr_prompt = (
            f"Translate these {len(articles)} news headlines into the target language ({lang}), "
            "preserving all proper names, teams, locations, dates, and numbers verbatim. "
            "Return ONLY a JSON array of strings:\n" + titles_json
        )
        raw = translate_fn(tr_prompt, lang, raw_json=True)
        m = re.search(r'\[.*\]', raw or "", re.DOTALL)
        if m:
            arr = json.loads(m.group(0))
            if isinstance(arr, list) and len(arr) == len(articles):
                out = []
                for a, tr_t in zip(articles, arr):
                    copy_a = dict(a)
                    copy_a["title"] = str(tr_t)
                    out.append(copy_a)
                return out
    except Exception:
        pass
    return articles
