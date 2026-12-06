import asyncio
import ctypes
import datetime
import base64
import logging
import os
import sys
import threading
import time
import webbrowser
import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
import math

from window_controls import WindowControls
from lyric_matching import (
    recording_key,
    best_result as _best_result,
    compatible_word_lyrics,
    RecordingMismatch,
    InstrumentalTrack,
    title_key,
    clean_title,
    clean_artist,
    artist_matches,
    version_tags,
    is_instrumental_match,
)
from media_monitor import MediaMonitor
from lyrics_provider import ProviderClient, ProviderRetry, NetEaseProvider
from artwork_cache import ArtworkCache

from flask import Flask, jsonify, request as flask_request, Response
from flask_cors import CORS
import hashlib
import requests
from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager
from winsdk.windows.storage.streams import Buffer

# System tray support
try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_SYSTRAY = True
except ImportError:
    HAS_SYSTRAY = False
    logging.warning("pystray or Pillow not installed - system tray disabled")

# When packaged as an EXE by PyInstaller, files are extracted to sys._MEIPASS.
# When running normally as a .py, they live next to the script.
def resource_path(relative):
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative)

app = Flask(__name__, static_folder=resource_path('web'), static_url_path='')
# Restrict CORS to localhost only — this app should never be accessible from external origins
CORS(app, origins=['http://127.0.0.1:5000', 'http://localhost:5000'])
logging.basicConfig(level=logging.INFO)

# --- Persistent Cache Configuration ---
DATA_DIR = os.environ.get('LYRICAL_DATA_DIR', os.path.expanduser("~"))
artwork_cache = ArtworkCache(os.path.join(DATA_DIR, '.lyrical_artwork'))
CACHE_FILE = os.path.join(DATA_DIR, ".lyrical_cache.json")
SYNC_FILE = os.path.join(DATA_DIR, ".lyrical_sync.json")
_state_lock = threading.RLock()
_preferences_lock = threading.RLock()
try:
    with open(SYNC_FILE, encoding='utf-8') as f:
        sync_preferences = json.load(f)
    if not isinstance(sync_preferences, dict):
        sync_preferences = {}
except (OSError, ValueError):
    sync_preferences = {}
sync_preferences.setdefault('preferred_source', '')
sync_preferences.setdefault('offsets', {})
if not isinstance(sync_preferences['preferred_source'], str):
    sync_preferences['preferred_source'] = ''
if not isinstance(sync_preferences['offsets'], dict):
    sync_preferences['offsets'] = {}


def save_sync_preferences():
    with _preferences_lock:
        temporary = SYNC_FILE + '.tmp'
        with open(temporary, 'w', encoding='utf-8') as f:
            json.dump(sync_preferences, f, ensure_ascii=False, indent=2)
        os.replace(temporary, SYNC_FILE)


def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_cache(cache):
    try:
        temporary = CACHE_FILE + '.tmp'
        with open(temporary, 'w', encoding='utf-8') as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
        os.replace(temporary, CACHE_FILE)
    except Exception:
        logging.exception('Lyrics remain available but could not be saved')

lyrics_db = load_cache()

# One-time purge: word-synced entries cached before the span-tail fix have
# their words glued together (no spaces). Drop them so they re-fetch cleanly;
# plain lrclib entries are unaffected.
if lyrics_db.get("_v") != 2:
    lyrics_db = {
        k: v for k, v in lyrics_db.items()
        if not (isinstance(v, str) and re.search(r'<\d{2}:\d{2}\.\d{2,3}>', v))
    }
    lyrics_db["_v"] = 2
    save_cache(lyrics_db)

# Shared settings across main window and miniplayer
global_settings = {
    "bgParticlesEnabled": True,
    "lyricParticlesEnabled": True,
    "appleLayoutEnabled": False
}

# Global state to cache lyrics to avoid spamming the API
current_song_state = {
    "title": "",
    "artist": "",
    "album": "",
    "lyrics": None,
    "position": 0.0,
    "duration": 0.0,
    "is_playing": False,
    "thumbnail": "",
    "last_fetch_time": 0
}
current_song_state.update(lyrics_error='', lyrics_retry_at=0, lyrics_version=0, thumbnail_url='')
_http_session = requests.Session()
lyrics_provider = ProviderClient(lambda *args, **kwargs: _http_session.get(*args, **kwargs))
netease_provider = NetEaseProvider(lambda *args, **kwargs: _http_session.get(*args, **kwargs))
INSTRUMENTAL_SENTINEL = '__INSTRUMENTAL__'
_word_fetch_lock = threading.Lock()
_monitor_started = False
_artwork_blobs = {}
_artwork_order = []
_ARTWORK_MAX_BLOBS = 16
_artwork_executor = ThreadPoolExecutor(max_workers=1)
_artwork_online_misses = set()
_artwork_online_inflight = set()


def fetch_online_artwork(title, artist, album=''):
    """Fetch a 600x600 cover from iTunes Search API when Windows SMTC omits artwork."""
    cleaned_t = clean_title(title, artist)
    cleaned_a = clean_artist(artist)
    term = f'{cleaned_t} {cleaned_a}'.strip()
    if not term:
        return None
    try:
        resp = _http_session.get(
            'https://itunes.apple.com/search',
            params={'term': term, 'entity': 'song', 'limit': 8},
            timeout=(4, 6),
        )
        if resp.status_code != 200:
            return None
        results = (resp.json() or {}).get('results') or []
    except Exception as error:
        logging.warning('Online artwork search failed for %r: %s', title, error)
        return None

    expected_exact = title_key(title)
    expected_clean = title_key(cleaned_t)
    expected_album = title_key(clean_title(album)) if album else ''
    best_score = None
    best_url = None
    for item in results:
        if not isinstance(item, dict):
            continue
        art_url = item.get('artworkUrl100') or ''
        parsed = urllib.parse.urlparse(art_url)
        if parsed.scheme != 'https' or not parsed.netloc.endswith('.mzstatic.com'):
            continue
        if not artist_matches(clean_artist(item.get('artistName', '')), cleaned_a):
            continue
        cand_track = item.get('trackName') or ''
        cand_album = item.get('collectionName') or ''
        exact_title = title_key(cand_track) == expected_exact
        cleaned_match = title_key(clean_title(cand_track)) == expected_clean
        album_match = bool(expected_album) and title_key(clean_title(cand_album)) == expected_album
        if not (exact_title or cleaned_match or album_match):
            continue
        score = (album_match, exact_title, cleaned_match)
        if best_score is None or score > best_score:
            best_score = score
            best_url = art_url

    if not best_url:
        return None
    hires_url = re.sub(r'/\d+x\d+bb\.', '/600x600bb.', best_url)
    try:
        return _download_capped(hires_url, 3 * 1024 * 1024, timeout=8)
    except Exception as error:
        logging.warning('Online artwork download failed for %r: %s', title, error)
        return None


