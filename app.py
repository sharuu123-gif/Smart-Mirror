import sys
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass
import os
import re
import json
import time
import datetime
import base64
import warnings
import urllib.request
import urllib.parse
from flask import Flask, request, jsonify, send_from_directory, Response
from flask_cors import CORS
import requests
import numpy as np
try:
    import cv2
except Exception as cv_e:
    cv2 = None
    print('cv2 import notice:', cv_e)

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.backends import default_backend
    from cryptography.utils import CryptographyDeprecationWarning
    warnings.filterwarnings("ignore", category=CryptographyDeprecationWarning)
    HAS_CRYPTO = True
except Exception:
    HAS_CRYPTO = False

app = Flask(__name__, static_folder='.', static_url_path='')
CORS(app)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MUSIC_DIR = os.path.join(BASE_DIR, 'music')
try:
    os.makedirs(MUSIC_DIR, exist_ok=True)
except Exception:
    MUSIC_DIR = '/tmp/music'
    os.makedirs(MUSIC_DIR, exist_ok=True)

try:
    import dotenv
    dotenv.load_dotenv(os.path.join(BASE_DIR, '.env'))
except Exception:
    pass

try:
    from services.market_data import fetch_live_gold_rates, fetch_live_market_indices, get_gold_briefing_text
except Exception as _e_mkt:
    print("[MarketData] Import notice:", _e_mkt)

try:
    from services.web_search import needs_web_search, search_web_background, extract_entity_candidate, normalize_query_to_english
except Exception as _e_ws:
    print("[WebSearch] Import notice:", _e_ws)
    def needs_web_search(query): return False
    def search_web_background(query, history=None, active_entity=None): return {"online": True, "found": False, "context": "", "source_title": None, "source_url": None, "verified_date": ""}
    def extract_entity_candidate(query): return ""
    def normalize_query_to_english(query): return query

try:
    from services.weather_history import (
        fetch_and_store_historical_weather,
        fetch_forecast_weather,
        get_weather_grounding_for_query,
        fetch_current_and_forecast_weather,
        get_preferred_location,
        save_preferred_location,
        clear_preferred_location,
        geocode_city_name,
        reverse_geocode_coords,
    )
except Exception as _e_wh:
    print("[WeatherHistory] Import notice:", _e_wh)
    def fetch_and_store_historical_weather(*a, **kw): return {"records": []}
    def fetch_forecast_weather(*a, **kw): return {"records": []}
    def get_weather_grounding_for_query(*a, **kw): return ""
    def fetch_current_and_forecast_weather(*a, **kw): return {}
    def get_preferred_location(): return None
    def save_preferred_location(*a, **kw): return {}
    def clear_preferred_location(): pass
    def geocode_city_name(*a, **kw): return None
    def reverse_geocode_coords(*a, **kw): return {"city": "Local Area", "display": "Local Area"}

try:
    from services.reminders import (
        handle_reminder_nl_command,
        list_reminders,
        create_reminder,
        complete_reminder,
        delete_reminder,
        reschedule_reminder,
        cancel_reminders_for_date,
        pop_undelivered_notifications,
        start_reminder_scheduler,
    )
except Exception as _e_rem:
    print("[Reminders] Import notice:", _e_rem)
    def handle_reminder_nl_command(*a, **kw): return None
    def list_reminders(*a, **kw): return []
    def create_reminder(*a, **kw): return {}
    def complete_reminder(*a, **kw): return None
    def delete_reminder(*a, **kw): return None
    def reschedule_reminder(*a, **kw): return None
    def cancel_reminders_for_date(*a, **kw): return 0
    def pop_undelivered_notifications(): return []
    def start_reminder_scheduler(): return None

import threading
from concurrent.futures import ThreadPoolExecutor
from requests.adapters import HTTPAdapter
_STATE_LOCK = threading.RLock()
_CHAT_POOL = ThreadPoolExecutor(max_workers=6)
_CHAT_RESPONSE_CACHE = {}
_CHAT_CACHE_TTL_SEC = 45
_HTTP_SESSION = requests.Session()
_HTTP_SESSION.mount("https://", HTTPAdapter(pool_connections=10, pool_maxsize=20))
_HTTP_SESSION.mount("http://", HTTPAdapter(pool_connections=10, pool_maxsize=20))

GROQ_KEY = os.environ.get("GROQ_API_KEY", "")
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
OPENAI_KEY = os.environ.get("OPENAI_API_KEY", "")
# ============================================================
# Local AI Vision Engines (YOLOv8 + MobileNet V3)
# ============================================================
GLOBAL_YOLO_MODEL = None
GLOBAL_MOBILENET_MODEL = None
GLOBAL_MOBILENET_CATEGORIES = []
GLOBAL_MOBILENET_PREPROCESS = None

try:
    from ultralytics import YOLO
    _yolo_path = os.path.join(BASE_DIR, 'yolov8n.pt') if os.path.exists(os.path.join(BASE_DIR, 'yolov8n.pt')) else 'yolov8n.pt'
    GLOBAL_YOLO_MODEL = YOLO(_yolo_path)
    print("✅ YOLOv8 AI object recognition model loaded ready for instant camera identification!")
except Exception as yolo_err:
    print("YOLO initialization notice:", yolo_err)

try:
    import torchvision.models as tv_models
    import torch
    from PIL import Image
    _mb_weights = tv_models.MobileNet_V3_Small_Weights.DEFAULT
    GLOBAL_MOBILENET_MODEL = tv_models.mobilenet_v3_small(weights=_mb_weights).eval()
    GLOBAL_MOBILENET_CATEGORIES = _mb_weights.meta['categories']
    GLOBAL_MOBILENET_PREPROCESS = _mb_weights.transforms()
    print("✅ MobileNet V3 ImageNet fine-grained classifier loaded ready!")
except Exception as mb_err:
    print("MobileNet initialization notice:", mb_err)

OBJECT_LABEL_MAP = {
    'cell phone': 'smartphone',
    'cellular telephone': 'smartphone',
    'handheld computer': 'smartphone',
    'bottle': 'water bottle',
    'water bottle': 'water bottle',
    'wine glass': 'drinking glass',
    'cup': 'coffee mug or cup',
    'coffee mug': 'coffee mug',
    'fork': 'fork',
    'knife': 'knife',
    'spoon': 'spoon',
    'bowl': 'bowl',
    'banana': 'fresh banana',
    'apple': 'fresh apple',
    'sandwich': 'sandwich',
    'orange': 'fresh orange',
    'remote': 'remote control',
    'remote control': 'remote control',
    'keyboard': 'keyboard',
    'mouse': 'computer mouse',
    'laptop': 'laptop computer',
    'book': 'book',
    'notebook': 'notebook',
    'clock': 'clock or watch',
    'digital clock': 'digital clock or screen',
    'analog clock': 'clock',
    'wall clock': 'clock',
    'wristwatch': 'wristwatch',
    'watch': 'wristwatch',
    'vase': 'decorative vase',
    'scissors': 'pair of scissors',
    'toothbrush': 'toothbrush',
    'hair drier': 'hair dryer',
    'backpack': 'backpack',
    'handbag': 'handbag or purse',
    'purse': 'handbag or purse',
    'wallet': 'wallet',
    'umbrella': 'umbrella',
    'tie': 'necktie',
    'sunglasses': 'sunglasses',
    'sunglass': 'sunglasses',
    'spectacles': 'reading glasses',
    'ballpoint': 'pen',
    'ballpoint pen': 'pen',
    'fountain pen': 'fountain pen',
    'lighter': 'lighter',
}

MULTILINGUAL_OBJECT_TERMS = {
    'smartphone': {'en': 'smartphone', 'kn': 'ಸ್ಮಾರ್ಟ್‌ಫೋನ್', 'te': 'స్మార్ట్‌ఫోన్', 'hi': 'स्मार्टफोन', 'ta': 'ஸ்மார்ட்போன்'},
    'water bottle': {'en': 'water bottle', 'kn': 'ನೀರಿನ ಬಾಟಲಿ', 'te': 'నీళ్ల సీసా', 'hi': 'पानी की बोतल', 'ta': 'தண்ணீர் பாட்டில்'},
    'coffee mug or cup': {'en': 'coffee mug', 'kn': 'ಕಾಫಿ ಕಪ್', 'te': 'కాఫీ కప్పు', 'hi': 'कॉफ़ी कप', 'ta': 'காபி கப்'},
    'coffee mug': {'en': 'coffee mug', 'kn': 'ಕಾಫಿ ಕಪ್', 'te': 'కాఫీ కప్పు', 'hi': 'कॉफ़ी कप', 'ta': 'காபி கப்'},
    'remote control': {'en': 'remote control', 'kn': 'ರಿಮೋಟ್ ಕಂಟ್ರೋಲ್', 'te': 'రిమోట్ కంట్రోల్', 'hi': 'रिमोट कंट्रोल', 'ta': 'ரிமோட் கண்ட்ரோல்'},
    'book': {'en': 'book', 'kn': 'ಪುಸ್ತಕ', 'te': 'పుస్తకం', 'hi': 'किताब', 'ta': 'புத்தகம்'},
    'wristwatch': {'en': 'wristwatch', 'kn': 'ಕೈ ಗಡಿಯಾರ', 'te': 'చేతి గడియారం', 'hi': 'हाथ की घड़ी', 'ta': 'கைக்கடிகாரம்'},
    'reading glasses': {'en': 'reading glasses', 'kn': 'ಕನ್ನಡಕ', 'te': 'కళ్లజోడు', 'hi': 'चश्मा', 'ta': 'கண்ணாடி'},
    'sunglasses': {'en': 'sunglasses', 'kn': 'ಕೂಲ್ ಸನ್ ಗ್ಲಾಸ್', 'te': 'సన్ గ్లాసెస్', 'hi': 'धूप का चश्मा', 'ta': 'சூரிய கண்ணாடி'},
    'pen': {'en': 'pen', 'kn': 'ಪೆನ್ನು', 'te': 'పెన్ను', 'hi': 'कलम', 'ta': 'பேனா'},
    'wallet': {'en': 'wallet', 'kn': 'ವ್ಯಾಲೆಟ್', 'te': 'పర్స్ లేదా వాలెట్', 'hi': 'बटुआ', 'ta': 'பணப்பை'},
    'pair of scissors': {'en': 'scissors', 'kn': 'ಕತ್ತರಿ', 'te': 'ಕತ್ತెర', 'hi': 'कैंची', 'ta': 'கத்தரிக்கோல்'},
    'fresh apple': {'en': 'apple', 'kn': 'ಸೇಬು ಹಣ್ಣು', 'te': 'యాపిల్ పండు', 'hi': 'सेब', 'ta': 'ஆப்பிள்'},
    'fresh banana': {'en': 'banana', 'kn': 'ಬಾಳೆಹಣ್ಣು', 'te': 'అరటిపండు', 'hi': 'केला', 'ta': 'வாழைப்பழம்'},
    'computer mouse': {'en': 'computer mouse', 'kn': 'ಕಂಪ್ಯೂಟರ್ ಮೌಸ್', 'te': 'కంప్యూటర్ మౌస్', 'hi': 'माउस', 'ta': 'மவுஸ்'},
    'laptop computer': {'en': 'laptop', 'kn': 'ಲ್ಯಾಪ್ಟಾಪ್', 'te': 'ల్యాప్‌టాప్', 'hi': 'लैपटॉप', 'ta': 'லேப்டாப்'},
    'keyboard': {'en': 'keyboard', 'kn': 'ಕೀಬೋರ್ಡ್', 'te': 'కీబోర్డ్', 'hi': 'कीबोर्ड', 'ta': 'விசைப்பலகை'},
    'toothbrush': {'en': 'toothbrush', 'kn': 'ಟೂತ್ ಬ್ರಷ್', 'te': 'టూత్‌బ్రష్', 'hi': 'टूथब्रश', 'ta': 'பல் துலக்கி'}
}

def detect_held_camera_object(img):
    if img is None or img.size == 0:
        return None, []

    h, w, _ = img.shape
    detected_candidates = []

    # 1. YOLOv8 on full image
    if GLOBAL_YOLO_MODEL:
        try:
            res = GLOBAL_YOLO_MODEL(img, verbose=False)[0]
            for b in res.boxes:
                cls_name = GLOBAL_YOLO_MODEL.names[int(b.cls[0])]
                conf = float(b.conf[0])
                if cls_name != 'person' and conf > 0.2:
                    xyxy = [int(x) for x in b.xyxy[0]]
                    detected_candidates.append({
                        'label': cls_name,
                        'confidence': conf,
                        'box': xyxy,
                        'source': 'yolo_full'
                    })
        except Exception as e:
            print("YOLO full inference notice:", e)

    # 2. YOLOv8 on foreground / center crop (where object is presented)
    ch1, ch2 = int(h * 0.15), int(h * 0.95)
    cw1, cw2 = int(w * 0.15), int(w * 0.85)
    center_crop = img[ch1:ch2, cw1:cw2]
    if GLOBAL_YOLO_MODEL and center_crop.size > 0:
        try:
            res_crop = GLOBAL_YOLO_MODEL(center_crop, verbose=False)[0]
            for b in res_crop.boxes:
                cls_name = GLOBAL_YOLO_MODEL.names[int(b.cls[0])]
                conf = float(b.conf[0])
                if cls_name != 'person' and conf > 0.22:
                    xyxy = [
                        int(b.xyxy[0][0]) + cw1,
                        int(b.xyxy[0][1]) + ch1,
                        int(b.xyxy[0][2]) + cw1,
                        int(b.xyxy[0][3]) + ch1
                    ]
                    detected_candidates.append({
                        'label': cls_name,
                        'confidence': conf,
                        'box': xyxy,
                        'source': 'yolo_crop'
                    })
        except Exception as e:
            print("YOLO crop inference notice:", e)

    # Sort YOLO candidates by confidence
    detected_candidates.sort(key=lambda x: x['confidence'], reverse=True)

    # 3. MobileNet V3 Classification on primary crop or center
    mobilenet_top = []
    if GLOBAL_MOBILENET_MODEL and GLOBAL_MOBILENET_PREPROCESS:
        try:
            import torch
            from PIL import Image
            crop_for_mb = None
            if detected_candidates:
                bx = detected_candidates[0]['box']
                x1, y1 = max(0, bx[0] - 15), max(0, bx[1] - 15)
                x2, y2 = min(w, bx[2] + 15), min(h, bx[3] + 15)
                crop_for_mb = img[y1:y2, x1:x2]
            else:
                crop_for_mb = center_crop

            if crop_for_mb is not None and crop_for_mb.size > 100:
                pil_c = Image.fromarray(cv2.cvtColor(crop_for_mb, cv2.COLOR_BGR2RGB))
                tensor = GLOBAL_MOBILENET_PREPROCESS(pil_c).unsqueeze(0)
                with torch.no_grad():
                    out = GLOBAL_MOBILENET_MODEL(tensor).squeeze(0)
                    probs = torch.softmax(out, dim=0)
                    top_vals, top_inds = torch.topk(probs, 5)
                    for val, ind in zip(top_vals, top_inds):
                        c_name = GLOBAL_MOBILENET_CATEGORIES[ind]
                        c_prob = float(val)
                        mobilenet_top.append((c_name, c_prob))
        except Exception as e:
            print("MobileNet inference notice:", e)

    # 4. Resolve Best Identified Label
    chosen_label = None
    if detected_candidates:
        raw_label = detected_candidates[0]['label']
        chosen_label = OBJECT_LABEL_MAP.get(raw_label.lower(), raw_label)
    elif mobilenet_top:
        for m_cat, m_prob in mobilenet_top:
            m_lower = m_cat.lower()
            if any(k in m_lower for k in ['pen', 'glass', 'watch', 'clock', 'bottle', 'mug', 'cup', 'phone', 'cellular', 'wallet', 'purse', 'remote', 'lighter', 'scissors']):
                chosen_label = OBJECT_LABEL_MAP.get(m_lower, m_cat)
                break
        if not chosen_label and mobilenet_top[0][1] > 0.12:
            chosen_label = OBJECT_LABEL_MAP.get(mobilenet_top[0][0].lower(), mobilenet_top[0][0])

    return chosen_label, detected_candidates


# ============================================================
# Multi-Model AI Engine: Groq Ultra-Fast + Google Gemini Fallback
# ============================================================
GEMINI_MODELS = [
    'gemini-2.0-flash',
    'gemini-1.5-flash',
    'gemini-1.5-flash-8b',
    'gemini-1.5-pro'
]

def call_groq_chat(prompt: str = None, system_instruction: str = None, json_mode: bool = False, timeout: int = 8, model: str = "openai/gpt-oss-20b", messages_history: list = None, max_tokens: int = 300, temperature: float = 0.65, memory: dict = None) -> str:
    """
    Executes fast inference via Groq cloud API with persistent connection pooling,
    full conversation memory, and user profile context injection.
    """
    if not GROQ_KEY:
        return ""

    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    if memory and isinstance(memory, dict):
        compact_mem = {k: v for k, v in memory.items() if v}
        if compact_mem:
            messages.append({"role": "system", "content": f"User Profile & Preferences: {json.dumps(compact_mem, ensure_ascii=False)}"})
    if messages_history:
        for m in messages_history:
            role = "assistant" if m.get("role") in ["assistant", "model"] else "user"
            content = m.get("text") or m.get("content") or ""
            if content:
                messages.append({"role": role, "content": content})
    if prompt:
        messages.append({"role": "user", "content": prompt})

    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {GROQ_KEY}',
        'User-Agent': 'SmartMirror-Vox/1.0'
    }

    models_to_try = [model, "openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
    models_to_try = list(dict.fromkeys(models_to_try))

    for m in models_to_try:
        try:
            payload = {
                "model": m,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens
            }
            if json_mode or m == "openai/gpt-oss-120b":
                payload["response_format"] = {"type": "json_object"}

            res = _HTTP_SESSION.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=timeout
            )
            if res.status_code == 200:
                resp = res.json()
                content = resp.get('choices', [{}])[0].get('message', {}).get('content', '').strip()
                if content:
                    return content
            else:
                try:
                    err_data = res.json()
                    failed_gen = err_data.get('error', {}).get('failed_generation', '').strip()
                    if failed_gen and "max completion tokens" not in failed_gen.lower():
                        if json_mode:
                            return json.dumps({"intent": "GENERAL_CHAT", "answer": failed_gen})
                        return failed_gen
                except Exception:
                    pass
                print(f"Groq chat [{m}] HTTP {res.status_code}")
        except Exception as e:
            print(f"Groq chat [{m}] error: {e}")
            continue
    if json_mode:
        return call_groq_chat(prompt=prompt, system_instruction=system_instruction, json_mode=False, timeout=timeout, model=model, messages_history=messages_history, max_tokens=max_tokens, temperature=temperature, memory=memory)
    return ""

