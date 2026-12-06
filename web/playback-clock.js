// Both windows project the same timestamped Windows sample with a monotonic clock.
class PlaybackClock {
    constructor(now = () => performance.now(), wallNow = () => Date.now()) {
        this.now = now;
        this.wallNow = wallNow;
        this.reset();
    }
    reset() {
        this.position = 0;
        this.duration = 0;
        this.rate = 1;
        this.playing = false;
        this.offset = 0;
        this.songId = '';
        this.anchor = this.now();
    }
    sync(data, { preserveSmallCorrections = false } = {}) {
        const previousPosition = this.read();
        const previousPlaying = this.playing;
        const previousRate = this.rate;
        const previousSong = this.songId;
        this.songId = data.song_id || `${data.title || ''}/${data.artist || ''}`;
        this.rate = Number.isFinite(data.playback_rate) ? data.playback_rate : 1;
        this.playing = Boolean(data.is_playing);
        this.duration = Math.max(0, Number(data.duration) || 0);
        this.offset = (Number(data.lyric_offset_ms) || 0) / 1000;
        const age = Number.isFinite(data.sampled_at)
            ? Math.max(0, this.wallNow() / 1000 - data.sampled_at) : 0;
        this.position = Math.max(0, (Number(data.position) || 0) + (this.playing ? age * this.rate : 0));
        // Keep the main player's established 300 ms tolerance. Small Windows
        // corrections should not disturb the lyric pacing that already feels right.
        if (preserveSmallCorrections && previousSong === this.songId &&
            previousPlaying && this.playing && previousRate === this.rate &&
            Math.abs(this.position - previousPosition) <= 0.3) {
            this.position = previousPosition;
        }
        this.anchor = this.now();
    }
    seek(position) {
        this.position = Math.max(0, position);
        this.anchor = this.now();
    }
    setPlaying(playing) {
        this.position = this.read();
        this.anchor = this.now();
        this.playing = playing;
    }
    read() {
        const position = Math.max(0, this.position +
            (this.playing ? (this.now() - this.anchor) / 1000 * this.rate : 0));
        return this.duration > 0 ? Math.min(this.duration, position) : position;
    }
    lyricsTime() { return this.read() + this.offset; }
}
if (typeof module !== 'undefined') module.exports = PlaybackClock;