def _register_artwork(data_url):
    """Store a data-URL cover in memory and return its cacheable /artwork/<etag> URL."""
    if not data_url or not data_url.startswith('data:image/'):
        return ''
    etag = hashlib.sha256(data_url.encode('ascii', errors='ignore')).hexdigest()[:16]
    if etag in _artwork_blobs:
        return f'/artwork/{etag}'
    try:
        header, b64_payload = data_url.split(',', 1)
        mime_type = header.split(';', 1)[0][5:] or 'image/jpeg'
        raw_bytes = base64.b64decode(b64_payload)
    except Exception:
        return ''
    _artwork_blobs[etag] = (mime_type, raw_bytes)
    _artwork_order.append(etag)
    while len(_artwork_order) > _ARTWORK_MAX_BLOBS:
        oldest = _artwork_order.pop(0)
        _artwork_blobs.pop(oldest, None)
    return f'/artwork/{etag}'

# System tray support
tray_icon = None
tray_thread = None
window_hidden = False

# --- Persistent event loop for WinSDK COM calls ---
# WinSDK COM objects are apartment-threaded. We must create ONE asyncio loop
# on ONE dedicated thread, and always call into it from everywhere else.
_media_loop = asyncio.new_event_loop()

def _run_media_loop():
    asyncio.set_event_loop(_media_loop)
    _media_loop.run_forever()

threading.Thread(target=_run_media_loop, daemon=True).start()

def run_on_media_loop(coro, timeout=5):
    """Safely submit an async coroutine to the persistent media loop and wait for its result."""
    future = asyncio.run_coroutine_threadsafe(coro, _media_loop)
    try:
        return future.result(timeout=timeout)
    except Exception as e:
        future.cancel()
        logging.error(f"Media loop call failed: {e}")
        return None

_thumbnail_key = None
_thumbnail_data = ''
_thumbnail_next_retry = 0
_thumbnail_native_loaded = False


async def get_media_info(session):
    global _thumbnail_key, _thumbnail_data, _thumbnail_next_retry, _thumbnail_native_loaded
    if not session:
        return None
    media_properties = await session.try_get_media_properties_async()
    if not media_properties or not media_properties.title:
        return None
    timeline = session.get_timeline_properties()
    playback_info = session.get_playback_info()
    sampled_at = time.time()
    is_playing = playback_info.playback_status == 4 if playback_info else False
    rate = playback_info.playback_rate if playback_info else None
    rate = float(rate) if rate is not None else 1.0
    if not math.isfinite(rate) or rate < 0:
        rate = 1.0
    start = timeline.start_time.total_seconds() if timeline.start_time else 0.0
    end = timeline.end_time.total_seconds() if timeline.end_time else 0.0
    position = (timeline.position.total_seconds() if timeline.position else start) - start
    duration = max(0.0, end - start)
    if timeline.last_updated_time and is_playing:
        elapsed = sampled_at - timeline.last_updated_time.timestamp()
        position += max(0.0, elapsed) * rate
    position = max(0.0, position)
    if duration:
        position = min(duration, position)
    source = session.source_app_user_model_id
    title, artist, album = media_properties.title, media_properties.artist, media_properties.album_title
    thumbnail_key = (source, title, artist, album)
    if thumbnail_key != _thumbnail_key:
        _thumbnail_key, _thumbnail_data, _thumbnail_next_retry = thumbnail_key, '', 0
        _thumbnail_native_loaded = False
        try:
            _thumbnail_data = await asyncio.to_thread(artwork_cache.get, title, artist, album)
        except Exception as error:
            logging.warning('Could not read saved cover: %s', error)
    if not _thumbnail_native_loaded and time.monotonic() >= _thumbnail_next_retry:
        # Some players publish metadata before artwork. Retry missing/failed
        # reads without repeatedly opening artwork that has already loaded.
        _thumbnail_next_retry = time.monotonic() + 3
        thumbnail = ''
        if media_properties.thumbnail:
            try:
                stream = await media_properties.thumbnail.open_read_async()
                buf = Buffer(stream.size)
                result = await stream.read_async(buf, buf.capacity, 0)
                image_bytes = bytes(result if result is not None else buf)
                if image_bytes:
                    thumbnail = 'data:image/png;base64,' + base64.b64encode(image_bytes).decode('utf-8')
                    _thumbnail_native_loaded = True
                    try:
                        saved = await asyncio.to_thread(artwork_cache.put, title, artist, album, image_bytes)
                        thumbnail = saved or thumbnail
                    except Exception as error:
                        logging.warning('Could not save cover: %s', error)
            except Exception as error:
                logging.debug('Artwork not ready: %s', error)
        if thumbnail:
            _thumbnail_data = thumbnail
    return {'title': title, 'artist': artist, 'album': album,
            'position': position, 'duration': duration, 'is_playing': is_playing,
            'playback_rate': rate, 'sampled_at': sampled_at, 'source_id': source,
            'timeline_start': start, 'thumbnail': _thumbnail_data}


async def control_media(action):
    try:
        session = await media_monitor.get_session()
        if not session:
            return False
            
        if action == 'play':
            return bool(await session.try_play_async())
        elif action == 'pause':
            return bool(await session.try_pause_async())
        elif action == 'next':
            return bool(await session.try_skip_next_async())
        elif action == 'prev':
            return bool(await session.try_skip_previous_async())
        return False
    except Exception as e:
        logging.error(f"Error controlling media: {e}")
        return False

async def seek_media(position_seconds):
    """Jump playback to an absolute position (seconds)."""
    try:
        session = await media_monitor.get_session()
        if not session:
            return False
        # Windows media timeline positions are in 100-nanosecond ticks
        timeline = session.get_timeline_properties()
        start = timeline.start_time.total_seconds() if timeline.start_time else 0.0
        ticks = int((max(0.0, position_seconds) + start) * 10_000_000)
        return bool(await session.try_change_playback_position_async(ticks))
    except Exception as e:
        logging.error(f"Error seeking media: {e}")
        return False

