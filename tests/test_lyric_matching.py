import unittest
from lyric_matching import (
    best_result,
    recording_key,
    compatible_word_lyrics,
    clean_title,
    clean_artist,
    version_tags,
    is_instrumental_match,
)


def candidate(**kwargs):
    return dict(trackName='Song', artistName='Artist', albumName='Album', duration=200,
                plainLyrics='Correct lyrics', syncedLyrics=None, **kwargs)


class MatchingTests(unittest.TestCase):
    def test_punctuation_and_unicode_title_variants_preserve_version_words(self):
        for title, expected in [('Song—Name', 'Song Name'), ('Don’t Go', "Don't Go"), ('Ｓｏｎｇ', 'Song')]:
            row = {**candidate(), 'trackName': title}
            self.assertIs(best_result([row], expected, 'Artist', 'Album', 200), row)
        self.assertIsNone(best_result([{**candidate(), 'trackName': 'Song - Live'}], 'Song', 'Artist', 'Album', 200))

    def test_guarded_duration_fallback_keeps_original_timestamps(self):
        lyric = '[00:01.00]First\n[01:00.00]Second\n[02:48.53]Third'
        row = {**candidate(), 'duration': 178, 'syncedLyrics': lyric}
        self.assertIs(best_result([row], 'Song', 'Artist', 'Album', 173), row)
        self.assertEqual(row['syncedLyrics'], lyric)

    def test_strict_duration_match_wins_over_fallback_even_on_another_album(self):
        fallback = {**candidate(), 'duration': 205, 'syncedLyrics': '[00:01]One\n[01:00]Two\n[03:00]Three'}
        strict = {**candidate(), 'albumName': 'Compilation'}
        self.assertIs(best_result([fallback, strict], 'Song', 'Artist', 'Album', 200), strict)

    def test_duration_fallback_requires_album_exact_artist_and_usable_anchors(self):
        row = {**candidate(), 'duration': 205, 'syncedLyrics': '[00:01]One\n[01:00]Two\n[03:00]Three'}
        for changes in [{'albumName': 'Other'}, {'artistName': 'Artist feat. Guest'},
                        {'duration': 230}, {'syncedLyrics': '[00:01]Only one'},
                        {'syncedLyrics': '[00:01]One\n[01:00]Two\n[03:30]Too late'},
                        {'syncedLyrics': None}]:
            with self.subTest(changes=changes):
                self.assertIsNone(best_result([{**row, **changes}], 'Song', 'Artist', 'Album', 200))
        self.assertIsNone(best_result([row], 'Song', 'Artist', '', 200))

    def test_wrong_song_cannot_win_by_having_synced_lyrics(self):
        exact = candidate()
        wrong = {**exact, 'trackName': 'Another Song', 'syncedLyrics': '[00:01.00]Wrong'}
        self.assertIs(best_result([wrong, exact], 'Song', 'Artist', 'Album', 200), exact)

    def test_rejects_wrong_duration_artist_and_version(self):
        for changes in [{'duration': 215}, {'artistName': 'Other Artist'}, {'trackName': 'Song (Live)'}]:
            with self.subTest(changes=changes):
                self.assertIsNone(best_result([{**candidate(), **changes}], 'Song', 'Artist', 'Album', 200))

    def test_album_and_duration_precede_sync_preference(self):
        exact = candidate()
        other = {**exact, 'albumName': 'Other Album', 'syncedLyrics': '[00:01.00]Other'}
        self.assertIs(best_result([other, exact], 'Song', 'Artist', 'Album', 200), exact)

    def test_duration_within_two_seconds_is_accepted(self):
        result = {**candidate(), 'duration': 201.9}
        self.assertIs(best_result([result], 'Song', 'Artist', duration=200), result)

    def test_artist_substring_is_not_a_match(self):
        self.assertIsNone(best_result([{**candidate(), 'artistName': 'Artists'}], 'Song', 'Artist'))

    def test_explicit_collaborations_are_supported(self):
        result = {**candidate(), 'artistName': 'Artist feat. Guest'}
        self.assertIs(best_result([result], 'Song', 'Artist'), result)

    def test_cache_separates_recordings_and_avoids_legacy_keys(self):
        keys = {recording_key('Song', 'Artist', 'Album', 200),
                recording_key('Song', 'Artist', 'Album', 220),
                recording_key('Song', 'Artist', 'Live Album', 200)}
        self.assertEqual(len(keys), 3)
        self.assertNotIn('song-artist', keys)

    def test_word_upgrade_requires_matching_text_and_timing(self):
        baseline = '[00:01.00]First line\n[00:04.00]Second line\n[00:08.00]Third line'
        enhanced = '[00:01.00]<00:01.00>First line<00:03.00>\n[00:04.00]<00:04.00>Second line<00:07.00>\n[00:08.00]<00:08.00>Third line<00:10.00>'
        self.assertTrue(compatible_word_lyrics(enhanced, baseline))
        self.assertFalse(compatible_word_lyrics(enhanced.replace('[00:08.00]', '[00:18.00]'), baseline))
        self.assertFalse(compatible_word_lyrics(enhanced.replace('Third line', 'Different lyrics'), baseline))

    def test_clean_title_and_artist_strip_noise_but_preserve_version_tags(self):
        self.assertEqual(clean_title('Leaves (Official Lyric Video)', 'Ben&Ben - Topic'), 'Leaves')
        self.assertEqual(clean_title('Ben&Ben - Leaves (feat. Guest) [Official Video]', 'Ben&Ben - Topic'), 'Leaves')
        self.assertEqual(clean_title('Song - 2011 Remaster'), 'Song')
        self.assertEqual(clean_title('Song (Live)'), 'Song (Live)')
        self.assertEqual(clean_artist('Ben&Ben - Topic'), 'Ben&Ben')
        self.assertEqual(version_tags('Song (Acoustic)'), frozenset({'acoustic'}))

    def test_relaxed_pass_matches_cleaned_title_and_empty_album_within_six_seconds(self):
        lyric = '[00:01.00]One\n[01:00.00]Two\n[02:50.00]Three'
        row = {**candidate(), 'trackName': 'Leaves', 'artistName': 'Ben&Ben', 'albumName': 'Limasawa Street',
               'duration': 205, 'syncedLyrics': lyric}
        self.assertIsNone(best_result([row], 'Leaves (Official Video)', 'Ben&Ben - Topic', '', 200))
        self.assertIs(best_result([row], 'Leaves (Official Video)', 'Ben&Ben - Topic', '', 200, relaxed=True), row)
        # Never cross-match a Live recording against a studio track even in relaxed mode
        live_row = {**row, 'trackName': 'Leaves (Live)'}
        self.assertIsNone(best_result([live_row], 'Leaves (Official Video)', 'Ben&Ben - Topic', '', 200, relaxed=True))

    def test_is_instrumental_match_detects_explicit_instrumental(self):
        inst = {'trackName': 'Intro', 'artistName': 'Artist', 'duration': 120,
                'instrumental': True, 'syncedLyrics': None, 'plainLyrics': None}
        self.assertTrue(is_instrumental_match([inst], 'Intro', 'Artist', '', 122))
        self.assertFalse(is_instrumental_match([inst], 'Intro', 'Artist', '', 150))
