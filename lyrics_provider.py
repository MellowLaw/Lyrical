"""Serialized, identified LRCLIB and NetEase requests with provider-directed retry deadlines."""
import logging
import math
import re
import threading
import time
from email.utils import parsedate_to_datetime
import requests

from lyric_matching import best_result, clean_artist, clean_title, InstrumentalTrack


class ProviderRetry(requests.RequestException):
    def __init__(self, seconds, status=429):
        self.retry_after = seconds
        self.status = status
        super().__init__(f'Lyrics provider returned {status}; retry after {seconds:.0f}s')


def retry_seconds(value, default=60, now=None):
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        try:
            seconds = parsedate_to_datetime(value).timestamp() - (time.time() if now is None else now)
        except (ValueError, TypeError, OverflowError):
            seconds = default
    return max(1, seconds) if math.isfinite(seconds) else default


class ProviderClient:
    def __init__(self, request, clock=time.monotonic, sleep=time.sleep):
        self.request = request
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self.retry_at = 0
        self.retry_status = 429
        self.last_end = None

    def get(self, endpoint, params):
        with self.lock:
            remaining = self.retry_at - self.clock()
            if remaining > 0:
                raise ProviderRetry(remaining, self.retry_status)
            if self.last_end is not None:
                self.sleep(max(0, .25 - (self.clock() - self.last_end)))
            try:
                response = self.request('https://lrclib.net/api/' + endpoint, params=params,
                    headers={'User-Agent': 'Lyrical/0.2.0 (https://github.com/MellowLaw/lyrics)',
                             'Accept': 'application/json'}, timeout=(4, 6))
                if response.status_code in (429, 503):
                    wait = retry_seconds(response.headers.get('Retry-After'),
                                         60 if response.status_code == 429 else 15)
                    self.retry_at = self.clock() + wait
                    self.retry_status = response.status_code
                    raise ProviderRetry(wait, response.status_code)
                if response.status_code not in (200, 404):
                    response.raise_for_status()
                return response
            finally:
                self.last_end = self.clock()


def _fmt_lrc_ms(ms):
    seconds = max(0.0, ms / 1000.0)
    minutes = int(seconds // 60)
    rem = seconds - minutes * 60
    return f'{minutes:02d}:{rem:06.3f}'


_YRC_LINE = re.compile(r'^\[(\d+),(\d+)\](.*)$')
_YRC_WORD = re.compile(r'\((\d+),(\d+),\d+\)([^\(]*)')


def yrc_to_enhanced_lrc(yrc_text):
    """Convert NetEase YRC word-synced lyrics into Enhanced LRC, or None."""
    if not yrc_text:
        return None
    lines = []
    word_synced_lines = 0
    for raw in yrc_text.splitlines():
        raw = raw.strip()
        if not raw or raw.startswith('{'):
            continue
        line_match = _YRC_LINE.match(raw)
        if not line_match:
            continue
        line_start = int(line_match.group(1))
        line_dur = int(line_match.group(2))
        body = line_match.group(3)
        words = []
        for wm in _YRC_WORD.finditer(body):
            ws = int(wm.group(1))
            wd = int(wm.group(2))
            text = wm.group(3)
            if text:
                words.append((ws, ws + wd, text))
        if words:
            parts = [f'[{_fmt_lrc_ms(line_start)}]']
            for ws, we, text in words:
                parts.append(f'<{_fmt_lrc_ms(ws)}>{text}')
            tail = max(line_start + line_dur, words[-1][1])
            parts.append(f'<{_fmt_lrc_ms(tail)}>')
            lines.append(''.join(parts))
            word_synced_lines += 1
    if word_synced_lines < 4:
        return None
    return '\n'.join(lines)


class NetEaseProvider:
    """Fallback lyrics provider using NetEase Cloud Music public search + lyric API."""

    _HEADERS = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                      '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Referer': 'https://music.163.com/',
        'Accept': 'application/json',
    }

    def __init__(self, request, clock=time.monotonic, sleep=time.sleep):
        self.request = request
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self.retry_at = 0
        self.last_end = None

    def _get(self, url, params):
        with self.lock:
            if self.retry_at > self.clock():
                return None
            if self.last_end is not None:
                self.sleep(max(0, 0.25 - (self.clock() - self.last_end)))
            try:
                response = self.request(url, params=params, headers=self._HEADERS, timeout=(4, 6))
                if response.status_code in (429, 503):
                    wait = retry_seconds(response.headers.get('Retry-After'), 60)
                    self.retry_at = self.clock() + wait
                    return None
                if response.status_code != 200:
                    return None
                return response.json()
            finally:
                self.last_end = self.clock()

    def fetch(self, track_name, artist_name, album_name='', duration=0):
        try:
            query = f'{clean_title(track_name, artist_name)} {clean_artist(artist_name)}'.strip()
            if not query:
                return None
            search_data = self._get(
                'https://music.163.com/api/search/get/web',
                {'s': query, 'type': 1, 'offset': 0, 'limit': 10},
            )
            songs = ((search_data or {}).get('result') or {}).get('songs') or []
            if not songs:
                return None
            candidates = []
            for song in songs:
                if not isinstance(song, dict) or not song.get('id'):
                    continue
                artists = ', '.join(a.get('name', '') for a in (song.get('artists') or []) if a.get('name'))
                candidates.append({
                    'trackName': song.get('name') or '',
                    'artistName': artists,
                    'albumName': (song.get('album') or {}).get('name') or '',
                    'duration': (song.get('duration') or 0) / 1000.0,
                    'plainLyrics': '__pending__',
                    '_netease_id': song['id'],
                })
            matched = (
                best_result(candidates, track_name, artist_name, album_name, duration, relaxed=False)
                or best_result(candidates, track_name, artist_name, album_name, duration, relaxed=True)
            )
            if not matched:
                return None
            lyric_data = self._get(
                'https://music.163.com/api/song/lyric',
                {'id': matched['_netease_id'], 'lv': 1, 'kv': 1, 'tv': 1, 'yv': 1},
            )
            if not isinstance(lyric_data, dict):
                return None
            yrc_raw = (lyric_data.get('yrc') or {}).get('lyric') or ''
            lrc_raw = ((lyric_data.get('lrc') or {}).get('lyric') or '').strip()
            if lyric_data.get('nolyric') and not yrc_raw and not lrc_raw:
                raise InstrumentalTrack('This track is instrumental.')
            enhanced = yrc_to_enhanced_lrc(yrc_raw)
            if enhanced:
                return enhanced
            if lrc_raw and len(lrc_raw.splitlines()) >= 2:
                return lrc_raw
            return None
        except InstrumentalTrack:
            raise
        except Exception as error:
            logging.warning('NetEase lyrics lookup failed for %r: %s', track_name, error)
            return None
