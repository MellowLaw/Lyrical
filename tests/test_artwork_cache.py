import base64
import io
import os
from pathlib import Path
import tempfile
import unittest
from PIL import Image
from artwork_cache import ArtworkCache


def picture(color='red', size=(900, 800)):
    image = Image.new('RGB', size, color)
    buffer = io.BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()


class ArtworkCacheTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.cache = ArtworkCache(self.folder.name)

    def test_cover_survives_restart_and_is_shared_by_album_only(self):
        saved = self.cache.put('Track one', 'NIKI', 'Nicole', picture())
        reopened = ArtworkCache(self.folder.name)
        self.assertEqual(reopened.get('Track two', 'NIKI', 'Nicole'), saved)
        self.assertEqual(reopened.get('Track one', 'Other artist', 'Nicole'), '')
        self.assertEqual(reopened.get('Track one', 'NIKI', 'Other album'), '')
        data = base64.b64decode(saved.split(',')[1])
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.format, 'JPEG')
            self.assertLessEqual(max(image.size), 512)

    def test_missing_album_does_not_share_cover_between_tracks(self):
        self.cache.put('One', 'Artist', '', picture())
        self.assertEqual(self.cache.get('Two', 'Artist', ''), '')

    def test_evicts_least_recently_used_and_never_exceeds_limit(self):
        first = self.cache.put('One', 'Artist', 'A', picture('red'))
        size = len(base64.b64decode(first.split(',')[1]))
        self.cache.limit_bytes = size * 2 + 30
        self.cache.put('Two', 'Artist', 'B', picture('blue'))
        # Establish distinct access ages before touching One; Windows timestamp
        # resolution can otherwise make this test's rapid calls tie.
        os.utime(self.cache._path('One','Artist','A'),(1,1))
        os.utime(self.cache._path('Two','Artist','B'),(2,2))
        self.cache.get('One', 'Artist', 'A')
        self.cache.put('Three', 'Artist', 'C', picture('green'))
        self.assertTrue(self.cache.get('One', 'Artist', 'A'))
        self.assertEqual(self.cache.get('Two', 'Artist', 'B'), '')
        self.assertLessEqual(self.cache.stats()['bytes'], self.cache.limit_bytes)

    def test_clear_only_deletes_owned_cover_files(self):
        self.cache.put('One', 'Artist', 'A', picture())
        other = Path(self.folder.name, 'unrelated.txt')
        other.write_text('keep')
        self.assertEqual(self.cache.clear()['bytes'], 0)
        self.assertTrue(other.exists())

    def test_corrupt_cover_is_discarded_and_can_be_replaced(self):
        path = self.cache._path('One', 'Artist', 'A')
        path.write_bytes(b'invalid image')
        self.assertEqual(self.cache.get('One', 'Artist', 'A'), '')
        self.assertFalse(path.exists())
        self.assertTrue(self.cache.put('One', 'Artist', 'A', picture()))


if __name__ == '__main__':
    unittest.main()