def call_gemini_generate(prompt: str, system_instruction: str = None, json_mode: bool = False, timeout: int = 10) -> str:
    """
    Unified LLM generation: Groq primary (fast & active) with Gemini fallback.
    """
    # 1. Try Groq first for instant 200ms response
    groq_resp = call_groq_chat(prompt, system_instruction=system_instruction, json_mode=json_mode, timeout=timeout)
    if groq_resp:
        return groq_resp

    # 2. Fallback to Gemini if key available
    if not GEMINI_KEY:
        return ""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}]
    }
    if system_instruction:
        payload["systemInstruction"] = {
            "parts": [{"text": system_instruction}]
        }
    if json_mode:
        payload["generationConfig"] = {
            "responseMimeType": "application/json"
        }
    data = json.dumps(payload).encode('utf-8')

    for model in GEMINI_MODELS:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}"
            req = urllib.request.Request(url, headers={'Content-Type': 'application/json'}, data=data)
            res = urllib.request.urlopen(req, timeout=timeout)
            resp_data = json.loads(res.read().decode('utf-8'))
            candidates = resp_data.get('candidates', [])
            if candidates and 'content' in candidates[0] and 'parts' in candidates[0]['content']:
                text = candidates[0]['content']['parts'][0].get('text', '').strip()
                if text:
                    return text
        except Exception as e:
            print(f"Gemini generateContent [{model}] error: {e}")
            continue
    return ""

def call_gemini_vision(image_base64: str, prompt: str, system_instruction: str = None, timeout: int = 12) -> str:
    if not GEMINI_KEY or not image_base64:
        return ""
    if ',' in image_base64:
        image_base64 = image_base64.split(',')[1]
    image_base64 = image_base64.strip()

    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "inline_data": {
                            "mime_type": "image/jpeg",
                            "data": image_base64
                        }
                    },
                    {
                        "text": prompt
                    }
                ]
            }
        ]
    }
    if system_instruction:
        payload["systemInstruction"] = {
            "parts": [{"text": system_instruction}]
        }
    data = json.dumps(payload).encode('utf-8')

    for model in GEMINI_MODELS:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}"
            req = urllib.request.Request(url, headers={'Content-Type': 'application/json'}, data=data)
            res = urllib.request.urlopen(req, timeout=timeout)
            resp_data = json.loads(res.read().decode('utf-8'))
            candidates = resp_data.get('candidates', [])
            if candidates and 'content' in candidates[0] and 'parts' in candidates[0]['content']:
                text = candidates[0]['content']['parts'][0].get('text', '').strip()
                if text:
                    return text
        except Exception as e:
            print(f"Gemini vision [{model}] error: {e}")
            continue
    return ""

def call_groq_vision(image_base64: str, prompt: str, timeout: int = 10) -> str:
    """
    Multimodal image understanding via Groq Qwen 3.8 27B vision.
    """
    if not GROQ_KEY or not image_base64:
        return ""
    if ',' in image_base64:
        image_base64 = image_base64.split(',')[1]
    image_base64 = image_base64.strip()

    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {GROQ_KEY}',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }

    payload = {
        "model": "qwen/qwen3.8-27b",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}}
                ]
            }
        ],
        "temperature": 0.4,
        "max_tokens": 400
    }

    try:
        data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions", headers=headers, data=data)
        res = urllib.request.urlopen(req, timeout=timeout)
        resp = json.loads(res.read().decode('utf-8'))
        content = resp.get('choices', [{}])[0].get('message', {}).get('content', '').strip()
        if content:
            return content
    except Exception as e:
        print(f"Groq vision error: {e}")
    return ""

def call_vision(image_base64: str, prompt: str, system_instruction: str = None, timeout: int = 12) -> str:
    """Unified vision pipeline: Groq Qwen 3.8 27B primary, Gemini fallback."""
    # 1. Try Groq multimodal vision first
    g_res = call_groq_vision(image_base64, prompt, timeout=timeout)
    if g_res:
        return g_res
    # 2. Try Gemini vision fallback
    return call_gemini_vision(image_base64, prompt, system_instruction=system_instruction, timeout=timeout)

# Persistent Session State across conversational turns
SESSION_STATE = {
    "active_language": "en",
    "conversation_active": False,
    "is_speaking": False,
    "current_music": None,
    "current_headlines": [],
    "last_intent": None,
    "pending_ambiguity": None
}

LANGUAGE_CONFIG = {
    "en": {"name": "English", "code": "en-IN", "confirm": "Sure, I'll speak in English from now on."},
    "kn": {"name": "Kannada", "code": "kn-IN", "confirm": "ಆಯ್ತು, ಇನ್ನು ಮುಂದೆ ನಾನು ಕನ್ನಡದಲ್ಲಿ ಉತ್ತರಿಸುತ್ತೇನೆ."},
    "hi": {"name": "Hindi", "code": "hi-IN", "confirm": "नमस्ते! अब मैं हिंदी में बात करूँगा।"},
    "ta": {"name": "Tamil", "code": "ta-IN", "confirm": "சரி, இனி நான் தமிழில் பேசுகிறேன்."},
    "te": {"name": "Telugu", "code": "te-IN", "confirm": "సరే, ఇకనుండి నేను తెలుగులో మాట్లాడతాను."},
    "ml": {"name": "Malayalam", "code": "ml-IN", "confirm": "ശരി, ഇനി ഞാൻ മലയാളത്തിൽ സംസാരിക്കാം."},
    "mr": {"name": "Marathi", "code": "mr-IN", "confirm": "ठीक आहे, आता मी मराठीत बोलेन."},
    "bn": {"name": "Bengali", "code": "bn-IN", "confirm": "ঠিক আছে, এখন থেকে আমি বাংলায় কথা বলব."}
}

# ============================================================
# 1. Session & Real Language State Management
# ============================================================
@app.route('/api/session', methods=['GET', 'POST'])
def handle_session():
    global SESSION_STATE
    if request.method == 'POST':
        data = request.get_json() or {}
        for key in ['active_language', 'conversation_active', 'is_speaking', 'current_music', 'last_intent', 'pending_ambiguity']:
            if key in data:
                SESSION_STATE[key] = data[key]
        return jsonify({"status": "success", "session": SESSION_STATE})
    return jsonify(SESSION_STATE)

@app.route('/api/language/switch', methods=['POST'])
def switch_language():
    global SESSION_STATE
    data = request.get_json() or {}
    lang = data.get("language", "en").lower().strip()
    
    lang_map = {
        "kannada": "kn", "kannad": "kn", "kn": "kn", "ಕನ್ನಡ": "kn",
        "hindi": "hi", "hind": "hi", "hi": "hi", "हिंदी": "hi",
        "tamil": "ta", "ta": "ta", "தமிழ்": "ta",
        "telugu": "te", "te": "te", "తెలుగు": "te",
        "malayalam": "ml", "ml": "ml", "മലയാളം": "ml",
        "marathi": "mr", "mr": "mr", "मराठी": "mr",
        "bengali": "bn", "bangla": "bn", "bn": "bn", "বাংলা": "bn",
        "english": "en", "en": "en"
    }
    
    target_code = lang_map.get(lang, "en")
    SESSION_STATE["active_language"] = target_code
    config = LANGUAGE_CONFIG.get(target_code, LANGUAGE_CONFIG["en"])
    
    return jsonify({
        "status": "success",
        "active_language": target_code,
        "language_name": config["name"],
        "speech_code": config["code"],
        "confirmation": config["confirm"]
    })

# ============================================================
# 1.5. High-Fidelity Audio TTS Streaming for Multilingual Output (JARVIS & LISA)
# ============================================================
TTS_AUDIO_CACHE = {}

@app.route('/api/tts', methods=['GET', 'POST'])
def api_tts():
    if request.method == 'POST':
        data = request.get_json(silent=True) or request.form or {}
        text = str(data.get('text', '')).strip()
        lang = str(data.get('lang', '')).strip().lower()
        persona = str(data.get('persona', 'Jarvis')).strip()
    else:
        text = request.args.get('text', '').strip()
        lang = request.args.get('lang', '').strip().lower()
        persona = request.args.get('persona', 'Jarvis').strip()

    if not text:
        return jsonify({"error": "No text provided"}), 400

    clean_text = re.sub(r'[*_~#`]', '', text)
    clean_text = re.sub(r'[\U00010000-\U0010ffff]', '', clean_text)
    clean_text = re.sub(r'\s+', ' ', clean_text).strip()

    # Intelligent Unicode Script Detection: Prevents mismatched voice selection
    kn_chars = len(re.findall(r'[\u0C80-\u0CFF]', clean_text))
    ta_chars = len(re.findall(r'[\u0B80-\u0BFF]', clean_text))
    te_chars = len(re.findall(r'[\u0C00-\u0C7F]', clean_text))
    hi_chars = len(re.findall(r'[\u0900-\u097F]', clean_text))
    ml_chars = len(re.findall(r'[\u0D00-\u0D7F]', clean_text))
    bn_chars = len(re.findall(r'[\u0980-\u09FF]', clean_text))

    script_counts = [
        ('kn', kn_chars),
        ('ta', ta_chars),
        ('te', te_chars),
        ('hi', hi_chars),
        ('ml', ml_chars),
        ('bn', bn_chars)
    ]
    script_counts.sort(key=lambda x: x[1], reverse=True)

    lang_map = {
        'kn-in': 'kn', 'kannada': 'kn', 'kn': 'kn',
        'te-in': 'te', 'telugu': 'te', 'te': 'te',
        'hi-in': 'hi', 'hindi': 'hi', 'hi': 'hi',
        'ta-in': 'ta', 'tamil': 'ta', 'ta': 'ta',
        'ml-in': 'ml', 'malayalam': 'ml', 'ml': 'ml',
        'mr-in': 'mr', 'marathi': 'mr', 'mr': 'mr',
        'bn-in': 'bn', 'bengali': 'bn', 'bn': 'bn',
        'en-in': 'en', 'en-us': 'en', 'english': 'en', 'en': 'en'
    }

    if script_counts[0][1] >= 2:
        if script_counts[0][0] == 'hi' and lang_map.get(lang) == 'mr':
            target_tl = 'mr'
        else:
            target_tl = script_counts[0][0]
    else:
        target_tl = lang_map.get(lang, 'en')

    is_lisa = (persona.lower() == 'lisa')
    cache_key = (clean_text[:400], target_tl, is_lisa)
    if cache_key in TTS_AUDIO_CACHE:
        return Response(TTS_AUDIO_CACHE[cache_key], mimetype='audio/mpeg')

    try:
        from gtts import gTTS
        import io
        if target_tl == 'en':
            tld = 'com' if is_lisa else 'co.uk'
            tts = gTTS(text=clean_text[:450], lang='en', tld=tld)
        else:
            tts = gTTS(text=clean_text[:450], lang=target_tl)

        buf = io.BytesIO()
        tts.write_to_fp(buf)
        audio_data = buf.getvalue()

        # Cache in memory
        if len(TTS_AUDIO_CACHE) > 150:
            TTS_AUDIO_CACHE.pop(next(iter(TTS_AUDIO_CACHE)))
        TTS_AUDIO_CACHE[cache_key] = audio_data

        return Response(audio_data, mimetype='audio/mpeg')
    except Exception as e:
        print(f"gTTS generation error for lang '{target_tl}':", e)
        return jsonify({"error": str(e), "lang": target_tl}), 500

# ============================================================
# 2. Dynamic Music System (Unlimited Songs: Local + Global)
# ============================================================
def fetch_jiosaavn_full_songs(query):
    if not HAS_CRYPTO:
        return []
    try:
        url = f"https://www.jiosaavn.com/api.php?__call=search.getResults&q={urllib.parse.quote(query)}&_format=json&_marker=0&api_version=4&ctx=web6dot0"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
        res = urllib.request.urlopen(req, timeout=5)
        data = json.loads(res.read().decode('utf-8'))
        
        tracks = []
        key = b'38346591'
        
        for item in data.get('results', []):
            more = item.get('more_info', {})
            enc_url = more.get('encrypted_media_url')
            if not enc_url:
                continue
            try:
                raw = base64.b64decode(enc_url)
                cipher = Cipher(algorithms.TripleDES(key * 3), modes.ECB(), backend=default_backend())
                decryptor = cipher.decryptor()
                dec = decryptor.update(raw) + decryptor.finalize()
                pad = dec[-1]
                dec_url = dec[:-pad].decode('utf-8')
                
                # Upgrade to full 320kbps complete studio quality audio with 160k & 96k fallbacks
                full_audio_url = dec_url.replace('_96.mp4', '_320.mp4')
                url_160 = dec_url.replace('_96.mp4', '_160.mp4')
                url_96 = dec_url
                
                title = item.get('title', '').replace('&quot;', '"').replace('&#039;', "'").replace('&amp;', '&')
                artist = more.get('music', '') or item.get('subtitle', '')
                artist = artist.replace('&quot;', '"').replace('&#039;', "'").replace('&amp;', '&')
                album = more.get('album', '').replace('&quot;', '"').replace('&#039;', "'")
                img = item.get('image', '').replace('150x150', '500x500').replace('50x50', '500x500')
                duration = int(more.get('duration', 180))
                
                tracks.append({
                    "title": title,
                    "artist": artist,
                    "album": album,
                    "url": full_audio_url,
                    "url_320": full_audio_url,
                    "url_160": url_160,
                    "url_96": url_96,
                    "artwork": img,
                    "duration": duration,
                    "is_full_song": True,
                    "source": "jiosaavn_full"
                })
            except Exception:
                continue
        return tracks
    except Exception as e:
        print("JioSaavn search error:", e)
        return []

def clean_music_query(raw_query, active_lang='en'):
    q = (raw_query or '').strip()
    if not q:
        return 'top trending hits'

    # Remove punctuation
    q = re.sub(r'[\.,!?।\-_"\'\(\)]', ' ', q)
    q = re.sub(r'\s+', ' ', q).strip()

    # Leading fillers across English, Kannada, Telugu, Hindi, Tamil
    leading_patterns = [
        r'^(?:can\s+you\s+)?(?:could\s+you\s+)?(?:please\s+)?(?:i\s+want\s+(?:to\s+listen\s+to\s+)?)?(?:play|start|put\s+on|listen\s+to|hear)\s+(?:me\s+)?(?:a\s+|some\s+|the\s+)?',
        r'^(?:play|start|put\s+on|listen\s+to|hear)\s+',
        r'^(?:some\s+|a\s+|the\s+)?(?:songs?\s+|music\s+|tracks?\s+)?(?:of\s+|by\s+|from\s+)?',
        r'^(?:ದಯವಿಟ್ಟು\s+)?(?:ಯಾವುದಾದರೂ\s+)?(?:ಒಂದು\s+)?(?:ಒಳ್ಳೆಯ\s+)?(?:ಹೊಸ\s+)?',
        r'^(?:దయచేసి\s+)?(?:ఏదైనా\s+)?(?:ఒక\s+)?(?:మంచి\s+)?(?:కొత్త\s+)?',
        r'^(?:कृपया\s+)?(?:कोई\s+)?(?:एक\s+)?(?:अच्छा\s+)?(?:नया\s+)?',
        r'^(?:தயவுசெய்து\s+)?(?:ஏதாவது\s+)?(?:ஒரு\s+)?(?:நல்ல\s+)?(?:புதிய\s+)?'
    ]
    for pat in leading_patterns:
        q = re.sub(pat, '', q, flags=re.IGNORECASE).strip()

    # Trailing fillers
    trailing_patterns = [
        r'\s+(?:songs?|music|tracks?|audios?|movie\s+songs?)$',
        r'(?:\s+)?(?:ಪ್ಲೇ\s*ಮಾಡು|ಪ್ಲೇ\s*ಮಾಡಿ|ಹಾಡು\s*ಹಾಕು|ಹಾಕು|ಕೇಳಿಸು|ಪ್ಲೇ|ಮಾಡು|ಹಾಕಿ|ಮಾಡಿಸು)$',
        r'(?:\s+)?(?:ಹಾಡುಗಳು?|ಸಾಂಗ್ಸ್?|ಸಾಂಗ್|ಸಂಗೀತ|ಮ್ಯೂಸಿಕ್)$',
        r'(?:\s+)?(?:ప్లే\s*చే[యియ][ిి]?|వినిపించు|పెట్టు|వేయి|ప్లే|చేయి)$',
        r'(?:\s+)?(?:పాటలు?|సాంగ్ಸ್?|సాంగ్|సಂಗీతం|మ్యూజిక్)$',
        r'(?:\s+)?(?:बजाओ|सुनाओ|चलाओ|लगाओ|प्ले\s*करो|प्ले)$',
        r'(?:\s+)?(?:गाने?|गीत|सॉन्ग्स?|सॉन्ग|संगीत|म्यूजिक)$',
        r'(?:\s+)?(?:போடு|பிளே\s*செய்|பிளே\s*பண்ணு|பிளே|பாடு)$',
        r'(?:\s+)?(?:பாடல்கள்?|பாட்டு|சாங்|இசை|மியூசிக்)$'
    ]
    for pat in trailing_patterns:
        q = re.sub(pat, '', q, flags=re.IGNORECASE).strip()

    lang_defaults = {
        'kn': 'Kannada top hits',
        'te': 'Telugu top hits',
        'hi': 'Bollywood Hindi hits',
        'ta': 'Tamil top hits',
        'ml': 'Malayalam hits',
        'mr': 'Marathi hits',
        'bn': 'Bengali hits',
        'en': 'top trending hits'
    }

    q_low = q.lower()
    specific_lang = None
    if 'kannada' in q_low or 'ಕನ್ನಡ' in q:
        specific_lang = 'kn'
    elif 'telugu' in q_low or 'తెలుగు' in q:
        specific_lang = 'te'
    elif 'hindi' in q_low or 'हिंदी' in q or 'हಿಂದಿ' in q:
        specific_lang = 'hi'
    elif 'tamil' in q_low or 'தமிழ்' in q or 'ತಮಿಳು' in q:
        specific_lang = 'ta'
    elif 'malayalam' in q_low or 'മലയാളം' in q:
        specific_lang = 'ml'

    residual = q
    residual = re.sub(r'\b(?:kannada|telugu|hindi|tamil|malayalam|english)\b', '', residual, flags=re.IGNORECASE)
    residual = re.sub(r'(?:ಕನ್ನಡ|తెలుగు|हिंदी|தமிழ்|മലയാളം)', '', residual)
    residual = re.sub(r'\b(?:top|trending|hit|hits|best|popular|super|latest|new|old|song|songs|music|track|audio|play)\b', '', residual, flags=re.IGNORECASE)
    residual = re.sub(r'(?:ಹಾಡುಗಳು?|ಹಾಡು|ಸಾಂಗ್ಸ್?|ಸಾಂಗ್|ಸಂಗೀತ|ಮ್ಯೂಸಿಕ್|ಪ್ಲೇ|ಹಾಕು|ಮಾಡಿಸು|ಕೇಳಿಸು)', '', residual)
    residual = re.sub(r'(?:పాటలు?|పాట|సాಂಗ್ಸ್?|సాంగ్|సಂಗీతం|మ్యూజిక్|ప్లే|పెట్టు|వేయి|చేయి|వినిపించు)', '', residual)
    residual = re.sub(r'(?:गाने?|गाना|गीत|सॉन्ग्स?|सॉन्ग|संगीत|म्यूजिक|बजाओ|सुनाओ|चलाओ|लगाओ|प्ले)', '', residual)
    residual = re.sub(r'(?:பாடல்கள்?|பாடல்|பாட்டு|சாங்|இசை|மியூசிக்|போடு|பிளே|பாடு)', '', residual)
    residual = re.sub(r'(?:ಒಂದು|ಯಾವುದಾದರೂ|ಒಳ್ಳೆಯ|ಹೊಸ|ಯಾವ್ದಾದ್ರೂ|ಒಳ್ಳೆ)', '', residual)
    residual = re.sub(r'(?:ఒక|ఏదైనా|మంచి|కొత్త|ఒక్క)', '', residual)
    residual = re.sub(r'(?:एक|कोई|अच्छा|नया|के|का|की|को)', '', residual)
    residual = re.sub(r'(?:ஒரு|ஏதாவது|நல்ல|புதிய)', '', residual)
    residual = re.sub(r'\s+', ' ', residual).strip()

    if not residual or len(residual) <= 1:
        if specific_lang:
            return lang_defaults[specific_lang]
        return lang_defaults.get(active_lang, 'top trending hits')

    clean_specific = q
    clean_specific = re.sub(r'\s+(?:songs?|music|track)$', '', clean_specific, flags=re.IGNORECASE)
    clean_specific = re.sub(r'(?:\s+)?(?:ಹಾಡುಗಳು?|ಹಾಡು|ಸಾಂಗ್ಸ್?|ಸಾಂಗ್|ಹಾಕು|ಪ್ಲೇ)$', '', clean_specific)
    clean_specific = re.sub(r'(?:\s+)?(?:పాటలు?|పాట|సాಂಗ್ಸ್?|సాಂಗ್|పెట్టు|ಪ್ಲೇ)$', '', clean_specific)
    clean_specific = re.sub(r'(?:\s+)?(?:गाने?|गाना|गीत|सॉन्ग्स?|सॉन्ग|बजाओ|सुनाओ)$', '', clean_specific)
    clean_specific = re.sub(r'(?:\s+)?(?:பாடல்கள்?|பாடல்|பாட்டு|போடு|பிளே)$', '', clean_specific)
    clean_specific = re.sub(r'(?:^[केकाकीको]\s+)', '', clean_specific)
    clean_specific = re.sub(r'(?:\s+[केकाकीको]$)', '', clean_specific)
    clean_specific = clean_specific.strip()

    return clean_specific or q

