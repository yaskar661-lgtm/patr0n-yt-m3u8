import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from flask import Flask, Response, abort, jsonify, redirect, request
import requests
import urllib3
from urllib3.exceptions import InsecureRequestWarning

urllib3.disable_warnings(InsecureRequestWarning)

app = Flask(__name__)

CHANNELS_FILE = Path("yt_channels.json")
PROXY_BASE = "https://palxlendimgaliba1010.mywire.org/proxy.php?url="
TOKEN_SOURCE_TARGET = "https://link.testworkery0.workers.dev/patron.m3u"
TOKEN_SOURCE_URL = f"{PROXY_BASE}{quote(TOKEN_SOURCE_TARGET, safe='')}"

CACHE_TTL_SECONDS = 3600  # 1 saat
STRICT_WHITELIST = False  # True yapılırsa yalnızca yt_channels.json içindekilere izin verir

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}

ASKINEVAYT_TOKEN_URL_PATTERN = re.compile(
    r"http://87\.121\.104\.29:1071/askinevayt/stream\.m3u8\?token=[^\s\"'<>\\&]+"
)
SEG_TS_PATTERN = re.compile(r"https://[^\s\"'<>\\]+?seg\.ts")
SQ_TAIL_PATTERN = re.compile(r"/sq/.*$")

_cache_lock = threading.Lock()
# yapı: {channel_name: {"url": str, "expires_at": float, "updated_at": float}}
_url_cache: dict[str, dict[str, float | str]] = {}
_token_cache: dict[str, float | str | None] = {"token": None, "expires_at": 0.0}


def sanitize_channel_name(raw_name: str) -> str | None:
    decoded = unquote(raw_name).strip()
    if not decoded or ".." in decoded or any(ch in decoded for ch in ("\r", "\n", "\x00")):
        return None
    if "?" in decoded or "#" in decoded:
        return None
    return decoded


def load_channels() -> list[str]:
    if not CHANNELS_FILE.exists():
        return []
    raw = json.loads(CHANNELS_FILE.read_text(encoding="utf-8"))
    result: list[str] = []
    for entry in raw:
        raw_name = entry["name"] if isinstance(entry, dict) else str(entry)
        clean_name = sanitize_channel_name(raw_name)
        if clean_name:
            result.append(clean_name)
    return result


def fetch_latest_token() -> str | None:
    response = requests.get(TOKEN_SOURCE_URL, headers=HEADERS, timeout=20, verify=False)
    try:
        content = unquote(response.text or "")
        match = ASKINEVAYT_TOKEN_URL_PATTERN.search(content)
        if not match:
            return None

        matched_url = match.group(0)
        parsed = urlparse(matched_url)
        token_values = parse_qs(parsed.query).get("token")
        if token_values and token_values[0]:
            return token_values[0]

        fallback_match = re.search(r"[?&]token=([^&\s\"'<>]+)", matched_url)
        return fallback_match.group(1) if fallback_match else None
    finally:
        response.close()


def get_cached_token(force: bool = False) -> str | None:
    now = time.time()
    with _cache_lock:
        if (
            not force
            and _token_cache["token"]
            and float(_token_cache["expires_at"]) > now
        ):
            return str(_token_cache["token"])

    token = fetch_latest_token()
    if token:
        with _cache_lock:
            _token_cache["token"] = token
            _token_cache["expires_at"] = now + CACHE_TTL_SECONDS
        return token

    with _cache_lock:
        return str(_token_cache["token"]) if _token_cache["token"] else None


def extract_param(pattern_name: str, text: str) -> str | None:
    match = re.search(rf"/{re.escape(pattern_name)}/([^/]+)", text)
    return match.group(1) if match else None


