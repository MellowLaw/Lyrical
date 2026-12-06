import unittest
from unittest.mock import Mock
from lyrics_provider import ProviderClient, ProviderRetry, retry_seconds, yrc_to_enhanced_lrc, NetEaseProvider
from lyric_matching import InstrumentalTrack


class ProviderTests(unittest.TestCase):
    def test_retry_after_supports_seconds_dates_and_invalid_headers(self):
        self.assertEqual(retry_seconds('120'),120)
        self.assertEqual(retry_seconds('Thu, 01 Jan 1970 00:02:00 GMT',now=0),120)
        self.assertEqual(retry_seconds('bad'),60)
        self.assertEqual(retry_seconds('nan'),60)
        self.assertEqual(retry_seconds('7200'),7200)

    def test_cooldown_is_shared_and_no_extra_request_is_sent(self):
        now=[0.0];response=Mock(status_code=429,headers={'Retry-After':'120'})
        request=Mock(return_value=response);client=ProviderClient(request,clock=lambda:now[0],sleep=lambda _:None)
        with self.assertRaises(ProviderRetry) as first:client.get('get',{'track_name':'One'})
        self.assertEqual(first.exception.retry_after,120)
        now[0]=10
        with self.assertRaises(ProviderRetry) as second:client.get('search',{'q':'Another'})
        self.assertEqual(second.exception.retry_after,110);self.assertEqual(request.call_count,1)
        request.return_value=Mock(status_code=200);now[0]=121
        self.assertEqual(client.get('get',{}).status_code,200)

    def test_overload_honors_retry_and_client_identifies_itself(self):
        request=Mock(return_value=Mock(status_code=503,headers={'Retry-After':'5'}))
        client=ProviderClient(request)
        with self.assertRaises(ProviderRetry) as failure:client.get('get',{})
        self.assertEqual(failure.exception.status,503);self.assertEqual(failure.exception.retry_after,5)
        self.assertIn('Lyrical/',request.call_args.kwargs['headers']['User-Agent'])

    def test_yrc_to_enhanced_lrc_converts_word_timings(self):
        yrc = '\n'.join(
            f'[{i * 5000},3000]({i * 5000},1000,0)Hello ({i * 5000 + 1000},1000,0)world'
            for i in range(4)
        )
        converted = yrc_to_enhanced_lrc(yrc)
        self.assertIsNotNone(converted)
        self.assertIn('[00:00.000]<00:00.000>Hello <00:01.000>world<00:03.000>', converted)

    def test_netease_provider_fetches_lrc_and_detects_instrumental(self):
        search_resp = Mock(status_code=200)
        search_resp.json.return_value = {
            'code': 200,
            'result': {'songs': [{
                'id': 42, 'name': 'Song', 'artists': [{'name': 'Artist'}],
                'album': {'name': 'Album'}, 'duration': 200000,
            }]}
        }
        lyric_resp = Mock(status_code=200)
        lyric_resp.json.return_value = {
            'lrc': {'lyric': '[00:01.00]Line one\n[00:05.00]Line two\n[00:10.00]Line three'}
        }
        client = NetEaseProvider(Mock(side_effect=[search_resp, lyric_resp]), sleep=lambda _: None)
        result = client.fetch('Song', 'Artist', 'Album', 200)
        self.assertIn('[00:01.00]Line one', result)

        inst_resp = Mock(status_code=200)
        inst_resp.json.return_value = {'nolyric': True}
        inst_client = NetEaseProvider(Mock(side_effect=[search_resp, inst_resp]), sleep=lambda _: None)
        with self.assertRaises(InstrumentalTrack):
            inst_client.fetch('Song', 'Artist', 'Album', 200)