@app.route('/api/music/search', methods=['GET'])
def search_music():
    raw_query = (request.args.get('q') or request.args.get('query') or '').strip()
    active_lang = request.args.get('lang') or SESSION_STATE.get("active_language", "en")

    lang_defaults = {
        'te': 'Telugu top hits',
        'kn': 'Kannada top hits',
        'hi': 'Bollywood Hindi hits',
        'ta': 'Tamil top hits',
        'ml': 'Malayalam hits',
        'mr': 'Marathi hits',
        'bn': 'Bengali hits',
        'en': 'top trending hits'
    }

    is_different = any(k in raw_query.lower() for k in ['different', 'another', 'next', 'ಬೇರೆ', 'ವೇರೇ', 'మరో', 'दूसरा', 'अगला'])

    if is_different:
        query = lang_defaults.get(active_lang, 'top trending hits')
    else:
        query = clean_music_query(raw_query, active_lang)

    results = []

    # 1. Search local music directory
    if os.path.exists(MUSIC_DIR):
        for f in os.listdir(MUSIC_DIR):
            if f.lower().endswith(('.mp3', '.m4a', '.wav', '.ogg')):
                if query.lower() in f.lower() or raw_query.lower() in f.lower():
                    results.append({
                        "title": os.path.splitext(f)[0],
                        "artist": "Local Library",
                        "url": f"/music/{urllib.parse.quote(f)}",
                        "is_full_song": True,
                        "source": "local"
                    })

    # Transliterate Indic-script song titles (e.g., Telugu "నాటు నాటు" -> "Naatu Naatu") for JioSaavn index matching
    jiosaavn_query = query
    if re.search(r'[\u0900-\u0DFF]', query):
        try:
            translit = call_groq_chat(
                prompt=f"Transliterate this Indian song/movie title to standard English/Latin spelling for music search (return ONLY the clean title, nothing else): {query}",
                json_mode=False,
                timeout=4,
                max_tokens=40
            )
            if translit and len(translit.strip()) >= 2:
                jiosaavn_query = re.sub(r'["\'*#\n]', '', translit).strip()
        except Exception as te:
            print("Music translit notice:", te)

    # 2. Search JioSaavn FULL Songs (Provides complete 3-5 min studio songs in 320kbps)
    full_tracks = fetch_jiosaavn_full_songs(jiosaavn_query)
    if not full_tracks and active_lang in ['kn', 'te', 'hi', 'ta', 'ml']:
        lang_names = {'kn': 'Kannada', 'te': 'Telugu', 'hi': 'Hindi', 'ta': 'Tamil', 'ml': 'Malayalam'}
        full_tracks = fetch_jiosaavn_full_songs(f"{jiosaavn_query} {lang_names.get(active_lang, '')}")

    if full_tracks:
        # Parse optional "song by artist" from query
        req_title = jiosaavn_query
        req_artist = ""
        m_by = re.search(r'^(.+?)\s+\bby\b\s+(.+)$', jiosaavn_query, flags=re.IGNORECASE)
        if m_by:
            req_title = m_by.group(1).strip()
            req_artist = m_by.group(2).strip().lower()

        is_generic_category = any(g in jiosaavn_query.lower() for g in ('top hits', 'trending hits', 'hindi hits', 'kannada top', 'telugu top', 'tamil top', 'malayalam hits'))
        q_words = [w.lower() for w in re.split(r'\s+', req_title) if len(w) > 2 and w.lower() not in ('movie', 'song', 'songs', 'hits', 'music', 'track', 'original', 'version', 'telugu', 'kannada', 'hindi', 'tamil', 'malayalam', 'the')]
        q_low_full = req_title.lower().strip()
        explicit_alt = any(a in raw_query.lower() for a in ('remix', 'cover', 'lofi', 'lo-fi', 'slowed', 'mashup', 'live', 'instrumental', 'karaoke'))

        def relevance_score(t):
            t_title = (t.get('title') or '').lower()
            t_album = (t.get('album') or '').lower()
            t_artist = (t.get('artist') or '').lower()
            score = 0
            if q_low_full and (q_low_full == t_title or q_low_full in t_title):
                score += 12
            for w in q_words:
                if w in t_title:
                    score += 5
                if w in t_album:
                    score += 2
            if req_artist and req_artist in t_artist:
                score += 8
            if not explicit_alt and any(bad in t_title for bad in ('remix', 'cover', 'lofi', 'lo-fi', 'slowed', 'reverb', 'mashup', 'karaoke', 'ringtone')):
                score -= 6
            return score

        scored = sorted([(relevance_score(t), t) for t in full_tracks], key=lambda x: x[0], reverse=True)
        if not is_generic_category and not is_different and q_words:
            best_score = scored[0][0] if scored else 0
            if best_score < 5:
                # No confident match in JioSaavn — try iTunes before giving up
                full_tracks = []
            else:
                full_tracks = [t for sc, t in scored if sc >= 5]
        else:
            full_tracks = [t for _, t in scored]

        if is_different and len(full_tracks) > 1:
            rot = SESSION_STATE.get("music_rotation_index", 1) % len(full_tracks)
            if rot == 0: rot = 1
            SESSION_STATE["music_rotation_index"] = (rot + 1) % len(full_tracks)
            full_tracks = full_tracks[rot:] + full_tracks[:rot]

        results.extend(full_tracks)

    # 3. Search iTunes India Storefront as fallback (&country=IN covers Indian languages)
    if not results:
        try:
            itunes_url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&entity=song&limit=12&country=IN"
            req = urllib.request.Request(itunes_url, headers={'User-Agent': 'Mozilla/5.0'})
            res = urllib.request.urlopen(req, timeout=5)
            data = json.loads(res.read().decode('utf-8'))
            q_words_it = [w.lower() for w in re.split(r'\s+', query) if len(w) > 2 and w.lower() not in ('song', 'songs', 'hits', 'music', 'track', 'by')]
            for item in data.get('results', []):
                if item.get('previewUrl'):
                    t_name = (item.get('trackName') or '').lower()
                    if not q_words_it or any(w in t_name for w in q_words_it):
                        results.append({
                            "title": item.get('trackName'),
                            "artist": item.get('artistName'),
                            "album": item.get('collectionName'),
                            "url": item.get('previewUrl'),
                            "artwork": item.get('artworkUrl100'),
                            "is_full_song": False,
                            "source": "itunes_in"
                        })
        except Exception as e:
            print("Music search country=IN error:", e)

    if not results:
        return jsonify({
            "status": "no_exact_match",
            "query": query,
            "count": 0,
            "tracks": [],
            "message": "I couldn't find the exact song. Would you like me to search for another version?"
        })

    return jsonify({"status": "success", "query": query, "count": len(results), "tracks": results})

@app.route('/music/<path:filename>')
def serve_music_file(filename):
    return send_from_directory(MUSIC_DIR, filename)

# ============================================================
# 3. Live News Headlines (Always Fresh + Interactive Drilldown)
# ============================================================
_NEWS_CACHE = {}
_NEWS_CACHE_TTL = 300

@app.route('/api/news/live', methods=['GET'])
def get_live_news():
    global SESSION_STATE
    lang = (request.args.get("lang") or SESSION_STATE.get("active_language", "en")).lower()
    now_ts = time.time()
    if lang in _NEWS_CACHE and (now_ts - _NEWS_CACHE[lang]["ts"] < _NEWS_CACHE_TTL):
        return jsonify(_NEWS_CACHE[lang]["payload"])

    lang_name = LANGUAGE_CONFIG.get(lang, {}).get("name", "English")
    today_str = time.strftime("%B %d, %Y")
    headlines = []

    # 1. Primary: Real Live Google News RSS (fast, zero-hallucination, localized)
    try:
        import xml.etree.ElementTree as ET
        hl_map = {
            "en": ("en-IN", "IN:en"),
            "kn": ("kn-IN", "IN:kn"),
            "hi": ("hi-IN", "IN:hi"),
            "te": ("te-IN", "IN:te"),
            "ta": ("ta-IN", "IN:ta"),
            "ml": ("ml-IN", "IN:ml"),
            "mr": ("mr-IN", "IN:mr"),
            "bn": ("bn-IN", "IN:bn"),
        }
        hl, ceid = hl_map.get(lang, ("en-IN", "IN:en"))
        rss_url = f"https://news.google.com/rss?hl={hl}&gl=IN&ceid={ceid}"
        r = _HTTP_SESSION.get(rss_url, headers={"User-Agent": "SmartMirror-Vox/1.0"}, timeout=4)
        if r.status_code == 200 and r.content:
            root = ET.fromstring(r.content)
            raw_items = []
            for idx, item in enumerate(root.findall("./channel/item")[:5], 1):
                raw_t = (item.findtext("title") or "").strip()
                if not raw_t:
                    continue
                parts = raw_t.rsplit(" - ", 1)
                title_clean = parts[0].strip()
                pub_name = parts[1].strip() if len(parts) > 1 else "News"
                pub_date = (item.findtext("pubDate") or today_str).strip()
                raw_items.append({
                    "id": idx,
                    "title": title_clean,
                    "category": pub_name,
                    "summary": f"{title_clean} ({pub_name}, {pub_date[:16]})"
                })
            # Verify script for Indic languages (Google News RSS often falls back to Hindi for kn/te/ta/ml/bn)
            script_rx = {
                "kn": r'[\u0C80-\u0CFF]', "te": r'[\u0C00-\u0C7F]',
                "ta": r'[\u0B80-\u0BFF]', "ml": r'[\u0D00-\u0D7F]',
                "bn": r'[\u0980-\u09FF]', "hi": r'[\u0900-\u097F]', "mr": r'[\u0900-\u097F]'
            }
            if lang in script_rx:
                joined_t = " ".join(it["title"] for it in raw_items)
                if len(re.findall(script_rx[lang], joined_t)) >= 5:
                    headlines = raw_items
                elif raw_items:
                    # Translate real live English RSS headlines into target Indic script fast
                    try:
                        en_r = _HTTP_SESSION.get("https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en", headers={"User-Agent": "SmartMirror-Vox/1.0"}, timeout=4)
                        en_titles = []
                        if en_r.status_code == 200:
                            en_root = ET.fromstring(en_r.content)
                            en_titles = [(it.findtext("title") or "").rsplit(" - ", 1)[0].strip() for it in en_root.findall("./channel/item")[:5]]
                        src_list = en_titles or [it["title"] for it in raw_items]
                        tr_prompt = f"Translate these 5 news headlines concisely into natural {lang_name} ({LANGUAGE_CONFIG[lang]['native']} script). Return ONLY a JSON array of 5 strings:\n" + json.dumps(src_list)
                        tr_resp = call_groq_chat(tr_prompt, system_instruction="Return ONLY a JSON array of 5 translated strings.", timeout=5, model="openai/gpt-oss-20b", max_tokens=450)
                        if tr_resp:
                            m_arr = re.search(r'\[.*\]', tr_resp, re.DOTALL)
                            if m_arr:
                                arr = json.loads(m_arr.group(0))
                                if isinstance(arr, list) and len(arr) >= 3:
                                    headlines = [{"id": i + 1, "title": str(t), "category": "Live", "summary": str(t)} for i, t in enumerate(arr[:5])]
                    except Exception as tr_e:
                        print("RSS translate notice:", tr_e)
            else:
                headlines = raw_items
    except Exception as rss_err:
        print("Live Google News RSS notice:", rss_err)

    # 2. Secondary: Groq fallback if RSS unavailable
    if not headlines:
        prompt = (
            f"Provide exactly 5 major current real news headlines in India and worldwide in {lang_name}. "
            "Keep each headline under 12 words. "
            "Return ONLY a JSON array: [ {\"id\": 1, \"title\": \"...\", \"category\": \"...\", \"summary\": \"...\"}, ... ]."
        )
        try:
            groq_resp = call_groq_chat(
                prompt,
                system_instruction="You are a live real-time news curator. Return ONLY a valid JSON array of 5 news headlines.",
                timeout=5,
                max_tokens=450
            )
            if groq_resp:
                clean_json = groq_resp.strip().replace('```json', '').replace('```', '').strip()
                parsed = json.loads(clean_json)
                if isinstance(parsed, list) and len(parsed) > 0 and isinstance(parsed[0], dict) and 'title' in parsed[0]:
                    headlines = parsed
        except Exception as ge:
            print("Groq news parse notice:", ge)

    if not headlines:
        multilingual_fallbacks = {
            'kn': [
                {"id": 1, "title": "ಭಾರತದ ತಂತ್ರಜ್ಞಾನ ವಲಯದಲ್ಲಿ ಎಐ ಕ್ರಾಂತಿ", "category": "ತಂತ್ರಜ್ಞಾನ", "summary": "ಕರ್ನಾಟಕ ಮತ್ತು ದೇಶಾದ್ಯಂತ ಕೃತಕ ಬುದ್ಧಿಮತ್ತೆ ಮತ್ತು ಸೆಮಿಕಂಡಕ್ಟರ್ ಉದ್ಯಮಗಳಿಗೆ ಭಾರಿ ಹೂಡಿಕೆ."},
                {"id": 2, "title": "ನವೀಕರಿಸಬಹುದಾದ ಇಂಧನ ಯೋಜನೆಗಳಲ್ಲಿ ಹೊಸ ದಾಖಲೆ", "category": "ಪರಿಸರ", "summary": "ಸೌರ ಮತ್ತು ಪವನ ಶಕ್ತಿ ಮೂಲಸೌಕರ್ಯ ಅಭಿವೃದ್ಧಿಗೆ ಜಾಗತಿಕ ಹೂಡಿಕೆಗಳು ಹೆಚ್ಚಳ."},
                {"id": 3, "title": "ಇಸ್ರೋದಿಂದ ನೂತನ ಬಾಹ್ಯಾಕಾಶ ಮತ್ತು ಉಪಗ್ರಹ ಯೋಜನೆಗಳು", "category": "ವಿಜ್ಞಾನ", "summary": "ಚಂದ್ರ ಹಾಗೂ ಗ್ರಹಗಳ ಸಂಶೋಧನೆಗಾಗಿ ಮುಂದಿನ ಪೀಳಿಗೆಯ ಉಪಗ್ರಹಗಳ ಉಡಾವಣೆಗೆ ಸಿದ್ಧತೆ."},
                {"id": 4, "title": "ರಾಷ್ಟ್ರೀಯ ಕ್ರೀಡಾಕೂಟದಲ್ಲಿ ಯುವ ಪ್ರತಿಭೆಗಳ ಮಿಂಚು", "category": "ಕ್ರೀಡೆ", "summary": "ರಾಷ್ಟ್ರೀಯ ಮಟ್ಟದ ಕ್ರೀಡೆಗಳಲ್ಲಿ ಹೊಸ ದಾಖಲೆಗಳನ್ನು ನಿರ್ಮಿಸಿದ ಯುವ ಆಟಗಾರರು."},
                {"id": 5, "title": "ಸ್ಮಾರ್ಟ್ ಸಿಟಿಗಳಲ್ಲಿ ಸುಧಾರಿತ ಸಂಚಾರ ಮತ್ತು ವಿದ್ಯುತ್ ವ್ಯವಸ್ಥೆ", "category": "ನಾಗರಿಕ", "summary": "ನಗರಗಳಲ್ಲಿ ಐಒಟಿ ಹಾಗೂ ಎಐ ಬಳಸಿ ಸುಗಮ ಸಂಚಾರ ನಿರ್ವಹಣೆ."}
            ],
            'te': [
                {"id": 1, "title": "భారత టెక్ రంగాన్ని నడిపిస్తున్న అధునాతన ఏఐ ప్రాజెక్టులు", "category": "టెక్నాలజీ", "summary": "దేశవ్యాప్తంగా సెమీకండక్టర్లు మరియు ఏఐ కంప్యూటింగ్ విస్తరణ."},
                {"id": 2, "title": "పునరుత్పాదక ఇంధన పెట్టుబడుల్లో సరికొత్త రికార్డులు", "category": "పర్యావరణం", "summary": "సౌర మరియు పవన విద్యుత్ ప్రాజెక్టులకు దేశవ్యాప్త ఊతం."},
                {"id": 3, "title": "ఇస్రో ద్వారా అంతరిక్ష అన్వేషణలో నూతన ముందడుగు", "category": "సైన్స్", "summary": "భవిష్యత్ పరిశోధనల కోసం సరికొత్త ఉపగ్రహాల ప్రయోగ సన్నాహాలు."},
                {"id": 4, "title": "జాతీయ క్రీడల్లో యువ అథ్లెట్ల అద్భుత ప్రదర్శన", "category": "క్రీడలు", "summary": "జాతీయ ఛాంపియన్‌షిప్‌లలో సరికొత్త రికార్డులు నెలకొల్పిన క్రీడాకారులు."},
                {"id": 5, "title": "స్మార్ట్ సిటీలలో ఆధునిక ట్రాఫిక్ & ఇంధన నిర్వహణ వ్యవస్థలు", "category": "నగరం", "summary": "పౌర సౌకర్యాల మెరుగుదలకు అత్యాధునిక ఆర్టిఫిషియల్ ఇంటెలిజెన్స్ పరిష్కారాలు."}
            ],
            'hi': [
                {"id": 1, "title": "भारत के तकनीकी क्षेत्र में एआई और सेमीकंडक्टर का बड़ा विस्तार", "category": "तकनीक", "summary": "देशभर में आधुनिक कंप्यूटिंग इंफ्रास्ट्रक्चर के लिए महत्वपूर्ण निवेश की घोषणा।"},
                {"id": 2, "title": "अक्षय ऊर्जा क्षेत्र में वैश्विक स्तर पर रिकॉर्ड निवेश", "category": "पर्यावरण", "summary": "सौर और पवन ऊर्जा विकास में भारी गति दर्ज की गई।"},
                {"id": 3, "title": "इसरो का आगामी अंतरिक्ष और उपग्रह मिशन तैयार", "category": "विज्ञान", "summary": "वैज्ञानिक अन्वेषण के लिए नए अनुसंधान उपग्रहों का प्रक्षेपण जल्द।"},
                {"id": 4, "title": "राष्ट्रीय खेल प्रतियोगिताओं में युवा खिलाड़ियों का उत्कृष्ट प्रदर्शन", "category": "खेल", "summary": "एथलेटिक्स और क्रिकेट में नए राष्ट्रीय कीर्तिमान स्थापित।"},
                {"id": 5, "title": "स्मार्ट शहरों में आधुनिक यातायात और डिजिटल ऊर्जा प्रबंधन", "category": "नागरिक", "summary": "स्मार्ट प्रबंधन के जरिए दैनिक शहरी सुविधाओं में व्यापक सुधार।"}
            ],
            'ta': [
                {"id": 1, "title": "இந்திய தொழில்நுட்பத் துறையில் புதிய ஏஐ முதலீடுகள்", "category": "தொழில்நுட்பம்", "summary": "நாடு முழுவதும் செயற்கை நுண்ணறிவு மற்றும் குறைக்கடத்தி விரிவாக்கம்."},
                {"id": 2, "title": "புதுப்பிக்கத்தக்க எரிசக்தி திட்டங்களில் புதிய சாதனை", "category": "சுற்றுச்சூழல்", "summary": "சூரிய மற்றும் காற்றாலை மின் உற்பத்தியில் உலகளாவிய முதலீடுகள் அதிகரிப்பு."},
                {"id": 3, "title": "இஸ்ரோவின் அடுத்த தலைமுறை விண்வெளி ஆய்வுகள் தீவிரம்", "category": "அறிவியல்", "summary": "புதிய செயற்கைக்கோள் திட்டங்களுக்கான தயாரிப்புகள் மும்முரம்."},
                {"id": 4, "title": "தேசிய விளையாட்டுப் போட்டிகளில் இளம் வீரர்களின் சாதனை", "category": "விளையாட்டு", "summary": "தேசிய தடகளப் போட்டிகளில் புதிய சாதனைகள் பதிவு."},
                {"id": 5, "title": "ஸ்மார்ட் நகரங்களில் அதிநவீன போக்குவரத்து மேலாண்மை", "category": "நகர்ப்புறம்", "summary": "ஐஓடி மற்றும் ஏஐ தொழில்நுட்பம் மூலம் சீரான போக்குவரத்து."}
            ],
            'en': [
                {"id": 1, "title": "India's Tech Sector Surges with New AI & Semiconductor Initiatives", "category": "Tech", "summary": "Government and industry leaders announce major computing expansions across Karnataka and nationwide."},
                {"id": 2, "title": "Global Climate Summit Focuses on Renewable Energy Investments", "category": "World", "summary": "Countries commit to accelerating solar, wind, and battery storage infrastructure development."},
                {"id": 3, "title": "Space Agency Announces Next-Gen Lunar and Planetary Missions", "category": "Science", "summary": "Preparations are underway for upcoming autonomous exploration flights and orbital satellites."},
                {"id": 4, "title": "National Sports Championship Highlights Emerging Athletes", "category": "Sports", "summary": "Record-breaking performances mark the national athletics and cricket championships."},
                {"id": 5, "title": "Smart Cities Mission Deploys Advanced Traffic & Energy Systems", "category": "National", "summary": "Urban municipal corporations integrate IoT and AI for improved daily citizen utilities."}
            ]
        }
        headlines = multilingual_fallbacks.get(lang, multilingual_fallbacks['en'])

    with _STATE_LOCK:
        SESSION_STATE["current_headlines"] = headlines
    payload = {"date": today_str, "headlines": headlines}
    _NEWS_CACHE[lang] = {"ts": time.time(), "payload": payload}
    return jsonify(payload)