def build_googlevideo_m3u8_from_content(raw_content: str) -> str | None:
    decoded = unquote(raw_content).replace("\\/", "/")

    seg_match = SEG_TS_PATTERN.search(decoded)
    if not seg_match:
        return None

    seg_url = seg_match.group(0)
    final_m3u8_url = SQ_TAIL_PATTERN.sub("", seg_url)

    expire = extract_param("expire", final_m3u8_url)
    ei = extract_param("ei", final_m3u8_url)
    ip = extract_param("ip", final_m3u8_url)
    id_val = extract_param("id", final_m3u8_url)
    itag = extract_param("itag", final_m3u8_url)
    source = extract_param("source", final_m3u8_url)

    new_line_match = re.search(r"(/requiressl/.*?)(?=/playlist\.m3u8|$)", final_m3u8_url)
    new_line = new_line_match.group(1) if new_line_match else ""

    if not all([expire, ei, ip, id_val, itag, source]):
        return None

    return (
        f"https://manifest.googlevideo.com/api/manifest/hls_playlist/"
        f"expire/{expire}/ei/{ei}/ip/{ip}/id/{id_val}/itag/{itag}/source/{source}{new_line}"
    )


def resolve_channel_m3u8(channel_name: str, token: str) -> str | None:
    safe_channel = quote(channel_name, safe="")
    base_url = (
        f"http://87.121.104.29:1071/{safe_channel}/stream.m3u8"
        f"?token={quote(token, safe='')}"
    )
    proxy_url = f"{PROXY_BASE}{quote(base_url, safe='')}"
    response = requests.get(proxy_url, headers=HEADERS, timeout=20, verify=False)
    try:
        raw_content = response.text or ""
        if not raw_content:
            return None
        return build_googlevideo_m3u8_from_content(raw_content)
    finally:
        response.close()


def resolve_channel_m3u8_two(channel_name: str, token: str) -> str | None:
    safe_channel = quote(channel_name, safe="")
    base_url = (
        f"http://87.121.104.29:1071/{safe_channel}/stream2.m3u8"
        f"?token={quote(token, safe='')}"
    )
    proxy_url = f"{PROXY_BASE}{quote(base_url, safe='')}"
    response = requests.get(proxy_url, headers=HEADERS, timeout=20, verify=False)
    try:
        raw_content = response.text or ""
        if not raw_content:
            return None
        return build_googlevideo_m3u8_from_content(raw_content)
    finally:
        response.close()
        
def get_stream_url(channel_name: str, force: bool = False) -> tuple[str | None, bool]:
    """Dönen değer: (m3u8_url, cache_hit_mi)"""
    now = time.time()

    with _cache_lock:
        entry = _url_cache.get(channel_name)
        if not force and entry and float(entry["expires_at"]) > now:
            return str(entry["url"]), True
        stale_url = str(entry["url"]) if entry else None

    token = get_cached_token(force=force)
    fresh_url = resolve_channel_m3u8(channel_name, token) if token else None

    # Token eskiyse zorla yenileyip bir kez daha dene
    if not fresh_url:
        refreshed_token = get_cached_token(force=True)
        if refreshed_token and refreshed_token != token:
            fresh_url = resolve_channel_m3u8(channel_name, refreshed_token)

    if fresh_url:
        with _cache_lock:
            _url_cache[channel_name] = {
                "url": fresh_url,
                "updated_at": now,
                "expires_at": now + CACHE_TTL_SECONDS,
            }
        return fresh_url, False

    if stale_url:
        return stale_url, True

    return None, False


