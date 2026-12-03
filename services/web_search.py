import os
import re
import json
import html
import datetime
import urllib.request
import urllib.parse
import urllib.error
import requests
from requests.adapters import HTTPAdapter
from concurrent.futures import ThreadPoolExecutor

_SEARCH_POOL = ThreadPoolExecutor(max_workers=6)


_SEARCH_CACHE = {}
_NORMALIZE_CACHE = {}
_CACHE_TTL_SEC = 600
_SEARCH_SESSION = requests.Session()
_SEARCH_SESSION.mount("https://", HTTPAdapter(pool_connections=10, pool_maxsize=20))
_SEARCH_SESSION.mount("http://", HTTPAdapter(pool_connections=10, pool_maxsize=20))


def normalize_query_to_english(query: str) -> str:
    """
    Convert a non-English (Kannada/Hindi/Telugu/Tamil/Malayalam) factual question
    into a clean English representation for unified factual retrieval.
    Returns original query immediately for English/ASCII text.
    """
    if not query or not re.search(r'[\u0900-\u0DFF]', query):
        return query
    ck = query.strip()
    if ck in _NORMALIZE_CACHE:
        return _NORMALIZE_CACHE[ck]

    # 1. Fast Google Translate endpoint (< 300ms, preserves proper nouns & Indic grammar)
    try:
        r_gt = _SEARCH_SESSION.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": ck},
            timeout=3.0,
        )
        if r_gt.status_code == 200:
            j_gt = r_gt.json()
            eng_gt = "".join(seg[0] for seg in (j_gt[0] or []) if seg and seg[0]).strip()
            if eng_gt and not re.search(r'[\u0900-\u0DFF]', eng_gt):
                _NORMALIZE_CACHE[ck] = eng_gt
                return eng_gt
    except Exception as e:
        print("[WebSearch] GT normalization notice:", e)

    # 2. Fallback: Groq gpt-oss-20b
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if groq_key and not groq_key.startswith("gsk_your_"):
        try:
            r = _SEARCH_SESSION.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                json={
                    "model": "openai/gpt-oss-20b",
                    "messages": [
                        {
                            "role": "system",
                            "content": "Translate the user's question into clear, concise English while preserving all proper names, places, dates, and numbers accurately. Return ONLY the English question, nothing else."
                        },
                        {"role": "user", "content": ck},
                    ],
                    "max_tokens": 120,
                    "temperature": 0.0,
                },
                timeout=4.0,
            )
            if r.status_code == 200:
                eng = (((r.json().get("choices") or [{}])[0]).get("message") or {}).get("content", "").strip()
                if eng and not re.search(r'[\u0900-\u0DFF]', eng):
                    _NORMALIZE_CACHE[ck] = eng
                    return eng
        except Exception as e:
            print("[WebSearch] Groq normalization notice:", e)
    return query


def extract_entity_candidate(query: str) -> str:
    """Extract a clean named entity/subject from a user query for multi-turn tracking."""
    if not query:
        return ""
    q = query.strip()
    pronouns = (r'\bits\b', r'\btheir\b', r'\bit\b', r'\bthere\b', r'\bthis college\b', r'\bthat college\b', r'\bthis institution\b', r'\bthat company\b', r'\bthis village\b', r'\bthat person\b')
    if any(re.search(p, q.lower()) for p in pronouns):
        return ""
    subj = re.sub(
        r'^(?:tell me about|who is the current|who is the|who is|what is the current|what is the|what is|where is|information about|details about)\s+',
        '',
        q,
        flags=re.IGNORECASE
    ).strip(' ?.')
    subj = re.sub(r'^(?:principal|hod|head of department|ceo|chairman|director|chief minister|prime minister)\s+of\s+', '', subj, flags=re.IGNORECASE).strip(' ?.')
    return subj if len(subj) > 2 else ""