@app.route('/api/news/explain', methods=['POST'])
def explain_headline():
    global SESSION_STATE
    data = request.get_json() or {}
    headline_id = data.get('id', 1)
    lang = SESSION_STATE.get("active_language", "en")
    lang_name = LANGUAGE_CONFIG.get(lang, {}).get("name", "English")

    headlines = SESSION_STATE.get("current_headlines", [])
    target = next((h for h in headlines if h.get('id') == headline_id), None)
    if not target and headlines:
        target = headlines[0]

    if not target:
        return jsonify({"explanation": "Headline details are currently unavailable."})

    prompt = f"The user asked about headline #{target.get('id')}: '{target.get('title')}'. Summary: '{target.get('summary')}'. Explain this headline concisely in 2 sentences in {lang_name}."
    text = call_gemini_generate(prompt, timeout=6)
    if text:
        return jsonify({"id": target.get('id'), "title": target.get('title'), "explanation": text})
    return jsonify({"id": target.get('id'), "title": target.get('title'), "explanation": target.get('summary')})

def extract_core_subject(user_prompt):
    # Try fast Gemini extraction
    try:
        sys_inst = "Extract the core visual subject, clothing item, or hairstyle requested by the user. Output ONLY 2-6 words (e.g. mullet haircut, blue tuxedo, cute kitten, red sports car). Do not explain."
        extracted = call_gemini_generate(user_prompt, system_instruction=sys_inst, timeout=5)
        if extracted:
            clean_ext = extracted.strip().strip('"').strip("'")
            if clean_ext and len(clean_ext) < 50:
                return clean_ext
    except Exception:
        pass

    # Regex fallback: Strip polite phrasing, questions, stuttering, and conversational fillers
    clean = user_prompt.strip()
    clean = re.sub(r'^(?:what\s+(?:i\s+am\s+)?if\s+(?:i\s+)?(?:if\s+i\s+)?(?:have|had)?\s*)', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'^(?:can\s+you\s+)?(?:please\s+)?(?:generate|create|draw|make|show(?:\s+me)?)\s+(?:an?\s+)?(?:image\s+(?:of\s+)?|picture\s+(?:of\s+)?|photo\s+(?:of\s+)?)?', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'(?:,?\s*can\s+you\s+(?:generate|create|show|make|draw).*$)', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'(?:,?\s*how\s+(?:i|would\s+i|do\s+i|will\s+i).*$)', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'\s+on\s+my\s+hair.*$', '', clean, flags=re.IGNORECASE)
    clean = clean.strip()
    return clean if clean else user_prompt

def extract_person_visual_profile(image_base64):
    if not image_base64:
        return "real young adult South Asian Indian person with natural warm skin tone, dark brown eyes, and dark hair"

    try:
        prompt_text = "In ONE concise sentence, describe this person's facial identity in the mirror for an authentic real-world photograph: gender, approximate age, ethnicity and skin complexion (e.g. South Asian / Indian with natural warm olive or brown skin tone), face structure, eye color, eyebrow shape, and facial hair. Do not describe their hairstyle or clothing."
        desc = call_vision(image_base64, prompt_text, timeout=8)
        if desc:
            neg_indicators = ['impossible', 'cannot', 'can not', 'no person', 'no human', 'not a person', 'screenshot', 'interface', 'graphic']
            if any(neg in desc.lower() for neg in neg_indicators):
                return "young adult South Asian Indian person with natural warm brown skin tone, dark brown eyes, and dark hair"
            desc = re.sub(r'^(?:The individual is\s+(?:a\s+|an\s+)?|The person is\s+(?:a\s+|an\s+)?|The image (?:features|shows|depicts)\s+(?:a\s+|an\s+)?|Based on [^,]+,\s*(?:the person is\s+)?|This is a\s+|A photograph of a\s+|In this [^,]+,\s*)', '', desc, flags=re.IGNORECASE).strip().rstrip('.')
            desc = re.sub(r'^(?:a\s+|an\s+)?', '', desc, flags=re.IGNORECASE)
            if len(desc) > 15:
                return desc
    except Exception as e:
        print("Vision feature extraction error:", e)

    return "young adult South Asian Indian person with natural warm brown skin tone, dark brown eyes, and dark hair"

# ============================================================
# 4. Multimodal Intent Classifier & Persona Attribute Extraction
# ============================================================
def classify_multimodal_intent(text: str, active_language: str = "en", context: dict = None) -> dict:
    # Auto-detect Indic script language if not already specified or defaulted
    if any('\u0c80' <= c <= '\u0cff' for c in text):
        active_language = "kn"
    elif any('\u0c00' <= c <= '\u0c7f' for c in text):
        active_language = "te"
    elif any('\u0900' <= c <= '\u097f' for c in text):
        active_language = "hi"
    elif any('\u0b80' <= c <= '\u0bff' for c in text):
        active_language = "ta"

    t = text.lower().strip()
    context = context or {}

    # Fast check for non-image intents using word boundaries
    text_only_patterns = [
        r'\bweather\b', r'\btemperature\b', r'\bforecast\b', r'\brain\b', r'\bclimate\b',
        r'\bnews\b', r'\bheadlines?\b',
        r'\bplay\b', r'\bsongs?\b', r'\bmusic\b', r'\blisten\b',
        r'\bwhat time\b', r'\bdate\b',
        r'\bhello\b', r'\bhi\b', r'\bhey\b', r'\bwho are you\b', r'\bhow are you\b',
        r'ಹಾಡು', r'ಸುದ್ದಿ', r'ಹವಾಮಾನ', r'ಸಂಗೀತ',
        r'పాట', r'వార్తలు', r'వాతావరణం', r'సంగీతం',
        r'गाना', r'समाचार', r'मौसम', r'संगीत'
    ]
    is_non_image = any(re.search(p, t) for p in text_only_patterns) and not any(k in t for k in ['generate', 'image', 'picture', 'photo', 'look in', 'wear', 'put me', 'show me', 'shirt', 'suit', 'hair', 'dress'])
    if is_non_image:
        return {
            "intent": "TEXT_ONLY",
            "is_personal": False,
            "requires_camera": False,
            "modifications": {},
            "core_prompt": text
        }

    system_prompt = (
        "You are an intent classification and attribute extraction engine for an AI Smart Mirror with camera, vision, and image generation.\n"
        "Analyze the user's spoken command (which may be in English, Kannada, Telugu, Hindi, or Tamil) and classify into EXACTLY ONE of these intents:\n"
        "- NORMAL_IMAGE_GENERATION: Generic image request unrelated to the user (e.g. 'generate a cat', 'a futuristic city at night', 'draw a sports car'). NO camera.\n"
        "- PERSONAL_TRY_ON: User wants to see themselves in clothing/outfit/appearance (e.g. 'how will I look in a white shirt?', 'show me with a black suit', 'see what I look like if I wear a white shirt'). Requires camera.\n"
        "- HAIRSTYLE_CHANGE: User specifically wants to see themselves with a different hairstyle or haircut (e.g. 'how will I look with a mullet?', 'give me a fade haircut', 'make it shorter'). Requires camera.\n"
        "- OUTFIT_CHANGE: User specifically wants to change their clothes/outfit (e.g. 'show me in a blue denim jacket', 'put me in a tuxedo', 'now make the shirt black'). Requires camera.\n"
        "- BACKGROUND_CHANGE: User wants to place themselves in a different setting/background (e.g. 'put me on a beach', 'place me in New York at night'). Requires camera.\n"
        "- IMAGE_ANALYSIS: User is asking for styling advice, recommendation, or analysis without generating an image (e.g. 'what hairstyle suits me?', 'what outfit should I wear?', 'how is my dress?'). Requires camera.\n"
        "- TEXT_ONLY: Non-image queries (weather, news, general chat, music).\n"
        "- UNKNOWN: Irrelevant noise.\n\n"
        "IMPORTANT RULES:\n"
        "1. Extract ONLY the clean attribute names (e.g. 'white button-down shirt', 'mullet haircut', 'beach at sunset'). Never include conversational speech like 'see what I am if I wear' or 'can you able to generate'.\n"
        "2. clean_prompt: Provide a clean, short 2-4 word title for UI display (e.g. 'White dress shirt', 'Mullet haircut', 'Tailored suit', 'Ginger cat').\n"
        "3. If Previous Context contains existing modifications or a generated image, follow-up tweak commands like 'now make the shirt black', 'change it to blue', 'make it shorter', 'add a beard' MUST be classified as the corresponding personal modification intent with is_personal: true and requires_camera: true.\n\n"
        "Output ONLY a valid JSON object matching this schema:\n"
        "{\n"
        '  "intent": "NORMAL_IMAGE_GENERATION" | "PERSONAL_TRY_ON" | "HAIRSTYLE_CHANGE" | "OUTFIT_CHANGE" | "BACKGROUND_CHANGE" | "IMAGE_ANALYSIS" | "TEXT_ONLY" | "UNKNOWN",\n'
        '  "is_personal": true | false,\n'
        '  "requires_camera": true | false,\n'
        '  "is_followup": true | false,\n'
        '  "clean_prompt": string,\n'
        '  "modifications": {\n'
        '    "clothing": string | null,\n'
        '    "hairstyle": string | null,\n'
        '    "background": string | null,\n'
        '    "details": string | null\n'
        '  },\n'
        '  "core_prompt": string\n'
        "}"
    )

    context_str = json.dumps(context) if context else "None"
    has_prev_context = bool(context and (context.get('lastType') or context.get('modifications') or context.get('lastReferenceImage')))

    try:
        user_prompt = f"Active Language: {active_language}\nPrevious Context: {context_str}\nUser Spoken Text: \"{text}\""
        gemini_res = call_gemini_generate(user_prompt, system_instruction=system_prompt, json_mode=True, timeout=5)
        if gemini_res:
            parsed = json.loads(gemini_res)
            parsed['is_personal'] = parsed.get('is_personal', False)
            parsed['requires_camera'] = parsed.get('requires_camera', False)
            parsed['is_followup'] = parsed.get('is_followup', has_prev_context)
            if not parsed.get('modifications'):
                parsed['modifications'] = {}
            if 'clothing' in parsed['modifications'] and 'outfit' not in parsed['modifications']:
                parsed['modifications']['outfit'] = parsed['modifications']['clothing']
            
            # Ensure clean prompt exists and is concise
            if not parsed.get('clean_prompt'):
                c = parsed['modifications'].get('clothing') or parsed['modifications'].get('outfit')
                h = parsed['modifications'].get('hairstyle')
                b = parsed['modifications'].get('background')
                chosen = c or h or b or text
                parsed['clean_prompt'] = re.sub(r'^(?:can\s+you\s+)?(?:generate|create|draw|make|show(?:\s+me)?)\s+(?:an?\s+)?', '', chosen, flags=re.IGNORECASE).strip()
            
            if not parsed.get('core_prompt'):
                parsed['core_prompt'] = text
            return parsed
    except Exception as e:
        print("Classifier LLM error:", e)

    # Heuristic fallback with concise attribute extraction
    modifications = {}
    clean_prompt = ""
    hair_keywords = ['hair', 'haircut', 'hairstyle', 'mullet', 'fade', 'curly', 'straight', 'blonde', 'bald', 'ಹೇರ್‌ಸ್ಟೈಲ್', 'ಹೇರ್', 'క్రాపింగ్', 'హెయిర్‌స్టైల్', 'హెయిర్', 'हेयरस्टाइल', 'बाल']
    outfit_keywords = ['shirt', 'suit', 'jacket', 'hoodie', 'dress', 'tuxedo', 'pants', 't-shirt', 'wearing', 'outfit', 'clothes', 'ಬಟ್ಟೆ', 'ಡ್ರೆಸ್', 'ಶರ್ಟ್', 'ಶರ್ಟ್‌', 'ಕುರ್ತಾ', 'షర్ట్', 'షర్టు', 'డ్రెస్', 'బట్టలు', 'కుర్తా', 'शर्ट', 'सूट', 'कुर्ता', 'कपड़े', 'ड्रेस', 'ஆடை', 'சட்டை']
    bg_keywords = ['beach', 'paris', 'new york', 'city', 'background', 'place me', 'put me on', 'put me in', 'ಸಮುದ್ರ', 'ನ್ಯೂಯಾರ್ಕ್', 'బీಚ್', 'న్యూయార్క్', 'बीच', 'न्यूयॉर्क']
    analysis_keywords = ['suits me', 'should i wear', 'advice', 'recommend', 'rate my', 'how do i look', 'how is my', 'ಸರಿಹೊಂದುತ್ತದೆ', 'ಹೇಗಿದೆ', 'బాగుంటుంది', 'ఎలా ఉంది', 'अच्छा लगेगा', 'कैसा है']
    gen_keywords = ['generate', 'create', 'draw', 'picture of', 'image of', 'photo of', 'ಚಿತ್ರ', 'ಫೋಟೋ', 'చిత్రం', 'ఫోటో', 'चित्र', 'तस्वीर', 'फोटो']

    if any(k in t for k in analysis_keywords):
        intent = "IMAGE_ANALYSIS"
        is_personal = True
        clean_prompt = "Style Advice"
    elif any(k in t for k in hair_keywords):
        intent = "HAIRSTYLE_CHANGE"
        is_personal = True
        if 'mullet' in t:
            modifications['hairstyle'] = 'mullet haircut'
            clean_prompt = 'Mullet haircut'
        elif 'fade' in t:
            modifications['hairstyle'] = 'fade haircut'
            clean_prompt = 'Fade haircut'
        else:
            modifications['hairstyle'] = 'new hairstyle'
            clean_prompt = 'Hairstyle change'
    elif any(k in t for k in outfit_keywords):
        intent = "OUTFIT_CHANGE"
        is_personal = True
        if 'white shirt' in t or ('white' in t and 'shirt' in t):
            modifications['clothing'] = 'white button-down dress shirt'
            modifications['outfit'] = 'white button-down dress shirt'
            clean_prompt = 'White dress shirt'
        elif 'black shirt' in t or ('black' in t and 'shirt' in t):
            modifications['clothing'] = 'black button-down shirt'
            modifications['outfit'] = 'black button-down shirt'
            clean_prompt = 'Black shirt'
        elif 'suit' in t or 'tuxedo' in t:
            modifications['clothing'] = 'tailored classic suit'
            modifications['outfit'] = 'tailored classic suit'
            clean_prompt = 'Tailored suit'
        elif 'jacket' in t:
            modifications['clothing'] = 'stylish jacket'
            modifications['outfit'] = 'stylish jacket'
            clean_prompt = 'Stylish jacket'
        else:
            modifications['clothing'] = 'outfit transformation'
            modifications['outfit'] = 'outfit transformation'
            clean_prompt = 'Outfit preview'
    elif any(k in t for k in bg_keywords):
        intent = "BACKGROUND_CHANGE"
        is_personal = True
        if 'beach' in t:
            modifications['background'] = 'tropical beach at sunset'
            clean_prompt = 'Beach background'
        elif 'paris' in t:
            modifications['background'] = 'Paris Eiffel Tower'
            clean_prompt = 'Paris background'
        elif 'new york' in t or 'city' in t:
            modifications['background'] = 'New York city skyline at night'
            clean_prompt = 'New York background'
        else:
            modifications['background'] = 'scenic background'
            clean_prompt = 'Background change'
    elif any(k in t for k in gen_keywords):
        intent = "NORMAL_IMAGE_GENERATION"
        is_personal = False
        clean_prompt = re.sub(r'^(?:can\s+you\s+)?(?:generate|create|draw|make|show(?:\s+me)?)\s+(?:an?\s+)?(?:image\s+(?:of\s+)?|picture\s+(?:of\s+)?|photo\s+(?:of\s+)?)?', '', text, flags=re.IGNORECASE).strip() or text
    else:
        intent = "TEXT_ONLY"
        is_personal = False
        clean_prompt = text

    return {
        "intent": intent,
        "is_personal": is_personal,
        "requires_camera": is_personal and intent != "NORMAL_IMAGE_GENERATION",
        "is_followup": has_prev_context,
        "modifications": modifications,
        "clean_prompt": clean_prompt,
        "core_prompt": text
    }

