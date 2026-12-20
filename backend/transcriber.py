import os
import re
import json
import urllib.request, urllib.error
import tempfile
import subprocess
import mimetypes
import urllib.parse
import base64
import socket
import requests
from ipaddress import ip_address, ip_network
from fastapi import HTTPException
from youtube_transcript_api import YouTubeTranscriptApi

WHISPER_ENABLED = os.getenv("WHISPER_ENABLED", "0") == "1"
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "whisper-large-v3-turbo")
GROQ_MAX_FILE_SIZE = int(os.getenv("GROQ_MAX_FILE_SIZE", str(24 * 1024 * 1024)))
_whisper_model = None

def get_whisper_model():
    global _whisper_model
    if not WHISPER_ENABLED:
        return None
    if _whisper_model is None:
        try:
            import whisper
            _whisper_model = whisper.load_model("base")
        except (ImportError, Exception):
            _whisper_model = False
    return _whisper_model if _whisper_model is not False else None

AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".webm", ".ogg"}

COOKIES_B64 = os.getenv("YOUTUBE_COOKIES", "")

PRIVATE_NETS = [
    ip_network("127.0.0.0/8"),
    ip_network("10.0.0.0/8"),
    ip_network("172.16.0.0/12"),
    ip_network("192.168.0.0/16"),
    ip_network("169.254.0.0/16"),
    ip_network("::1/128"),
]

