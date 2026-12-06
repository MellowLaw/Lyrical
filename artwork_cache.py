"""Bounded local cache of artwork supplied by Windows media sessions."""
import base64
import hashlib
import io
import os
from pathlib import Path
import re
import threading

from PIL import Image, ImageOps
from lyric_matching import normalize


class ArtworkCache:
    def __init__(self, folder, limit_bytes=50 * 1024 * 1024):
        self.folder = Path(folder)
        self.limit_bytes = limit_bytes
        self._lock = threading.RLock()

    def _path(self, title, artist, album):
        # Without album metadata, isolate the cover to this track.
        identity = repr((normalize(artist), normalize(album), '' if album else normalize(title)))
        return self.folder / (hashlib.sha256(identity.encode()).hexdigest() + '.jpg')

    def _files(self):
        if not self.folder.exists():
            return []
        return [path for path in self.folder.iterdir() if
                re.fullmatch(r'[a-f0-9]{64}\.jpg', path.name) and path.is_file() and not path.is_symlink()]

    def get(self, title, artist, album):
        with self._lock:
            path = self._path(title, artist, album)
            if not path.is_file() or path.is_symlink():
                return ''
            try:
                data = path.read_bytes()
                with Image.open(io.BytesIO(data)) as image:
                    image.verify()
                os.utime(path, None)
                return self._data_url(data)
            except (OSError, ValueError, SyntaxError):
                path.unlink(missing_ok=True)
                return ''

    @staticmethod
    def _data_url(data):
        return 'data:image/jpeg;base64,' + base64.b64encode(data).decode('ascii')

    def put(self, title, artist, album, data):
        if not data or len(data) > 8 * 1024 * 1024:
            return ''
        with Image.open(io.BytesIO(data)) as source:
            image = ImageOps.exif_transpose(source)
            image.thumbnail((512, 512), Image.Resampling.LANCZOS)
            image = image.convert('RGB')
            output = io.BytesIO()
            image.save(output, format='JPEG', quality=85, optimize=True)
        encoded = output.getvalue()
        if len(encoded) > self.limit_bytes:
            return ''
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            target = self._path(title, artist, album)
            files = [p for p in self._files() if p != target]
            size = sum(p.stat().st_size for p in files)
            for path in sorted(files, key=lambda p: p.stat().st_mtime_ns):
                if size + len(encoded) <= self.limit_bytes:
                    break
                size -= path.stat().st_size
                path.unlink()
            temporary = target.with_suffix('.tmp')
            try:
                temporary.write_bytes(encoded)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        return self._data_url(encoded)

    def stats(self):
        with self._lock:
            files = self._files()
            return {'bytes': sum(p.stat().st_size for p in files), 'covers': len(files),
                    'limit_bytes': self.limit_bytes}

    def clear(self):
        with self._lock:
            for path in self._files():
                path.unlink()
            return self.stats()