def check_person_visibility(image_base64: str):
    """
    Checks if a usable person or human face is visible in front of the mirror camera.
    Returns (True, person_visual_profile) or (False, user_friendly_error_message).
    """
    if not image_base64 or len(image_base64.strip()) < 100:
        return False, "I can't see you clearly. Please move in front of the mirror."

    if ',' in image_base64:
        image_base64 = image_base64.split(',')[1]

    try:
        vis_prompt = "Analyze this mirror camera frame. Is there an actual human person or face clearly visible in front of the mirror? If yes, answer 'YES: ' followed by a one-sentence description of their gender (male/female), approximate age, ethnicity, skin tone, facial hair (e.g. mustache), and facial features. If no person/face is visible (e.g. empty room, wall, ceiling, completely black, blurry, or blocked), answer 'NO: <brief reason>'."
        reply = call_vision(image_base64, vis_prompt, timeout=8)
        if reply:
            if reply.upper().startswith("YES"):
                profile = reply[4:].strip()
                return True, profile
            elif reply.upper().startswith("NO"):
                return False, "I can't see you clearly. Please move in front of the mirror."
    except Exception as e:
        print("Visibility check error:", e)

    # If vision check timed out but image was provided, gracefully assume user presence with authentic profile
    return True, "young adult South Asian Indian male with natural warm brown skin tone, dark brown eyes, neat dark hair, and neat short mustache"

# ============================================================
# 4. Multimodal Image Generation & Analysis Endpoints
# ============================================================
@app.route('/api/market/gold', methods=['GET'])
def api_market_gold():
    city = request.args.get('city', 'bangalore')
    data = fetch_live_gold_rates(city)
    if data:
        return jsonify({"status": "success", "data": data})
    return jsonify({"status": "error", "message": "Failed to fetch live gold rates"}), 500

@app.route('/api/market/indices', methods=['GET'])
def api_market_indices():
    indices = fetch_live_market_indices()
    if indices:
        return jsonify({"status": "success", "data": indices})
    return jsonify({"status": "error", "message": "Failed to fetch market indices"}), 500

def analyze_user_appearance_opencv(b64_str):
    try:
        if not b64_str:
            return {"face_detected": False, "clothing_color": "neutral tone", "face_shape": "balanced oval"}
        if ',' in b64_str:
            b64_str = b64_str.split(',')[1]
        raw_bytes = base64.b64decode(b64_str)
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return {"face_detected": False, "clothing_color": "neutral tone", "face_shape": "balanced oval"}

        h, w, _ = img.shape
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
        faces = face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(60, 60))

        face_shape = "balanced oval"
        color_desc = "neutral tone"
        if len(faces) > 0:
            fx, fy, fw, fh = max(faces, key=lambda f: f[2] * f[3])
            ratio = fh / float(fw)
            if ratio > 1.25:
                face_shape = "elongated oval"
            elif ratio < 1.05:
                face_shape = "square / defined"
            else:
                face_shape = "balanced oval"

            torso_y1 = min(h - 1, fy + fh + int(fh * 0.15))
            torso_y2 = min(h, torso_y1 + int(fh * 1.2))
            torso_x1 = max(0, fx - int(fw * 0.4))
            torso_x2 = min(w, fx + fw + int(fw * 0.4))

            if torso_y2 > torso_y1 and torso_x2 > torso_x1:
                torso = img[torso_y1:torso_y2, torso_x1:torso_x2]
                mean_bgr = cv2.mean(torso)[:3]
                b, g, r = mean_bgr
                brightness = 0.299 * r + 0.587 * g + 0.114 * b
                if brightness < 65:
                    color_desc = "dark / black"
                elif brightness > 185:
                    color_desc = "light / white"
                elif b > r + 20 and b > g + 20:
                    color_desc = "blue / navy"
                elif g > r + 20 and g > b + 20:
                    color_desc = "olive / green"
                elif r > g + 20 and r > b + 20:
                    color_desc = "warm red / maroon"
                else:
                    color_desc = "classic neutral"
        return {
            "face_detected": len(faces) > 0,
            "face_shape": face_shape,
            "clothing_color": color_desc
        }
    except Exception as e:
        print("Visual appearance analysis notice:", e)
        return {"face_detected": False, "clothing_color": "neutral tone", "face_shape": "balanced oval"}

@app.route('/api/analyze-image', methods=['POST'])
def api_analyze_image():
    data = request.get_json() or {}
    image_base64 = data.get('image') or data.get('image_base64')
    question = data.get('question') or data.get('prompt') or "Give me detailed suggestions for my overall look, outfit, and hairstyle."
    weather = (data.get('weather') or data.get('weather_summary') or '').strip()
    lang = (data.get('active_language') or data.get('language') or 'en').lower()
    persona = data.get('persona', 'Jarvis')
    lang_info = LANGUAGE_CONFIG.get(lang, LANGUAGE_CONFIG['en'])

    if not image_base64:
        return jsonify({
            "success": False,
            "message": "I cannot see you clearly in the mirror. Please step in front of the camera and let's check your look."
        }), 400

    if ',' in image_base64:
        image_base64 = image_base64.split(',')[1]

    # Validate base64 image payload before running AI/OpenCV
    try:
        raw_bytes = base64.b64decode(image_base64, validate=True)
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        decoded_img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if decoded_img is None or decoded_img.size == 0:
            raise ValueError("Empty decoded image")
    except Exception:
        return jsonify({
            "success": False,
            "message": "Invalid or unreadable image data. Please capture a clear frame from the mirror camera."
        }), 400

    # Fast OpenCV visual appearance extraction
    cv_info = analyze_user_appearance_opencv(image_base64)
    cv_summary = f"Detected visual features: face structure is {cv_info['face_shape']}, upper clothing tone is {cv_info['clothing_color']}."
    weather_note = f"Current local weather is {weather}. Address whether their clothes suit this weather and suggest practical layering if helpful. " if weather else ""

    prompt_text = (
        f"You are {persona}, talking with a close friend in front of the smart mirror. "
        f"Look at their mirror camera image and visual details: {cv_summary}. "
        f"{weather_note}"
        f"The friend asks: '{question}'. "
        f"Give them a simple, friendly styling suggestion for their overall look in {lang_info['name']}. "
        f"STRICT RULES: "
        f"- Provide exactly 2 or 3 short, simple, easily understandable sentences (maximum 40 words total). "
        f"- Sentence 1: A simple, friendly compliment on their current outfit color ({cv_info['clothing_color']}) and fit. "
        f"- Sentence 2: One simple hairstyle or grooming tip for their face. "
        f"- Sentence 3: One simple accessory or styling suggestion (like a classic watch or clean footwear). "
        f"- Use everyday words that anyone can easily understand. "
        f"- Speak naturally like two good friends having a conversation. Do NOT use 'bro', 'buddy', or repetitive slang. "
        f"- Must be complete, grammatically correct, simple sentences."
    )

    def clean_simple_outfit_sentences(text: str, max_sentences: int = 3) -> str:
        if not text:
            return ""
        clean = re.sub(r'[*_~#`]', '', text)
        clean = re.sub(r'^[-\d\.\s]+', '', clean, flags=re.MULTILINE)
        clean = re.sub(r'\s+', ' ', clean).strip()
        sentences = re.findall(r'[^.!?।\n]+[.!?।]', clean)
        if not sentences:
            sentences = [clean]
        return ' '.join(s.strip() for s in sentences[:max_sentences])

    # 0. Primary: Direct Multimodal AI Vision Stylist (Groq Qwen 3.8 27B)
    try:
        outfit_prompt = (
            f"You are {persona}, a thoughtful, stylish personal fashion stylist in Smart Mirror Vox.\n"
            f"Examine this mirror camera snapshot of the user carefully.\n"
            f"Analyze their outfit, clothing items (shirts, t-shirt, jacket, dress, colors), hairstyle, and overall look.\n"
            f"{weather_note}\n"
            f"Provide 2 to 3 articulate, warm, and helpful styling suggestions in {lang_info['name']} ({lang_info.get('native', '')}).\n"
            f"Acknowledge what they are wearing, what suits them well, and suggest one sharp enhancement (colors to match, accessories, or hairstyle grooming). Maximum 40 words total."
        )
        groq_outfit = call_vision(image_base64, outfit_prompt, timeout=8)
        if groq_outfit and len(groq_outfit.strip()) > 8:
            clean_outfit = clean_simple_outfit_sentences(groq_outfit)
            if clean_outfit:
                return jsonify({
                    "success": True,
                    "analysis": clean_outfit,
                    "recommendations": clean_outfit,
                    "message": clean_outfit
                })
    except Exception as ove:
        print("Groq outfit vision notice:", ove)

    # Primary: Dynamic Groq LLM with visual attributes extracted by OpenCV (< 1s latency)
    try:
        groq_sys = (
            f"You are {persona}, a stylish, thoughtful close friend giving honest advice on your friend's overall appearance. "
            f"Speak naturally like two close, polite friends having a real conversation. "
            f"Never use 'bro', 'buddy', or repetitive slang. "
            f"Provide exactly 2 to 3 complete, simple, and articulate sentences in {lang_info['name']} (maximum 40 words total)."
        )
        groq_advice = call_groq_chat(
            prompt_text,
            system_instruction=groq_sys,
            timeout=6
        )
        if groq_advice:
            cleaned_groq = clean_simple_outfit_sentences(groq_advice)
            if cleaned_groq and len(cleaned_groq) > 8:
                return jsonify({
                    "success": True,
                    "analysis": cleaned_groq,
                    "recommendations": cleaned_groq,
                    "message": cleaned_groq
                })
    except Exception as ge:
        print("Groq analyze image notice:", ge)

    # 3. Resilient fallback advice in simple 2-3 sentences
    fallback_map = {
        'te': f"మీ {cv_info['clothing_color']} దుస్తులు మీకు చాలా బాగున్నాయి. మీ ముఖానికి తగినట్లుగా హెయిర్ సైడ్స్ నీట్‌గా ఉంచితే లుక్ మరింత బాగుంటుంది. దీనికి ఒక సింపుల్ వాచ్ జతచేస్తే మీ లుక్ పరిపూర్ణంగా ఉంటుంది.",
        'kn': f"ನಿಮ್ಮ {cv_info['clothing_color']} ಬಟ್ಟೆ ನಿಮಗೆ ತುಂಬಾ ಚೆನ್ನಾಗಿ ಹೊಂದುತ್ತದೆ. ನಿಮ್ಮ ಮುಖಕ್ಕೆ ಸೈಡ್ಸ್ ನೀಟಾಗಿ ಟ್ರಿಮ್ ಮಾಡಿದ ಹೇರ್‌ಸ್ಟೈಲ್ ಇನ್ನಷ್ಟು ಚೆನ್ನಾಗಿ ಕಾಣಿಸುತ್ತದೆ. ಇದಕ್ಕೆ ಒಂದು ಕ್ಲಾಸಿಕ್ ವಾಚ್ ಸೇರಿಸಿದರೆ ನಿಮ್ಮ ಲುಕ್ ಪರ್ಫೆಕ್ಟ್ ಆಗಿರುತ್ತದೆ.",
        'hi': f"आपके {cv_info['clothing_color']} कपड़े आप पर बहुत अच्छे लग रहे हैं। आपके चेहरे पर साइड्स से ट्रिम की हुई हेयरस्टाइल और भी बढ़िया लगेगी। इसके साथ एक सिंपल क्लासिक घड़ी पहनेंगे तो आपका पूरा लुक एकदम परफेक्ट लगेगा।",
        'ta': f"உங்கள் {cv_info['clothing_color']} ஆடை உங்களுக்கு மிகவும் அழகாகப் பொருந்துகிறது. உங்கள் முகத்திற்கு பக்கவாட்டில் நேர்த்தியான ஹேர்ஸ்டைல் இன்னும் எடுப்பாக இருக்கும். அத்துடன் ஒரு எளிய வாட்ச் அணிந்தால் உங்கள் லுக் அருமையாக இருக்கும்.",
        'en': f"Your {cv_info['clothing_color']} outfit looks great on you. Neatly tapered sides with a textured hairstyle will frame your face nicely. Adding a simple classic watch will complete your stylish look."
    }
    fallback_advice = fallback_map.get(lang, fallback_map['en'])
    return jsonify({
        "success": True,
        "analysis": fallback_advice,
        "recommendations": fallback_advice,
        "message": fallback_advice
    })

@app.route('/api/camera/capture', methods=['POST'])
def api_camera_capture():
    data = request.get_json() or {}
    image_base64 = data.get('image') or data.get('image_base64')
    if not image_base64:
        return jsonify({"success": False, "message": "No camera frame received"}), 400
    clean_b64 = image_base64.split(',')[1] if ',' in image_base64 else image_base64
    try:
        raw_bytes = base64.b64decode(clean_b64, validate=True)
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        decoded_img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if decoded_img is None or decoded_img.size == 0:
            raise ValueError("Empty decoded image")
    except Exception:
        return jsonify({"success": False, "message": "Invalid or unreadable camera frame"}), 400
    return jsonify({"success": True, "status": "captured", "message": "Frame received successfully"})

@app.route('/api/voice', methods=['POST'])
def api_voice():
    data = request.get_json() or {}
    text = data.get('text', '').strip()
    lang = (data.get('active_language') or 'en').lower()
    context = data.get('context', {})
    if not text:
        return jsonify({"success": False, "message": "No voice text received"}), 400
    
    classification = classify_multimodal_intent(text, lang, context)
    return jsonify({
        "success": True,
        "text": text,
        "classification": classification
    })

@app.route('/api/image/generate', methods=['POST'])
def generate_user_image():
    return jsonify({
        "status": "disabled",
        "message": "Image generation feature has been removed. Camera outfit analysis and object vision remain fully active."
    }), 200