def _normalize(s):
    """Lowercase and strip punctuation for fuzzy comparison."""
    return re.sub(r'[^\w\s]', '', s.lower()).strip()

# --- AMLL TTML Database: community word-synced lyrics (Apple Music style) ---
# https://github.com/amll-dev/amll-ttml-db — CC0 licensed, fetched read-only over
# HTTPS from raw.githubusercontent.com. Lyrics are converted to Enhanced LRC
# (word-level <mm:ss.xxx> tags) so the rest of the app keeps working with plain
# LRC strings, and the frontend falls back to line-level crawling when absent.

# defusedxml guards against XML attacks (entity bombs, XXE) in fetched TTML
try:
    from defusedxml import ElementTree as SafeET
    HAS_DEFUSEDXML = True
except ImportError:
    from xml.etree import ElementTree as SafeET
    HAS_DEFUSEDXML = False
    logging.warning("defusedxml not installed - using stdlib XML parser for TTML lyrics")

AMLL_REPO_RAW = "https://raw.githubusercontent.com/amll-dev/amll-ttml-db/main"
AMLL_INDEX_CACHE = os.path.join(os.path.expanduser("~"), ".lyrical_amll_index.jsonl")
AMLL_INDEX_MAX_AGE = 7 * 24 * 3600     # Refresh the song index weekly
AMLL_INDEX_MAX_BYTES = 20 * 1024 * 1024
AMLL_TTML_MAX_BYTES = 2 * 1024 * 1024
# Only fetch files whose names look exactly like the DB's timestamp-id-hash pattern
AMLL_SAFE_FILENAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*\.ttml$')

_amll_index = None
_amll_index_lock = threading.Lock()

def _download_capped(url, max_bytes, timeout=15):
    """GET with a hard size cap so a misbehaving response can't exhaust memory/disk."""
    resp = _http_session.get(url, timeout=timeout, stream=True)
    if resp.status_code != 200:
        return None
    chunks = []
    total = 0
    for chunk in resp.iter_content(chunk_size=65536):
        total += len(chunk)
        if total > max_bytes:
            logging.warning(f"Download exceeded size cap ({max_bytes} bytes), aborting: {url}")
            return None
        chunks.append(chunk)
    return b"".join(chunks)

def _load_amll_index():
    """Return the parsed AMLL song index, downloading/refreshing the on-disk copy if stale."""
    global _amll_index
    with _amll_index_lock:
        if _amll_index is not None:
            return _amll_index

        data = None
        if os.path.exists(AMLL_INDEX_CACHE) and (time.time() - os.path.getmtime(AMLL_INDEX_CACHE)) < AMLL_INDEX_MAX_AGE:
            try:
                with open(AMLL_INDEX_CACHE, 'rb') as f:
                    data = f.read()
            except Exception:
                data = None
        if data is None:
            data = _download_capped(f"{AMLL_REPO_RAW}/metadata/raw-lyrics-index.jsonl", AMLL_INDEX_MAX_BYTES)
            if data:
                try:
                    with open(AMLL_INDEX_CACHE, 'wb') as f:
                        f.write(data)
                except Exception:
                    pass
            elif os.path.exists(AMLL_INDEX_CACHE):
                # Download failed — a stale local copy still beats nothing
                try:
                    with open(AMLL_INDEX_CACHE, 'rb') as f:
                        data = f.read()
                except Exception:
                    data = None
        if not data:
            return None

        exact_index = {}
        clean_index = {}
        count = 0
        for line in data.decode('utf-8', errors='replace').splitlines():
            try:
                obj = json.loads(line)
                meta = {}
                for pair in obj.get("metadata", []):
                    if isinstance(pair, list) and len(pair) == 2:
                        meta[pair[0]] = pair[1]
                titles = meta.get("musicName") or []
                artists = meta.get("artists") or []
                fname = obj.get("rawLyricFile", "")
                if titles and fname:
                    entry = {"title": titles[0], "artists": artists, "file": fname}
                    exact_k = title_key(titles[0])
                    clean_k = title_key(clean_title(titles[0]))
                    if exact_k:
                        exact_index.setdefault(exact_k, []).append(entry)
                    if clean_k:
                        clean_index.setdefault(clean_k, []).append(entry)
                    count += 1
            except Exception:
                continue
        logging.info(f"AMLL TTML DB index loaded: {count} entries")
        _amll_index = {"exact": exact_index, "clean": clean_index}
        return _amll_index

def _find_amll_lyric_file(track_name, artist_name):
    index = _load_amll_index()
    if not index:
        return None
    exact_k = title_key(track_name)
    clean_k = title_key(clean_title(track_name, artist_name))
    if not exact_k and not clean_k:
        return None
    expected_versions = version_tags(track_name)
    cleaned_artist = clean_artist(artist_name)

    def _pick(bucket, check_versions):
        best = None
        for e in bucket:
            if check_versions and version_tags(e["title"]) != expected_versions:
                continue
            if cleaned_artist and e["artists"]:
                if not any(artist_matches(clean_artist(a), cleaned_artist) for a in e["artists"]):
                    continue
            fname = e["file"]
            # The filename comes from downloaded data — never build a URL from a
            # shape we don't expect (blocks path traversal / URL smuggling)
            if '/' in fname or '\\' in fname or '..' in fname or not AMLL_SAFE_FILENAME.fullmatch(fname):
                continue
            # Names start with a ms timestamp, so lexicographically-latest = newest revision
            if best is None or fname > best:
                best = fname
        return best

    found = _pick(index["exact"].get(exact_k, ()), check_versions=False)
    if found:
        return found
    if clean_k:
        return _pick(index["clean"].get(clean_k, ()), check_versions=True)
    return None

_TTM_ROLE = '{http://www.w3.org/ns/ttml#metadata}role'

def _localname(tag):
    """Element name without namespace — AMLL files mix namespaced and xmlns=\"\" elements."""
    return tag.split('}')[-1] if isinstance(tag, str) else ''

def _parse_ttml_time(val):
    """TTML clock values: 'mm:ss.mmm', 'hh:mm:ss.mmm', or seconds like '12.5s'."""
    if not val:
        return None
    val = val.strip()
    try:
        if ':' not in val:
            return float(val[:-1]) if val.endswith('s') else float(val)
        t = 0.0
        for part in val.split(':'):
            t = t * 60 + float(part)
        return t
    except ValueError:
        return None

