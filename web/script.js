// --- PARTICLES ENGINE ---
const canvas = document.getElementById('glintCanvas');
const ctx = canvas.getContext('2d');

let particlesArray = [];
let activeKaraokeRect = null;
let currentAccentColor = '180, 255, 230'; // Default teal glint
let spriteAccentColor = '';
let ambientSprite = null;
let emitterSprite = null;

function ensureGlowSprites() {
    if (spriteAccentColor !== currentAccentColor) {
        spriteAccentColor = currentAccentColor;
        ambientSprite = createGlowSprite(currentAccentColor, false);
        emitterSprite = createGlowSprite(currentAccentColor, true);
    }
}

let isWindowHidden = false;
let isAnimating = false;
let isTicking = false;
let pollInterval = null;

// Turn the album's dominant color into a vivid accent (same hue, boosted
// saturation, controlled lightness) instead of washing it toward white.
function makeVibrantAccent(r, g, b) {
    const rn = r / 255, gn = g / 255, bn = b / 255;
    const max = Math.max(rn, gn, bn), min = Math.min(rn, gn, bn);
    let h = 0, s = 0, l = (max + min) / 2;
    if (max !== min) {
        const d = max - min;
        s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
        switch (max) {
            case rn: h = (gn - bn) / d + (gn < bn ? 6 : 0); break;
            case gn: h = (bn - rn) / d + 2; break;
            default: h = (rn - gn) / d + 4;
        }
        h /= 6;
    }
    // Grayscale covers stay neutral; anything colorful becomes vivid
    s = s < 0.08 ? s : Math.max(s, 0.6);
    l = Math.min(Math.max(l, 0.62), 0.75);

    const hue2rgb = (p, q, t) => {
        if (t < 0) t += 1;
        if (t > 1) t -= 1;
        if (t < 1 / 6) return p + (q - p) * 6 * t;
        if (t < 1 / 2) return q;
        if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
        return p;
    };
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    const p = 2 * l - q;
    const R = Math.round(hue2rgb(p, q, h + 1 / 3) * 255);
    const G = Math.round(hue2rgb(p, q, h) * 255);
    const B = Math.round(hue2rgb(p, q, h - 1 / 3) * 255);
    return `${R}, ${G}, ${B}`;
}

function resizeCanvas() {
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
}
window.addEventListener('resize', resizeCanvas);
resizeCanvas();

class Particle {
    constructor(isEmitter = false, ex = 0, ey = 0) {
        this.isEmitter = isEmitter;
        if (isEmitter) {
            this.x = ex + (Math.random() * 15 - 7.5);
            this.y = ey + (Math.random() * 15 - 7.5);
            this.size = Math.random() * 2 + 1.5;
            this.speedX = (Math.random() - 0.5) * 2;
            this.speedY = (Math.random() - 0.7) * 3; // burst upwards
            this.opacity = 1.0;
            this.baseColor = '255, 255, 255';
            this.glowColor = currentAccentColor;
        } else {
            this.x = Math.random() * canvas.width;
            this.y = Math.random() * canvas.height;
            this.size = Math.random() * 3 + 1;
            this.speedX = Math.random() * 1 - 0.5;
            this.speedY = Math.random() * -1 - 0.5; // Drift upwards
            this.opacity = Math.random() * 0.5 + 0.1;
            this.baseColor = currentAccentColor;
            this.glowColor = currentAccentColor;
        }
    }
    update() {
        // Phonk mode goes WILD
        let multiplier = window.isPhonkMode ? 4 : 1;

        // Add some jitter for phonk
        if (window.isPhonkMode && !this.isEmitter) {
            this.x += (Math.random() - 0.5) * 5;
            this.y += (Math.random() - 0.5) * 5;
        }

        this.x += this.speedX * multiplier;
        this.y += this.speedY * multiplier;

        if (this.isEmitter) {
            this.opacity -= 0.02; // fade out quickly
            this.color = `rgba(255, 255, 255, ${this.opacity})`;
        } else {
            // Reset ambient if goes off screen
            if (this.y < 0) {
                this.y = canvas.height;
                this.x = Math.random() * canvas.width;
            }
        }
    }
    draw() {
        const sprite = this.isEmitter ? emitterSprite : ambientSprite;
        if (sprite) {
            const drawSize = this.size * 6;
            ctx.globalAlpha = Math.max(0, Math.min(1, this.opacity));
            ctx.drawImage(sprite, this.x - drawSize / 2, this.y - drawSize / 2, drawSize, drawSize);
            return;
        }
        ctx.beginPath();
        ctx.arc(this.x, this.y, this.size, 0, Math.PI * 2);
        let activeBase = this.isEmitter ? '255, 255, 255' : currentAccentColor;
        ctx.fillStyle = `rgba(${activeBase}, ${this.opacity})`;
        ctx.fill();
    }
}

function initParticles() {
    particlesArray = [];
    // Adjust density based on screen size
    const particleCount = (window.innerWidth * window.innerHeight) / 15000;
    for (let i = 0; i < particleCount; i++) {
        particlesArray.push(new Particle());
    }
}