def resolve_followup_query(query: str, history: list = None, active_entity: str = None) -> str:
    """Resolve pronouns like 'it', 'its', 'their', 'there', 'this college' using active_entity or recent history."""
    if not query:
        return query
    q_low = query.strip().lower()
    pronouns = (r'\bits\b', r'\btheir\b', r'\bit\b', r'\bthere\b', r'\bthis college\b', r'\bthat college\b', r'\bthis institution\b', r'\bthat company\b', r'\bthis village\b', r'\bthat person\b')
    if not any(re.search(p, q_low) for p in pronouns):
        return query
    if active_entity and len(active_entity.strip()) > 2:
        return re.sub(
            r'\b(?:its|their|it|there|this college|that college|this institution|that company|this village|that person)\b',
            active_entity.strip(),
            query,
            flags=re.IGNORECASE
        )
    if not history:
        return query
    for item in reversed(history[-8:]):
        if item.get("role") == "user":
            prev = (item.get("text") or item.get("content") or "").strip()
            subj = extract_entity_candidate(prev)
            if subj:
                return re.sub(
                    r'\b(?:its|their|it|there|this college|that college|this institution|that company|this village|that person)\b',
                    subj,
                    query,
                    flags=re.IGNORECASE
                )
    return query


def needs_web_search(query: str) -> bool:
    """
    Intelligent Search Decision Layer:
    Decides whether a query requires live/local/specific background web lookup
    vs. direct conversational LLM handling (greetings, basic math, general concepts).
    Works uniformly across English and Indic languages.
    """
    if not query:
        return False
    norm_q = normalize_query_to_english(query)
    q = norm_q.strip().lower()

    # 1. Skip trivial greetings & basic math
    if re.fullmatch(r'(?:hi|hello|hey|hey jarvis|hey lisa|good morning|good afternoon|good evening|how are you|thanks|thank you|namaste|namaskara|namaskaram)[!.? ]*', q):
        return False
    if re.fullmatch(r'(?:what is|calculate|compute)?\s*[\d\.\s\+\-\*/\^()%]+(?:plus|minus|times|divided by|multiplied by)?[\d\.\s\+\-\*/\^()%]*\??', q):
        return False

    # 2. Trigger search for current office holders, factual who/what/when questions, institutions, villages, locations, latest info
    search_triggers = [
        r'\b(?:principal|hod|head of department|chairman|chancellor|vice chancellor|dean|director|ceo|founder|chief minister|prime minister|president|governor|minister|mla|mp|cm|pm)\b',
        r'\b(?:village|town|taluk|tehsil|district|panchayat|pin\s*code|pincode|postal code|locality|hamlet)\b',
        r'\b(?:tell me about|information about|details about|where is|history of|population of|who is|who\'s)\b',
        r'\b(?:latest|recent|current|today|2025|2026|developments|news|update|search|google|look up|internet|online)\b',
        r'\b(?:college|university|school|institute|hospital|company|organization)\b',
        r'(?:ಮುಖ್ಯಮಂತ್ರಿ|ಪ್ರಧಾನಮಂತ್ರಿ|ಪ್ರಸ್ತುತ|ಯಾರು|मुख्यमंत्री|प्रधानमंत्री|वर्तमान|कौन|ముఖ్యమంత్రి|ప్రధానమంత్రి|ప్రస్తుత|ఎవరు|முதலமைச்சர்|யார்|മുഖ്യമന്ത്രി|ആര്)',
    ]
    return any(re.search(pat, q) for pat in search_triggers)


