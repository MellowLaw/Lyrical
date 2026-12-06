"""Recording identity and conservative lyric candidate selection."""
import json
import math
import re
import unicodedata


class RecordingMismatch(ValueError):
    """Lyrics exist for the identity, but not for the reported track length."""


class InstrumentalTrack(ValueError):
    """The matched recording is explicitly marked instrumental."""


_VERSION_PATTERN = re.compile(
    r'\b(live|acoustic|sped\s*up|slowed|reverb|remix|karaoke|instrumental|'
    r'demo|unplugged|piano|cover|extended|a\s*capella|acapella|nightcore|'
    r'stripped|orchestral)\b',
    re.I,
)

_BRACKET_NOISE = re.compile(
    r'\s*[\(\[]\s*(?:'
    r'(?:feat\.?|ft\.?|featuring|with)\b[^\)\]]*|'
    r'official\s+(?:music\s+|lyric\s+)?(?:video|audio|visualizer)|'
    r'lyric\s+video|lyrics?|audio|visualizer|hd|4k|explicit|clean|'
    r'(?:\d{4}\s*)?remaster(?:ed)?(?:\s*\d{4})?|'
    r'radio\s+edit|single\s+version|album\s+version|original\s+mix|'
    r'from\s+["\'].*?["\']'
    r')\s*[\)\]]',
    re.I,
)

_DASH_NOISE = re.compile(
    r'\s+[-–—]\s+(?:'
    r'(?:\d{4}\s*)?remaster(?:ed)?(?:\s*\d{4})?|'
    r'radio\s+edit|single\s+version|album\s+version|original\s+mix|'
    r'official\s+(?:music\s+|lyric\s+)?(?:video|audio)|'
    r'explicit|clean'
    r')\s*$',
    re.I,
)


def normalize(text):
    return ' '.join(re.sub(r'[^\w\s]', '', (text or '').casefold()).split())


def title_key(text):
    text = unicodedata.normalize('NFKC', text or '').casefold()
    text = re.sub(r"['’]", '', text)
    return ' '.join(re.sub(r'[^\w\s]', ' ', text).split())


def version_tags(text):
    """Extract normalized alternate-recording qualifiers that must not be cross-matched."""
    tags = set()
    for match in _VERSION_PATTERN.finditer(unicodedata.normalize('NFKC', text or '')):
        tag = re.sub(r'\s+', ' ', match.group(1).casefold()).strip()
        if tag == 'a capella':
            tag = 'acapella'
        tags.add(tag)
    return frozenset(tags)


def clean_artist(text):
    """Strip streaming/YouTube channel suffixes while preserving artist identity."""
    cleaned = (text or '').strip()
    cleaned = re.sub(r'\s*[-–—]\s*topic\s*$', '', cleaned, flags=re.I)
    cleaned = re.sub(r'\s+official(?:\s+channel)?\s*$', '', cleaned, flags=re.I)
    cleaned = re.sub(r'\s+vevo\s*$', '', cleaned, flags=re.I)
    cleaned = ' '.join(cleaned.split())
    return cleaned or (text or '').strip()


def clean_title(text, artist=''):
    """Strip non-version noise (feat., Official Video, Remastered, etc.) for Pass 2."""
    original = (text or '').strip()
    cleaned = original
    cleaned_artist = clean_artist(artist)
    if cleaned_artist:
        prefix_match = re.match(r'^(.+?)\s+[-–—]\s+(.+)$', cleaned)
        if prefix_match and normalize(prefix_match.group(1)) == normalize(cleaned_artist):
            cleaned = prefix_match.group(2).strip()

    def _strip_bracket(match):
        if version_tags(match.group(0)):
            return match.group(0)
        return ''

    prev = None
    while prev != cleaned:
        prev = cleaned
        cleaned = _BRACKET_NOISE.sub(_strip_bracket, cleaned)
        cleaned = _DASH_NOISE.sub('', cleaned)
        cleaned = ' '.join(cleaned.split()).strip(' -–—')
    return cleaned or original


def _has_usable_anchors(synced_lyrics, duration):
    anchors = [int(m) * 60 + int(s) + float('0.' + (f or '0'))
               for m, s, f in re.findall(r'\[(\d{1,3}):([0-5]\d)(?:\.(\d{1,3}))?\]', synced_lyrics or '')]
    return len(set(anchors)) >= 3 and (not duration or max(anchors) <= duration + 2)


def duration_fallback(result, title, artist, album, duration, difference, relaxed=False):
    # Community records sometimes carry inaccurate total lengths. Require strong
    # identity plus usable anchors inside the playing track; never retime them.
    if difference is None:
        return False
    if relaxed:
        if not artist_matches(clean_artist(result.get('artistName', '')), clean_artist(artist)):
            return False
        if result.get('syncedLyrics'):
            return difference <= 6 and _has_usable_anchors(result.get('syncedLyrics'), duration)
        return bool(result.get('plainLyrics')) and difference <= 5
    if difference > min(8, max(3, duration * .04)):
        return False
    if normalize(result.get('artistName')) != normalize(artist):
        return False
    if not album or title_key(result.get('albumName')) != title_key(album):
        return False
    return _has_usable_anchors(result.get('syncedLyrics'), duration)