let lyricParticlesEnabled = true;
let bgParticlesEnabled = true;
let appleLayoutEnabled = false; // Spotify layout by default
let lyricsMode = 'synced'; // 'synced' | 'plain' | 'loading'

try {
    const saved = localStorage.getItem('lyricalSettings');
    if (saved) {
        const s = JSON.parse(saved);
        lyricParticlesEnabled = s.lyricParticlesEnabled !== undefined ? s.lyricParticlesEnabled : true;
        bgParticlesEnabled = s.bgParticlesEnabled !== undefined ? s.bgParticlesEnabled : true;
        appleLayoutEnabled = s.appleLayoutEnabled !== undefined ? s.appleLayoutEnabled : false;
        if (document.getElementById('lyricParticlesToggle')) document.getElementById('lyricParticlesToggle').checked = lyricParticlesEnabled;
        if (document.getElementById('bgParticlesToggle')) document.getElementById('bgParticlesToggle').checked = bgParticlesEnabled;

        if (!appleLayoutEnabled) {
            document.body.classList.add('spotify-layout');
        }
    }
} catch (e) { }

async function saveSettings() {
    const s = { lyricParticlesEnabled, bgParticlesEnabled, appleLayoutEnabled };
    localStorage.setItem('lyricalSettings', JSON.stringify(s));
    try {
        await fetch('http://127.0.0.1:5000/settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(s)
        });
    } catch (e) {
        console.error('Failed to sync settings to backend:', e);
    }
}

function applyLayoutMode(isApple) {
    appleLayoutEnabled = isApple;
    document.body.classList.toggle('spotify-layout', !isApple);
    const seg = document.getElementById('layoutSegmented');
    if (seg) {
        seg.querySelectorAll('.segmented-option').forEach(btn => {
            btn.classList.toggle('active', btn.dataset.layout === (isApple ? 'apple' : 'spotify'));
        });
    }
    saveSettings();
}

function ensureParticlesRunning() {
    if (!isWindowHidden && !isAnimating && (bgParticlesEnabled || lyricParticlesEnabled)) {
        isAnimating = true;
        requestAnimationFrame(animateParticles);
    }
}

function animateParticles() {
    if (isWindowHidden || (!bgParticlesEnabled && !lyricParticlesEnabled)) {
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        isAnimating = false;
        return;
    }
    isAnimating = true;

    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ensureGlowSprites();

    // Spawn text-linked particles from the active karaoke letter while playing
    if (lyricParticlesEnabled && isPlaying && activeKaraokeRect && lyricsMode === 'synced') {
        let px = activeKaraokeRect.left + (Math.random() * activeKaraokeRect.width);
        let py = activeKaraokeRect.top + (Math.random() * activeKaraokeRect.height);
        particlesArray.push(new Particle(true, px, py));
    }

    for (let i = particlesArray.length - 1; i >= 0; i--) {
        const p = particlesArray[i];
        if (!bgParticlesEnabled && !p.isEmitter) {
            continue;
        }
        if (!lyricParticlesEnabled && p.isEmitter) {
            particlesArray[i] = particlesArray[particlesArray.length - 1];
            particlesArray.pop();
            continue;
        }
        p.update();
        p.draw();

        if (p.isEmitter && p.opacity <= 0) {
            particlesArray[i] = particlesArray[particlesArray.length - 1];
            particlesArray.pop();
        }
    }
    ctx.globalAlpha = 1;
    requestAnimationFrame(animateParticles);
}

initParticles();
ensureParticlesRunning();

// --- LYRICS LOGIC ---

let currentSongId = "";
let parsedLyrics = []; // Array of { time: seconds, text: "string" }
let isPlaying = false;
const playbackClock = new PlaybackClock();
let currentPosition = 0; // In seconds
let lastPollTime = Date.now();
let rawLyrics = ""; // Track raw lyrics string to detect changes
let lastLyricsVersion = -1;
const container = document.getElementById('lyricsContainer');
const progressBarEl = document.getElementById('progressBar');
const timeCurrentEl = document.getElementById('timeCurrent');
const timeTotalEl = document.getElementById('timeTotal');
const songTitleEl = document.getElementById('songTitle');
const songArtistEl = document.getElementById('songArtist');
const miniSongTitleEl = document.getElementById('miniSongTitle');
const miniSongArtistEl = document.getElementById('miniSongArtist');
let lastDisplayedSecond = -1;
let lastDisplayedDuration = -1;

const mainRenderer = new LyricsRenderer({
    lineClass: 'lyric-line',
    idPrefix: 'line-',
    anchorRatio: 0.5,
    activeScale: 1.05,
    pastOffset: -28,
    pastScale: 0.95,
    futureOffset: 20,
    futureScale: 0.95,
    cascadeStep: 0.045,
    cascadeMax: 0.4,
    swellLift: 3,
    swellScale: 0.12,
    maxBlurLines: 6,
    addFiller: true,
    getViewportHeight: () => window.innerHeight
});