def validate_url(url: str):
    if not url or len(url) > 2048:
        raise HTTPException(400, "URL is empty or too long")
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise HTTPException(400, "Invalid URL")
    if parsed.scheme not in ("http", "https") or not host:
        raise HTTPException(400, "Only valid http/https URLs are allowed")
    if parsed.username or parsed.password:
        raise HTTPException(400, "URLs containing credentials are not allowed")
    if port not in (None, 80, 443):
        raise HTTPException(400, "Custom URL ports are not allowed")
    try:
        addresses = {ip_address(host)}
    except ValueError:
        try:
            records = socket.getaddrinfo(host, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            addresses = {ip_address(record[4][0]) for record in records}
        except socket.gaierror:
            raise HTTPException(400, "URL hostname could not be resolved")
    for address in addresses:
        if not address.is_global:
            raise HTTPException(400, "URLs resolving to non-public IP addresses are not allowed")

def extract_video_id(url: str) -> str | None:
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([a-zA-Z0-9_-]{11})", url)
    return m.group(1) if m else None

def detect_platform(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        return "youtube"
    if host == "instagram.com" or host.endswith(".instagram.com"):
        return "instagram"
    return "unknown"

PREFERRED_LANGS = ["en", "hi", "es", "ar", "pt", "fr", "de", "ja", "ru", "ko", "zh-Hans", "zh-Hant"]

def _make_youtube_session() -> requests.Session | None:
    """Build a requests.Session with YouTube cookies from the env var."""
    if not COOKIES_B64:
        return None
    try:
        raw = json.loads(base64.b64decode(COOKIES_B64).decode())
        session = requests.Session()
        for c in raw:
            if isinstance(c, dict) and "domain" in c and "name" in c and "value" in c:
                session.cookies.set(
                    c["name"], c["value"],
                    domain=c["domain"].lstrip("."),
                    path=c.get("path", "/"),
                )
        return session
    except Exception:
        return None

def _fetch_transcript_with_cookies(video_id: str) -> dict | None:
    """Scrape ytInitialPlayerResponse from YouTube page using an authenticated session."""
    session = _make_youtube_session()
    if not session:
        return None
    try:
        resp = session.get(
            f"https://www.youtube.com/watch?v={video_id}",
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
            },
            timeout=20,
        )
        if resp.status_code != 200:
            return None
        m = re.search(r'ytInitialPlayerResponse\s*=\s*({.*?});', resp.text, re.DOTALL)
        if not m:
            return None
        player = json.loads(m.group(1))
        tracks = (
            player.get("captions", {})
            .get("playerCaptionsTracklistRenderer", {})
            .get("captionTracks", [])
        )
        if not tracks:
            return None
        track = next((t for t in tracks if t.get("languageCode", "").startswith("en")), tracks[0])
        base_url = track["baseUrl"]
        if "fmt=" not in base_url:
            base_url += "&fmt=json"
        tr_resp = session.get(base_url, timeout=15)
        tr_data = tr_resp.json()
        segments = []
        for event in tr_data.get("events", []):
            start = event.get("tStartMs", 0) / 1000.0
            segs = event.get("segs", [])
            text = " ".join(s.get("utf8", "") for s in segs if isinstance(s, dict))
            if text.strip():
                duration = event.get("dDurationMs", 2000) / 1000.0
                segments.append({
                    "start": round(start, 2),
                    "end": round(start + duration, 2),
                    "text": text.strip(),
                })
        if not segments:
            return None
        full_text = " ".join(s["text"] for s in segments)
        return {"text": full_text, "segments": segments, "language": track.get("languageCode", "en")}
    except Exception:
        return None

def _fetch_transcript_fallback(video_id: str) -> dict | None:
    try:
        url = f"https://youtubetranscript.com/api?vid={video_id}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
        if not data or not isinstance(data, list):
            return None
        segments = [
            {"start": round(s["start"], 2), "end": round(s["start"] + s["duration"], 2), "text": s["text"].strip()}
            for s in data if isinstance(s, dict)
        ]
        if not segments:
            return None
        text = " ".join(s["text"] for s in segments)
        return {"text": text, "segments": segments, "language": "en"}
    except Exception:
        return None

def get_youtube_transcript(video_id: str) -> dict | None:
    result = _fetch_transcript_with_cookies(video_id)
    if result is not None:
        return result
    last_error = None
    for lang in (None, *PREFERRED_LANGS):
        try:
            langs = [lang] if lang else ["en"]
            transcript = YouTubeTranscriptApi().fetch(video_id, languages=langs)
            if not transcript:
                continue
            segments = [
                {"start": round(s.start, 2), "end": round(s.start + s.duration, 2), "text": s.text.strip()}
                for s in transcript
            ]
            text = " ".join(s["text"] for s in segments)
            return {"text": text, "segments": segments, "language": lang or "en"}
        except Exception as e:
            last_error = e
            continue
    fallback = _fetch_transcript_fallback(video_id)
    if fallback:
        return fallback
    if COOKIES_B64:
        raise HTTPException(404, "No captions found for this video — music videos and shorts often lack captions. Try a video with dialogue (talks, tutorials, news).")
    msg = str(last_error or "")
    raise HTTPException(502, msg.split("\n")[0] or "Failed to fetch transcript")

def _write_yt_dlp_cookies(out_dir: str) -> str | None:
    """Convert the optional base64-encoded browser cookie JSON into Netscape format."""
    if not COOKIES_B64:
        return None
    try:
        cookies = json.loads(base64.b64decode(COOKIES_B64).decode("utf-8"))
        if not isinstance(cookies, list):
            return None
        cookie_path = os.path.join(out_dir, "youtube-cookies.txt")
        with open(cookie_path, "w", encoding="utf-8") as handle:
            handle.write("# Netscape HTTP Cookie File\\n")
            for cookie in cookies:
                if not isinstance(cookie, dict):
                    continue
                domain = str(cookie.get("domain", "")).strip()
                name = str(cookie.get("name", "")).strip()
                value = str(cookie.get("value", ""))
                if not domain or not name:
                    continue
                http_only = bool(cookie.get("httpOnly", False))
                if http_only:
                    domain = "#HttpOnly_" + domain
                include_subdomains = "TRUE" if domain.lstrip("#HttpOnly_").startswith(".") else "FALSE"
                secure = "TRUE" if cookie.get("secure", False) else "FALSE"
                path = str(cookie.get("path", "/")) or "/"
                try:
                    expiry = str(int(cookie.get("expirationDate", cookie.get("expires", 0)) or 0))
                except (TypeError, ValueError):
                    expiry = "0"
                handle.write("\\t".join((domain, include_subdomains, path, secure, expiry, name, value)) + "\\n")
        return cookie_path
    except Exception:
        return None


def download_audio(url: str) -> str:
    out_dir = tempfile.mkdtemp(prefix="transcribe_")
    try:
        out_template = os.path.join(out_dir, "%(title)s.%(ext)s")
        command = [
            "yt-dlp",
            "-f", "worstaudio",
            "-x",
            "--audio-format", "mp3",
            "--audio-quality", "5",
            "--no-playlist",
            "--no-warnings",
            "--restrict-filenames",
            "--max-filesize", os.getenv("MAX_DOWNLOAD_SIZE", "250M"),
            "--socket-timeout", "20",
            "-o", out_template,
        ]
        cookie_path = _write_yt_dlp_cookies(out_dir)
        if cookie_path:
            command.extend(["--cookies", cookie_path])
        command.append(url)
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=600,
        )
        if result.returncode != 0:
            error = result.stderr[:1200]
            if "Sign in to confirm" in error or "not a bot" in error.lower():
                raise HTTPException(
                    502,
                    "YouTube blocked this server from downloading the video. Configure a fresh YOUTUBE_COOKIES value in Render, or upload the audio/video file directly.",
                )
            raise RuntimeError(f"yt-dlp failed: {error}")
        for filename in os.listdir(out_dir):
            if any(filename.lower().endswith(ext) for ext in AUDIO_EXTS):
                return os.path.join(out_dir, filename)
        raise RuntimeError("No audio file extracted from the URL")
    except Exception:
        _cleanup_dir(out_dir)
        raise