def recording_key(title, artist, album='', duration=0):
    # Keep version qualifiers and album identity. Legacy title-only cache entries
    # are intentionally not reused: they cannot identify the recording.
    length = round(float(duration)) if duration and math.isfinite(float(duration)) else 0
    return 'recording-v3:' + json.dumps(
        [normalize(title), normalize(artist), normalize(album), length], ensure_ascii=False)


def artist_matches(candidate, expected):
    if not normalize(expected) or not normalize(candidate):
        return False
    if normalize(candidate) == normalize(expected):
        return True
    # Explicit collaboration separators only; never arbitrary substrings.
    split = r'\s+(?:feat\.?|ft\.?|featuring|with|&|x|×)\s+|[,;]'
    left = {normalize(a) for a in re.split(split, candidate, flags=re.I) if normalize(a)}
    right = {normalize(a) for a in re.split(split, expected, flags=re.I) if normalize(a)}
    return bool(left & right)


def best_result(results, title, artist, album='', duration=0, relaxed=False):
    candidates = []
    expected_title_key = title_key(clean_title(title, artist)) if relaxed else title_key(title)
    expected_versions = version_tags(title)
    expected_artist = clean_artist(artist) if relaxed else artist
    for result in results:
        if not isinstance(result, dict) or not (result.get('syncedLyrics') or result.get('plainLyrics')):
            continue
        cand_track = result.get('trackName') or ''
        cand_artist = result.get('artistName') or ''
        if relaxed:
            if title_key(clean_title(cand_track, cand_artist)) != expected_title_key:
                continue
            if version_tags(cand_track) != expected_versions:
                continue
            if not artist_matches(clean_artist(cand_artist), expected_artist):
                continue
        else:
            if title_key(cand_track) != expected_title_key:
                continue
            if not artist_matches(cand_artist, expected_artist):
                continue
        try:
            length = float(result.get('duration') or 0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(length):
            continue
        difference = abs(length - duration) if duration > 0 and length > 0 else None
        strict = difference is None or difference <= 2
        if not strict and not duration_fallback(result, title, artist, album, duration, difference, relaxed=relaxed):
            continue
        score = (strict, normalize(cand_artist) == normalize(artist),
                 bool(album) and normalize(result.get('albumName')) == normalize(album),
                 difference is not None,
                 -(difference or 0), bool(result.get('syncedLyrics')))
        candidates.append((score, result))
    return max(candidates, key=lambda item: item[0])[1] if candidates else None


def is_instrumental_match(results, title, artist, album='', duration=0):
    """Return True if a matching candidate explicitly marks the track as instrumental."""
    expected_clean = title_key(clean_title(title, artist))
    expected_versions = version_tags(title)
    expected_artist = clean_artist(artist)
    for result in results:
        if not isinstance(result, dict) or not result.get('instrumental'):
            continue
        if result.get('syncedLyrics') or result.get('plainLyrics'):
            continue
        cand_track = result.get('trackName') or ''
        cand_artist = result.get('artistName') or ''
        if title_key(clean_title(cand_track, cand_artist)) != expected_clean:
            continue
        if version_tags(cand_track) != expected_versions:
            continue
        if not artist_matches(clean_artist(cand_artist), expected_artist):
            continue
        try:
            length = float(result.get('duration') or 0)
        except (TypeError, ValueError):
            continue
        if duration > 0 and length > 0 and abs(length - duration) > 6:
            continue
        return True
    return False


def compatible_word_lyrics(enhanced, baseline):
    """Only upgrade a matched recording when lyric text and time anchors agree."""
    def lines(text):
        output = {}
        for line in text.splitlines():
            match = re.match(r'\[(\d+):(\d+)\.(\d{2,3})\](.*)', line)
            if not match:
                continue
            plain = normalize(re.sub(r'<\d+:\d+\.\d{2,3}>', '', match[4]))
            if plain:
                output.setdefault(plain, []).append(
                    int(match[1]) * 60 + int(match[2]) + int(match[3]) / 10 ** len(match[3]))
        return output
    source, target = lines(enhanced), lines(baseline)
    shared = source.keys() & target.keys()
    if len(shared) < 3 or len(shared) < min(len(source), len(target)) * 0.6:
        return False
    # Match repeated choruses by their closest occurrence, in both directions.
    return all(min(abs(a - b) for b in target[text]) <= 2
               for text in shared for a in source[text]) and all(
        min(abs(a - b) for b in source[text]) <= 2 for text in shared for a in target[text])