// While the window is resizing, reposition lines instantly — the cascade wave
// is only for lyric line changes, not for layout reflows.
let resizeSettleTimer = null;
window.addEventListener('resize', () => {
    container.classList.add('no-motion');
    mainRenderer.measure();
    updateLyricsDisplay(true); // snap to the new geometry even while paused
    clearTimeout(resizeSettleTimer);
    resizeSettleTimer = setTimeout(() => container.classList.remove('no-motion'), 250);
});

const lyricsStatus = document.getElementById('lyricsStatus');
const lyricsStatusLabel = document.getElementById('lyricsStatusLabel');
const lyricsStatusDots = document.querySelector('#lyricsStatus .intro-dots');

function setStatusOverlay(visible, label, showDots = true) {
    if (visible) {
        lyricsStatus.classList.remove('hidden');
        lyricsStatusLabel.textContent = label;
        if (lyricsStatusDots) lyricsStatusDots.style.display = showDots ? '' : 'none';
        container.style.transform = 'translateY(0px)';
        container.innerHTML = '';
        mainRenderer.reset();
    } else {
        lyricsStatus.classList.add('hidden');
        lyricsStatusLabel.textContent = '';
    }
}

function renderLyrics() {
    container.classList.remove('plain-lyrics');
    if(lyricsMode==='plain' && rawLyrics && rawLyrics!=='Loading...'){
        setStatusOverlay(false);
        mainRenderer.reset();
        container.classList.add('plain-lyrics');
        container.textContent=rawLyrics;
        return;
    }
    if (lyricsMode === 'loading') {
        setStatusOverlay(true, 'Looking for lyrics...', true);
        return;
    }
    if (parsedLyrics.length === 0) {
        setStatusOverlay(true, 'No synchronized lyrics found', false);
        return;
    }
    setStatusOverlay(false);
    // Scrolling is per-line now — pin the container without animating the reset
    container.style.transition = 'none';
    container.style.transform = 'translateY(0px)';
    void container.offsetHeight; // flush so the restored transition doesn't animate the pin
    container.style.transition = '';

    mainRenderer.render(container, parsedLyrics);
}

function updateLyricsDisplay(forceLayout = false) {
    const lyricPosition = currentPosition + playbackClock.offset;
    activeKaraokeRect = null;
    if (parsedLyrics.length === 0 || lyricsMode !== 'synced') return;

    activeKaraokeRect = mainRenderer.update(lyricPosition, {
        accentColor: currentAccentColor,
        forceLayout,
        needKaraokeRect: lyricParticlesEnabled && isPlaying
    });
}

let lastAlbumArtwork = null;
function updateAlbumArtwork(thumbnail) {
    thumbnail = thumbnail || '';
    if (thumbnail === lastAlbumArtwork) return;
    lastAlbumArtwork = thumbnail;
    const albumArt = document.getElementById('albumArt');
    const miniAlbumArt = document.getElementById('miniAlbumArt');
    const sidebar = document.getElementById('sidebar');
    if (thumbnail) {
        albumArt.onload = () => {
            try {
                const canvas = document.createElement('canvas');
                const ctx = canvas.getContext('2d');
                // Sample the image into a 50x50 grid
                canvas.width = 50;
                canvas.height = 50;
                ctx.drawImage(albumArt, 0, 0, 50, 50);
                const data = ctx.getImageData(0, 0, 50, 50).data;

                let highestCount = 0;
                let dominantRGB = { r: 50, g: 50, b: 50 }; // safe fallback

                // Simple bucketing to find the most common color
                const buckets = {};
                for (let i = 0; i < data.length; i += 4) {
                    let r = data[i];
                    let g = data[i + 1];
                    let b = data[i + 2];
                    let a = data[i + 3];

                    if (a < 255) continue; // Ignore transparent

                    // Quantize colors to group similar ones
                    let qr = Math.round(r / 24) * 24;
                    let qg = Math.round(g / 24) * 24;
                    let qb = Math.round(b / 24) * 24;

                    // Ignore pure grays, blacks, and whites to find the VIBE color
                    let max = Math.max(r, g, b);
                    let min = Math.min(r, g, b);
                    if (max - min < 20) continue; // Very low saturation (grays)
                    if (max < 40 || max > 240) continue; // Too dark or too bright

                    let key = `${qr},${qg},${qb}`;
                    if (!buckets[key]) {
                        buckets[key] = { count: 0, r: 0, g: 0, b: 0 };
                    }
                    buckets[key].count++;
                    buckets[key].r += r;
                    buckets[key].g += g;
                    buckets[key].b += b;

                    if (buckets[key].count > highestCount) {
                        highestCount = buckets[key].count;
                        dominantRGB = {
                            r: Math.floor(buckets[key].r / buckets[key].count),
                            g: Math.floor(buckets[key].g / buckets[key].count),
                            b: Math.floor(buckets[key].b / buckets[key].count)
                        };
                    }
                }

                // Fallback to average of top-left if NO vibrant colors found (e.g. B&W photo)
                if (highestCount === 0) {
                    dominantRGB = { r: data[0], g: data[1], b: data[2] };
                }

                // Make the glint and particles match the album's dominant color, kept vivid
                currentAccentColor = makeVibrantAccent(dominantRGB.r, dominantRGB.g, dominantRGB.b);
                // Set CSS variable for gradient blending
                document.body.style.setProperty('--album-dominant-color', `${dominantRGB.r}, ${dominantRGB.g}, ${dominantRGB.b}`);
            } catch (e) {
                currentAccentColor = '180, 255, 230';
            }
        };
        albumArt.onerror = () => {
            albumArt.onerror = null;
            albumArt.src = 'Images/Default.png';
            miniAlbumArt.src = 'Images/Default.png';
            document.getElementById('blurredBackground').style.backgroundImage = "url('Images/Default.png')";
            sidebar.style.backgroundImage = "url('Images/Default.png')";
        };
        albumArt.src = thumbnail;
        albumArt.style.display = 'block';
        miniAlbumArt.src = thumbnail;
        miniAlbumArt.style.display = 'block';
        document.getElementById('blurredBackground').style.backgroundImage = `url('${thumbnail}')`;
        sidebar.style.backgroundImage = `url('${thumbnail}')`;
    } else {
        // No thumbnail — show the Lyrical logo as a fallback
        albumArt.onload = null;
        albumArt.src = 'Images/Default.png';
        albumArt.style.display = 'block';
        miniAlbumArt.src = 'Images/Default.png';
        miniAlbumArt.style.display = 'block';
        document.getElementById('blurredBackground').style.backgroundImage = "url('Images/Default.png')";
        document.getElementById('sidebar').style.backgroundImage = "url('Images/Default.png')";
        currentAccentColor = '180, 255, 230'; // Default teal glint
        document.body.style.setProperty('--album-dominant-color', '43, 163, 99');
    }

}