def _fmt_lrc_time(seconds):
    seconds = max(0.0, seconds)
    m = int(seconds // 60)
    s = seconds - m * 60
    return f"{m:02d}:{s:06.3f}"

def _ttml_to_enhanced_lrc(xml_bytes):
    """Convert AMLL TTML (word-synced) into an Enhanced LRC string."""
    root = SafeET.fromstring(xml_bytes)
    lines = []
    word_synced_lines = 0
    for p in root.iter():
        if _localname(p.tag) != 'p':
            continue
        begin = _parse_ttml_time(p.get('begin'))
        end = _parse_ttml_time(p.get('end'))
        if begin is None:
            continue

        words = []
        for span in list(p):
            if _localname(span.tag) != 'span':
                continue
            # Skip translations, romanizations, background vocals etc.
            if span.get(_TTM_ROLE):
                continue
            wb = _parse_ttml_time(span.get('begin'))
            # Some files carry the inter-word spaces as tail text BETWEEN the
            # spans rather than inside them — dropping tails glues words together
            text = (span.text or '') + (span.tail or '')
            text = re.sub(r'\s+', ' ', text)
            if wb is None or not text.strip():
                continue
            we = _parse_ttml_time(span.get('end'))
            words.append((wb, we, text))

        if words:
            parts = [f"[{_fmt_lrc_time(begin)}]"]
            for wb, we, text in words:
                parts.append(f"<{_fmt_lrc_time(wb)}>{text}")
            tail = end if end is not None else words[-1][1]
            if tail is not None:
                parts.append(f"<{_fmt_lrc_time(tail)}>")
            lines.append(''.join(parts))
            word_synced_lines += 1
        else:
            # Line has no per-word syllables — emit as a normal line-level entry
            plain = ''.join(
                (s.text or '') + (s.tail or '') for s in p.iter()
                if _localname(s.tag) == 'span' and not s.get(_TTM_ROLE)
            ) or (p.text or '')
            plain = re.sub(r'\s+', ' ', plain).strip()
            if plain:
                lines.append(f"[{_fmt_lrc_time(begin)}]{plain}")

    # Too little word-synced content to be worth preferring over lrclib
    if word_synced_lines < 4:
        return None
    return '\n'.join(lines)

def fetch_amll_lyrics(track_name, artist_name):
    """Word-synced lyrics from the AMLL TTML Database as Enhanced LRC, or None."""
    try:
        fname = _find_amll_lyric_file(track_name, artist_name)
        if not fname:
            return None
        xml_bytes = _download_capped(f"{AMLL_REPO_RAW}/raw-lyrics/{fname}", AMLL_TTML_MAX_BYTES, timeout=10)
        if not xml_bytes:
            return None
        lrc = _ttml_to_enhanced_lrc(xml_bytes)
        if lrc:
            logging.info(f"Found word-synced lyrics in AMLL TTML DB: {track_name} ({fname})")
        return lrc
    except Exception as e:
        logging.warning(f"AMLL TTML DB lookup failed for '{track_name}': {e}")
        return None

def fetch_netease_lyrics(track_name, artist_name, album_name='', duration=0):
    """Fallback synced/word-synced lyrics from NetEase Cloud Music, or None."""
    return netease_provider.fetch(track_name, artist_name, album_name, duration)


def fetch_lyrics(track_name, artist_name, album_name, duration=0):
    # Check persistent cache first
    cache_key = recording_key(track_name, artist_name, album_name, duration)
    cached = lyrics_db.get(cache_key)
    if cached == INSTRUMENTAL_SENTINEL:
        raise InstrumentalTrack('This track is instrumental.')
    if isinstance(cached, str) and cached.strip():
        logging.info(f"Loaded lyrics from persistent cache: {track_name}")
        return cached

    def finish(lyrics):
        # Optional word timing enrichment happens after the base result is published.
        if lyrics:
            with _state_lock:
                lyrics_db[cache_key] = lyrics
                save_cache(lyrics_db)
        return lyrics

    def cache_instrumental():
        with _state_lock:
            lyrics_db[cache_key] = INSTRUMENTAL_SENTINEL
            save_cache(lyrics_db)
        raise InstrumentalTrack('This track is instrumental.')

    # Using lrclib.net because it's free and doesn't require API keys
    plain_fallback = None
    exact_record = None
    candidates = []
    try:
        # --- Pass 1, Attempt 1: structured /api/get (exact lookup) ---
        params = {
            "track_name": track_name.strip(),
            "artist_name": artist_name.strip(),
        }
        if album_name and album_name.strip():
            params["album_name"] = album_name.strip()

        if 1 <= duration <= 3600:
            params['duration'] = duration
        response = lyrics_provider.get('get', params)
        if response.status_code == 429 or response.status_code >= 500:
            response.raise_for_status()
        if response.status_code == 200:
            rec = response.json()
            candidates.append(rec)
            data = _best_result(candidates, track_name, artist_name, album_name, duration)
            if data and data.get("syncedLyrics"):
                return finish(data["syncedLyrics"])
            # Has only plain lyrics — save as fallback but keep trying for synced
            plain_fallback = data.get("plainLyrics") if data else None
            exact_record = data

        # --- Pass 1, Attempt 2: structured /api/search with track+artist fields ---
        search_params = {
            "track_name": track_name.strip(),
            "artist_name": artist_name.strip(),
        }
        search_res = lyrics_provider.get('search', search_params)
        if search_res.status_code == 429 or search_res.status_code >= 500:
            search_res.raise_for_status()
        if search_res.status_code == 200:
            results = search_res.json()
            candidates.extend(results)
            if exact_record:
                results = [exact_record] + results
            best = _best_result(results, track_name, artist_name, album_name, duration)
            if best:
                if best.get("syncedLyrics"):
                    return finish(best["syncedLyrics"])
                plain_fallback = plain_fallback or best.get("plainLyrics")

        # --- Pass 1, Attempt 3: freetext /api/search ---
        q_res = lyrics_provider.get('search', {'q': title_key(track_name) + ' ' + artist_name.strip()})
        if q_res.status_code == 429 or q_res.status_code >= 500:
            q_res.raise_for_status()
        if q_res.status_code == 200:
            results = q_res.json()
            candidates.extend(results)
            if exact_record:
                results = [exact_record] + results
            best = _best_result(results, track_name, artist_name, album_name, duration)
            if best:
                if best.get("syncedLyrics"):
                    return finish(best["syncedLyrics"])
                plain_fallback = plain_fallback or best.get("plainLyrics")

        # --- Pass 2: relaxed matching on existing candidates + cleaned-metadata search ---
        relaxed_best = _best_result(candidates, track_name, artist_name, album_name, duration, relaxed=True)
        if relaxed_best:
            if relaxed_best.get("syncedLyrics"):
                return finish(relaxed_best["syncedLyrics"])
            plain_fallback = plain_fallback or relaxed_best.get("plainLyrics")

        cleaned_title = clean_title(track_name, artist_name)
        cleaned_artist = clean_artist(artist_name)
        if (cleaned_title, cleaned_artist) != (track_name.strip(), artist_name.strip()):
            clean_res = lyrics_provider.get('search', {
                'track_name': cleaned_title,
                'artist_name': cleaned_artist,
            })
            if clean_res.status_code == 429 or clean_res.status_code >= 500:
                clean_res.raise_for_status()
            if clean_res.status_code == 200:
                results = clean_res.json()
                candidates.extend(results)
                best = _best_result(results, track_name, artist_name, album_name, duration, relaxed=True)
                if best:
                    if best.get("syncedLyrics"):
                        return finish(best["syncedLyrics"])
                    plain_fallback = plain_fallback or best.get("plainLyrics")

        if not plain_fallback and is_instrumental_match(candidates, track_name, artist_name, album_name, duration):
            cache_instrumental()

    except InstrumentalTrack:
        raise
    except Exception as e:
        logging.error(f"Failed to fetch lyrics: {e}")
        if plain_fallback:
            return finish(plain_fallback)
        raise

    # --- Fallback Providers (only reached when LRCLIB did not return synced lyrics) ---
    amll_lrc = fetch_amll_lyrics(track_name, artist_name)
    if amll_lrc:
        return finish(amll_lrc)

    try:
        netease_lrc = fetch_netease_lyrics(track_name, artist_name, album_name, duration)
    except InstrumentalTrack:
        if plain_fallback:
            return finish(plain_fallback)
        cache_instrumental()
    if netease_lrc:
        if re.search(r'\[\d+:\d+(?:\.\d+)?\]', netease_lrc):
            return finish(netease_lrc)
        plain_fallback = plain_fallback or netease_lrc

    # --- Final fallback: plain lyrics if nothing synced found ---
    if plain_fallback:
        return finish(plain_fallback)

    if (_best_result(candidates, track_name, artist_name, album_name, duration=0)
            or _best_result(candidates, track_name, artist_name, album_name, duration=0, relaxed=True)):
        raise RecordingMismatch('Lyrics found, but their track length differs from your music app. No safe match found.')
    return None

_song_generation = 0


def _bump_lyrics_version():
    current_song_state['lyrics_version'] = current_song_state.get('lyrics_version', 0) + 1


def update_state(media_info):
    global _song_generation
    with _state_lock:
        if not media_info:
            if current_song_state.get('song_id'):
                _song_generation += 1
            current_song_state.update(song_id='', lyrics=None, lyrics_error='', lyrics_retry_at=0,
                                      lyrics_misses=0, is_playing=False, position=0, thumbnail_url='')
            _bump_lyrics_version()
            return
        recording = recording_key(media_info['title'], media_info['artist'],
                                  media_info['album'], media_info['duration'])
        song_id = json.dumps([media_info['source_id'], recording])
        changed = song_id != current_song_state.get('song_id')
        prev_thumb = current_song_state.get('thumbnail', '')
        current_song_state.update(media_info)
        current_song_state.update(song_id=song_id, recording_id=recording)
        new_thumb = media_info.get('thumbnail', '')
        if new_thumb != prev_thumb or (new_thumb and not current_song_state.get('thumbnail_url')):
            current_song_state['thumbnail_url'] = _register_artwork(new_thumb) if new_thumb else ''
        if changed:
            _song_generation += 1
            current_song_state.update(lyrics=None, lyrics_error='', lyrics_retry_at=0, lyrics_misses=0)
            _bump_lyrics_version()
        # Fallback to online artwork if Windows SMTC omitted thumbnail and cover isn't cached
        if ('thumbnail' in media_info and not new_thumb
                and media_info['title'].strip() and media_info['artist'].strip()):
            art_key = (media_info.get('source_id', ''), media_info['title'],
                       media_info['artist'], media_info['album'])
            if art_key not in _artwork_online_misses and art_key not in _artwork_online_inflight:
                _artwork_online_inflight.add(art_key)
                art_gen = _song_generation

                def fetch_art_bg(key=art_key, gen=art_gen):
                    global _thumbnail_data
                    try:
                        with _state_lock:
                            if gen != _song_generation or current_song_state.get('thumbnail'):
                                return
                        image_bytes = fetch_online_artwork(key[1], key[2], key[3])
                        if not image_bytes:
                            if len(_artwork_online_misses) > 256:
                                _artwork_online_misses.clear()
                            _artwork_online_misses.add(key)
                            return
                        try:
                            saved = artwork_cache.put(key[1], key[2], key[3], image_bytes)
                        except Exception as error:
                            logging.warning('Could not save online cover: %s', error)
                            saved = ''
                        if not saved:
                            saved = 'data:image/jpeg;base64,' + base64.b64encode(image_bytes).decode('ascii')
                        with _state_lock:
                            if _thumbnail_key == key and not _thumbnail_native_loaded:
                                _thumbnail_data = saved
                            if gen == _song_generation and not current_song_state.get('thumbnail'):
                                current_song_state['thumbnail'] = saved
                                current_song_state['thumbnail_url'] = _register_artwork(saved)
                    finally:
                        _artwork_online_inflight.discard(key)

                _artwork_executor.submit(fetch_art_bg)
        # Spotify can expose a title before all of its metadata at startup.
        # Keep watching rather than permanently recording that incomplete lookup as a miss.
        if not media_info['title'].strip() or not media_info['artist'].strip():
            if current_song_state.get('lyrics_error') != 'Waiting for song details from your music app.':
                current_song_state.update(lyrics=None, lyrics_error='Waiting for song details from your music app.')
                _bump_lyrics_version()
            return
        retry = ((current_song_state.get('lyrics') is None
                  or (current_song_state.get('lyrics') == '' and current_song_state.get('lyrics_misses', 0) < 3))
                 and time.monotonic() >= current_song_state.get('lyrics_retry_at', 0))
        if changed or retry:
            generation = _song_generation
            current_song_state['lyrics'] = 'Loading...'
            current_song_state.update(lyrics_error='', lyrics_retry_at=0)
            current_song_state['last_fetch_time'] = time.time()
            _bump_lyrics_version()

            def fetch_bg():
                with _state_lock:
                    if generation != _song_generation:
                        return
                error, retry_at = '', 0
                is_instrumental = False
                try:
                    lyrics = fetch_lyrics(media_info['title'], media_info['artist'],
                                          media_info['album'], media_info['duration']) or ''
                except InstrumentalTrack as failure:
                    lyrics, error, is_instrumental = '', str(failure), True
                except RecordingMismatch as failure:
                    lyrics, error = '', str(failure)
                except ProviderRetry as failure:
                    lyrics = None
                    error = 'Lyrics provider is busy. Waiting before retrying.'
                    retry_at = time.monotonic() + failure.retry_after
                except Exception:
                    lyrics = None  # A transient failure can retry after the backoff.
                    error = 'Lyrics connection failed. Retrying shortly.'
                    retry_at = time.monotonic() + 15
                with _state_lock:
                    # Reject stale responses, including an A -> B -> A switch.
                    if generation == _song_generation:
                        if is_instrumental:
                            current_song_state['lyrics_misses'] = 3
                        elif lyrics == '':
                            misses = current_song_state.get('lyrics_misses', 0) + 1
                            current_song_state['lyrics_misses'] = misses
                            error = error or 'No matching lyrics found for this recording.'
                            # Two bounded retries recover a temporarily empty startup response.
                            # A genuine catalog miss must not hammer the provider indefinitely.
                            if misses < 3:
                                retry_at = time.monotonic() + (5 if misses == 1 else 20)
                                error += ' Retrying shortly.'
                        elif lyrics:
                            current_song_state['lyrics_misses'] = 0
                        current_song_state['lyrics'] = lyrics
                        current_song_state.update(lyrics_error=error, lyrics_retry_at=retry_at)
                        _bump_lyrics_version()
                    else:
                        return
                if lyrics and re.search(r'\[\d+:\d+\.\d+\]', lyrics) and not re.search(r'<\d+:\d+\.\d+>', lyrics):
                    def enrich_bg():
                        with _word_fetch_lock:
                            with _state_lock:
                                if generation != _song_generation:
                                    return
                            enhanced = fetch_amll_lyrics(media_info['title'], media_info['artist'])
                            if enhanced and compatible_word_lyrics(enhanced, lyrics):
                                with _state_lock:
                                    if generation != _song_generation:
                                        return
                                    lyrics_db[recording] = enhanced
                                    save_cache(lyrics_db)
                                    current_song_state['lyrics'] = enhanced
                                    _bump_lyrics_version()
                    threading.Thread(target=enrich_bg, daemon=True).start()

            threading.Thread(target=fetch_bg, daemon=True).start()


media_monitor = MediaMonitor(GlobalSystemMediaTransportControlsSessionManager.request_async,
                             get_media_info, update_state,
                             lambda: sync_preferences['preferred_source'])


@app.route('/')
def index():
    return app.send_static_file('index.html')

@app.route('/settings', methods=['GET', 'POST'])
def handle_settings():
    global global_settings
    if flask_request.method == 'POST':
        data = flask_request.get_json() or {}
        global_settings.update(data)
        return jsonify({"success": True, "settings": global_settings})
    else:
        return jsonify(global_settings)


@app.route('/artwork/cache', methods=['GET', 'DELETE'])
def handle_artwork_cache():
    try:
        return jsonify(artwork_cache.clear() if flask_request.method == 'DELETE' else artwork_cache.stats())
    except OSError:
        logging.exception('Could not access cover cache')
        return jsonify({'error': 'Could not access saved covers.'}), 500

def _ensure_monitor_started():
    global _monitor_started
    if not _monitor_started:
        run_on_media_loop(media_monitor.start())
        _monitor_started = True


@app.route('/artwork/<etag>')
def serve_artwork(etag):
    if not re.fullmatch(r'[0-9a-f]{16}', etag):
        return jsonify({'error': 'Invalid artwork id'}), 400
    entry = _artwork_blobs.get(etag)
    if not entry:
        return jsonify({'error': 'Artwork not found'}), 404
    mime_type, raw_bytes = entry
    return Response(
        raw_bytes,
        mimetype=mime_type,
        headers={'Cache-Control': 'public, max-age=86400, immutable'},
    )


@app.route('/current')
def current_track():
    _ensure_monitor_started()
    with _state_lock:
        response = dict(current_song_state)
    if not response.get('song_id'):
        return jsonify({'error': 'No media currently playing', 'settings': global_settings}), 404
    response['settings'] = global_settings
    response['lyric_offset_ms'] = sync_preferences['offsets'].get(response['recording_id'], 0)
    if flask_request.args.get('compact') == '1':
        response.pop('thumbnail', None)
        client_ver = flask_request.args.get('lyrics_version')
        if client_ver is not None and client_ver == str(response.get('lyrics_version', 0)):
            response.pop('lyrics', None)
            response['lyrics_unchanged'] = True
    return jsonify(response)


_source_names = {}


def source_display_name(source):
    if source not in _source_names:
        try:
            from winsdk.windows.applicationmodel import AppInfo
            info = AppInfo.get_from_app_user_model_id(source)
            name = info.display_info.display_name if info else ''
        except Exception:
            name = ''
        fallback = source.rsplit('\\', 1)[-1].removesuffix('.exe')
        _source_names[source] = name or {'chrome': 'Google Chrome', 'msedge': 'Microsoft Edge',
                                       'Spotify': 'Spotify'}.get(fallback, fallback)
    return _source_names[source]


@app.route('/sources', methods=['GET', 'POST'])
def media_sources():
    run_on_media_loop(media_monitor.start())
    if flask_request.method == 'POST':
        data = flask_request.get_json(silent=True) or {}
        source = data.get('source_id')
        if not isinstance(source, str) or len(source) > 512:
            return jsonify({'error': 'Invalid music app'}), 400
        with _preferences_lock:
            previous = sync_preferences['preferred_source']
            sync_preferences['preferred_source'] = source
            try:
                save_sync_preferences()
            except OSError:
                sync_preferences['preferred_source'] = previous
                return jsonify({'error': 'Could not save music app'}), 500
        run_on_media_loop(media_monitor.refresh())
    return jsonify({'sources': [{'id': source, 'name': source_display_name(source)} for source in media_monitor.sources],
                    'selected_source': sync_preferences['preferred_source']})


@app.route('/lyrics/offset', methods=['POST'])
def save_lyric_offset():
    data = flask_request.get_json(silent=True) or {}
    offset = data.get('offset_ms')
    if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(offset) or abs(offset) > 10000:
        return jsonify({'error': 'Timing adjustment must be between -10000 and 10000 ms'}), 400
    with _state_lock, _preferences_lock:
        if not current_song_state.get('song_id') or data.get('song_id') != current_song_state['song_id']:
            return jsonify({'error': 'The song changed. Try again.'}), 409
        recording = current_song_state['recording_id']
        previous = sync_preferences['offsets'].get(recording, 0)
        sync_preferences['offsets'][recording] = round(offset)
        try:
            save_sync_preferences()
        except OSError:
            sync_preferences['offsets'][recording] = previous
            return jsonify({'error': 'Could not save timing adjustment'}), 500
    return jsonify({'offset_ms': round(offset), 'song_id': data['song_id']})


@app.route('/control/seek', methods=['POST'])
def control_seek():
    data = flask_request.get_json(silent=True) or {}
    try:
        position = float(data.get('position'))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid position"}), 400

    if not math.isfinite(position):
        return jsonify({'error': 'Invalid position'}), 400
    success = run_on_media_loop(seek_media(position))
    if success:
        run_on_media_loop(media_monitor.refresh())
        return jsonify({"success": True})
    return jsonify({"error": "Failed to seek"}), 500

@app.route('/control/<action>', methods=['POST'])
def control_action(action):
    if action not in ['play', 'pause', 'next', 'prev']:
        return jsonify({"error": "Invalid action"}), 400
        
    success = run_on_media_loop(control_media(action))
    if success:
        run_on_media_loop(media_monitor.refresh())
        return jsonify({"success": True})
    else:
        return jsonify({"error": "Failed to control media"}), 500


@app.route('/miniplayer/toggle', methods=['POST'])
def toggle_miniplayer():
    """Toggle the always-on-top miniplayer window."""
    data = flask_request.get_json() or {}
    show = data.get('show', True)

    create_func = app.config.get('create_miniplayer')
    hide_func = app.config.get('hide_miniplayer')

    if show and create_func:
        create_func()
        if main_window:
            try:
                main_window.evaluate_js("if (window.onMiniplayerVisibilityChanged) { window.onMiniplayerVisibilityChanged(true); }")
            except Exception as e:
                logging.error(f"Error notifying main window of miniplayer open: {e}")
        return jsonify({"success": True, "visible": True})
    elif not show and hide_func:
        hide_func()
        if main_window:
            try:
                main_window.evaluate_js("if (window.onMiniplayerVisibilityChanged) { window.onMiniplayerVisibilityChanged(false); }")
            except Exception as e:
                logging.error(f"Error notifying main window of miniplayer close: {e}")
        return jsonify({"success": True, "visible": False})

    return jsonify({"error": "Miniplayer functions not initialized"}), 500

# --- Windows 11 rounds every top-level window's corners via DWM by default.
# In fullscreen, pywebview just resizes the window to the screen rather than
# removing that OS-level rounding, so the rounded corners clip the content
# and the desktop shows through underneath. We turn rounding off while
# fullscreen and restore it in windowed mode (where it looks normal).
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
is_main_window_fullscreen = False

def _set_window_corner_rounding(window_title, rounded):
    try:
        hwnd = ctypes.windll.user32.FindWindowW(None, window_title)
        if not hwnd:
            return
        preference = ctypes.c_int(DWMWCP_DEFAULT if rounded else DWMWCP_DONOTROUND)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(preference), ctypes.sizeof(preference)
        )
    except Exception as e:
        # Silently no-op on Windows 10 or anything older than build 22000 —
        # this attribute simply isn't supported there.
        logging.info(f"Could not set window corner preference: {e}")