# ============================================================
# 4.5. Real-Time Object & Item Identification via Mirror Camera
# ============================================================
@app.route('/api/vision/identify', methods=['POST'])
def identify_camera_object():
    data = request.get_json() or {}
    image_base64 = data.get('image') or data.get('image_base64')
    question = data.get('question') or data.get('prompt') or data.get('text') or "What is this object?"
    detected_label = data.get('detected_label') or data.get('label') or ""
    lang = (data.get('active_language') or data.get('language') or 'en').lower()
    persona = data.get('persona', 'Jarvis')
    lang_info = LANGUAGE_CONFIG.get(lang, LANGUAGE_CONFIG['en'])

    if not image_base64 and not detected_label:
        return jsonify({
            "status": "error",
            "answer": "I couldn't see anything. Please hold the object clearly in front of the mirror camera."
        }), 400

    clean_b64 = image_base64
    if clean_b64 and ',' in clean_b64:
        clean_b64 = clean_b64.split(',')[1]

    img = None
    if clean_b64:
        # Validate base64 image before calling vision models
        try:
            img_bytes = base64.b64decode(clean_b64, validate=True)
            img_arr = np.frombuffer(img_bytes, dtype=np.uint8)
            img = cv2.imdecode(img_arr, cv2.IMREAD_COLOR)
            if img is None or img.size == 0:
                raise ValueError("Empty decoded image")
            if float(np.mean(img)) < 3.0:
                return jsonify({
                    "status": "error",
                    "answer": "The camera frame appears dark or empty. Please uncover the camera or improve lighting."
                }), 400
        except Exception:
            return jsonify({
                "status": "error",
                "answer": "Invalid or unreadable image data. Please hold the object clearly in front of the mirror camera."
            }), 400

        # 0. Primary: High-Accuracy Multimodal AI Vision (Groq Qwen 3.8 27B)
        vision_prompt = (
            f"You are {persona}, an intelligent Smart Mirror visual assistant.\n"
            f"Examine this mirror camera frame carefully. The user is asking: '{question}'.\n"
            f"Identify specifically and accurately what item, object, gadget, fruit, drink, tool, book, accessory, or thing the user is holding up or presenting to the mirror camera.\n"
            f"Respond strictly in {lang_info['name']} ({lang_info.get('native', '')}).\n"
            f"Provide 1 to 2 crisp, friendly, and articulate sentences. Name the exact item clearly, describe its color/finish, and state its practical use. Maximum 30 words total."
        )
        try:
            groq_vis = call_vision(clean_b64, vision_prompt, timeout=8)
            if groq_vis and len(groq_vis.strip()) > 6:
                clean_ans = re.sub(r'[*_~#`"]', '', groq_vis).strip()
                return jsonify({
                    "status": "success",
                    "object_description": clean_ans,
                    "answer": clean_ans,
                    "language": lang,
                    "detected_label": "vision_identified"
                })
        except Exception as ve:
            print("Groq vision primary identification notice:", ve)

    # 1. State-of-the-Art Dual Local Vision Engine (YOLOv8 + MobileNet)
    chosen_label, detections = detect_held_camera_object(img)
    if not chosen_label and detected_label:
        chosen_label = OBJECT_LABEL_MAP.get(detected_label.lower(), detected_label)

    # 2. Extract visual color and finish cues with OpenCV
    color_cues = []
    if img is not None and img.shape[0] > 10 and img.shape[1] > 10:
        try:
            h, w, _ = img.shape
            ch1, ch2 = int(h * 0.2), int(h * 0.8)
            cw1, cw2 = int(w * 0.2), int(w * 0.8)
            center_crop = img[ch1:ch2, cw1:cw2]
            hsv = cv2.cvtColor(center_crop, cv2.COLOR_BGR2HSV)
            val = np.mean(hsv[:, :, 2])
            sat = np.mean(hsv[:, :, 1])
            if val < 65:
                color_cues.append("sleek dark or black finish")
            elif val > 185 and sat < 40:
                color_cues.append("metallic silver or clean light finish")
            elif sat > 90:
                color_cues.append("vibrant colored design")
        except Exception as cv_e:
            print("Color cues extraction notice:", cv_e)

    resolved_item = chosen_label or "handheld item"
    appearance_desc = f"{resolved_item}"
    if color_cues:
        appearance_desc += f" with a {color_cues[0]}"

    # 3. Dynamic Friendly Groq Generation in User's Active Language (< 1s latency)
    prompt_text = (
        f"You are {persona}, talking with a close friend in front of the smart mirror.\n"
        f"Your friend is holding up an item to the camera. The item is clearly identified as a {appearance_desc}.\n"
        f"The friend asks: '{question}'.\n"
        f"In exactly 1 to 2 short, complete, and friendly sentences in {lang_info['name']}, clearly acknowledge and identify the {resolved_item} they are holding. "
        f"Describe its neat appearance or practical use. Speak naturally like two close friends talking in everyday life. "
        f"STRICT RULES: Do NOT use slang, do NOT say 'bro' or 'buddy'. Maximum 25 words total. Must be grammatically complete and accurate."
    )

    try:
        groq_answer = call_groq_chat(
            prompt_text,
            system_instruction=f"You are {persona}, an articulate, friendly close friend who identifies objects for the user in {lang_info['name']}. Always speak in complete, polite sentences.",
            timeout=5
        )
        if groq_answer and len(groq_answer.strip()) > 6:
            clean_ans = re.sub(r'[*_~#`"]', '', groq_answer).strip()
            return jsonify({
                "status": "success",
                "object_description": clean_ans,
                "answer": clean_ans,
                "language": lang,
                "detected_label": resolved_item
            })
    except Exception as ge:
        print("Groq vision identify notice:", ge)

    # 4. Instant Resilient Multilingual Fallback (Never Fail, 0ms Latency)
    native_term = MULTILINGUAL_OBJECT_TERMS.get(resolved_item, {}).get(lang, resolved_item)
    fallback_identify = {
        'kn': f"ನಿಮ್ಮ ಕೈಯಲ್ಲಿರುವ {native_term} ನನಗೆ ಸ್ಪಷ್ಟವಾಗಿ ಕಾಣಿಸುತ್ತಿದೆ. ಇದು ತುಂಬಾ ಅಚ್ಚುಕಟ್ಟಾಗಿದೆ.",
        'hi': f"मुझे आपके हाथ में {native_term} साफ़ दिखाई दे रहा है। यह देखने में काफ़ी अच्छा और उपयोगी है।",
        'te': f"మీ చేతిలోని {native_term} నాకు స్పష్టంగా కనిపిస్తోంది. ఇది చాలా చక్కగా ఉంది.",
        'ta': f"உங்கள் கையில் உள்ள {native_term} தெளிவாகத் தெரிகிறது. இது மிகவும் நேர்த்தியாக உள்ளது.",
        'en': f"I can clearly see the {resolved_item} you are holding. It looks sleek and well kept."
    }
    answer = fallback_identify.get(lang, fallback_identify['en'])
    return jsonify({
        "status": "success",
        "object_description": answer,
        "answer": answer,
        "language": lang,
        "detected_label": resolved_item
    })

# ============================================================
# 4.6. Intelligent Conversational Agent (Gemini 2.5 Flash)
def get_entity_grounding(text: str, history: list = None) -> str:
    if not text:
        return ""
    t = text.lower()

    # 1. NCET Factual Grounding
    if any(k in t for k in ['nagarjuna', 'ncet', 'ನಾಗಾರ್ಜುನ', 'నాగార్జున', 'नागार्जुन']):
        return "Fact Context: Nagarjuna College of Engineering and Technology (NCET) is an autonomous engineering college located in Devanahalli, Bengaluru (Bangalore), Karnataka, near Kempegowda International Airport. It was established in 2001 by Nagarjuna Education Society and is affiliated with Visvesvaraya Technological University (VTU). It is located in Bengaluru, Karnataka (NOT in Andhra Pradesh/Guntur/Hyderabad)."

    # 2. Real-Time Verified Gold and Precious Metals Grounding
    gold_keywords = [
        'gold', '24k', '22k', '18k', 'bullion', 'sovereign', 'silver',
        'ಚಿನ್ನ', 'ಚಿನ್ನದ', 'ಬಂಗಾರ', 'ಬಂಗಾರದ', 'ಬೆಳ್ಳಿ', 'ಬೆಳ್ಳಿಯ',
        'బంగారం', 'బంగారు', 'బంగారము', 'వెండి',
        'सोना', 'सोने', 'स्वर्ण', 'चांदी',
        'தங்கம்', 'தங்க', 'தங்கத்தின்', 'வெள்ளி',
        'സ്വർണ്ണം', 'സ്വർണം', 'സ്വർണ്ണ', 'സ്വർണ്ണത്തിന്റെ', 'വെള്ളി'
    ]
    hist_text = " ".join([h.get("text") or h.get("content") or "" for h in (history or [])[-4:]]).lower()
    is_gold_context = any(k in t for k in gold_keywords) or (
        any(k in hist_text for k in gold_keywords) and
        any(w in t for w in ['yesterday', 'today', 'gram', '10g', 'price', 'rate', 'what about', 'in ', 'cost', 'ಹಿಂದಿನ', 'ನಿನ್ನೆ', 'ನಿನ್ನೆಯ', 'నిన్న', 'నిన్నటి', 'कल', 'நேற்று', 'நேற்றைய', 'இன்று', 'இன்றைய'])
    )
    if is_gold_context:
        cities = ['bangalore', 'bengaluru', 'chennai', 'delhi', 'mumbai', 'hyderabad', 'kolkata', 'pune', 'mysore', 'mangalore', 'kerala', 'jaipur', 'ahmedabad', 'coimbatore', 'vijayawada']
        detected_city = 'bangalore'
        for c in cities:
            if c in t or c in hist_text:
                detected_city = c
                break
        is_yesterday = any(w in t for w in ['yesterday', 'yesterdays', 'ನಿನ್ನೆ', 'ನಿನ್ನೆಯ', 'నిన్న', 'నిన్నటి', 'कल', 'நேற்று', 'நேற்றைய', 'இன்னലെ', 'previous day', 'last day', 'before'])
        try:
            return get_gold_briefing_text(city=detected_city, is_yesterday=is_yesterday)
        except Exception as eg:
            print("[MarketData] Gold grounding error:", eg)

    # 3. Real-Time Verified Stock Market Indices Grounding
    market_keywords = ['sensex', 'nifty', 'stock market', 'share market', 'bse', 'nse', 'dollar', 'usd to inr', 'usdinr']
    if any(k in t for k in market_keywords):
        try:
            indices = fetch_live_market_indices()
            parts = []
            for k, info in indices.items():
                parts.append(f"- {info['name']}: {info['price']} (Change: {info['change']} / {info['change_pct']}%)")
            return "REAL-TIME VERIFIED STOCK INDICES (Live):\n" + "\n".join(parts)
        except Exception as em:
            print("[MarketData] Market indices grounding error:", em)

    return ""

def _offline_local_answer(message, active_language):
    """Handle basic greetings, time/date, and simple math when offline or cloud LLMs are unreachable."""
    m = (message or "").strip().lower()
    # 1. Safe basic arithmetic
    math_m = re.search(r'(\d+(?:\.\d+)?)\s*([+\-*/x×÷])\s*(\d+(?:\.\d+)?)', m)
    if math_m:
        try:
            a = float(math_m.group(1))
            op = math_m.group(2)
            b = float(math_m.group(3))
            res = None
            if op == '+': res = a + b
            elif op == '-': res = a - b
            elif op in ('*', 'x', '×'): res = a * b
            elif op in ('/', '÷') and b != 0: res = a / b
            if res is not None:
                res_str = str(int(res)) if res == int(res) else f"{res:.2f}"
                return f"The answer is {res_str}."
        except Exception:
            pass

    # 2. Local time / date
    now = datetime.datetime.now()
    if any(k in m for k in ['time', 'samaya', 'ಗಂಟೆ', 'समय', 'टाइम']):
        return f"The current time is {now.strftime('%I:%M %p')}."
    if any(k in m for k in ['date', 'today', 'day is it', 'ದಿನಾಂಕ', 'तारीख', 'आज']):
        return f"Today is {now.strftime('%A, %B %d, %Y')}."

    # 3. Greetings
    if any(k in m for k in ['hello', 'hi ', 'hey', 'namaste', 'namaskara', 'good morning', 'good evening', 'ನಮಸ್ಕಾರ', 'नमस्ते']):
        greet = {
            'en': "Hello! I'm listening and ready to help.",
            'kn': "ನಮಸ್ಕಾರ! ನಾನು ಕೇಳುತ್ತಿದ್ದೇನೆ, ಹೇಳಿ.",
            'hi': "नमस्ते! मैं सुन रहा हूँ, बताइए कैसे मदद करूँ?",
            'te': "నమస్కారం! నేను వింటున్నాను, చెప్పండి."
        }
        return greet.get(active_language, greet['en'])
    return None

# ============================================================
def detect_language_switch_intent(message: str):
    """
    Global language-switch detector that works independently of the currently active language.
    Recognizes English and cross-script native language names & switch phrases.
    Returns ('SWITCH', code) | ('CLARIFY_CANADA', None) | (None, None).
    """
    if not message:
        return None, None
    m_low = message.lower().strip()

    # Guard against music/weather/vision/reminder queries
    if any(tok in m_low for tok in ('play ', 'song', 'music', 'weather', 'temperature', 'remind me', 'reminder', 'capital of')):
        return None, None

    if any(p in m_low for p in ("speak in canada", "talk in canada", "change language to canada", "change your language to canada", "respond in canada", "reply in canada")):
        return "SWITCH", "kn"
    if re.search(r'\bswitch to canada\b', m_low):
        return "CLARIFY_CANADA", None

    cross_lang_names = {
        "kn": ("kannada", "kannad", "ಕನ್ನಡ", "ಕన్నಡ", "కన్నడ", "कन्नड़", "कन्नड", "கன்னடம்"),
        "hi": ("hindi", "hind", "हिंदी", "हिन्दी", "ಹಿಂದಿ", "హిందీ", "இந்தி", "ஹிந்தி"),
        "te": ("telugu", "telegu", "తెలుగు", "ತೆಲುಗು", "तेलुगु", "तेलुगू", "தெலுங்கு"),
        "ta": ("tamil", "tamizh", "தமிழ்", "ತಮಿಳು", "తమిళం", "तमिल"),
        "ml": ("malayalam", "മലയാളം", "ಮಲಯಾಳಂ", "మలయాళం", "मलयालम"),
        "mr": ("marathi", "मराठी", "ಮರಾಠಿ", "మరాఠీ"),
        "bn": ("bengali", "bangla", "বাংলা", "ಬೆಂಗಾಲಿ", "బెಂಗಾಲీ", "बंगाली"),
        "en": ("english", "inglish", "angrezi", "ಇಂಗ್ಲಿಷ್", "ಇಂಗ್ಲೀಷ್", "ಆಂಗ್ಲ", "ఇంగ్లీష్", "ఇంగ్లిష్", "ఆంగ్లం", "अंग्रेजी", "अंग्रेज़ी", "इंग्लिश", "ஆங்கிலம்"),
    }
    switch_verbs = (
        "switch to", "switch", "change language", "change your language", "change to",
        "speak in", "talk in", "respond in", "reply in", "answer in", "talk to me in", "speak to me in",
        "speak ", "talk ", "in ",
        "ಮಾತನಾಡು", "ಮಾತನಾಡಿ", "ಮಾತಾಡು", "ಬದಲಾಯಿಸು", "ಸ್ವಿಚ್", "ನಲ್ಲಿ",
        "మాట్లాడు", "మాట్లాడండి", "మార్చు", "స్విచ్", "లో",
        "बोलो", "बोलिए", "बात करो", "बात करें", "बदलो", "स्विच", "में",
        "பேசு", "மாற்று", "தமிழில்", "സംസാരിക്കുക", "മാറ്റുക",
    )
    has_verb = any(v in m_low or v in message for v in switch_verbs)
    if not has_verb:
        return None, None

    for code, names in cross_lang_names.items():
        if any(n in m_low or n in message for n in names):
            return "SWITCH", code
    return None, None