// Poll the backend
let playbackRequestPending = false;
async function fetchCurrentSong() {
    if (playbackRequestPending) return;
    playbackRequestPending = true;
    try {
        const res = await fetch(`http://127.0.0.1:5000/current?compact=1&lyrics_version=${lastLyricsVersion}`);
        if (!res.ok) {
            window.updateSyncControls?.(null);
            playbackClock.reset();
            isPlaying = false;
            currentPosition = 0;
            currentSongId = '';
            lastLyricsVersion = -1;
            parsedLyrics = [];
            renderLyrics();
            songTitleEl.innerText = "Not Playing";
            songArtistEl.innerText = "Start music for lyrics...";
            lastAlbumArtwork = null;
            // Show default image when not playing
            const albumArt = document.getElementById('albumArt');
            const miniAlbumArt = document.getElementById('miniAlbumArt');
            albumArt.onload = null;
            albumArt.src = 'Images/Default.png';
            albumArt.style.display = 'block';
            miniAlbumArt.src = 'Images/Default.png';
            miniAlbumArt.style.display = 'block';
            document.getElementById('blurredBackground').style.backgroundImage = "url('Images/Default.png')";
            document.getElementById('sidebar').style.backgroundImage = "url('Images/Default.png')";
            currentAccentColor = '180, 255, 230';
            document.body.style.setProperty('--album-dominant-color', '41, 163, 99');
            return;
        }
        const data = await res.json();
        playbackClock.sync(data, { preserveSmallCorrections: true });
        currentPosition = playbackClock.read();
        currentDuration = playbackClock.duration;
        isPlaying = playbackClock.playing;

        songTitleEl.innerText = data.title;
        songArtistEl.innerText = data.artist;
        miniSongTitleEl.innerText = data.title;
        miniSongArtistEl.innerText = data.artist;

        isPlaying = data.is_playing;
        lastPollTime = Date.now();

        updatePlayPauseIcons();

        updateAlbumArtwork(data.thumbnail_url || data.thumbnail || '');
        const songId = data.song_id || `${data.title}-${data.artist}`;
        const incomingLyrics = data.lyrics_unchanged ? rawLyrics : data.lyrics;
        if (data.lyrics_version !== undefined) lastLyricsVersion = data.lyrics_version;
        if (songId !== currentSongId) {
            currentSongId = songId;
            rawLyrics = incomingLyrics; // Reset raw lyrics for new song

            // Zero delay precise synchronization
            currentPosition = playbackClock.read();
            currentDuration = data.duration || 0;
            if (incomingLyrics === "Loading...") {
                lyricsMode = 'loading';
                parsedLyrics = [];
            } else if (incomingLyrics && typeof incomingLyrics === 'string') {
                const parsed = parseLRC(incomingLyrics);
                if (parsed.length > 0) {
                    lyricsMode = 'synced';
                    parsedLyrics = parsed;
                } else {
                    lyricsMode = 'plain';
                    parsedLyrics = [];
                }
            } else {
                lyricsMode = 'plain';
                parsedLyrics = [];
            }
            renderLyrics();

            // Auto update selector if it's currently open
            if (!selectorOverlay.classList.contains('hidden')) {
                selectedLineIndices.clear();
                buildSelectorList();
            }
        } else {
            currentDuration = data.duration || currentDuration;

            // CHECK IF LYRICS ARRIVED (if they were loading previously)
            if (!data.lyrics_unchanged && incomingLyrics !== rawLyrics) {
                rawLyrics = incomingLyrics;
                if (incomingLyrics === "Loading...") {
                    lyricsMode = 'loading';
                    parsedLyrics = [];
                } else if (incomingLyrics) {
                    const parsed = parseLRC(incomingLyrics);
                    if (parsed.length > 0) {
                        lyricsMode = 'synced';
                        parsedLyrics = parsed;
                    } else {
                        lyricsMode = 'plain';
                        parsedLyrics = [];
                    }
                } else {
                    lyricsMode = 'plain';
                    parsedLyrics = [];
                }
                renderLyrics();
            }
        }
        updateLyricsDisplay();
        window.updateSyncControls?.(data);
        if (data.lyrics_error && !incomingLyrics) {
            const isTransient = /Retrying|Waiting/i.test(data.lyrics_error);
            setStatusOverlay(true, data.lyrics_error, isTransient);
        }
    } catch (e) {
        console.error("Backend offline. Make sure you run 'python backend.py'.", e);
    }
    finally { playbackRequestPending = false; }
}