@app.route('/window/fullscreen', methods=['POST'])
def toggle_fullscreen():
    """Toggle fullscreen of the main window."""
    if main_window is not None:
        _toggle_main_fullscreen()
        return jsonify({"success": True})
    return jsonify({"error": "Main window not initialized"}), 500


def _toggle_main_fullscreen():
    global is_main_window_fullscreen
    controls = app.config.get('window_controls')
    if controls:
        controls.toggle_fullscreen()
        is_main_window_fullscreen = controls.fullscreen
        _set_window_corner_rounding('Lyrical', rounded=not is_main_window_fullscreen)
        main_window.evaluate_js(
            f"window.onNativeWindowStateChanged && window.onNativeWindowStateChanged({json.dumps(controls.get_state())});"
        )

@app.route('/save-card', methods=['POST'])
def save_card():
    """Save a lyric card image via a native Windows Save As dialog (tkinter)."""
    data = flask_request.get_json()
    b64_data = data.get('image', '')
    filename = data.get('filename', 'lyrical_card.png')
    
    if ',' in b64_data:
        b64_data = b64_data.split(',')[1]
    
    result = {'saved': False}
    
    def do_save():
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()  # Hide the root window
        root.attributes('-topmost', True)  # Make sure dialog appears on top
        
        save_path = filedialog.asksaveasfilename(
            defaultextension='.png',
            filetypes=[('PNG Image', '*.png'), ('All files', '*.*')],
            initialfile=filename
        )
        
        root.destroy()
        
        if save_path:
            try:
                with open(save_path, 'wb') as f:
                    f.write(base64.b64decode(b64_data))
                result['saved'] = True
            except Exception as e:
                logging.error(f"Failed to write image: {e}")
    
    # tkinter must run on its own thread to avoid blocking Flask
    save_thread = threading.Thread(target=do_save)
    save_thread.start()
    save_thread.join(timeout=60)  # Wait up to 60 seconds for user to pick a location
    
    return jsonify(result)


