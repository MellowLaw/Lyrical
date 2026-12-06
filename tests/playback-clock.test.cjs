const { test } = require('node:test');
const assert = require('node:assert/strict');
const PlaybackClock = require('../web/playback-clock.js');

test('both windows use sample age rather than their polling interval', () => {
    let mono = 0;
    const first = new PlaybackClock(() => mono, () => 100200);
    const second = new PlaybackClock(() => mono, () => 100600);
    const sample = { position: 10, sampled_at: 100, is_playing: true, duration: 200 };
    first.sync(sample);
    second.sync(sample);
    assert.ok(Math.abs(first.read() - 10.2) < 1e-9);
    assert.ok(Math.abs(second.read() - 10.6) < 1e-9);
    mono = 400;
    assert.ok(Math.abs(first.read() - 10.6) < 1e-9);
});

test('pause and backward seek snap to the authoritative position', () => {
    let mono = 0;
    const clock = new PlaybackClock(() => mono, () => 100000);
    clock.sync({ position: 20, is_playing: true });
    mono = 2000;
    assert.equal(clock.read(), 22);
    clock.sync({ position: 5, is_playing: false, sampled_at: 99 });
    mono = 9000;
    assert.equal(clock.read(), 5);
    clock.seek(2);
    assert.equal(clock.read(), 2);
});

test('playback speed is respected and position stops at the end', () => {
    let mono = 0;
    const clock = new PlaybackClock(() => mono, () => 100000);
    clock.sync({ position: 10, is_playing: true, playback_rate: 1.5, duration: 15 });
    mono = 2000;
    assert.equal(clock.read(), 13);
    mono = 10000;
    assert.equal(clock.read(), 15);
});

test('lyric offset leaves playback and seeking unchanged', () => {
    const clock = new PlaybackClock(() => 0, () => 100000);
    clock.sync({ position: 10, is_playing: false, lyric_offset_ms: 500 });
    assert.equal(clock.read(), 10);
    assert.equal(clock.lyricsTime(), 10.5);
    clock.seek(20);
    assert.equal(clock.read(), 20);
    assert.equal(clock.lyricsTime(), 20.5);
});

test('main player keeps its established tolerance without ignoring seeks', () => {
    let mono = 0;
    const clock = new PlaybackClock(() => mono, () => 100000);
    clock.sync({ song_id: 'song', position: 10, is_playing: true });
    mono = 1000;
    clock.sync({ song_id: 'song', position: 11.2, is_playing: true }, { preserveSmallCorrections: true });
    assert.equal(clock.read(), 11);
    clock.sync({ song_id: 'song', position: 4, is_playing: true }, { preserveSmallCorrections: true });
    assert.equal(clock.read(), 4);
});
