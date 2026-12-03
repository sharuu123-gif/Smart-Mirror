import os
import re
import json
import html
import datetime
import urllib.request
import urllib.parse
import urllib.error


_SEARCH_CACHE = {}
_CACHE_TTL_SEC = 600


def needs_web_search(query: str) -> bool:
    """
    Intelligent Search Decision Layer:
    Decides whether a query requires live/local/specific background web lookup
    vs. direct conversational LLM handling (greetings, basic math, general concepts).
    """
    if not query:
        return False
    q = query.strip().lower()

    # 1. Skip trivial greetings & basic math
    if re.fullmatch(r'(?:hi|hello|hey|hey jarvis|hey lisa|good morning|good afternoon|good evening|how are you|thanks|thank you)[!.? ]*', q):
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
    ]
    return any(re.search(pat, q) for pat in search_triggers)


def _http_get_json(url: str, headers: dict = None, timeout: int = 5):
    req_headers = {"User-Agent": "SmartMirror-Vox/1.0 (background-knowledge-retrieval)"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", errors="ignore"))


def _http_post_json(url: str, payload: dict, headers: dict = None, timeout: int = 6):
    req_headers = {
        "Content-Type": "application/json",
        "User-Agent": "SmartMirror-Vox/1.0"
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, data=json.dumps(payload).encode("utf-8"))
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", errors="ignore"))


def _search_google_cse(query: str, max_results: int = 4):
    api_key = os.getenv("GOOGLE_SEARCH_API_KEY", "").strip()
    cx = os.getenv("GOOGLE_SEARCH_CX", "").strip()
    if not api_key or not cx or api_key.startswith("your_"):
        return []
    url = f"https://www.googleapis.com/customsearch/v1?key={urllib.parse.quote(api_key)}&cx={urllib.parse.quote(cx)}&q={urllib.parse.quote(query)}&num={max_results}"
    data = _http_get_json(url, timeout=5)
    out = []
    for item in (data.get("items") or [])[:max_results]:
        out.append({
            "title": item.get("title", ""),
            "snippet": item.get("snippet", ""),
            "url": item.get("link", ""),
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
        out.append({"title": "Tavily Summary", "snippet": data["answer"], "url": "", "provider": "Tavily"})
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
        out.append({
            "title": item.get("title", ""),
            "snippet": item.get("description", ""),
            "url": item.get("url", ""),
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
    """Search Wikipedia and fetch summary + infobox facts + search snippet of the top matching articles."""
    clean_q = re.sub(r'^(?:tell me about|who is the current|who is the|who is|what is the|what is|what are the|information about|details about|where is)\s+', '', query.strip(), flags=re.IGNORECASE).strip(' ?.')
    if not clean_q:
        return []
    search_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(clean_q)}&utf8=&format=json&srlimit=3"
    data = _http_get_json(search_url, timeout=5)
    hits = data.get("query", {}).get("search") or []
    out = []
    for idx, h in enumerate(hits[:3]):
        title = h.get("title", "")
        if not title:
            continue
        raw_snip = html.unescape(re.sub(r'<[^>]+>', '', h.get("snippet", ""))).strip()
        infobox = _fetch_wiki_infobox_facts(title) if idx == 0 else ""
        try:
            sum_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(title.replace(' ', '_'))}"
            s_data = _http_get_json(sum_url, timeout=4)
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
                out.append({
                    "title": s_data.get("title", title),
                    "snippet": combined[:750],
                    "url": s_data.get("content_urls", {}).get("desktop", {}).get("page", ""),
                    "provider": "Wikipedia"
                })
        except Exception:
            if infobox or raw_snip:
                out.append({"title": title, "snippet": f"{infobox} | {raw_snip}".strip(" |"), "url": "", "provider": "Wikipedia"})
    return out


def _search_nominatim_place(query: str):
    """Fetch verified geographic/village/town/district/PIN details from OpenStreetMap Nominatim."""
    place = re.sub(r'^(?:tell me about|information about|details about|where is|history of|about)\s+', '', query.strip(), flags=re.IGNORECASE)
    place = re.sub(r'\b(?:village|town|city|taluk|district)\b', '', place, flags=re.IGNORECASE).strip(' ?.,')
    if not place or len(place) < 2:
        return []
    url = f"https://nominatim.openstreetmap.org/search?format=json&addressdetails=1&limit=2&q={urllib.parse.quote(place)}"
    items = _http_get_json(url, timeout=5)
    out = []
    for it in (items or [])[:1]:
        addr = it.get("address") or {}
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
    return out


def _search_duckduckgo_lite(query: str, max_results: int = 4):
    """Fallback public web snippet lookup via DuckDuckGo HTML endpoint."""
    url = "https://html.duckduckgo.com/html/"
    data = urllib.parse.urlencode({"q": query}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Content-Type": "application/x-www-form-urlencoded"
        }
    )
    with urllib.request.urlopen(req, timeout=6) as res:
        page = res.read().decode("utf-8", errors="ignore")

    titles = re.findall(r'class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>', page, re.DOTALL)
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', page, re.DOTALL)
    out = []
    for i, (href, raw_t) in enumerate(titles[:max_results]):
        t = html.unescape(re.sub(r'<[^>]+>', '', raw_t)).strip()
        s = html.unescape(re.sub(r'<[^>]+>', '', snippets[i])).strip() if i < len(snippets) else ""
        if t or s:
            out.append({"title": t, "snippet": s, "url": href, "provider": "Web Search"})
    return out


def _search_google_news_rss(query: str, max_results: int = 4):
    """Fallback public Google News RSS search for current officeholders, news, and recent events."""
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


def search_web_background(query: str) -> dict:
    """
    Silently searches online in the background using configured official APIs
    (Google CSE / Tavily / Brave) or open knowledge providers (Wikipedia, OpenStreetMap, Web Search).
    Handles offline/network failures gracefully without ever raising exceptions.
    """
    now_ts = datetime.datetime.now().timestamp()
    cache_key = query.strip().lower()
    if cache_key in _SEARCH_CACHE and (now_ts - _SEARCH_CACHE[cache_key]["ts"] < _CACHE_TTL_SEC):
        return _SEARCH_CACHE[cache_key]["result"]

    results = []
    network_error = False

    # 1. Configured Official Search APIs (Google CSE -> Tavily -> Brave)
    for provider_fn in (_search_google_cse, _search_tavily, _search_brave):
        try:
            res = provider_fn(query)
            if res:
                results.extend(res)
                break
        except (urllib.error.URLError, TimeoutError, OSError) as net_e:
            network_error = True
            print("Search provider network notice:", net_e)
        except Exception as e:
            print("Search provider notice:", e)

    # 2. Zero-Key Open Knowledge Providers (Wikipedia + OpenStreetMap for locations + Web snippets)
    if not results:
        is_place = bool(re.search(r'\b(?:village|town|taluk|district|pin\s*code|where is|tell me about)\b', cache_key))
        if is_place:
            try:
                results.extend(_search_nominatim_place(query))
            except (urllib.error.URLError, TimeoutError, OSError):
                network_error = True
            except Exception:
                pass

        try:
            results.extend(_search_wikipedia(query))
        except (urllib.error.URLError, TimeoutError, OSError):
            network_error = True
        except Exception:
            pass

        # If institution/principal/CEO/officeholder/latest developments or Wikipedia returned nothing, fetch web + news snippets
        is_person_or_latest = bool(re.search(
            r'\b(?:who is|who\'s|chief minister|prime minister|president|governor|minister|cm|pm|mla|mp|principal|hod|chairman|ceo|founder|director|latest|recent|current|today|price|2025|2026|developments|college|company)\b',
            cache_key
        ))
        if not results or is_person_or_latest:
            ddg = []
            try:
                ddg = _search_duckduckgo_lite(query, max_results=4)
                # Prioritize official .edu / .ac.in / .gov.in / official org pages
                ddg.sort(key=lambda r: 0 if any(ext in (r.get("url") or "").lower() for ext in [".ac.in", ".edu", ".gov", "official"]) else 1)
                results.extend(ddg)
            except (urllib.error.URLError, TimeoutError, OSError):
                network_error = True
            except Exception:
                pass
            if not ddg:
                try:
                    results.extend(_search_google_news_rss(query, max_results=3))
                except Exception:
                    pass

    today_str = datetime.datetime.now().strftime("%B %d, %Y")
    if not results:
        out = {
            "online": not network_error,
            "found": False,
            "context": "",
            "source_title": None,
            "source_url": None,
            "verified_date": today_str
        }
    else:
        lines = []
        for idx, r in enumerate(results[:5], 1):
            lines.append(f"[{idx}] ({r['provider']}) {r['title']}: {r['snippet']}")
        top = results[0]
        out = {
            "online": True,
            "found": True,
            "context": f"BACKGROUND VERIFIED SEARCH RESULTS (Verified {today_str}):\n" + "\n".join(lines),
            "source_title": top.get("provider") or top.get("title"),
            "source_url": top.get("url") or "",
            "verified_date": today_str
        }

    _SEARCH_CACHE[cache_key] = {"ts": now_ts, "result": out}
    return out