# ==================== SYSTEM TRAY FUNCTIONS ====================

def create_tray_icon():
    """Create system tray icon with menu."""
    global tray_icon, main_window, miniplayer_window
    
    if not HAS_SYSTRAY:
        return
    
    # Try to load the app icon, fall back to generated one
    def create_image():
        try:
            icon_path = resource_path('icon.ico')
            if os.path.exists(icon_path):
                with Image.open(icon_path) as source:
                    return source.convert('RGBA')
        except Exception:
            pass
        
        # Fallback: create a simple music note icon
        image = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
        dc = ImageDraw.Draw(image)
        # Draw a music note
        dc.ellipse((15, 15, 25, 25), fill='white')
        dc.line((25, 20, 40, 20, 40, 45, 25, 45), fill='white', width=2)
        dc.line((25, 25, 25, 45), fill='white', width=2)
        return image
    
    icon_image = create_image()
    
    def show_window(icon, item):
        show_from_tray()
    
    def hide_window(icon, item):
        hide_to_tray()
    
    def exit_app(icon, item):
        global tray_icon
        if tray_icon:
            tray_icon.stop()
        os._exit(0)
    
    # Create tray menu
    menu = pystray.Menu(
        pystray.MenuItem('Show', show_window, default=True),
        pystray.MenuItem('Hide', hide_window),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('Exit', exit_app)
    )
    
    # Create and run tray icon
    tray_icon = pystray.Icon("Lyrical", icon_image, "Lyrical - Lyrics Viewer", menu)
    tray_icon.run()