@app.route('/api/agent/chat', methods=['POST'])
def api_agent_chat():
    global SESSION_STATE
    data = request.get_json() or {}
    message = (data.get('message') or data.get('text') or '').strip()
    active_language = (data.get('active_language') or data.get('language') or SESSION_STATE.get('active_language', 'en')).lower()
    persona = data.get('persona', 'Jarvis')
    history = data.get('history') or []
    memory = data.get('memory') or {}

    if not message:
        return jsonify({"status": "error", "message": "No message provided"}), 400

    # 0. Global Language Switch Intent (independent of active_language, runs before search/LLM)
    sw_kind, sw_code = detect_language_switch_intent(message)
    if sw_kind == "CLARIFY_CANADA":
        return jsonify({
            "status": "success",
            "intent": "LANGUAGE_CLARIFY",
            "answer": "Did you mean switch to the Kannada language, or Canada?",
            "language": active_language
        })
    if sw_kind == "SWITCH" and sw_code:
        with _STATE_LOCK:
            SESSION_STATE['active_language'] = sw_code
        target_config = LANGUAGE_CONFIG.get(sw_code, LANGUAGE_CONFIG['en'])
        return jsonify({
            "status": "success",
            "intent": "LANGUAGE_SWITCH",
            "active_language": sw_code,
            "answer": target_config["confirm"],
            "language": sw_code
        })

    # 0. Persistent SQLite Reminder Commands (Works 24/7, even offline, in Asia/Kolkata TZ)
    rem_res = handle_reminder_nl_command(message, session_id=data.get("session_id", "default"))
    if not rem_res and any(ord(c) > 127 for c in message):
        norm_rem_msg = normalize_query_to_english(message)
        if norm_rem_msg and norm_rem_msg != message:
            rem_res = handle_reminder_nl_command(norm_rem_msg, session_id=data.get("session_id", "default"))
    if rem_res and rem_res.get("handled"):
        return jsonify({
            "status": "success",
            "intent": rem_res.get("intent", "REMINDER_ADD"),
            "answer": rem_res.get("answer", ""),
            "reminder": rem_res.get("reminder"),
            "reminders": rem_res.get("reminders"),
            "language": active_language,
        })

    # Normalize non-English factual query to English internally for unified search/grounding
    search_msg = normalize_query_to_english(message)

    with _STATE_LOCK:
        active_entity = SESSION_STATE.get("active_entity", "")
        candidate_ent = extract_entity_candidate(search_msg)
        if candidate_ent and not any(k in search_msg.lower() for k in ['gold', 'nifty', 'sensex', 'weather', 'time', 'date', 'news', 'music', 'song', 'reminder', 'remind']):
            SESSION_STATE["active_entity"] = candidate_ent
            active_entity = candidate_ent

    # Fast response cache for repeated non-personal queries (no history/memory/pronouns/live queries)
    cache_eligible = (
        not history and not memory
        and not any(p in search_msg.lower() for p in ['my ', 'me ', 'i ', 'its ', 'their ', 'time', 'clock', 'weather', 'rain', 'forecast', 'tomorrow', 'today', 'reminder'])
    )
    chat_ck = f"{active_language}:{persona.lower()}:{message.lower()}"
    now_ts = time.time()
    if cache_eligible and chat_ck in _CHAT_RESPONSE_CACHE:
        cached_entry = _CHAT_RESPONSE_CACHE[chat_ck]
        if now_ts - cached_entry["ts"] < _CHAT_CACHE_TTL_SEC:
            return jsonify(cached_entry["payload"])

    # Parallel grounding retrieval (entity DB + weather history/forecast + background web search)
    fut_entity = _CHAT_POOL.submit(get_entity_grounding, search_msg, history=history)
    fut_weather = _CHAT_POOL.submit(
        get_weather_grounding_for_query,
        search_msg,
        lat=data.get('lat'),
        lon=data.get('lon'),
        city=data.get('city')
    )
    should_web = needs_web_search(search_msg)
    fut_web = _CHAT_POOL.submit(search_web_background, search_msg, history=history, active_entity=active_entity) if should_web else None

    grounding = fut_entity.result(timeout=6) or ""
    weather_grounding = fut_weather.result(timeout=6) or ""
    if weather_grounding:
        grounding = f"{grounding}\n{weather_grounding}".strip() if grounding else weather_grounding

    search_meta = None
    is_offline = False
    has_live_market_grounding = "REAL-TIME VERIFIED" in (grounding or "")
    has_verified_search = has_live_market_grounding

    if not has_live_market_grounding and fut_web is not None:
        try:
            search_res = fut_web.result(timeout=8)
            if not search_res.get("online", True):
                is_offline = True
                grounding = (
                    "OFFLINE STATUS: Internet connection is currently unavailable. "
                    "Do NOT invent facts. Politely inform the user that you are offline and cannot verify live/local information right now."
                )
            elif search_res.get("found"):
                has_verified_search = True
                search_ctx = search_res.get("context", "")
                grounding = f"{grounding}\n{search_ctx}".strip() if grounding else search_ctx
                if search_res.get("source_title") or search_res.get("source_url"):
                    search_meta = {
                        "title": search_res.get("source_title"),
                        "url": search_res.get("source_url"),
                        "verified_date": search_res.get("verified_date"),
                        "search_query": search_res.get("search_query"),
                        "sources": search_res.get("sources", [])[:3]
                    }
            elif re.search(r'\b(principal|hod|head of department|village|taluk|tehsil|panchayat|pincode|pin code)\b', search_msg.lower()):
                # Strict anti-fabrication only for unverified local officeholders / obscure villages
                unverified_msg = {
                    'en': "I couldn't verify that information from reliable sources. Please check the official website or provide a clearer name.",
                    'kn': "ವಿಶ್ವಾಸಾರ್ಹ ಮೂಲಗಳಿಂದ ಆ ಮಾಹಿತಿಯನ್ನು ಪರಿಶೀಲಿಸಲು ಸಾಧ್ಯವಾಗಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಅಧಿಕೃತ ವೆಬ್‌ಸೈಟ್ ನೋಡಿ ಅಥವಾ ಸ್ಪಷ್ಟವಾದ ಹೆಸರು ನೀಡಿ.",
                    'hi': "मैं विश्वसनीय स्रोतों से यह जानकारी सत्यापित नहीं कर सका। कृपया आधिकारिक वेबसाइट देखें या स्पष्ट नाम बताएं।",
                    'te': "నమ్మదగిన మూలాల నుండి ఆ సమాచారాన్ని నిర్ధారించలేకపోయాను. దయచేసి అధికారిక వెబ్‌సైట్ చూడండి లేదా స్పష్టమైన పేరు చెప్పండి."
                }.get(active_language, "I couldn't verify that information from reliable sources.")
                return jsonify({
                    "status": "success",
                    "intent": "GENERAL_CHAT",
                    "answer": unverified_msg,
                    "verified": False,
                    "search_query": search_res.get("search_query"),
                    "language": active_language
                })
        except Exception as _ws_err:
            print(f"[WebSearch] Background search notice: {_ws_err}")

    enriched_message = f"{message}\n[{grounding}]" if grounding else message

    lang_info = LANGUAGE_CONFIG.get(active_language, LANGUAGE_CONFIG['en'])
    lang_name = lang_info['name']

    # Auto-detect language switch if user asks in their native script or text
    lang_map = {
        "kannada": "kn", "kannad": "kn", "kn": "kn", "ಕನ್ನಡ": "kn",
        "hindi": "hi", "hind": "hi", "hi": "hi", "हिंदी": "hi",
        "tamil": "ta", "ta": "ta", "தமிழ்": "ta",
        "telugu": "te", "te": "te", "తెలుగు": "te",
        "malayalam": "ml", "ml": "ml", "മലയാളം": "ml",
        "marathi": "mr", "mr": "mr", "मराठी": "mr",
        "bengali": "bn", "bangla": "bn", "bn": "bn", "বাংলা": "bn",
        "english": "en", "en": "en"
    }
    m_low = message.lower()
    # Disambiguate "Speak in Canada" (clearly Kannada) vs ambiguous "Switch to Canada"
    if any(p in m_low for p in ("speak in canada", "talk in canada", "change language to canada", "change your language to canada", "respond in canada", "reply in canada")):
        with _STATE_LOCK:
            SESSION_STATE['active_language'] = 'kn'
        return jsonify({
            "status": "success",
            "intent": "LANGUAGE_SWITCH",
            "active_language": "kn",
            "answer": LANGUAGE_CONFIG['kn']["confirm"],
            "language": "kn"
        })
    if re.search(r'\bswitch to canada\b', m_low):
        return jsonify({
            "status": "success",
            "intent": "LANGUAGE_CLARIFY",
            "answer": "Did you mean switch to the Kannada language, or Canada?",
            "language": active_language
        })

    for name, code in lang_map.items():
        if (
            f"switch to {name}" in m_low
            or f"speak in {name}" in m_low
            or f"talk in {name}" in m_low
            or f"respond in {name}" in m_low
            or f"reply in {name}" in m_low
            or f"answer in {name}" in m_low
            or f"talk to me in {name}" in m_low
            or f"change your language to {name}" in m_low
            or f"change language to {name}" in m_low
            or f"speak {name}" in m_low
            or f"talk {name}" in m_low
            or f"{name}ದಲ್ಲಿ ಮಾತನಾಡು" in message
            or f"{name}ಲ್ಲಿ ಮಾತನಾಡು" in message
            or f"{name} ಮಾತಾಡು" in message
        ):
            with _STATE_LOCK:
                SESSION_STATE['active_language'] = code
            target_config = LANGUAGE_CONFIG.get(code, LANGUAGE_CONFIG['en'])
            return jsonify({
                "status": "success",
                "intent": "LANGUAGE_SWITCH",
                "active_language": code,
                "answer": target_config["confirm"],
                "language": code
            })

    # Auto-detect native script in user message (e.g., Kannada spoken while English is active)
    script_detect = [
        ("kn", len(re.findall(r'[\u0C80-\u0CFF]', message))),
        ("hi", len(re.findall(r'[\u0900-\u097F]', message))),
        ("te", len(re.findall(r'[\u0C00-\u0C7F]', message))),
        ("ta", len(re.findall(r'[\u0B80-\u0BFF]', message))),
        ("ml", len(re.findall(r'[\u0D00-\u0D7F]', message))),
        ("bn", len(re.findall(r'[\u0980-\u09FF]', message))),
    ]
    script_detect.sort(key=lambda x: x[1], reverse=True)
    if script_detect[0][1] >= 2 and script_detect[0][0] != active_language:
        active_language = script_detect[0][0]
        with _STATE_LOCK:
            SESSION_STATE['active_language'] = active_language
        lang_info = LANGUAGE_CONFIG.get(active_language, LANGUAGE_CONFIG['en'])
        lang_name = lang_info['name']

    live_weather_info = (data.get('weather') or data.get('weather_summary') or '').strip()
    weather_context = f"\nCURRENT LIVE LOCAL WEATHER ON MIRROR: {live_weather_info}\nUse this live weather data to give accurate weather info or weather-appropriate outfit advice.\n" if live_weather_info else ""

    system_prompt = (
        f"You are {persona}, a friendly, intelligent, respectful personal assistant inside Smart Mirror Vox. "
        f"Speak in clear, natural, conversational language — concise and helpful (1 to 3 natural sentences, adapting length to complexity, up to 75 words for verified summaries). "
        f"NEVER use the word 'buddy', 'bro', or repetitive slang. Do not repeat the user's question back to them, and do not announce internal operations (like searching or checking databases). "
        f"Active language: {lang_name} ({active_language}, {lang_info.get('native', '')}). Always reply in natural, everyday {lang_name}. "
        f"Remember conversation history for follow-ups ('it', 'there', 'that person', 'its', 'give me an example'). "
        f"You are connected to a live Smart Mirror camera; NEVER say you lack visual access — if the user asks what you see, invite them to show the object or ask 'What do you see' / 'Analyze my outfit' so the camera captures a frame. "
        f"{weather_context}"
        f"Time: {datetime.datetime.now().strftime('%I:%M %p, %A, %b %d, %Y')}. "
        f"Think carefully and answer the user's question clearly, naturally, and helpfully. "
        f"If [REAL-TIME VERIFIED...] or [BACKGROUND VERIFIED SEARCH RESULTS...] data is in the user message, use those verified facts (override any older training knowledge), preserve exact proper names, dates, and numbers accurately when translating into {lang_name} (transliterate person names naturally into the {lang_name} script — e.g., 'D. K. Shivakumar' as 'ಡಿ. ಕೆ. ಶಿವಕುಮಾರ್' in Kannada — without mixing English unnecessarily), cite the source name naturally, and NEVER output raw URLs, JSON, or markdown links. "
        f"If AMBIGUITY NOTICE appears, ask the user which district, state, or person they mean. If sources conflict, mention both. "
        f"NCET (Nagarjuna College of Engineering and Technology) is in Devanahalli, Bengaluru, Karnataka (VTU). "
        f"Return JSON only: {{\"intent\":\"GENERAL_CHAT\"|\"MUSIC_PLAY\"|\"IMAGE_OUTFIT\"|\"OBJECT_IDENTIFY\"|\"TRIP_PLAN\"|\"REMINDER_ADD\"|\"WEATHER_CITY\",\"answer\":\"reply in {lang_name}\",\"song_query\":null,\"subject\":null,\"learned_preference\":null,\"reminder_text\":null,\"city\":null}}"
    )

    user_turn_text = f"Language: {lang_name} ({active_language})\nUser Spoken: {enriched_message}"

    contents = []
    if memory:
        contents.append({"parts": [{"text": f"User Profile & Preferences: {json.dumps(memory)}"}]})
    for h in history[-8:]:
        role = "user" if h.get("role") == "user" else "model"
        text = h.get("text") or h.get("content") or ""
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})
    contents.append({"role": "user", "parts": [{"text": user_turn_text}]})

    def _clean_answer_text(raw_ans: str) -> str:
        if not raw_ans:
            return ""
        s = re.sub(r'<think>[\s\S]*?</think>', '', raw_ans, flags=re.IGNORECASE)
        s = re.sub(r'\[([^\]]+)\]\((https?:\/\/[^\)]+)\)', r'\1', s)
        s = re.sub(r'https?:\/\/\S+', '', s)
        s = re.sub(r',?\s*\bbuddy\b([!.,?]*)', r'\1', s, flags=re.IGNORECASE)
        return re.sub(r'\s+', ' ', s).strip()

    def _extract_json_or_answer(raw_str: str) -> dict:
        if not raw_str:
            return {"intent": "GENERAL_CHAT", "answer": ""}
        cleaned = re.sub(r'<think>[\s\S]*?</think>', '', raw_str, flags=re.IGNORECASE).strip()
        try:
            obj = json.loads(cleaned)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
        m_match = re.search(r'\{[\s\S]*\}', cleaned)
        if m_match:
            try:
                obj = json.loads(m_match.group(0))
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
        # Handle truncated JSON cleanly (extract "answer" and "intent" without leaking raw JSON)
        m_ans = re.search(r'"answer"\s*:\s*"((?:\\.|[^"\\])*)"', cleaned, re.DOTALL)
        if m_ans:
            ans_txt = m_ans.group(1).replace('\\"', '"').replace('\\n', ' ').replace('\\\\', '\\').strip()
            m_int = re.search(r'"intent"\s*:\s*"([A-Z_]+)"', cleaned)
            return {"intent": m_int.group(1) if m_int else "GENERAL_CHAT", "answer": ans_txt}
        # Strip any accidental JSON wrapper prefix if still present
        if cleaned.lstrip().startswith('{'):
            return {"intent": "GENERAL_CHAT", "answer": "Could you please rephrase that?"}
        return {"intent": "GENERAL_CHAT", "answer": cleaned}

    # 1. Primary High-Speed Agent: Groq LLM with fast gpt-oss-20b/120b routing, memory & pooled connection
    try:
        groq_resp = call_groq_chat(
            prompt=user_turn_text,
            system_instruction=system_prompt,
            json_mode=False,
            timeout=6,
            model="openai/gpt-oss-120b" if has_verified_search else "openai/gpt-oss-20b",
            messages_history=history[-8:],
            max_tokens=900 if grounding else 700,
            temperature=0.1 if has_verified_search else 0.7,
            memory=memory
        )
        if groq_resp:
            parsed = _extract_json_or_answer(groq_resp)
            resp_payload = {
                "status": "success",
                "intent": parsed.get("intent", "GENERAL_CHAT"),
                "answer": _clean_answer_text(parsed.get("answer", "")),
                "song_query": parsed.get("song_query"),
                "subject": parsed.get("subject"),
                "learned_preference": parsed.get("learned_preference"),
                "reminder_text": parsed.get("reminder_text"),
                "city": parsed.get("city"),
                "language": active_language
            }
            if search_meta:
                resp_payload["source"] = search_meta
            if cache_eligible and resp_payload.get("answer"):
                if len(_CHAT_RESPONSE_CACHE) > 80:
                    _CHAT_RESPONSE_CACHE.clear()
                _CHAT_RESPONSE_CACHE[chat_ck] = {"ts": time.time(), "payload": resp_payload}
            return jsonify(resp_payload)
    except Exception as ge:
        print(f"Groq chat agent error: {ge}")

    # 2. Gemini Fallback
    if GEMINI_KEY:
        try:
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": contents,
                "generationConfig": {"responseMimeType": "application/json"}
            }
            data_bytes = json.dumps(payload).encode('utf-8')
            for model in GEMINI_MODELS:
                try:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}"
                    req = urllib.request.Request(url, headers={'Content-Type': 'application/json'}, data=data_bytes)
                    res = urllib.request.urlopen(req, timeout=6)
                    resp_data = json.loads(res.read().decode('utf-8'))
                    raw_text = resp_data.get('candidates', [{}])[0].get('content', {}).get('parts', [{}])[0].get('text', '').strip()
                    if raw_text:
                        parsed = json.loads(raw_text)
                        return jsonify({
                            "status": "success",
                            "intent": parsed.get("intent", "GENERAL_CHAT"),
                            "answer": parsed.get("answer", ""),
                            "song_query": parsed.get("song_query"),
                            "subject": parsed.get("subject"),
                            "learned_preference": parsed.get("learned_preference"),
                            "language": active_language
                        })
                except Exception:
                    continue
        except Exception:
            pass

    if grounding and not is_offline and "BACKGROUND SEARCH RESULT:" not in grounding:
        resp_fb = {
            "status": "success",
            "intent": "GENERAL_CHAT",
            "answer": grounding,
            "language": active_language
        }
        if search_meta:
            resp_fb["source"] = search_meta
        return jsonify(resp_fb)

    # 4. Offline / Local Graceful Fallback
    local_ans = _offline_local_answer(message, active_language)
    if local_ans:
        return jsonify({
            "status": "success",
            "intent": "GENERAL_CHAT",
            "answer": local_ans,
            "language": active_language,
            "offline": is_offline
        })

    if is_offline:
        offline_answers = {
            'en': "I'm currently offline, so I can't access live online information right now. I can still help with time, basic math, music, camera, and mirror controls.",
            'kn': "ನಾನು ಈಗ ಆಫ್‌ಲೈನ್‌ನಲ್ಲಿದ್ದೇನೆ, ಆದ್ದರಿಂದ ಆನ್‌ಲೈನ್ ಮಾಹಿತಿ ತರಲು ಸಾಧ್ಯವಾಗುತ್ತಿಲ್ಲ. ಆದರೆ ಸಮಯ, ಸರಳ ಗಣಿತ, ಸಂಗೀತ ಮತ್ತು ಕ್ಯಾಮೆರಾ ನಿಯಂತ್ರಣದಲ್ಲಿ ಸಹಾಯ ಮಾಡಬಲ್ಲೆ.",
            'hi': "मैं अभी ऑफ़लाइन हूँ, इसलिए लाइव ऑनलाइन जानकारी नहीं ला सकता। लेकिन मैं समय, सरल गणित, संगीत और मिरर कंट्रोल में मदद कर सकता हूँ।",
            'te': "నేను ప్రస్తుతం ఆఫ్‌లైన్‌లో ఉన్నాను, కాబట్టి లైవ్ ఆన్‌లైన్ సమాచారం తీసుకురాలేను. కానీ సమయం, సాధారణ గణితం మరియు మ్యూజిక్‌లో సహాయం చేయగలను."
        }
        return jsonify({
            "status": "success",
            "intent": "GENERAL_CHAT",
            "answer": offline_answers.get(active_language, offline_answers['en']),
            "language": active_language,
            "offline": True
        })

    fallback_answers = {
        'en': "I'm right here! What would you like to explore or do next?",
        'kn': "ನಾನು ಇಲ್ಲೇ ಇದ್ದೇನೆ! ಮುಂದೆ ಏನು ಮಾಡೋಣ?",
        'te': "నేను ఇక్కడే ఉన్నాను! తదుపరి ఏం చేద్దాం?",
        'hi': "मैं यहीं हूँ! आगे क्या करना चाहेंगे?"
    }
    return jsonify({
        "status": "success",
        "intent": "GENERAL_CHAT",
        "answer": fallback_answers.get(active_language, fallback_answers['en']),
        "language": active_language
    })

# ============================================================
# 5. Serve Frontend
# ============================================================
@app.after_request
def add_cache_headers(response):
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

def _geocode_place(query: str):
    """Geocode a city/place via OpenStreetMap Nominatim."""
    if not query:
        return None
    try:
        url = f"https://nominatim.openstreetmap.org/search?format=json&limit=1&q={urllib.parse.quote(query)}"
        req = urllib.request.Request(url, headers={"User-Agent": "SmartMirror-Vox/1.0 (trip-planner)"})
        with urllib.request.urlopen(req, timeout=6) as res:
            items = json.loads(res.read().decode("utf-8"))
            if items:
                return {
                    "name": items[0].get("display_name", query).split(",")[0].strip(),
                    "full_name": items[0].get("display_name", query),
                    "lat": float(items[0]["lat"]),
                    "lon": float(items[0]["lon"])
                }
    except Exception as ge:
        print(f"Geocode error for {query}: {ge}")
    return None

def _haversine_km(lat1, lon1, lat2, lon2):
    import math
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * R * math.asin(math.sqrt(a)), 1)

def _format_osrm_step(step):
    man = step.get("maneuver", {})
    m_type = (man.get("type") or "continue").replace("_", " ").title()
    mod = (man.get("modifier") or "").replace("_", " ").strip()
    road = (step.get("name") or "").strip()
    dist_m = step.get("distance", 0)
    dist_str = f"{dist_m/1000:.1f} km" if dist_m >= 1000 else f"{int(round(dist_m))} m"
    if m_type.lower() == "arrive":
        return f"Arrive at destination ({dist_str})"
    if m_type.lower() == "depart":
        return f"Head {mod or 'forward'}" + (f" on {road}" if road else "") + f" ({dist_str})"
    turn = f"{m_type} {mod}".strip()
    return f"{turn}" + (f" onto {road}" if road else "") + f" ({dist_str})"

