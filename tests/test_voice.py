import os
import subprocess
import urllib.parse
import requests

BASE_URL = "http://127.0.0.1:5000"
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_frontend_js_syntax():
    js_check = os.path.join(ROOT_DIR, "tests", "_tmp_check.js")
    cmd = (
        f'const fs=require("fs");'
        f'const html=fs.readFileSync({os.path.join(ROOT_DIR, "index.html")!r},"utf8");'
        f'const scripts=[...html.matchAll(/<script[^>]*>([\\s\\S]*?)<\\/script>/gi)].map(m=>m[1]).filter(s=>s.trim());'
        f'fs.writeFileSync({js_check!r}, scripts.join("\\n;\\n"));'
    )
    subprocess.run(["node", "-e", cmd], check=True)
    try:
        res = subprocess.run(["node", "--check", js_check], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
    finally:
        if os.path.exists(js_check):
            os.remove(js_check)


def test_stop_intent_and_echo_filter_logic():
    script = r'''
const fs = require("fs");
const html = fs.readFileSync(process.argv[1], "utf8");
const stopMatch = html.match(/function isStopConversationIntent\(rawText\)\s*\{[\s\S]*?\n  \}/);
const echoMatch = html.match(/function isAcousticEcho\(rawHeard\)\s*\{[\s\S]*?\n  \}/);
const incMatch = html.match(/function isSentenceIncomplete\(text\)\s*\{[\s\S]*?\n  \}/);
if (!stopMatch || !echoMatch || !incMatch) throw new Error("Missing voice helper");
const code = `
  let isSpeakingAudio = true;
  let conversationState = "SPEAKING";
  let lastAssistantSpokenClean = "the weather in bengaluru today is 28 degrees";
  let lastAssistantSpokenTime = Date.now() - 12000;
  let recentAssistantSpokenHistory = ["ಬೆಂಗಳೂರಿನಲ್ಲಿ ಹವಾಮಾನ ಚೆನ್ನಾಗಿದೆ"];
  function isAssistantSpeakingNow() { return Boolean(isSpeakingAudio || conversationState === "SPEAKING"); }
  function isMusicStopIntent() { return false; }
  function isCloseImageIntent() { return false; }
  ${stopMatch[0]}
  ${echoMatch[0]}
  ${incMatch[0]}
  return { isStopConversationIntent, isAcousticEcho, isSentenceIncomplete };
`;
const api = (new Function(code))();
for (const fp of ["database connection error", "where is the bus stop", "listen to Telugu songs", "cancel my reminder", "enough sleep", "do not stop"]) {
  if (api.isStopConversationIntent(fp) !== false) throw new Error("False positive: " + fp);
}
for (const tp of ["stop", "stop talking", "be quiet", "ನಿಲ್ಲಿಸು", "रुको", "ఆపు", "நிறுத்து", "നിർത്ത്"]) {
  if (api.isStopConversationIntent(tp) !== true) throw new Error("Missed stop: " + tp);
}
if (api.isAcousticEcho("weather in bengaluru today") !== true) throw new Error("Echo not blocked");
if (api.isAcousticEcho("stop") !== false) throw new Error("Intentional stop blocked");
if (api.isSentenceIncomplete("what is the weather in") !== true) throw new Error("Incomplete clause missed");
if (api.isSentenceIncomplete("what is the weather in bengaluru today") !== false) throw new Error("Complete clause flagged");
console.log("VOICE_LOGIC_OK");
'''
    res = subprocess.run(
        ["node", "-e", script, os.path.join(ROOT_DIR, "index.html")],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0 and "VOICE_LOGIC_OK" in res.stdout, res.stderr + res.stdout


def test_tts_endpoint_returns_audio():
    txt = urllib.parse.quote("Hello, I am ready to assist you.")
    r = requests.get(f"{BASE_URL}/api/tts?lang=en&persona=Jarvis&text={txt}", timeout=15)
    assert r.status_code == 200
    assert r.headers.get("Content-Type", "").startswith("audio/")
    assert len(r.content) > 1000
