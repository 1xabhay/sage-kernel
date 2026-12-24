"""Say, in Sage's voice, when a Claude Code session stops or needs you.

A Claude Code hook (Stop, Notification) runs this with the hook's JSON on stdin. It makes one
short line ("quila: done. The tests pass.") and speaks it through Sage's local text to speech
(Pocket, POST /v1/audio/speech: 16-bit mono PCM at 24 kHz), played with afplay on the Mac or
winsound on Windows. Only a voice on this machine is used, so nothing leaves the computer. It never fails or holds up Claude Code: any
error goes to stderr and it exits 0. Stdlib only.

    SAGE_SAY_TTS_URL   the voice's base URL (default http://127.0.0.1:8782)
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import wave

MAX_LINE = 160  # characters said: a glance, not a report
RATE = 24000
TIMEOUT_S = 10
LOCAL = ("127.0.0.1", "localhost", "::1")
# No proxy, ever: http_proxy in the environment would carry the line off the machine.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def local(url):
    """The voice's URL, only if it is on this machine."""
    if urllib.parse.urlsplit(url).hostname not in LOCAL:
        raise ValueError(f"SAGE_SAY_TTS_URL must be on this machine, not {url}")
    return url


def plain(text):
    """Text as it should sound: no markdown, links, code marks or emoji."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [words](url) -> words
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[`*_#>|]", "", text)
    text = "".join(c for c in text if ord(c) < 0x2000)  # emoji and symbols
    return re.sub(r"\s+", " ", text).strip()


def first_sentence(text):
    text = re.sub(r"\s*\(#?\d+\)", "", plain(text))  # "(#146)" reads badly
    return re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]


def last_reply(path):
    """The last assistant text in a Claude Code transcript (JSONL), or ''."""
    last = ""
    try:
        with open(path) as f:
            for row in f:
                entry = json.loads(row)
                if entry.get("type") != "assistant":
                    continue
                texts = [c.get("text", "") for c in entry.get("message", {}).get("content", [])
                         if isinstance(c, dict) and c.get("type") == "text"]
                last = " ".join(t for t in texts if t) or last
    except (OSError, ValueError):
        return ""
    return last


def cut(text):
    if len(text) <= MAX_LINE:
        return text
    return text[:MAX_LINE].rsplit(" ", 1)[0].rstrip()


def line(event):
    project = os.path.basename(event.get("cwd", "").rstrip("/")) or "Claude Code"
    if event.get("hook_event_name") == "Notification":
        return cut(f"{project}: {plain(event.get('message', 'needs you'))}")
    said = first_sentence(last_reply(event.get("transcript_path", "")))
    return cut(f"{project}: done. {said}".strip())


def speak(text, url):
    body = json.dumps({"input": text, "response_format": "pcm"}).encode()
    request = urllib.request.Request(url + "/v1/audio/speech", body, {"Content-Type": "application/json"})
    with OPENER.open(request, timeout=TIMEOUT_S) as response:
        pcm = response.read()
    # A folder, not NamedTemporaryFile: Windows can't reopen an open temp file by name.
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "say.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        play(path)


def play(path):
    """afplay on the Mac, winsound (stdlib) on Windows."""
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(path, winsound.SND_FILENAME)
    else:
        subprocess.run(["afplay", path], timeout=30, check=False)


def main():
    try:
        url = local(os.environ.get("SAGE_SAY_TTS_URL", "http://127.0.0.1:8782"))
        speak(line(json.load(sys.stdin)), url)
    except Exception as error:  # noqa: BLE001 - never fail the hook: Claude Code goes on either way
        print(f"say.py: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