def _http_get_json(url: str, headers: dict = None, timeout: int = 5):
    req_headers = {"User-Agent": "SmartMirror-Vox/1.0 (verified-knowledge-retrieval)"}
    if headers:
        req_headers.update(headers)
    try:
        r = _SEARCH_SESSION.get(url, headers=req_headers, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as rexc:
        raise urllib.error.URLError(str(rexc))


def _http_post_json(url: str, payload: dict, headers: dict = None, timeout: int = 6):
    req_headers = {
        "Content-Type": "application/json",
        "User-Agent": "SmartMirror-Vox/1.0"
    }
    if headers:
        req_headers.update(headers)
    try:
        r = _SEARCH_SESSION.post(url, headers=req_headers, json=payload, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as rexc:
        raise urllib.error.URLError(str(rexc))


def _fetch_page_text(url: str, max_chars: int = 1200) -> str:
    """Fetch underlying official/verified page text rather than relying solely on a short snippet."""
    if not url or not url.startswith(("http://", "https://")):
        return ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=4) as res:
            raw = res.read(160000).decode("utf-8", errors="ignore")
        cleaned = re.sub(r'<script[\s\S]*?</script>|<style[\s\S]*?</style>|<nav[\s\S]*?</nav>|<footer[\s\S]*?</footer>', ' ', raw, flags=re.IGNORECASE)
        cleaned = re.sub(r'<[^>]+>', ' ', cleaned)
        cleaned = re.sub(r'\s+', ' ', html.unescape(cleaned)).strip()
        return cleaned[:max_chars]
    except Exception:
        return ""


def _search_google_cse(query: str, max_results: int = 4):
    api_key = os.getenv("GOOGLE_SEARCH_API_KEY", "").strip()
    cx = os.getenv("GOOGLE_SEARCH_CX", "").strip()
    if not api_key or not cx or api_key.startswith("your_"):
        return []
    url = f"https://www.googleapis.com/customsearch/v1?key={urllib.parse.quote(api_key)}&cx={urllib.parse.quote(cx)}&q={urllib.parse.quote(query)}&num={max_results}"
    data = _http_get_json(url, timeout=5)
    out = []
    for item in (data.get("items") or [])[:max_results]:
        link = item.get("link", "")
        snip = item.get("snippet", "")
        if any(ext in link.lower() for ext in [".ac.in", ".edu", ".gov", "official"]):
            page_txt = _fetch_page_text(link, max_chars=700)
            if page_txt:
                snip = f"{snip} | Page Extract: {page_txt}"
        out.append({
            "title": item.get("title", ""),
            "snippet": snip,
            "url": link,
            "provider": "Google Search"
        })
    return out


def _search_tavily(query: str, max_results: int = 4):
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key or api_key.startswith("tvly_your_"):
        return []
    data = _http_post_json(
        "https://api.tavily.com/search",
        {"api_key": api_key, "query": query, "max_results": max_results, "include_answer": True},
        timeout=6
    )
    out = []
    if data.get("answer"):
        out.append({"title": "Tavily Verified Summary", "snippet": data["answer"], "url": "", "provider": "Tavily"})
    for item in (data.get("results") or [])[:max_results]:
        out.append({
            "title": item.get("title", ""),
            "snippet": item.get("content", ""),
            "url": item.get("url", ""),
            "provider": "Tavily"
        })
    return out


def _search_brave(query: str, max_results: int = 4):
    api_key = os.getenv("BRAVE_SEARCH_API_KEY", "").strip()
    if not api_key or api_key.startswith("your_"):
        return []
    url = f"https://api.search.brave.com/res/v1/web/search?q={urllib.parse.quote(query)}&count={max_results}"
    data = _http_get_json(url, headers={"X-Subscription-Token": api_key, "Accept": "application/json"}, timeout=5)
    out = []
    for item in (data.get("web", {}).get("results") or [])[:max_results]:
        link = item.get("url", "")
        snip = item.get("description", "")
        if any(ext in link.lower() for ext in [".ac.in", ".edu", ".gov", "official"]):
            page_txt = _fetch_page_text(link, max_chars=700)
            if page_txt:
                snip = f"{snip} | Page Extract: {page_txt}"
        out.append({
            "title": item.get("title", ""),
            "snippet": snip,
            "url": link,
            "provider": "Brave Search"
        })
    return out


def _fetch_wiki_infobox_facts(title: str) -> str:
    """Extract current officeholder / population / PIN / location facts from Wikipedia section 0 infobox."""
    try:
        url = f"https://en.wikipedia.org/w/api.php?action=query&titles={urllib.parse.quote(title)}&prop=revisions&rvprop=content&rvsection=0&format=json"
        data = _http_get_json(url, timeout=4)
        pages = data.get("query", {}).get("pages") or {}
        page = next(iter(pages.values()), {})
        wikitext = ((page.get("revisions") or [{}])[0]).get("*", "")
        if not wikitext:
            return ""
        keys = (
            "incumbent", "incumbent_since", "leader_name", "chief_minister", "prime_minister",
            "president", "governor", "principal", "director", "ceo", "chairman", "chancellor",
            "vice-chancellor", "subdivision_name1", "subdivision_name2", "population_total",
            "postal_code", "location", "established"
        )
        facts = []
        for line in wikitext.splitlines():
            s = line.strip()
            if not s.startswith("|") or "=" not in s:
                continue
            k, v = s[1:].split("=", 1)
            k_clean = k.strip().lower()
            if k_clean in keys:
                v_clean = re.sub(r'\{\{[^}]*\}\}', '', v)
                v_clean = re.sub(r'\[\[([^|\]]+\|)?([^\]]+)\]\]', r'\2', v_clean)
                v_clean = re.sub(r'<[^>]+>', '', v_clean)
                v_clean = re.sub(r'\s+', ' ', v_clean).strip(" []|,'\"")
                if v_clean and len(v_clean) > 1:
                    facts.append(f"{k_clean}: {v_clean[:100]}")
        return "; ".join(facts[:8])
    except Exception:
        return ""


def _search_wikipedia(query: str):
    """Search Wikipedia and fetch summary + infobox facts + search snippet in parallel."""
    clean_q = re.sub(r'^(?:tell me about|who is the current|who is the|who is|what is the|what is|what are the|information about|details about|where is)\s+', '', query.strip(), flags=re.IGNORECASE).strip(' ?.')
    if not clean_q:
        return []
    search_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(clean_q)}&utf8=&format=json&srlimit=2"
    data = _http_get_json(search_url, timeout=4)
    hits = data.get("query", {}).get("search") or []
    if not hits:
        return []

    def _hydrate(idx_h):
        idx, h = idx_h
        title = h.get("title", "")
        if not title:
            return None
        raw_snip = html.unescape(re.sub(r'<[^>]+>', '', h.get("snippet", ""))).strip()
        infobox = ""
        if idx == 0:
            infobox_fut = _SEARCH_POOL.submit(_fetch_wiki_infobox_facts, title)
        try:
            sum_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(title.replace(' ', '_'))}"
            s_data = _http_get_json(sum_url, timeout=4)
            if idx == 0:
                infobox = infobox_fut.result(timeout=4)
            extract = (s_data.get("extract") or "").strip()
            parts = []
            if infobox:
                parts.append(f"Infobox [{infobox}]")
            if extract:
                parts.append(extract[:450])
            if raw_snip and raw_snip[:35].lower() not in (extract or "").lower():
                parts.append(raw_snip)
            combined = " | ".join(parts)
            if combined:
                return {
                    "title": s_data.get("title", title),
                    "snippet": combined[:750],
                    "url": s_data.get("content_urls", {}).get("desktop", {}).get("page", ""),
                    "provider": "Wikipedia"
                }
        except Exception:
            if idx == 0:
                try:
                    infobox = infobox_fut.result(timeout=2)
                except Exception:
                    pass
            if infobox or raw_snip:
                return {"title": title, "snippet": f"{infobox} | {raw_snip}".strip(" |"), "url": "", "provider": "Wikipedia"}
        return None

    futs = [_SEARCH_POOL.submit(_hydrate, (i, h)) for i, h in enumerate(hits[:2])]
    out = []
    for f in futs:
        try:
            item = f.result(timeout=5)
            if item:
                out.append(item)
        except Exception:
            pass
    return out


