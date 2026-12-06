(() => {
    const source = document.getElementById('musicSource');
    const earlier = document.getElementById('lyricsEarlier');
    const later = document.getElementById('lyricsLater');
    const reset = document.getElementById('lyricsTimingReset');
    const value = document.getElementById('lyricTimingValue');
    const status = document.getElementById('syncSettingsStatus');
    let song = null;
    let saving = false;

    function render() {
        const offset = song?.lyric_offset_ms || 0;
        earlier.disabled = !song || saving || offset >= 10000;
        later.disabled = !song || saving || offset <= -10000;
        reset.disabled = !song || saving || offset === 0;
        value.textContent = offset === 0 ? 'No adjustment'
            : `${(Math.abs(offset) / 1000).toFixed(1)} s ${offset > 0 ? 'earlier' : 'later'}`;
        document.getElementById('lyricTimingSong').textContent = song
            ? `${song.title} — ${song.artist}` : 'Play a song to adjust its timing.';
    }
    window.updateSyncControls = data => {
        if (!saving) song = data?.song_id ? data : null;
        render();
    };

    async function request(url, body) {
        const response = await fetch(url, body === undefined ? {} : {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Could not save changes.');
        return result;
    }
    async function loadSources() {
        try {
            const data = await request('/sources');
            source.replaceChildren(new Option('Automatic (Windows choice)', ''));
            for (const app of data.sources) source.add(new Option(app.name, app.id));
            if (data.selected_source && !data.sources.some(app => app.id === data.selected_source)) {
                source.add(new Option(`${data.selected_source} (not open)`, data.selected_source));
            }
            source.value = data.selected_source;
            status.textContent = '';
        } catch (error) { status.textContent = error.message; }
    }
    source.addEventListener('change', async () => {
        source.disabled = true;
        try {
            await request('/sources', { source_id: source.value });
            status.textContent = 'Music app saved.';
            await fetchCurrentSong();
        } catch (error) {
            await loadSources();
            status.textContent = error.message;
        } finally { source.disabled = false; }
    });
    async function adjust(offset) {
        if (!song || saving) return;
        saving = true;
        render();
        try {
            const result = await request('/lyrics/offset', { song_id: song.song_id, offset_ms: offset });
            song = { ...song, lyric_offset_ms: result.offset_ms };
            status.textContent = 'Timing saved for this song version.';
        } catch (error) { status.textContent = error.message; }
        finally {
            saving = false;
            render();
            await fetchCurrentSong();
        }
    }
    earlier.addEventListener('click', () => adjust((song?.lyric_offset_ms || 0) + 100));
    later.addEventListener('click', () => adjust((song?.lyric_offset_ms || 0) - 100));
    reset.addEventListener('click', () => adjust(0));
    document.getElementById('settingsBtn').addEventListener('click', loadSources);
    const clearCovers = document.getElementById('clearArtworkCache');
    const coverUsage = document.getElementById('artworkCacheUsage');
    function showCoverUsage(data) {
        coverUsage.textContent = `${data.covers} saved covers · ${(data.bytes / 1024 / 1024).toFixed(1)} of 50 MB. Least recently used covers are removed automatically.`;
    }
    document.getElementById('settingsBtn').addEventListener('click', async () => {
        try { showCoverUsage(await request('/artwork/cache')); }
        catch (error) { coverUsage.textContent = error.message; }
    });
    clearCovers.addEventListener('click', async () => {
        clearCovers.disabled = true;
        try {
            const response = await fetch('/artwork/cache', { method: 'DELETE' });
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Could not clear saved covers.');
            showCoverUsage(data);
            coverUsage.textContent += ' Saved covers cleared. The current picture stays visible.';
        } catch (error) { coverUsage.textContent = error.message; }
        finally { clearCovers.disabled = false; }
    });
})();