def _cleanup_dir(d):
    try:
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
        os.rmdir(d)
    except Exception:
        pass

def transcribe_audio(audio_path: str) -> dict:
    """Transcribe with Groq's hosted Whisper API, avoiding a large local model on Render."""
    if GROQ_API_KEY:
        file_size = os.path.getsize(audio_path)
        if file_size > GROQ_MAX_FILE_SIZE:
            limit_mb = GROQ_MAX_FILE_SIZE // (1024 * 1024)
            raise HTTPException(
                413,
                f"Audio is too large for the configured Groq limit ({limit_mb} MB). "
                "Use a shorter or smaller/compressed file.",
            )
        try:
            with open(audio_path, "rb") as audio_file:
                response = requests.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
                    data={
                        "model": GROQ_MODEL,
                        "response_format": "verbose_json",
                    },
                    files={
                        "file": (
                            os.path.basename(audio_path),
                            audio_file,
                            mimetypes.guess_type(audio_path)[0] or "application/octet-stream",
                        )
                    },
                    timeout=(30, 600),
                )
            if response.status_code >= 400:
                try:
                    detail = response.json().get("error", {}).get("message", "")
                except Exception:
                    detail = ""
                if response.status_code == 401:
                    raise HTTPException(503, "The speech-to-text API key is invalid. Check GROQ_API_KEY in Render.")
                if response.status_code == 429:
                    raise HTTPException(429, "The free speech-to-text quota or rate limit has been reached. Please try again later.")
                if response.status_code == 413:
                    raise HTTPException(413, "The audio file exceeds the speech-to-text provider's file-size limit.")
                raise HTTPException(502, detail[:240] or "The speech-to-text provider could not process this audio.")
            payload = response.json()
            segments = [
                {
                    "start": round(float(segment.get("start", 0)), 2),
                    "end": round(float(segment.get("end", 0)), 2),
                    "text": str(segment.get("text", "")).strip(),
                }
                for segment in payload.get("segments", [])
                if str(segment.get("text", "")).strip()
            ]
            text = str(payload.get("text", "")).strip()
            if not text:
                raise HTTPException(422, "No speech could be detected in this file.")
            if not segments:
                segments = [{"start": 0.0, "end": 0.0, "text": text}]
            return {"text": text, "segments": segments, "language": payload.get("language")}
        except HTTPException:
            raise
        except requests.Timeout:
            raise HTTPException(504, "Speech-to-text processing timed out. Please try again.")
        except requests.RequestException:
            raise HTTPException(502, "Could not reach the speech-to-text provider. Please try again.")

    model = get_whisper_model()
    if model:
        result = model.transcribe(audio_path)
        return {
            "text": result["text"].strip(),
            "segments": [
                {
                    "start": round(s["start"], 2),
                    "end": round(s["end"], 2),
                    "text": s["text"].strip(),
                }
                for s in result["segments"]
            ],
        }
    raise HTTPException(
        503,
        "Speech-to-text is not configured. Add GROQ_API_KEY as a Render environment variable. "
        "YouTube videos with available captions can still be transcribed without it.",
    )

def process_url(url: str) -> dict:
    validate_url(url)
    platform = detect_platform(url)
    if platform == "youtube":
        video_id = extract_video_id(url)
        if video_id:
            try:
                transcript = get_youtube_transcript(video_id)
                if transcript:
                    return {"platform": platform, "url": url, **transcript}
            except HTTPException as exc:
                # A missing/blocked caption track should fall through to speech recognition.
                if exc.status_code not in (404, 502):
                    raise
            if not GROQ_API_KEY and not WHISPER_ENABLED:
                raise HTTPException(
                    503,
                    "This YouTube video has no accessible captions. Add GROQ_API_KEY in Render to transcribe videos without captions.",
                )
    if not GROQ_API_KEY and not WHISPER_ENABLED:
        raise HTTPException(
            503,
            "Audio transcription is not configured. Add GROQ_API_KEY in Render to transcribe this link.",
        )
    audio_path = download_audio(url)
    try:
        result = transcribe_audio(audio_path)
        result["platform"] = platform
        result["url"] = url
        return result
    finally:
        _cleanup_dir(os.path.dirname(audio_path))