def _search_ddg_instant(query: str):
    """Fetch structured entity abstract and official URL from DuckDuckGo Instant Answer API."""
    clean_q = re.sub(r'^(?:tell me about|who is the current|who is the|who is|what is the|what is)\s+', '', query.strip(), flags=re.IGNORECASE).strip(' ?.')
    if not clean_q:
        return []
    url = f"https://api.duckduckgo.com/?q={urllib.parse.quote(clean_q)}&format=json&no_html=1&skip_disambig=1"
    data = _http_get_json(url, timeout=4)
    out = []
    abstract = (data.get("AbstractText") or "").strip()
    if abstract:
        out.append({
            "title": data.get("Heading") or clean_q,
            "snippet": abstract[:500],
            "url": data.get("AbstractURL") or "",
            "provider": data.get("AbstractSource") or "DuckDuckGo Knowledge"
        })
    return out


def _search_nominatim_place(query: str):
    """Fetch verified geographic/village/town/district/PIN details and detect multi-state ambiguity."""
    place = re.sub(r'^(?:tell me about|information about|details about|where is|history of|about)\s+', '', query.strip(), flags=re.IGNORECASE)
    place = re.sub(r'\b(?:village|town|city|taluk|district)\b', '', place, flags=re.IGNORECASE).strip(' ?.,')
    if not place or len(place) < 2:
        return [], False
    url = f"https://nominatim.openstreetmap.org/search?format=json&addressdetails=1&limit=4&q={urllib.parse.quote(place)}"
    items = _http_get_json(url, timeout=5)
    out = []
    seen_regions = set()
    for it in (items or [])[:3]:
        addr = it.get("address") or {}
        region = f"{addr.get('state_district') or addr.get('county') or ''}, {addr.get('state') or ''}, {addr.get('country') or ''}".strip(" ,")
        if region:
            seen_regions.add(region)
        parts = []
        for k in ["village", "town", "city", "suburb", "county", "state_district", "state", "country", "postcode"]:
            if addr.get(k):
                label = "PIN Code" if k == "postcode" else k.replace("_", " ").title()
                parts.append(f"{label}: {addr[k]}")
        if parts:
            out.append({
                "title": it.get("display_name", place),
                "snippet": " | ".join(parts) + f" | Coordinates: ({it.get('lat')}, {it.get('lon')})",
                "url": "",
                "provider": "OpenStreetMap"
            })
    ambiguous = len(seen_regions) > 1 and not any(st in query.lower() for st in [r.split(",")[-2].strip().lower() for r in seen_regions if "," in r])
    return out[:2], ambiguous