@app.route('/api/trip/plan', methods=['POST'])
def api_trip_plan():
    data = request.get_json() or {}
    origin_q = (data.get('origin') or 'Bengaluru').strip()
    dest_q = (data.get('destination') or '').strip()
    natural_query = (data.get('query') or '').strip()
    days = max(1, min(14, int(data.get('days') or 3)))
    travelers = max(1, min(20, int(data.get('travelers') or 2)))
    budget_style = (data.get('budget_style') or 'standard').strip().lower()
    transport = (data.get('transport') or 'car').strip().lower()
    requirements = (data.get('requirements') or '').strip()
    lang = (data.get('active_language') or data.get('language') or 'en').lower()
    persona = data.get('persona', 'Jarvis')
    lang_info = LANGUAGE_CONFIG.get(lang, LANGUAGE_CONFIG['en'])

    budget_cap_inr = data.get('budget_cap_inr')

    # Always extract complete trip parameters when natural_query is provided
    if natural_query:
        extract_prompt = (
            f"Extract ALL trip details from: '{natural_query}'. "
            f"Defaults if omitted: origin='{origin_q}', days={days}, travelers={travelers}, budget_style='{budget_style}', transport='{transport}', budget_cap_inr=null, requirements=''. "
            f"Return JSON only: {{\"origin\":\"city\",\"destination\":\"city\",\"days\":3,\"travelers\":2,\"budget_style\":\"budget|standard|luxury\",\"transport\":\"car|bus|train|flight\",\"budget_cap_inr\":null,\"requirements\":\"all specific preferences/places/food/activities\"}}"
        )
        raw_ext = call_groq_chat(prompt=extract_prompt, json_mode=False, timeout=5, max_tokens=180)
        try:
            m_ext = re.search(r'\{.*\}', raw_ext, re.DOTALL)
            ext = json.loads(m_ext.group(0) if m_ext else raw_ext)
            origin_q = (ext.get("origin") or origin_q).strip()
            dest_q = (ext.get("destination") or dest_q).strip()
            days = max(1, min(14, int(ext.get("days") or days)))
            travelers = max(1, min(20, int(ext.get("travelers") or travelers)))
            budget_style = (ext.get("budget_style") or budget_style).lower()
            transport = (ext.get("transport") or transport).lower()
            if ext.get("budget_cap_inr"):
                budget_cap_inr = int(ext.get("budget_cap_inr"))
            requirements = (ext.get("requirements") or requirements).strip()
        except Exception as ext_err:
            print("Trip extract notice:", ext_err)

    if not dest_q:
        return jsonify({"status": "error", "message": "Please provide a destination city or place to plan your trip."}), 400

    origin_geo = _geocode_place(origin_q)
    dest_geo = _geocode_place(dest_q)
    if not origin_geo or not dest_geo:
        return jsonify({
            "status": "error",
            "message": f"Could not locate '{origin_q if not origin_geo else dest_q}' on the map. Please try a clearer city or place name."
        }), 400

    # Real OSRM road routing for distance, duration, polyline & turn-by-turn directions
    route_coords = [[origin_geo["lat"], origin_geo["lon"]], [dest_geo["lat"], dest_geo["lon"]]]
    distance_km = _haversine_km(origin_geo["lat"], origin_geo["lon"], dest_geo["lat"], dest_geo["lon"])
    duration_mins = int(round((distance_km / 60.0) * 60))
    directions = [f"Travel from {origin_geo['name']} to {dest_geo['name']} ({distance_km} km)"]
    route_mode = "estimated"

    if transport != "flight":
        try:
            osrm_url = (
                f"https://router.project-osrm.org/route/v1/driving/"
                f"{origin_geo['lon']},{origin_geo['lat']};{dest_geo['lon']},{dest_geo['lat']}"
                f"?overview=full&geometries=geojson&steps=true"
            )
            osrm_req = urllib.request.Request(osrm_url, headers={"User-Agent": "SmartMirror-Vox/1.0"})
            with urllib.request.urlopen(osrm_req, timeout=7) as r_res:
                r_data = json.loads(r_res.read().decode("utf-8"))
                routes = r_data.get("routes") or []
                if routes:
                    rt = routes[0]
                    distance_km = round(rt.get("distance", 0) / 1000.0, 1)
                    duration_mins = max(1, int(round(rt.get("duration", 0) / 60.0)))
                    geom_coords = rt.get("geometry", {}).get("coordinates", [])
                    if geom_coords:
                        # Convert [lon, lat] -> [lat, lon] for Leaflet
                        step_stride = max(1, len(geom_coords) // 180)
                        route_coords = [[c[1], c[0]] for c in geom_coords[::step_stride]]
                        if route_coords[-1] != [geom_coords[-1][1], geom_coords[-1][0]]:
                            route_coords.append([geom_coords[-1][1], geom_coords[-1][0]])
                    legs = rt.get("legs") or []
                    if legs:
                        raw_steps = legs[0].get("steps") or []
                        formatted = [_format_osrm_step(s) for s in raw_steps if s.get("distance", 0) > 50 or s.get("maneuver", {}).get("type") in ("depart", "arrive")]
                        if formatted:
                            directions = formatted[:14]
                    route_mode = "road"
        except Exception as re_err:
            print("OSRM routing notice:", re_err)

    hrs = duration_mins // 60
    mins = duration_mins % 60
    duration_text = f"{hrs} hr {mins} min" if hrs > 0 else f"{mins} min"

    # Generate tailored budget & day-by-day itinerary in INR using Groq (json_mode=False avoids 400 validation stalls)
    cap_note = f"Target total budget cap: ₹{budget_cap_inr:,} INR (keep total close to or within this cap). " if budget_cap_inr else ""
    plan_prompt = (
        f"You are {persona}, an expert travel & lifestyle concierge. Create a realistic, specific trip plan and budget in INR.\n"
        f"Route: {origin_geo['name']} to {dest_geo['name']} ({distance_km} km, ~{duration_text} by {transport}).\n"
        f"Trip: {days} day(s), {travelers} traveler(s), tier: {budget_style}. {cap_note}"
        f"User requirements (MUST address all of these specifically): {requirements or 'sightseeing, local food, comfortable stay'}.\n"
        f"Language for text fields: {lang_info['name']} ({lang_info.get('native', '')}).\n"
        f"Return ONLY valid JSON (no markdown):\n"
        f"{{\n"
        f'  "summary": "2 friendly sentences summarizing the trip, distance, key highlights, and total estimated budget in {lang_info["name"]}",\n'
        f'  "budget_inr": {{\n'
        f'    "transport": 0,\n'
        f'    "stay": 0,\n'
        f'    "food": 0,\n'
        f'    "activities": 0,\n'
        f'    "misc": 0,\n'
        f'    "total": 0,\n'
        f'    "per_person": 0\n'
        f'  }},\n'
        f'  "itinerary": [\n'
        f'    {{"day": 1, "title": "specific day title", "morning": "specific places", "afternoon": "specific food/places", "evening": "specific evening plan"}}\n'
        f'  ],\n'
        f'  "packing_tips": ["tip 1", "tip 2", "tip 3"]\n'
        f"}}"
    )

    ai_plan = None
    raw_plan = call_groq_chat(prompt=plan_prompt, json_mode=False, timeout=10, max_tokens=950)
    if raw_plan:
        try:
            ai_plan = json.loads(raw_plan)
        except Exception:
            m = re.search(r'\{.*\}', raw_plan, re.DOTALL)
            if m:
                try:
                    ai_plan = json.loads(m.group(0))
                except Exception:
                    pass

    # Deterministic realistic INR budget fallback if LLM JSON failed
    if not isinstance(ai_plan, dict) or "budget_inr" not in ai_plan:
        tier_mult = {"budget": 0.7, "standard": 1.0, "luxury": 2.2}.get(budget_style, 1.0)
        b_trans = int(round(max(800, distance_km * 12 * (1.5 if transport == "flight" else 1.0)) * (1 if transport == "car" else travelers * 0.55)))
        b_stay = int(round(1800 * tier_mult * max(1, days - 1) * max(1, (travelers + 1) // 2)))
        b_food = int(round(750 * tier_mult * days * travelers))
        b_act = int(round(500 * tier_mult * days * travelers))
        b_misc = int(round(350 * tier_mult * days * travelers))
        b_tot = b_trans + b_stay + b_food + b_act + b_misc
        ai_plan = {
            "summary": f"Your {days}-day {budget_style} trip from {origin_geo['name']} to {dest_geo['name']} is {distance_km} km (~{duration_text}). Estimated total budget for {travelers} traveler(s) is ₹{b_tot:,}.",
            "budget_inr": {
                "transport": b_trans,
                "stay": b_stay,
                "food": b_food,
                "activities": b_act,
                "misc": b_misc,
                "total": b_tot,
                "per_person": int(round(b_tot / travelers))
            },
            "itinerary": [
                {"day": d, "title": f"Day {d} in {dest_geo['name']}", "morning": f"Explore key highlights of {dest_geo['name']}.", "afternoon": "Enjoy local cuisine and scenic viewpoints.", "evening": "Evening walk and dinner."}
                for d in range(1, days + 1)
            ],
            "packing_tips": ["Comfortable breathable layers", "Walking shoes & sunglasses", "Power bank & hydration bottle"]
        }

    return jsonify({
        "status": "success",
        "origin": origin_geo,
        "destination": dest_geo,
        "distance_km": distance_km,
        "duration_mins": duration_mins,
        "duration_text": duration_text,
        "route_mode": route_mode,
        "transport": transport,
        "days": days,
        "travelers": travelers,
        "budget_style": budget_style,
        "requirements": requirements,
        "route_coords": route_coords,
        "directions": directions,
        "summary": ai_plan.get("summary", ""),
        "budget_inr": ai_plan.get("budget_inr", {}),
        "itinerary": ai_plan.get("itinerary", []),
        "packing_tips": ai_plan.get("packing_tips", [])
    })

@app.route('/favicon.ico')
def favicon():
    return '', 204

@app.route('/')
def index():
    for name in ['index.html', 'mirror.html']:
        path = os.path.join(BASE_DIR, name)
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                return f.read()
    return "mirror.html not found!"


@app.route('/api/weather/history', methods=['GET'])
def api_weather_history():
    try:
        lat = float(request.args.get('lat', 12.9716))
        lon = float(request.args.get('lon', 77.5946))
        city = request.args.get('city', 'Local Area')
        today = datetime.date.today()
        start_date = request.args.get('start_date') or (today - datetime.timedelta(days=7)).isoformat()
        end_date = request.args.get('end_date') or (today - datetime.timedelta(days=1)).isoformat()
        res = fetch_and_store_historical_weather(lat, lon, start_date, end_date, city=city)
        return jsonify({"status": "success", **res})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400


@app.route('/api/weather/forecast', methods=['GET'])
def api_weather_forecast():
    try:
        lat = float(request.args.get('lat', 12.9716))
        lon = float(request.args.get('lon', 77.5946))
        city = request.args.get('city', 'Local Area')
        days = int(request.args.get('days', 7))
        res = fetch_forecast_weather(lat, lon, days=days, city=city)
        return jsonify({"status": "success", **res})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400


@app.route('/api/weather/current', methods=['GET'])
def api_weather_current():
    try:
        city_q = (request.args.get('city') or '').strip()
        lat_s = request.args.get('lat')
        lon_s = request.args.get('lon')
        force_refresh = request.args.get('refresh') in ('1', 'true', 'yes')
        lat = float(lat_s) if lat_s not in (None, '', 'null') else None
        lon = float(lon_s) if lon_s not in (None, '', 'null') else None

        if lat is not None and lon is not None:
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                return jsonify({"status": "error", "message": "Invalid coordinates"}), 400
            if not city_q or city_q.upper() in ("LOCAL AREA", "MY LOCATION"):
                rev = reverse_geocode_coords(lat, lon)
                city_q = rev.get("display") or "Local Area"

        if city_q and (lat is None or lon is None):
            geo = geocode_city_name(city_q)
            if not geo:
                return jsonify({"status": "error", "message": f"City '{city_q}' not found"}), 404
            lat, lon, city_q = geo

        if lat is None or lon is None:
            pref = get_preferred_location()
            if pref:
                lat, lon, city_q = pref["lat"], pref["lon"], pref["city"]
            else:
                return jsonify({"status": "needs_location", "message": "No preferred location saved"}), 200

        res = fetch_current_and_forecast_weather(lat, lon, city=city_q or "Local Area", days=5, force_refresh=force_refresh)
        return jsonify({"status": "success", **res})
    except ValueError as ve:
        return jsonify({"status": "error", "message": str(ve)}), 400
    except Exception as e:
        print(f"[Weather] /api/weather/current error: {e}")
        return jsonify({"status": "error", "message": "Weather temporarily unavailable."}), 503


@app.route('/api/weather/refresh', methods=['POST'])
def api_weather_refresh():
    try:
        data = request.get_json(silent=True) or {}
        lat = data.get('lat')
        lon = data.get('lon')
        city = (data.get('city') or '').strip()
        if lat is not None and lon is not None:
            lat, lon = float(lat), float(lon)
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                return jsonify({"status": "error", "message": "Invalid coordinates"}), 400
        elif city:
            geo = geocode_city_name(city)
            if not geo:
                return jsonify({"status": "error", "message": f"City '{city}' not found"}), 404
            lat, lon, city = geo
        else:
            pref = get_preferred_location()
            if not pref:
                return jsonify({"status": "needs_location", "message": "No preferred location saved"}), 200
            lat, lon, city = pref["lat"], pref["lon"], pref["city"]
        res = fetch_current_and_forecast_weather(lat, lon, city=city or "Local Area", days=5, force_refresh=True)
        return jsonify({"status": "success", **res})
    except Exception as e:
        print(f"[Weather] /api/weather/refresh error: {e}")
        return jsonify({"status": "error", "message": "Weather temporarily unavailable."}), 503


@app.route('/api/weather/location', methods=['GET', 'POST', 'DELETE'])
def api_weather_location():
    if request.method == 'GET':
        pref = get_preferred_location()
        return jsonify({"status": "success", "location": pref})
    if request.method == 'DELETE':
        clear_preferred_location()
        return jsonify({"status": "success", "location": None})
    data = request.get_json() or {}
    city = (data.get('city') or '').strip()
    lat = data.get('lat')
    lon = data.get('lon')
    source = data.get('source', 'manual')
    if lat is not None and lon is not None:
        try:
            lat, lon = float(lat), float(lon)
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Invalid coordinates"}), 400
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return jsonify({"status": "error", "message": "Coordinates out of range"}), 400
        if not city or city.upper() in ("MY LOCATION", "LOCAL AREA"):
            rev = reverse_geocode_coords(lat, lon)
            city = rev.get("display") or "Local Area"
    elif city:
        geo = geocode_city_name(city)
        if not geo:
            return jsonify({"status": "error", "message": f"Could not find city '{city}'"}), 404
        lat, lon, city = geo
    if lat is None or lon is None:
        return jsonify({"status": "error", "message": "Latitude and longitude or valid city required"}), 400
    saved = save_preferred_location(city or "Local Area", float(lat), float(lon), source=source)
    return jsonify({"status": "success", "location": saved})


@app.route('/api/reminders', methods=['GET', 'POST'])
def api_reminders():
    try:
        if request.method == 'GET':
            scope = (request.args.get('scope') or 'pending').strip().lower()
            target_date = (request.args.get('date') or '').strip() or None
            items = list_reminders(scope=scope, target_date=target_date)
            return jsonify({"status": "success", "reminders": items})
        data = request.get_json(silent=True) or {}
        nl_text = (data.get('text') or '').strip()
        if nl_text:
            sess_id = data.get("session_id", "default")
            res = handle_reminder_nl_command(nl_text, session_id=sess_id)
            if not res and any(ord(c) > 127 for c in nl_text):
                norm_nl = normalize_query_to_english(nl_text)
                if norm_nl and norm_nl != nl_text:
                    res = handle_reminder_nl_command(norm_nl, session_id=sess_id)
            if res and res.get("handled"):
                return jsonify({"status": "success", **res})
            return jsonify({
                "status": "success",
                "handled": True,
                "intent": "REMINDER_CLARIFY",
                "answer": "Please tell me what you'd like to be reminded about and the time, for example: 'Remind me to study at 6 PM'."
            })
        title = (data.get('title') or '').strip()
        r_date = (data.get('reminder_date') or '').strip()
        r_time = (data.get('reminder_time') or '').strip()
        if not title or not r_date or not r_time:
            return jsonify({"status": "error", "message": "title, reminder_date, and reminder_time are required"}), 400
        rec = create_reminder(
            title=title,
            reminder_date=r_date,
            reminder_time=r_time,
            description=data.get('description', ''),
            recurrence=data.get('recurrence', 'none'),
        )
        return jsonify({"status": "success", "reminder": rec}), 201
    except ValueError as ve:
        return jsonify({"status": "error", "message": str(ve)}), 400
    except Exception as e:
        print(f"[Reminders] /api/reminders error: {e}")
        return jsonify({"status": "error", "message": "Reminder service error."}), 500


@app.route('/api/reminders/today', methods=['GET'])
def api_reminders_today():
    try:
        items = list_reminders(scope='today')
        return jsonify({"status": "success", "reminders": items})
    except Exception as e:
        print(f"[Reminders] /api/reminders/today error: {e}")
        return jsonify({"status": "error", "message": "Unable to load today's reminders."}), 500


@app.route('/api/reminders/upcoming', methods=['GET'])
def api_reminders_upcoming():
    try:
        items = list_reminders(scope='upcoming')
        return jsonify({"status": "success", "reminders": items})
    except Exception as e:
        print(f"[Reminders] /api/reminders/upcoming error: {e}")
        return jsonify({"status": "error", "message": "Unable to load upcoming reminders."}), 500


@app.route('/api/reminders/<int:rid>', methods=['PUT', 'PATCH', 'DELETE'])
def api_reminder_item(rid):
    try:
        if request.method == 'DELETE':
            rec = delete_reminder(reminder_id=rid)
            if not rec:
                return jsonify({"status": "error", "message": "Reminder not found"}), 404
            return jsonify({"status": "success", "reminder": rec})
        data = request.get_json(silent=True) or {}
        rec = reschedule_reminder(
            reminder_id=rid,
            new_date=data.get('reminder_date'),
            new_time=data.get('reminder_time'),
            new_title=data.get('title'),
        )
        if not rec:
            return jsonify({"status": "error", "message": "Reminder not found"}), 404
        return jsonify({"status": "success", "reminder": rec})
    except ValueError as ve:
        return jsonify({"status": "error", "message": str(ve)}), 400
    except Exception as e:
        print(f"[Reminders] /api/reminders/{rid} error: {e}")
        return jsonify({"status": "error", "message": "Reminder update failed."}), 500


@app.route('/api/reminders/<int:rid>/complete', methods=['POST', 'PATCH'])
def api_reminder_complete(rid):
    try:
        rec = complete_reminder(reminder_id=rid)
        if not rec:
            return jsonify({"status": "error", "message": "Reminder not found"}), 404
        return jsonify({"status": "success", "reminder": rec})
    except Exception as e:
        print(f"[Reminders] /api/reminders/{rid}/complete error: {e}")
        return jsonify({"status": "error", "message": "Unable to complete reminder."}), 500


@app.route('/api/reminders/cancel-today', methods=['POST'])
def api_reminders_cancel_today():
    try:
        cnt = cancel_reminders_for_date()
        return jsonify({"status": "success", "cancelled_count": cnt})
    except Exception as e:
        print(f"[Reminders] /api/reminders/cancel-today error: {e}")
        return jsonify({"status": "error", "message": "Unable to cancel today's reminders."}), 500


@app.route('/api/reminders/notifications', methods=['GET'])
def api_reminder_notifications():
    try:
        notifs = pop_undelivered_notifications()
        return jsonify({"status": "success", "notifications": notifs})
    except Exception as e:
        print(f"[Reminders] /api/reminders/notifications error: {e}")
        return jsonify({"status": "error", "message": "Unable to fetch notifications."}), 500


@app.route('/api/health')
def api_health():
    return jsonify({
        "status": "healthy",
        "service": "SmartMirror-Vox Backend",
        "groq": bool(GROQ_KEY),
        "yolo": GLOBAL_YOLO_MODEL is not None,
        "mobilenet": GLOBAL_MOBILENET_MODEL is not None
    })

if __name__ == '__main__':
    start_reminder_scheduler()
    print("==================================================")
    print("[*] SmartMirror-Vox Flask Backend running on http://127.0.0.1:5000")
    print("==================================================")
    app.run(host='0.0.0.0', port=5000, debug=False)