def start_tray_icon():
    """Start system tray icon in a separate thread."""
    global tray_thread
    if HAS_SYSTRAY and tray_thread is None:
        tray_thread = threading.Thread(target=create_tray_icon, daemon=True)
        tray_thread.start()


def hide_to_tray():
    """Hide main window to system tray."""
    global main_window, window_hidden
    if main_window:
        main_window.hide()
        window_hidden = True
        try:
            main_window.evaluate_js("if (window.onWindowVisibilityChanged) { window.onWindowVisibilityChanged(true); }")
        except Exception as e:
            logging.error(f"Error notifying main window hidden: {e}")


def show_from_tray():
    """Show main window from system tray."""
    global main_window, window_hidden
    if main_window:
        main_window.show()
        main_window.restore()
        window_hidden = False
        try:
            main_window.evaluate_js("if (window.onWindowVisibilityChanged) { window.onWindowVisibilityChanged(false); }")
        except Exception as e:
            logging.error(f"Error notifying main window shown: {e}")


@app.route('/window/hide', methods=['POST'])
def hide_window():
    """Hide window to system tray."""
    hide_to_tray()
    return jsonify({"success": True, "hidden": True})


@app.route('/window/show', methods=['POST'])
def show_window():
    """Show window from system tray."""
    show_from_tray()
    return jsonify({"success": True, "hidden": False})


