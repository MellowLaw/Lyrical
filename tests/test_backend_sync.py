import asyncio
import datetime
import importlib
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

try:
    import flask
    import winsdk
    HAS_RUNTIME = True
except ImportError:
    HAS_RUNTIME = False


@unittest.skipUnless(HAS_RUNTIME, 'Run backend integration checks with venv/Scripts/python.exe')
class BackendSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.environment = patch.dict(os.environ, {'LYRICAL_DATA_DIR': cls.folder.name})
        cls.environment.start()
        cls.backend = importlib.import_module('backend')

    @classmethod
    def tearDownClass(cls):
        cls.environment.stop()
        cls.folder.cleanup()

    def setUp(self):
        self.backend.lyrics_provider = self.backend.ProviderClient(lambda *args, **kwargs: self.backend.requests.get(*args, **kwargs))
        self.backend.current_song_state.update(song_id='song-1', recording_id='recording-1',
                                               title='Song', artist='Artist', lyrics='[00:01.00]Line')
        self.backend.sync_preferences.update(preferred_source='', offsets={})
        self.client = self.backend.app.test_client()
        def do_not_start_native_monitor(coroutine, **_):
            coroutine.close()
            return True
        self.native = patch.object(self.backend, 'run_on_media_loop', do_not_start_native_monitor)
        self.native.start()
        self.addCleanup(self.native.stop)

    def test_offset_persists_and_is_returned_to_both_windows(self):
        response = self.client.post('/lyrics/offset', json={'song_id': 'song-1', 'offset_ms': 300})
        self.assertEqual(response.status_code, 200)
        with open(self.backend.SYNC_FILE, encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['offsets']['recording-1'], 300)
        self.assertEqual(self.client.get('/current').json['lyric_offset_ms'], 300)

    def test_changed_song_cannot_receive_previous_songs_adjustment(self):
        response = self.client.post('/lyrics/offset', json={'song_id': 'old-song', 'offset_ms': 300})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.backend.sync_preferences['offsets'], {})

    def test_invalid_offsets_and_nonfinite_seek_are_rejected(self):
        for value in [10001, -10001, True, '500', float('inf')]:
            self.assertEqual(self.client.post('/lyrics/offset', json={
                'song_id': 'song-1', 'offset_ms': value}).status_code, 400)
        self.assertEqual(self.client.post('/control/seek', json={'position': float('nan')}).status_code, 400)

    def test_music_app_selection_persists(self):
        response = self.client.post('/sources', json={'source_id': 'Spotify.exe'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['selected_source'], 'Spotify.exe')
        with open(self.backend.SYNC_FILE, encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['preferred_source'], 'Spotify.exe')

    def test_duration_is_sent_and_old_cache_entries_are_not_reused(self):
        record = dict(trackName='Song', artistName='Artist', albumName='Album', duration=200,
                      syncedLyrics='[00:01.00]Correct recording', plainLyrics=None)
        response = Mock(status_code=200)
        response.json.return_value = record
        with patch.object(self.backend, 'lyrics_db', {'song-artist': 'Wrong cached lyrics'}), \
             patch.object(self.backend.requests, 'get', return_value=response) as get, \
             patch.object(self.backend, 'fetch_amll_lyrics', return_value=None):
            self.assertEqual(self.backend.fetch_lyrics('Song', 'Artist', 'Album', 200), record['syncedLyrics'])
            self.assertEqual(get.call_args.kwargs['params']['duration'], 200)

    def test_old_background_fetch_is_rejected_after_a_b_a_switch(self):
        jobs = []
        class Thread:
            def __init__(self, target, **_): self.target = target
            def start(self): jobs.append(self.target)
        info = dict(title='A', artist='Artist', album='Album', duration=200,
                    source_id='Music', position=1, is_playing=True)
        self.backend.current_song_state['song_id'] = ''
        with patch.object(self.backend.threading, 'Thread', Thread), \
             patch.object(self.backend, 'fetch_lyrics', return_value='New A'):
            self.backend.update_state(info)
            self.backend.update_state({**info, 'title': 'B'})
            self.backend.update_state(info)
            jobs[0]()
            self.assertEqual(self.backend.current_song_state['lyrics'], 'Loading...')
            jobs[2]()
            self.assertEqual(self.backend.current_song_state['lyrics'], 'New A')

    def test_found_lyrics_do_not_wait_for_optional_word_lookup(self):
        record=dict(trackName='Fast fixture',artistName='Artist',albumName='Album',duration=200,syncedLyrics='[00:01.00]First line')
        response=Mock(status_code=200);response.json.return_value=record
        with patch.object(self.backend,'lyrics_db',{}),patch.object(self.backend.requests,'get',return_value=response),patch.object(self.backend,'fetch_amll_lyrics') as words:
            self.assertEqual(self.backend.fetch_lyrics('Fast fixture','Artist','Album',200),record['syncedLyrics']);words.assert_not_called()

    def test_base_lyrics_are_published_before_background_word_enrichment(self):
        jobs=[]
        class Thread:
            def __init__(self,target,**_):self.target=target
            def start(self):jobs.append(self.target)
        baseline='[00:01.00]First line\n[00:05.00]Second line\n[00:09.00]Third line'
        enhanced='[00:01.00]<00:01.00>First line<00:03.00>\n[00:05.00]<00:05.00>Second line<00:08.00>\n[00:09.00]<00:09.00>Third line<00:11.00>'
        info=dict(title='Enrichment fixture',artist='Artist',album='Album',duration=200,source_id='Music',position=1,is_playing=True)
        self.backend.current_song_state['song_id']=''
        with patch.object(self.backend.threading,'Thread',Thread),patch.object(self.backend,'fetch_lyrics',return_value=baseline),patch.object(self.backend,'fetch_amll_lyrics',return_value=enhanced) as words:
            self.backend.update_state(info);jobs[0]();self.assertEqual(self.backend.current_song_state['lyrics'],baseline);words.assert_not_called()
            jobs[1]();self.assertEqual(self.backend.current_song_state['lyrics'],enhanced)

    def test_provider_deadline_stops_pc_from_retrying_every_fifteen_seconds(self):
        jobs=[]
        class Thread:
            def __init__(self,target,**_):self.target=target
            def start(self):jobs.append(self.target)
        info=dict(title='Retry fixture',artist='Artist',album='Album',duration=200,source_id='Music',position=1,is_playing=True)
        self.backend.current_song_state['song_id']=''
        with patch.object(self.backend.threading,'Thread',Thread),patch.object(self.backend,'fetch_lyrics',side_effect=self.backend.ProviderRetry(120)),patch.object(self.backend.time,'monotonic',return_value=100):
            self.backend.update_state(info);jobs[0]();self.assertIsNone(self.backend.current_song_state['lyrics']);self.assertEqual(self.backend.current_song_state['lyrics_retry_at'],220)
            self.backend.update_state(info);self.assertEqual(len(jobs),1)

    def test_startup_miss_retries_without_changing_or_restarting_the_song(self):
        jobs = []
        class Thread:
            def __init__(self, target, **_): self.target = target
            def start(self): jobs.append(self.target)
        info = dict(title='Already playing', artist='Artist', album='Album', duration=200,
                    source_id='Spotify', position=74, is_playing=True)
        self.backend.current_song_state['song_id'] = ''
        with patch.object(self.backend.threading, 'Thread', Thread), \
             patch.object(self.backend, 'fetch_lyrics', side_effect=[None, 'Recovered lyrics']) as fetch, \
             patch.object(self.backend.time, 'monotonic', return_value=100) as clock:
            self.backend.update_state(info)
            jobs[0]()
            self.assertEqual(self.backend.current_song_state['lyrics'], '')
            self.assertEqual(self.backend.current_song_state['lyrics_retry_at'], 105)
            clock.return_value = 104
            self.backend.update_state(info)
            self.assertEqual(len(jobs), 1)
            clock.return_value = 105
            self.backend.update_state(info)
            jobs[1]()
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(self.backend.current_song_state['lyrics'], 'Recovered lyrics')
            self.assertEqual(self.backend.current_song_state['lyrics_error'], '')

    def test_catalog_misses_have_only_two_retries(self):
        jobs = []
        class Thread:
            def __init__(self, target, **_): self.target = target
            def start(self): jobs.append(self.target)
        info = dict(title='Missing fixture', artist='Artist', album='Album', duration=200,
                    source_id='Spotify', position=74, is_playing=True)
        self.backend.current_song_state['song_id'] = ''
        with patch.object(self.backend.threading, 'Thread', Thread), \
             patch.object(self.backend, 'fetch_lyrics', return_value=None), \
             patch.object(self.backend.time, 'monotonic', return_value=100) as clock:
            for now, index in [(100, 0), (105, 1), (125, 2)]:
                clock.return_value = now
                self.backend.update_state(info)
                jobs[index]()
            clock.return_value = 10000
            self.backend.update_state(info)
            self.assertEqual(len(jobs), 3)
            self.assertNotIn('Retrying', self.backend.current_song_state['lyrics_error'])

    def test_incomplete_startup_metadata_waits_without_provider_requests(self):
        info = dict(title='Startup fixture', artist='', album='', duration=0,
                    source_id='Spotify', position=74, is_playing=True)
        self.backend.current_song_state['song_id'] = ''
        jobs = []
        class Thread:
            def __init__(self, target, **_): self.target = target
            def start(self): jobs.append(self.target)
        with patch.object(self.backend.threading, 'Thread', Thread), \
             patch.object(self.backend, 'fetch_lyrics', return_value='Ready lyrics') as fetch:
            self.backend.update_state(info)
            self.backend.update_state(info)
            self.assertEqual(jobs, [])
            fetch.assert_not_called()
            self.backend.update_state({**info, 'artist': 'Artist', 'duration': 200})
            jobs[0]()
            self.assertEqual(self.backend.current_song_state['lyrics'], 'Ready lyrics')

    def test_screenshot_song_reports_recording_mismatch_instead_of_no_lyrics(self):
        missing = Mock(status_code=404)
        search = Mock(status_code=200)
        search.json.return_value = [dict(trackName='Summer Crush', artistName='HELLMERRY',
            albumName='Summer Crush', duration=194, syncedLyrics='[00:01.00]Fixture text')]
        with patch.object(self.backend, 'lyrics_db', {}), \
             patch.object(self.backend.requests, 'get', side_effect=[missing, search, search]), \
             patch.object(self.backend, 'fetch_amll_lyrics', return_value=None), \
             patch.object(self.backend, 'fetch_netease_lyrics', return_value=None):
            with self.assertRaisesRegex(self.backend.RecordingMismatch, 'track length differs'):
                self.backend.fetch_lyrics('Summer Crush', 'HELLMERRY', 'Summer Crush', 189)

    def test_timeline_start_speed_and_sample_timestamp_are_preserved(self):
        async def properties():
            return SimpleNamespace(title='Song', artist='Artist', album_title='Album', thumbnail=None)
        timeline = SimpleNamespace(start_time=datetime.timedelta(seconds=30),
                                   end_time=datetime.timedelta(seconds=230),
                                   position=datetime.timedelta(seconds=40),
                                   last_updated_time=datetime.datetime.fromtimestamp(100, datetime.timezone.utc))
        session = SimpleNamespace(try_get_media_properties_async=properties,
                                  get_timeline_properties=lambda: timeline,
                                  get_playback_info=lambda: SimpleNamespace(playback_status=4, playback_rate=2),
                                  source_app_user_model_id='Music')
        with patch.object(self.backend.time, 'time', return_value=105):
            result = asyncio.run(self.backend.get_media_info(session))
        self.assertEqual(result['position'], 20)
        self.assertEqual(result['duration'], 200)
        self.assertEqual(result['sampled_at'], 105)
        self.assertEqual(result['playback_rate'], 2)

    def test_ttml_preserves_existing_word_start_and_line_end_timing(self):
        paragraphs = ''.join(f'<p begin="{i * 10}s" end="{i * 10 + 8}s">'
                             f'<span begin="{i * 10}s" end="{i * 10 + 1}s">First </span>'
                             f'<span begin="{i * 10 + 4}s" end="{i * 10 + 5}s">word</span></p>'
                             for i in range(4))
        lrc = self.backend._ttml_to_enhanced_lrc(f'<tt><body>{paragraphs}</body></tt>'.encode())
        self.assertIn('<00:00.000>First <00:04.000>word<00:08.000>', lrc)

    def test_missing_or_failed_artwork_recovers_without_changing_song(self):
        properties = SimpleNamespace(title='Delayed art', artist='Artist', album_title='Album', thumbnail=None)
        session = SimpleNamespace(
            try_get_media_properties_async=AsyncMock(return_value=properties),
            get_timeline_properties=lambda: SimpleNamespace(
                start_time=None, end_time=None, position=None, last_updated_time=None),
            get_playback_info=lambda: SimpleNamespace(playback_status=4, playback_rate=1),
            source_app_user_model_id='Music')
        stream = SimpleNamespace(size=3, read_async=AsyncMock())
        thumbnail = SimpleNamespace(open_read_async=AsyncMock(side_effect=[OSError('Not ready'), stream]))
        class ImageBuffer(bytearray):
            @property
            def capacity(self): return len(self)
        async def check():
            first = await self.backend.get_media_info(session)
            self.assertEqual(first['thumbnail'], '')
            properties.thumbnail = thumbnail
            self.backend._thumbnail_next_retry = 0
            self.assertEqual((await self.backend.get_media_info(session))['thumbnail'], '')
            await self.backend.get_media_info(session)
            self.assertEqual(thumbnail.open_read_async.await_count, 1)  # Retry is throttled.
            self.backend._thumbnail_next_retry = 0
            recovered = await self.backend.get_media_info(session)
            self.assertTrue(recovered['thumbnail'].startswith('data:image/'))
            self.assertEqual((await self.backend.get_media_info(session))['thumbnail'], recovered['thumbnail'])
            self.assertEqual(thumbnail.open_read_async.await_count, 2)  # Successful artwork stays cached.
            properties.title = 'Another song'
            properties.thumbnail = None
            self.assertEqual((await self.backend.get_media_info(session))['thumbnail'], '')
        with patch.object(self.backend, '_thumbnail_key', None), \
             patch.object(self.backend, '_thumbnail_data', ''), \
             patch.object(self.backend, '_thumbnail_next_retry', 0), \
             patch.object(self.backend, 'Buffer', side_effect=lambda size: ImageBuffer(size)):
            asyncio.run(check())

    def test_saved_cover_stays_visible_until_fresh_native_artwork_arrives(self):
        props = SimpleNamespace(title='Replay', artist='Artist', album_title='Album', thumbnail=None)
        session = SimpleNamespace(
            try_get_media_properties_async=AsyncMock(return_value=props),
            get_timeline_properties=lambda: SimpleNamespace(
                start_time=None, end_time=None, position=None, last_updated_time=None),
            get_playback_info=lambda: SimpleNamespace(playback_status=4, playback_rate=1),
            source_app_user_model_id='Music')
        cache = Mock()
        cache.get.return_value = 'data:image/jpeg;base64,cached'
        cache.put.return_value = 'data:image/jpeg;base64,fresh'
        class ImageBuffer(bytearray):
            @property
            def capacity(self): return len(self)
        async def check():
            self.assertEqual((await self.backend.get_media_info(session))['thumbnail'], cache.get.return_value)
            self.backend._thumbnail_next_retry = 0
            props.thumbnail = SimpleNamespace(open_read_async=AsyncMock(return_value=
                SimpleNamespace(size=3, read_async=AsyncMock(return_value=None))))
            self.assertEqual((await self.backend.get_media_info(session))['thumbnail'], cache.put.return_value)
            cache.put.assert_called_once()
        with patch.object(self.backend, 'artwork_cache', cache), \
             patch.object(self.backend, '_thumbnail_key', None), \
             patch.object(self.backend, 'Buffer', side_effect=lambda size: ImageBuffer(size)):
            asyncio.run(check())

    def test_cover_cache_usage_and_clear_endpoints(self):
        cache = Mock()
        cache.stats.return_value = {'bytes': 123, 'covers': 1, 'limit_bytes': 50 * 1024 * 1024}
        cache.clear.return_value = {**cache.stats.return_value, 'bytes': 0, 'covers': 0}
        with patch.object(self.backend, 'artwork_cache', cache):
            self.assertEqual(self.client.get('/artwork/cache').json['covers'], 1)
            self.assertEqual(self.client.delete('/artwork/cache').json['bytes'], 0)
            cache.clear.assert_called_once_with()

    def test_pass2_cleaned_query_and_fallback_providers(self):
        missing = Mock(status_code=404)
        empty = Mock(status_code=200)
        empty.json.return_value = []
        cleaned_hit = Mock(status_code=200)
        cleaned_hit.json.return_value = [dict(
            trackName='Leaves', artistName='Ben&Ben', albumName='Album', duration=200,
            syncedLyrics='[00:01.00]One\n[00:10.00]Two\n[00:20.00]Three'
        )]
        with patch.object(self.backend, 'lyrics_db', {}), \
             patch.object(self.backend.requests, 'get', side_effect=[missing, empty, empty, cleaned_hit]), \
             patch.object(self.backend, 'fetch_amll_lyrics', return_value=None), \
             patch.object(self.backend, 'fetch_netease_lyrics', return_value=None):
            lrc = self.backend.fetch_lyrics('Leaves (Official Video)', 'Ben&Ben - Topic', '', 200)
            self.assertIn('[00:01.00]One', lrc)

        # Fallback to NetEase when LRCLIB + AMLL miss
        with patch.object(self.backend, 'lyrics_db', {}), \
             patch.object(self.backend.requests, 'get', side_effect=[missing, empty, empty]), \
             patch.object(self.backend, 'fetch_amll_lyrics', return_value=None), \
             patch.object(self.backend, 'fetch_netease_lyrics', return_value='[00:01.00]NetEase hit'):
            self.assertEqual(self.backend.fetch_lyrics('Unique Song', 'Artist', '', 200), '[00:01.00]NetEase hit')

    def test_instrumental_is_cached_without_retries(self):
        inst_resp = Mock(status_code=200)
        inst_resp.json.return_value = dict(
            trackName='Interlude', artistName='Artist', albumName='Album',
            duration=90, instrumental=True, syncedLyrics=None, plainLyrics=None
        )
        empty = Mock(status_code=200)
        empty.json.return_value = []
        cache = {}
        with patch.object(self.backend, 'lyrics_db', cache), \
             patch.object(self.backend.requests, 'get', side_effect=[inst_resp, empty, empty]):
            with self.assertRaises(self.backend.InstrumentalTrack):
                self.backend.fetch_lyrics('Interlude', 'Artist', 'Album', 90)
        # Cached sentinel raises immediately with zero network calls
        with patch.object(self.backend, 'lyrics_db', cache), \
             patch.object(self.backend.requests, 'get') as get:
            with self.assertRaises(self.backend.InstrumentalTrack):
                self.backend.fetch_lyrics('Interlude', 'Artist', 'Album', 90)
            get.assert_not_called()

    def test_artwork_endpoint_and_compact_delta_current(self):
        url = self.backend._register_artwork('data:image/png;base64,iVBORw0KGgo=')
        self.assertTrue(url.startswith('/artwork/'))
        art_resp = self.client.get(url)
        self.assertEqual(art_resp.status_code, 200)
        self.assertEqual(art_resp.mimetype, 'image/png')

        self.backend.current_song_state.update(
            song_id='song-1', recording_id='recording-1',
            thumbnail='data:image/png;base64,iVBORw0KGgo=',
            thumbnail_url=url, lyrics='[00:01.00]Line', lyrics_version=7
        )
        compact = self.client.get('/current?compact=1&lyrics_version=7').json
        self.assertNotIn('thumbnail', compact)
        self.assertNotIn('lyrics', compact)
        self.assertTrue(compact['lyrics_unchanged'])
        self.assertEqual(compact['thumbnail_url'], url)

    def test_online_artwork_fallback_fetches_hires_cover_and_caches_it(self):
        search_resp = Mock(status_code=200)
        search_resp.json.return_value = {
            'results': [
                {'trackName': 'The One That Got Away', 'artistName': 'Katy Perry',
                 'collectionName': 'Teenage Dream',
                 'artworkUrl100': 'https://is1-ssl.mzstatic.com/image/thumb/x/100x100bb.jpg'},
                {'trackName': 'The One That Got Away', 'artistName': 'Katy Perry',
                 'collectionName': 'Bad Host',
                 'artworkUrl100': 'https://evil.example.com/100x100bb.jpg'},
            ]
        }
        with patch.object(self.backend._http_session, 'get', return_value=search_resp), \
             patch.object(self.backend, '_download_capped', return_value=b'jpeg-bytes') as dl:
            raw = self.backend.fetch_online_artwork('The One That Got Away', 'Katy Perry', 'Teenage Dream')
            self.assertEqual(raw, b'jpeg-bytes')
            self.assertIn('/600x600bb.jpg', dl.call_args.args[0])

        class SyncExecutor:
            def submit(self, fn):
                fn()

        cache = Mock()
        cache.put.return_value = 'data:image/jpeg;base64,iVBORw0KGgo='
        info = dict(title='The One That Got Away', artist='Katy Perry', album='Teenage Dream',
                    duration=227, source_id='Spotify', position=1, is_playing=True, thumbnail='')
        self.backend.current_song_state['song_id'] = ''
        with patch.object(self.backend, '_artwork_executor', SyncExecutor()), \
             patch.object(self.backend, '_artwork_online_misses', set()), \
             patch.object(self.backend, '_artwork_online_inflight', set()), \
             patch.object(self.backend, 'artwork_cache', cache), \
             patch.object(self.backend, 'fetch_online_artwork', return_value=b'jpeg-bytes'), \
             patch.object(self.backend.threading, 'Thread', lambda *a, **kw: Mock()):
            self.backend.update_state(info)
            self.assertTrue(self.backend.current_song_state['thumbnail_url'].startswith('/artwork/'))
            cache.put.assert_called_once()