let currentDuration = 0;

function formatTime(seconds) {
    if (!seconds || isNaN(seconds)) return "0:00";
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s < 10 ? '0' : ''}${s}`;
}

// Extrapolate position locally between polls for smoother scrolling
function tick() {
    if (isWindowHidden) {
        isTicking = false;
        return;
    }
    isTicking = true;

    if (isPlaying) {
        currentPosition = playbackClock.read();
        updateLyricsDisplay();

        if (currentDuration > 0) {
            const pct = Math.min(1, Math.max(0, currentPosition / currentDuration));
            if (progressBarEl) {
                progressBarEl.style.transform = `scaleX(${pct})`;
            }

            const sec = Math.floor(currentPosition);
            if (sec !== lastDisplayedSecond && timeCurrentEl) {
                lastDisplayedSecond = sec;
                timeCurrentEl.textContent = formatTime(currentPosition);
            }

            const dur = Math.floor(currentDuration);
            if (dur !== lastDisplayedDuration && timeTotalEl) {
                lastDisplayedDuration = dur;
                timeTotalEl.textContent = formatTime(currentDuration);
            }
        }
    }
    requestAnimationFrame(tick);
}

function startPolling() {
    if (!pollInterval) {
        pollInterval = setInterval(fetchCurrentSong, 800);
    }
}

function stopPolling() {
    if (pollInterval) {
        clearInterval(pollInterval);
        pollInterval = null;
    }
}

startPolling();
fetchCurrentSong(); // Initial call
isTicking = true;
requestAnimationFrame(tick); // Start local extrapolation loop

// ===== SHARE / LYRICS CARD FEATURE =====
let selectedLineIndices = new Set();

const shareBtn = document.getElementById('shareBtn');
const selectorOverlay = document.getElementById('selectorOverlay');
const selectorClose = document.getElementById('selectorClose');
const selectorList = document.getElementById('selectorList');
const selectorCount = document.getElementById('selectorCount');
const selectorContinue = document.getElementById('selectorContinue');
const cardModal = document.getElementById('cardModal');
const cardModalBackdrop = document.getElementById('cardModalBackdrop');
const cardBack = document.getElementById('cardBack');
const cardDownload = document.getElementById('cardDownload');

// ===== MEDIA CONTROLS =====
let localIsPlaying = null;
function updatePlayPauseIcons() {
    if (localIsPlaying === isPlaying) return;
    localIsPlaying = isPlaying;

    const pairs = [
        { play: document.getElementById('iconPlay'), pause: document.getElementById('iconPause') },
        { play: document.getElementById('miniIconPlay'), pause: document.getElementById('miniIconPause') },
        { play: document.getElementById('miniLyricsIconPlay'), pause: document.getElementById('miniLyricsIconPause') }
    ];

    pairs.forEach(pair => {
        if (pair.play && pair.pause) {
            if (isPlaying) {
                pair.play.style.display = 'none';
                pair.pause.style.display = 'block';
            } else {
                pair.play.style.display = 'block';
                pair.pause.style.display = 'none';
            }
        }
    });
}

async function controlMedia(action) {
    try {
        await fetch(`/control/${action}`, { method: 'POST' });
        setTimeout(fetchCurrentSong, 300); // Quick poll to update UI fast
    } catch (e) {
        console.error("Media control failed", e);
    }
}

// --- SHORTCUTS: Spacebar & F11 Fullscreen ---
document.addEventListener('keydown', (e) => {
    // Only trigger if not typing in an input field
    if (e.target.matches('input, textarea, select, button, [contenteditable]')) return;

    if (e.code === 'Space') {
        e.preventDefault();
        controlMedia(isPlaying ? 'pause' : 'play');
        isPlaying = !isPlaying;
    playbackClock.setPlaying(isPlaying);
        updatePlayPauseIcons();
    } else if (e.key === 'F11') {
        e.preventDefault();
        toggleFullscreen();
    }
});

async function toggleFullscreen() {
    try {
        await fetch('http://127.0.0.1:5000/window/fullscreen', { method: 'POST' });
    } catch (e) {
        console.error('Failed to toggle fullscreen:', e);
    }
}

// ===== MORE MENU =====
const moreBtn = document.getElementById('moreBtn');
const moreMenu = document.getElementById('moreMenu');

moreBtn?.addEventListener('click', (e) => {
    e.stopPropagation();
    moreMenu.classList.toggle('hidden');
});

// Close when clicking anywhere outside, and after choosing any item
document.addEventListener('click', (e) => {
    if (moreMenu && !moreMenu.classList.contains('hidden') && !moreMenu.contains(e.target)) {
        moreMenu.classList.add('hidden');
    }
});
moreMenu?.querySelectorAll('.menu-item').forEach(item => {
    item.addEventListener('click', () => moreMenu.classList.add('hidden'));
});

document.getElementById('fullscreenBtn')?.addEventListener('click', toggleFullscreen);

// Click-to-seek on the progress bar
document.querySelector('.progress-container')?.addEventListener('click', async (e) => {
    if (!currentDuration || currentDuration <= 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const pct = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
    const target = pct * currentDuration;

    // Optimistic update so the lyrics/bar jump immediately
    playbackClock.seek(target);
    currentPosition = playbackClock.read();
    lastPollTime = Date.now();
    if (progressBarEl) progressBarEl.style.transform = `scaleX(${pct})`;
    updateLyricsDisplay(true);

    try {
        await fetch('/control/seek', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ position: target })
        });
        setTimeout(fetchCurrentSong, 300);
    } catch (err) {
        console.error('Seek failed', err);
    }
});

document.getElementById('btnPrev')?.addEventListener('click', () => controlMedia('prev'));
document.getElementById('btnNext')?.addEventListener('click', () => controlMedia('next'));
document.getElementById('btnPlayPause')?.addEventListener('click', () => {
    controlMedia(isPlaying ? 'pause' : 'play');
    isPlaying = !isPlaying;
    playbackClock.setPlaying(isPlaying);
    updatePlayPauseIcons();
});

document.getElementById('miniBtnPrev')?.addEventListener('click', () => controlMedia('prev'));
document.getElementById('miniBtnNext')?.addEventListener('click', () => controlMedia('next'));
document.getElementById('miniBtnPlayPause')?.addEventListener('click', () => {
    controlMedia(isPlaying ? 'pause' : 'play');
    isPlaying = !isPlaying;
    playbackClock.setPlaying(isPlaying);
    updatePlayPauseIcons();
});

// ===== SIDEBAR TOGGLE =====
const sidebar = document.getElementById('sidebar');
const topMiniPlayer = document.getElementById('topMiniPlayer');
const sidebarCollapseBtn = document.getElementById('sidebarCollapseBtn');
const sidebarExpandBtn = document.getElementById('sidebarExpandBtn');

sidebarCollapseBtn?.addEventListener('click', () => {
    sidebar.classList.add('collapsed');
    sidebarCollapseBtn.classList.add('hidden');
    topMiniPlayer.classList.remove('hidden');
});

sidebarExpandBtn?.addEventListener('click', () => {
    sidebar.classList.remove('collapsed');
    sidebarCollapseBtn.classList.remove('hidden');
    topMiniPlayer.classList.add('hidden');
});

// ===== SETTINGS MODAL =====
const settingsBtn = document.getElementById('settingsBtn');
const settingsModal = document.getElementById('settingsModal');
const settingsModalBackdrop = document.getElementById('settingsModalBackdrop');
const settingsCloseBtn = document.getElementById('settingsCloseBtn');

settingsBtn?.addEventListener('click', () => settingsModal.classList.remove('hidden'));
settingsCloseBtn?.addEventListener('click', () => settingsModal.classList.add('hidden'));
settingsModalBackdrop?.addEventListener('click', () => settingsModal.classList.add('hidden'));

document.getElementById('lyricParticlesToggle')?.addEventListener('change', (e) => {
    lyricParticlesEnabled = e.target.checked;
    ensureParticlesRunning();
    saveSettings();
});

document.getElementById('bgParticlesToggle')?.addEventListener('change', (e) => {
    bgParticlesEnabled = e.target.checked;
    ensureParticlesRunning();
    saveSettings();
});

// Sync segmented toggle with current state on load
applyLayoutMode(appleLayoutEnabled);

document.getElementById('layoutSegmented')?.addEventListener('click', (e) => {
    const btn = e.target.closest('.segmented-option');
    if (!btn) return;
    applyLayoutMode(btn.dataset.layout === 'apple');
});


// Open the selector when the share button is clicked
shareBtn?.addEventListener('click', () => {
    if (parsedLyrics.length === 0) return;
    selectedLineIndices.clear();
    buildSelectorList();
    selectorOverlay.classList.remove('hidden');
});

// Close selector
selectorClose.addEventListener('click', () => {
    selectorOverlay.classList.add('hidden');
});

// Build the list of all lyric lines
function buildSelectorList() {
    selectorList.innerHTML = '';
    selectedLineIndices.clear();
    updateSelectorState();

    parsedLyrics.forEach((line, idx) => {
        const item = document.createElement('div');
        item.className = 'selector-lyric-item';
        item.textContent = line.isHTML ? '...' : line.text;
        item.dataset.idx = idx;
        item.id = `sel-item-${idx}`;
        item.addEventListener('click', () => {
            if (selectedLineIndices.has(idx)) {
                // Deselect: only allow removing from the edges of the consecutive range
                const sorted = [...selectedLineIndices].sort((a, b) => a - b);
                const minIdx = sorted[0];
                const maxIdx = sorted[sorted.length - 1];
                if (idx === minIdx || idx === maxIdx) {
                    selectedLineIndices.delete(idx);
                    item.classList.remove('selected');
                }
                // Ignore clicks on interior selected items
            } else {
                // Only allow selecting if it is adjacent to the current range (or first pick)
                if (selectedLineIndices.size === 0) {
                    selectedLineIndices.add(idx);
                    item.classList.add('selected');
                } else if (selectedLineIndices.size >= 4) {
                    // Max 4 lines — ignore
                } else {
                    const sorted = [...selectedLineIndices].sort((a, b) => a - b);
                    const minIdx = sorted[0];
                    const maxIdx = sorted[sorted.length - 1];
                    if (idx === minIdx - 1 || idx === maxIdx + 1) {
                        selectedLineIndices.add(idx);
                        item.classList.add('selected');
                    }
                    // Non-adjacent: ignore
                }
            }
            updateSelectorState();
        });
        selectorList.appendChild(item);
    });
}

function updateSelectorState() {
    const count = selectedLineIndices.size;
    selectorCount.textContent = count === 0 ? '0 lines selected' : `${count} line${count > 1 ? 's' : ''} selected`;
    selectorContinue.disabled = count === 0;

    // Gray out non-selectable items
    const sorted = [...selectedLineIndices].sort((a, b) => a - b);
    const minIdx = sorted[0];
    const maxIdx = sorted[sorted.length - 1];

    parsedLyrics.forEach((_, idx) => {
        const el = document.getElementById(`sel-item-${idx}`);
        if (!el) return;
        if (selectedLineIndices.has(idx)) {
            el.style.opacity = '1';
            el.style.pointerEvents = 'auto';
        } else if (count === 0 || count >= 4) {
            // count=0: all selectable, count=4: none selectable
            el.style.opacity = count >= 4 ? '0.25' : '1';
            el.style.pointerEvents = count >= 4 ? 'none' : 'auto';
        } else {
            // Only adjacent items are selectable
            const isAdjacent = idx === minIdx - 1 || idx === maxIdx + 1;
            el.style.opacity = isAdjacent ? '1' : '0.25';
            el.style.pointerEvents = isAdjacent ? 'auto' : 'none';
        }
    });
}

// Build the card preview
selectorContinue.addEventListener('click', async () => {
    selectorContinue.textContent = '...';
    await buildCard();
    selectorContinue.textContent = 'Continue';
    selectorOverlay.classList.add('hidden');
    cardModal.classList.remove('hidden');
});

function generateBlurredBackground(imgSrc) {
    return new Promise((resolve) => {
        const img = new Image();
        img.crossOrigin = "anonymous";
        img.onload = () => {
            const canvas = document.createElement('canvas');
            const ctx = canvas.getContext('2d');
            canvas.width = 150; // Low resolution is perfectly fine for massive blurs
            canvas.height = 150;
            // Native canvas filter gets completely baked into the raw image pixels!
            ctx.filter = `blur(20px) brightness(0.5) saturate(2)`;
            // Draw image slightly out of bounds to avoid clear transparent borders
            ctx.drawImage(img, -20, -20, canvas.width + 40, canvas.height + 40);
            resolve(canvas.toDataURL('image/jpeg', 0.8));
        };
        img.onerror = () => resolve(''); // Fallback
        img.src = imgSrc;
    });
}

async function buildCard() {
    // Sort selected lines by their original order
    const sortedIndices = [...selectedLineIndices].sort((a, b) => a - b);
    const lyricsText = sortedIndices.map(i => parsedLyrics[i].text).join('\n');

    // Fill in song info
    document.getElementById('cardSongTitle').textContent = document.getElementById('songTitle').innerText;
    document.getElementById('cardSongArtist').textContent = document.getElementById('songArtist').innerText;

    // Fill in lyrics, preserving line breaks
    const cardLyricsEl = document.getElementById('cardLyrics');
    cardLyricsEl.innerHTML = '';
    sortedIndices.forEach((idx) => {
        const line = document.createElement('div');
        line.textContent = parsedLyrics[idx].isHTML ? '...' : parsedLyrics[idx].text;
        cardLyricsEl.appendChild(line);
    });

    // Adjust text sizing based on how many lines are selected
    const wantGlow = document.getElementById('glowToggle').checked;
    if (sortedIndices.length === 1) {
        cardLyricsEl.style.fontSize = '32px';
        cardLyricsEl.style.textShadow = wantGlow ? '0 0 30px rgba(255,255,255,0.5), 0 0 60px rgba(255,255,255,0.2)' : 'none';
    } else {
        cardLyricsEl.style.fontSize = '';
        cardLyricsEl.style.textShadow = wantGlow ? '0 0 20px rgba(255,255,255,0.35), 0 0 40px rgba(255,255,255,0.15)' : 'none';
    }

    // Clear out any old inline flex/alignment styles from previous version
    cardLyricsEl.style.display = '';
    cardLyricsEl.style.alignItems = '';
    cardLyricsEl.style.justifyContent = '';
    cardLyricsEl.style.textAlign = '';

    // Album art on the card
    const albumSrc = document.getElementById('albumArt').src;
    const cardArtEl = document.getElementById('cardAlbumArt');
    if (albumSrc && document.getElementById('albumArt').style.display !== 'none') {
        cardArtEl.src = albumSrc;
        cardArtEl.style.display = 'block';
        // Also set the card background blur (Bake it to canvas first to bypass html2canvas bug)
        const bakedBlurB64 = await generateBlurredBackground(albumSrc);
        document.getElementById('cardBgBlur').style.backgroundImage = bakedBlurB64 ? `url('${bakedBlurB64}')` : 'none';
        document.getElementById('cardBgBlur').style.filter = 'none'; // Clear any stray CSS
    } else {
        cardArtEl.style.display = 'none';
        document.getElementById('cardBgBlur').style.backgroundImage = 'none';
        document.getElementById('cardBgBlur').style.background = '#1c3d3a';
    }
}

// Back button returns to selector
cardBack.addEventListener('click', () => {
    cardModal.classList.add('hidden');
    selectorOverlay.classList.remove('hidden');
});

// Close modal on backdrop click
cardModalBackdrop.addEventListener('click', () => {
    cardModal.classList.add('hidden');
});

// Download the card as an image
cardDownload.addEventListener('click', async () => {
    const card = document.getElementById('lyricalCard');
    cardDownload.textContent = 'Saving...';

    try {
        const canvas = await html2canvas(card, {
            scale: 3,           // High DPI for crisp output
            useCORS: true,
            backgroundColor: null,
            logging: false
        });

        const b64_data = canvas.toDataURL('image/png');
        const title = document.getElementById('cardSongTitle').textContent.replace(/[^a-z0-9]/gi, '_').toLowerCase();
        const filename = `lyrical_${title || 'card'}.png`;

        // Send image data to the Python backend which opens a native Save As dialog
        const response = await fetch('/save-card', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ image: b64_data, filename: filename })
        });
        const result = await response.json();
        if (!result.saved) {
            console.log('Save cancelled by user');
        }
    } catch (e) {
        console.error('Failed to save card:', e);
    }

    cardDownload.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg> Save Image`;
});