@app.route('/window/tray-status', methods=['GET'])
def get_tray_status():
    """Get current tray/window status."""
    global window_hidden
    return jsonify({
        "hidden": window_hidden,
        "tray_supported": HAS_SYSTRAY,
        "tray_active": tray_icon is not None
    })

if __name__ == '__main__':
    import webview
    from werkzeug.serving import make_server
    import signal

    # Global window references
    main_window = None
    miniplayer_window = None
    http_server = None

    def start_server():
        global http_server
        http_server = make_server('127.0.0.1', 5000, app, threaded=True)
        http_server.serve_forever()

    def create_miniplayer_window():
        """Create the always-on-top miniplayer window."""
        global miniplayer_window
        if miniplayer_window is not None:
            miniplayer_window.show()
            try:
                miniplayer_window.evaluate_js("if (window.onWindowVisibilityChanged) { window.onWindowVisibilityChanged(false); }")
            except Exception as e:
                logging.error(f"Error notifying miniplayer shown: {e}")
            return miniplayer_window

        miniplayer_window = webview.create_window(
            'Lyrical Miniplayer',
            'http://127.0.0.1:5000/miniplayer.html',
            width=360,
            height=360,
            on_top=True,  # Always stays on top of other windows
            resizable=False,  # Fixed size like a widget
            frameless=True,  # No title bar - clean look
            easy_drag=True,  # Drag by clicking anywhere
            background_color='#0d1b1a'
        )
        return miniplayer_window

    def hide_miniplayer():
        """Hide the miniplayer window."""
        global miniplayer_window
        if miniplayer_window is not None:
            miniplayer_window.hide()
            try:
                miniplayer_window.evaluate_js("if (window.onWindowVisibilityChanged) { window.onWindowVisibilityChanged(true); }")
            except Exception as e:
                logging.error(f"Error notifying miniplayer hidden: {e}")

    # Store functions in app config for JS to call
    app.config['create_miniplayer'] = create_miniplayer_window
    app.config['hide_miniplayer'] = hide_miniplayer

    print("Starting Lyrics Backend Engine...")

    # Start the local server as daemon thread
    server_thread = threading.Thread(target=start_server, daemon=True)
    server_thread.start()

    # Wait a moment for server to start
    import time
    time.sleep(1)

    # Start system tray icon (if supported)
    start_tray_icon()
    time.sleep(0.5)  # Give tray icon time to start

    # Create the main application window
    window_controls = WindowControls(exit_fullscreen=_toggle_main_fullscreen)
    app.config['window_controls'] = window_controls
    main_window = webview.create_window(
        'Lyrical',
        'http://127.0.0.1:5000',
        width=1000,
        height=720,
        min_size=(850, 600),
        frameless=True,
        easy_drag=False,
        resizable=True,
        js_api=window_controls,
        background_color='#0d1b1a'
    )

    window_controls._window = main_window

    def notify_window_state(maximized):
        try:
            # Native notifications run asynchronously; read the current state
            # instead of applying an older maximize/restore event after a toggle.
            window_controls.sync_native_state()
            main_window.evaluate_js(
                f"window.onNativeWindowStateChanged && window.onNativeWindowStateChanged({json.dumps(window_controls.get_state())});"
            )
        except Exception as e:
            logging.info(f"Could not sync caption buttons: {e}")

    def on_maximized():
        notify_window_state(True)

    def on_restored():
        notify_window_state(False)

    def on_closed():
        global tray_icon
        print("Main window closed. Force exiting process...")
        if tray_icon:
            try:
                tray_icon.stop()
            except Exception:
                pass
        os._exit(0)

    def on_minimized():
        global window_hidden
        # Hide to tray when minimized
        if HAS_SYSTRAY:
            hide_to_tray()

    main_window.events.maximized += on_maximized
    main_window.events.restored += on_restored
    main_window.events.closed += on_closed
    main_window.events.minimized += on_minimized

    try:
        webview.start()
    except KeyboardInterrupt:
        pass
    finally:
        # Shutdown the Flask server
        if http_server:
            http_server.shutdown()
        # Stop tray icon if running
        if tray_icon:
            tray_icon.stop()
        # Force exit the entire process including all threads
        print("Shutting down Lyrical...")
        os._exit(0)