def get_stream_url_two(channel_name: str, force: bool = False) -> tuple[str | None, bool]:
    """Dönen değer: (m3u8_url, cache_hit_mi)"""
    now = time.time()

    with _cache_lock:
        entry = _url_cache.get(channel_name)
        if not force and entry and float(entry["expires_at"]) > now:
            return str(entry["url"]), True
        stale_url = str(entry["url"]) if entry else None

    token = get_cached_token(force=force)
    fresh_url = resolve_channel_m3u8_two(channel_name, token) if token else None

    # Token eskiyse zorla yenileyip bir kez daha dene
    if not fresh_url:
        refreshed_token = get_cached_token(force=True)
        if refreshed_token and refreshed_token != token:
            fresh_url = resolve_channel_m3u8(channel_name, refreshed_token)

    if fresh_url:
        with _cache_lock:
            _url_cache[channel_name] = {
                "url": fresh_url,
                "updated_at": now,
                "expires_at": now + CACHE_TTL_SECONDS,
def resolve_channel_m3u8(
    channel_name: str,
    token: str,
    stream_filename: str = "stream.m3u8",
) -> str | None:
    safe_channel = quote(channel_name, safe="")
    base_url = (
        f"http://87.121.104.29:1071/{safe_channel}/{stream_filename}"
        f"?token={quote(token, safe='')}"
    )
    proxy_url = f"{PROXY_BASE}{quote(base_url, safe='')}"
    response = requests.get(proxy_url, headers=HEADERS, timeout=20, verify=False)
    try:
        raw_content = response.text or ""
        if not raw_content:
            return None
        return build_googlevideo_m3u8_from_content(raw_content)
    finally:
        response.close()


def get_stream_url(
    channel_name: str,
    force: bool = False,
    stream_filename: str = "stream.m3u8",
    cache_prefix: str = "stream1",
) -> tuple[str | None, bool]:
    """Dönen değer: (m3u8_url, cache_hit_mi)"""
    now = time.time()
    cache_key = f"{cache_prefix}:{channel_name}"

    with _cache_lock:
        entry = _url_cache.get(cache_key)
        if not force and entry and float(entry["expires_at"]) > now:
            return str(entry["url"]), True
        stale_url = str(entry["url"]) if entry else None

    token = get_cached_token(force=force)
    fresh_url = (
        resolve_channel_m3u8(channel_name, token, stream_filename=stream_filename)
        if token
        else None
    )

    if not fresh_url:
        refreshed_token = get_cached_token(force=True)
        if refreshed_token and refreshed_token != token:
            fresh_url = resolve_channel_m3u8(
                channel_name,
                refreshed_token,
                stream_filename=stream_filename,
            )

    if fresh_url:
        with _cache_lock:
            _url_cache[cache_key] = {
                "url": fresh_url,
                "updated_at": now,
                "expires_at": now + CACHE_TTL_SECONDS,
            }
        return fresh_url, False

    if stale_url:
        return stale_url, True

    return None, False


def _handle_stream_redirect(
    channel_name: str,
    stream_filename: str,
    cache_prefix: str,
):
    clean_name = sanitize_channel_name(channel_name)
    if not clean_name:
        abort(400, description="Geçersiz kanal adı.")

    if STRICT_WHITELIST:
        allowed_channels = load_channels()
        if allowed_channels and clean_name not in allowed_channels:
            abort(404, description="Kanal bulunamadı.")

    force = request.args.get("force") in {"1", "true", "yes"}
    try:
        m3u8_url, cache_hit = get_stream_url(
            clean_name,
            force=force,
            stream_filename=stream_filename,
            cache_prefix=cache_prefix,
        )
    except requests.RequestException as exc:
        return jsonify({"error": f"İstek hatası: {exc}"}), 502

    if not m3u8_url:
        return jsonify({"error": "m3u8 URL üretilemedi."}), 502

    resp = redirect(m3u8_url, code=302)
    resp.headers["X-Cache"] = "HIT" if cache_hit else "MISS"
    return resp


@app.route("/stream/<path:channel_name>")
def stream_redirect(channel_name: str):
    return _handle_stream_redirect(channel_name, "stream.m3u8", "stream")


@app.route("/stream2/<path:channel_name>")
def stream_redirect_two(channel_name: str):
    return _handle_stream_redirect(channel_name, "stream2.m3u8", "stream2")


@app.route("/playlist.m3u")
def master_playlist():
    channels = load_channels()
    host_url = request.host_url.rstrip("/")
    lines = ["#EXTM3U"]
    for name in channels:
        lines.append(f"#EXTINF:-1,{name}")
        lines.append(f"{host_url}/stream/{quote(name, safe='')}")
    return Response("\n".join(lines) + "\n", mimetype="application/vnd.apple.mpegurl")


@app.route("/cache/status")
def cache_status():
    now = time.time()
    with _cache_lock:
        data = {
            ch: {
                "cached": True,
                "remaining_seconds": max(0, int(float(info["expires_at"]) - now)),
                "url": info["url"],
            }
            for ch, info in _url_cache.items()
        }
    return jsonify(data)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