// ===== FLOATING LYRICS MINIPLAYER - Separate Always-on-Top Window =====
const miniplayerToggleBtn = document.getElementById('miniplayerToggleBtn');
let isMiniplayerWindowOpen = false;

// Toggle miniplayer window (separate always-on-top window)
async function toggleMiniplayerWindow() {
    if (!miniplayerToggleBtn) return;

    isMiniplayerWindowOpen = !isMiniplayerWindowOpen;

    try {
        const response = await fetch('http://127.0.0.1:5000/miniplayer/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ show: isMiniplayerWindowOpen })
        });
        const result = await response.json();

        if (result.success) {
            if (isMiniplayerWindowOpen) {
                miniplayerToggleBtn.classList.add('active');
            } else {
                miniplayerToggleBtn.classList.remove('active');
            }
        } else {
            // Revert state on error
            isMiniplayerWindowOpen = !isMiniplayerWindowOpen;
            console.error('Failed to toggle miniplayer:', result.error);
        }
    } catch (e) {
        // Revert state on error
        isMiniplayerWindowOpen = !isMiniplayerWindowOpen;
        console.error('Failed to toggle miniplayer window:', e);
    }
}

// Toggle button event
miniplayerToggleBtn?.addEventListener('click', toggleMiniplayerWindow);

window.onWindowVisibilityChanged = function(hidden) {
    isWindowHidden = hidden;
    if (hidden) {
        stopPolling();
    } else {
        lastPollTime = Date.now();
        if (!isAnimating) {
            ensureParticlesRunning();
        }
        if (!isTicking) {
            tick();
        }
        startPolling();
        fetchCurrentSong();
    }
};

window.onMiniplayerVisibilityChanged = function(isOpen) {
    isMiniplayerWindowOpen = isOpen;
    const btn = document.getElementById('miniplayerToggleBtn');
    if (btn) {
        if (isOpen) {
            btn.classList.add('active');
        } else {
            btn.classList.remove('active');
        }
    }
};