def _search_google_news_rss(query: str, max_results: int = 4):
    """Public Google News RSS search for current officeholders, news, and latest developments."""
    import xml.etree.ElementTree as ET
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-IN&gl=IN&ceid=IN:en"
    req = urllib.request.Request(url, headers={"User-Agent": "SmartMirror-Vox/1.0"})
    with urllib.request.urlopen(req, timeout=5) as res:
        xml_bytes = res.read()
    root = ET.fromstring(xml_bytes)
    out = []
    for item in root.findall("./channel/item")[:max_results]:
        title = (item.findtext("title") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        if title:
            out.append({"title": title, "snippet": f"Published: {pub}" if pub else title, "url": "", "provider": "Google News"})
    return out


def _is_relevant_result(query: str, results: list) -> bool:
    """Validate that retrieved results actually relate to the query entity/topic rather than unrelated noise."""
    if not results:
        return False
    q_words = [w for w in re.findall(r'[a-zA-Z0-9]+', query.lower()) if len(w) >= 3 and w not in {
        'who', 'what', 'where', 'when', 'tell', 'about', 'the', 'current', 'today', 'latest',
        'village', 'college', 'principal', 'hod', 'ceo', 'company', 'information', 'details', 'india'
    }]
    if not q_words:
        return True
    blob = " ".join((r.get("title", "") + " " + r.get("snippet", "")).lower() for r in results)
    matched = sum(1 for w in q_words if w in blob)
    return matched >= 1


def search_web_background(query: str, history: list = None, active_entity: str = None) -> dict:
    """
    Silently searches online in the background using configured official APIs
    (Google CSE / Tavily / Brave) or open knowledge providers (Wikipedia + Infobox,
    DuckDuckGo Instant Answer, OpenStreetMap Nominatim, Google News RSS).
    """
    resolved_query = resolve_followup_query(query, history=history, active_entity=active_entity)
    resolved_query = normalize_query_to_english(resolved_query)
    now_ts = datetime.datetime.now().timestamp()
    cache_key = resolved_query.strip().lower()
    if cache_key in _SEARCH_CACHE and (now_ts - _SEARCH_CACHE[cache_key]["ts"] < _CACHE_TTL_SEC):
        return _SEARCH_CACHE[cache_key]["result"]

    results = []
    network_error = False
    any_provider_reached = False
    ambiguous_location = False

    # 1. Configured Official Search APIs (Google CSE -> Tavily -> Brave)
    for provider_fn in (_search_google_cse, _search_tavily, _search_brave):
        try:
            res = provider_fn(resolved_query)
            if res:
                any_provider_reached = True
                results.extend(res)
                break
        except (urllib.error.URLError, TimeoutError, OSError) as net_e:
            network_error = True
            print("Search provider network notice:", net_e)
        except Exception as e:
            print("Search provider notice:", e)

    # 2. Zero-Key Open Knowledge Providers — run concurrently for sub-second lookup
    if not results:
        is_place = bool(re.search(r'\b(?:village|town|taluk|district|pin\s*code|where is|tell me about)\b', cache_key))
        is_news_or_officeholder = bool(re.search(
            r'\b(?:latest|recent|today|2025|2026|developments|news|chief minister|prime minister|president|governor|ceo|current)\b',
            cache_key
        ))

        fut_map = {}
        if is_place:
            fut_map["place"] = _SEARCH_POOL.submit(_search_nominatim_place, resolved_query)
        fut_map["ddg"] = _SEARCH_POOL.submit(_search_ddg_instant, resolved_query)
        fut_map["wiki"] = _SEARCH_POOL.submit(_search_wikipedia, resolved_query)
        if is_news_or_officeholder:
            fut_map["gnews"] = _SEARCH_POOL.submit(_search_google_news_rss, resolved_query, 4)

        for key_name, fut in fut_map.items():
            try:
                val = fut.result(timeout=5.5)
                any_provider_reached = True
                if key_name == "place":
                    place_res, ambiguous_location = val
                    results.extend(place_res)
                else:
                    results.extend(val)
            except (urllib.error.URLError, TimeoutError, OSError):
                network_error = True
            except Exception:
                pass

    # Filter out irrelevant hits
    if results and not _is_relevant_result(resolved_query, results):
        results = []

    if results:
        def _source_priority_score(item: dict) -> int:
            url = (item.get("url") or "").lower()
            prov = (item.get("provider") or "").lower()
            if any(ext in url for ext in (".gov.in", ".gov", ".nic.in", ".ac.in", ".edu")):
                return 0
            if "official" in url or "official" in (item.get("title") or "").lower():
                return 1
            if prov in ("google search", "tavily", "brave search", "wikipedia"):
                return 2
            if "news" in prov:
                return 3
            return 4
        results.sort(key=_source_priority_score)

    today_str = datetime.datetime.now().strftime("%B %d, %Y")
    if not results:
        out = {
            "online": any_provider_reached or (not network_error),
            "found": False,
            "ambiguous": False,
            "search_query": resolved_query,
            "sources": [],
            "context": "",
            "source_title": None,
            "source_url": None,
            "verified_date": today_str
        }
    else:
        lines = []
        sources = []
        for idx, r in enumerate(results[:5], 1):
            lines.append(f"[{idx}] ({r['provider']}) {r['title']}: {r['snippet']}")
            sources.append({"provider": r["provider"], "title": r["title"], "url": r.get("url") or ""})
        top = results[0]
        ambig_note = "\nAMBIGUITY NOTICE: Multiple places share this name in different districts/states. Ask the user to clarify which district/state they mean." if ambiguous_location else ""
        out = {
            "online": True,
            "found": True,
            "ambiguous": ambiguous_location,
            "search_query": resolved_query,
            "sources": sources,
            "context": f"BACKGROUND VERIFIED SEARCH RESULTS (Verified {today_str}):\n" + "\n".join(lines) + ambig_note,
            "source_title": top.get("provider") or top.get("title"),
            "source_url": top.get("url") or "",
            "verified_date": today_str
        }

    _SEARCH_CACHE[cache_key] = {"ts": now_ts, "result": out}
    return out
