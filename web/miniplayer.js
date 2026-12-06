// Miniplayer standalone script - runs in the always-on-top window
const miniplayerBg = document.getElementById('miniplayerBg');
const miniplayerContainer = document.getElementById('miniplayerContainer');
const miniplayerCanvas = document.getElementById('miniplayerCanvas');
const miniplayerCtx = miniplayerCanvas ? miniplayerCanvas.getContext('2d') : null;

// State
let parsedLyrics = [];
const playbackClock = new PlaybackClock();
let currentPosition = 0;
let currentDuration = 0;
let isPlaying = false;
let lastPollTime = Date.now();
let currentAccentColor = '180, 255, 230';
let spriteAccentColor = '';
let ambientSprite = null;
let emitterSprite = null;
let currentSongId = '';
let lastActiveIndex = -1;
let renderedLyrics = null;
let rawLyrics = '';
let lastLyricsVersion = -1;
let lastThumbnail = '';
let bgParticlesEnabled = true;
let lyricParticlesEnabled = true;
let activeKaraokeRect = null;

let isWindowHidden = false;
let isAnimating = false;
let isTicking = false;
let pollInterval = null;

// ===== PARTICLES =====
let particles = [];
let lastFrame = 0;
let animateParticles;

if (miniplayerCanvas) {
    function resizeCanvas() {
        miniplayerCanvas.width = window.innerWidth;
        miniplayerCanvas.height = window.innerHeight;
    }
    window.addEventListener('resize', resizeCanvas);
    resizeCanvas();

    // Extract dominant color from image for particles
    function extractDominantColor(imageUrl, callback) {
        const img = new Image();
        img.crossOrigin = 'Anonymous';
        img.onload = function() {
            const canvas = document.createElement('canvas');
            const ctx = canvas.getContext('2d');
            canvas.width = 50;
            canvas.height = 50;
            ctx.drawImage(img, 0, 0, 50, 50);
            try {
                const data = ctx.getImageData(0, 0, 50, 50).data;
                let r = 0, g = 0, b = 0, count = 0;
                for (let i = 0; i < data.length; i += 16) {
                    r += data[i];
                    g += data[i + 1];
                    b += data[i + 2];
                    count++;
                }
                r = Math.round(r / count);
                g = Math.round(g / count);
                b = Math.round(b / count);
                callback(`${r}, ${g}, ${b}`);
            } catch (e) {
                callback('180, 255, 230'); // Default teal
            }
        };
        img.onerror = () => callback('180, 255, 230');
        img.src = imageUrl;
    }

    class Particle {
        constructor(isEmitter = false, ex = 0, ey = 0) {
            this.isEmitter = isEmitter;
            if (isEmitter) {
                this.x = ex + (Math.random() * 10 - 5);
                this.y = ey + (Math.random() * 10 - 5);
                this.size = Math.random() * 1.5 + 1.2;
                this.speedX = (Math.random() - 0.5) * 1.5;
                this.speedY = (Math.random() - 0.7) * 2.2; // burst upwards
                this.opacity = 1.0;
            } else {
                this.x = Math.random() * miniplayerCanvas.width;
                this.y = Math.random() * miniplayerCanvas.height;
                this.size = Math.random() * 3 + 1.5;
                this.speedX = (Math.random() - 0.5) * 0.3;
                this.speedY = (Math.random() - 0.5) * 0.3 - 0.1;
                this.opacity = Math.random() * 0.6 + 0.3;
            }
        }
        update() {
            this.x += this.speedX;
            this.y += this.speedY;
            if (this.isEmitter) {
                this.opacity -= 0.025; // fade out quickly
            } else {
                if (this.y < 0) {
                    this.y = miniplayerCanvas.height;
                    this.x = Math.random() * miniplayerCanvas.width;
                }
                if (this.x < 0) this.x = miniplayerCanvas.width;
                if (this.x > miniplayerCanvas.width) this.x = 0;
            }
        }
        draw() {
            if (!miniplayerCtx) return;
            const sprite = this.isEmitter ? emitterSprite : ambientSprite;
            if (sprite) {
                const drawSize = this.size * 5;
                miniplayerCtx.globalAlpha = Math.max(0, Math.min(1, this.opacity));
                miniplayerCtx.drawImage(sprite, this.x - drawSize / 2, this.y - drawSize / 2, drawSize, drawSize);
                return;
            }
            miniplayerCtx.beginPath();
            miniplayerCtx.arc(this.x, this.y, this.size, 0, Math.PI * 2);
            let activeBase = this.isEmitter ? '255, 255, 255' : currentAccentColor;
            miniplayerCtx.fillStyle = `rgba(${activeBase}, ${this.opacity})`;
            miniplayerCtx.fill();
        }
    }

    // Adjust density based on screen size (matching main window's density formula)
    const particleCount = (window.innerWidth * window.innerHeight) / 15000;
    for (let i = 0; i < particleCount; i++) {
        particles.push(new Particle(false));
    }

    animateParticles = function(timestamp) {
        if (isWindowHidden || (!bgParticlesEnabled && !lyricParticlesEnabled)) {
            if (miniplayerCtx) miniplayerCtx.clearRect(0, 0, miniplayerCanvas.width, miniplayerCanvas.height);
            isAnimating = false;
            return;
        }
        isAnimating = true;

        // Spawn lyric-linked particles from the active karaoke letter (subtle, elegant rate of ~15 particles/sec)
        if (lyricParticlesEnabled && activeKaraokeRect && isPlaying && Math.random() < 0.25) {
            let px = activeKaraokeRect.left + (Math.random() * activeKaraokeRect.width);
            let py = activeKaraokeRect.top + (Math.random() * activeKaraokeRect.height);
            particles.push(new Particle(true, px, py));
        }

        if (timestamp - lastFrame < 33) {
            requestAnimationFrame(animateParticles);
            return;
        }
        lastFrame = timestamp;

        if (miniplayerCtx) {
            if (spriteAccentColor !== currentAccentColor) {
                spriteAccentColor = currentAccentColor;
                ambientSprite = createGlowSprite(currentAccentColor, false);
                emitterSprite = createGlowSprite(currentAccentColor, true);
            }
            miniplayerCtx.clearRect(0, 0, miniplayerCanvas.width, miniplayerCanvas.height);
            
            for (let i = particles.length - 1; i >= 0; i--) {
                const p = particles[i];
                
                // If bg particles are disabled, skip ambient ones
                if (!bgParticlesEnabled && !p.isEmitter) {
                    continue;
                }
                
                // If lyric particles are disabled, remove emitter ones
                if (!lyricParticlesEnabled && p.isEmitter) {
                    particles[i] = particles[particles.length - 1];
                    particles.pop();
                    continue;
                }
                
                p.update();
                p.draw();
                
                // Remove expired emitter particles
                if (p.isEmitter && p.opacity <= 0) {
                    particles[i] = particles[particles.length - 1];
                    particles.pop();
                }
            }
            miniplayerCtx.globalAlpha = 1;
        }

        requestAnimationFrame(animateParticles);
    }
    isAnimating = true;
    requestAnimationFrame(animateParticles);
}

// ===== LYRICS SYNC =====
const miniRenderer = new LyricsRenderer({
    lineClass: 'miniplayer-line',
    idPrefix: 'miniplayer-line-',
    anchorRatio: 0.5,
    activeScale: 1.02,
    pastOffset: -14,
    pastScale: 0.95,
    futureOffset: 8,
    futureScale: 0.98,
    cascadeStep: 0.025,
    cascadeMax: 0.15,
    swellLift: 1,
    swellScale: 0.04,
    maxBlurLines: 6,
    addFiller: false,
    getViewportHeight: () => (miniplayerContainer.parentElement ? miniplayerContainer.parentElement.clientHeight : 300)
});

function renderMiniplayerLyrics() {
    miniRenderer.render(miniplayerContainer, parsedLyrics);
    renderedLyrics = parsedLyrics;
}

function updateLyricsDisplay(forceLayout = false) {
    const lyricPosition = currentPosition + playbackClock.offset;
    activeKaraokeRect = null;
    if (parsedLyrics.length === 0) {
        if (rawLyrics && rawLyrics !== 'Loading...') {
            miniplayerContainer.classList.add('plain-lyrics');
            miniplayerContainer.style.transform = 'none';
            if (miniplayerContainer.textContent !== rawLyrics) miniplayerContainer.textContent = rawLyrics;
            miniRenderer.reset();
            renderedLyrics = null;
            lastActiveIndex = -1;
            return;
        }
        miniplayerContainer.classList.remove('plain-lyrics');
        miniplayerContainer.innerHTML = '<div class="miniplayer-line waiting">Waiting for lyrics...</div>';
        miniRenderer.reset();
        renderedLyrics = null;
        lastActiveIndex = -1;
        return;
    }
    if (renderedLyrics !== parsedLyrics) renderMiniplayerLyrics();
    miniplayerContainer.classList.remove('plain-lyrics');

    activeKaraokeRect = miniRenderer.update(lyricPosition, {
        accentColor: currentAccentColor,
        forceLayout,
        needKaraokeRect: lyricParticlesEnabled && isPlaying
    });
    lastActiveIndex = miniRenderer.lastActiveIndex;
}

// Extrapolate position between polls
function tick() {
    if (isWindowHidden) {
        isTicking = false;
        return;
    }
    isTicking = true;

    if (isPlaying) {
        currentPosition = playbackClock.read();
        updateLyricsDisplay();
    }
    requestAnimationFrame(tick);
}
isTicking = true;
requestAnimationFrame(tick);

// ===== FETCH DATA =====
let playbackRequestPending = false;
async function fetchData() {
    if (playbackRequestPending) return;
    playbackRequestPending = true;
    try {
        const res = await fetch(`http://127.0.0.1:5000/current?compact=1&lyrics_version=${lastLyricsVersion}`);
        if (!res.ok) {
            playbackClock.reset();
            isPlaying = false;
            currentPosition = 0;
            currentSongId = '';
            lastLyricsVersion = -1;
            parsedLyrics = [];
            updateLyricsDisplay();
            miniplayerBg.style.backgroundImage = "url('Images/Default.png')";
            currentAccentColor = '180, 255, 230';
            return;
        }

        const data = await res.json();
        playbackClock.sync(data);
        currentPosition = playbackClock.read();
        currentDuration = playbackClock.duration;
        isPlaying = playbackClock.playing;

        // Sync shared settings from backend
        if (data.settings) {
            if (data.settings.bgParticlesEnabled !== undefined) {
                bgParticlesEnabled = data.settings.bgParticlesEnabled;
            }
            if (data.settings.lyricParticlesEnabled !== undefined) {
                lyricParticlesEnabled = data.settings.lyricParticlesEnabled;
            }
            if (!isWindowHidden && !isAnimating && animateParticles && (bgParticlesEnabled || lyricParticlesEnabled)) {
                lastFrame = performance.now();
                requestAnimationFrame(animateParticles);
            }
        }

        // Update background and extract dominant color for particles
        const thumb = data.thumbnail_url || data.thumbnail || '';
        if (thumb && thumb !== lastThumbnail) {
            lastThumbnail = thumb;
            miniplayerBg.style.backgroundImage = `url('${thumb}')`;
            // Extract dominant color for particles
            extractDominantColor(thumb, (color) => {
                currentAccentColor = color;
            });
        } else if (!thumb) {
            lastThumbnail = "";
            miniplayerBg.style.backgroundImage = "url('Images/Default.png')";
            currentAccentColor = '180, 255, 230';
        }

        // Check if song changed or if we need to load newly available lyrics
        const newSongId = data.song_id || data.title + data.artist;
        const incomingLyrics = data.lyrics_unchanged ? rawLyrics : data.lyrics;
        if (data.lyrics_version !== undefined) lastLyricsVersion = data.lyrics_version;
        const lyricsLoaded = incomingLyrics && incomingLyrics !== 'Loading...' && incomingLyrics !== 'Waiting for playing...';

        if (newSongId !== currentSongId || (!data.lyrics_unchanged && lyricsLoaded && (parsedLyrics.length === 0 || incomingLyrics !== rawLyrics))) {
            if (newSongId !== currentSongId) {
                currentSongId = newSongId;
                parsedLyrics = [];
                lastActiveIndex = -1;
            }
            if (lyricsLoaded) {
                rawLyrics = incomingLyrics;
                parsedLyrics = parseLRC(incomingLyrics);
            }
        }

        // Update position
        currentPosition = playbackClock.read();
        currentDuration = data.duration || 0;
        isPlaying = data.is_playing || false;
        lastPollTime = Date.now();

        // Render poll updates even when playback is paused.
        updateLyricsDisplay();

        // Update play/pause icons
        updatePlayPauseIcon();

    } catch (e) {
        console.error('Fetch error:', e);
    }
    finally { playbackRequestPending = false; }
}

// ===== MEDIA CONTROLS =====
function updatePlayPauseIcon() {
    const playIcon = document.getElementById('iconPlay');
    const pauseIcon = document.getElementById('iconPause');
    if (!playIcon || !pauseIcon) return;

    if (isPlaying) {
        playIcon.style.display = 'none';
        pauseIcon.style.display = 'block';
    } else {
        playIcon.style.display = 'block';
        pauseIcon.style.display = 'none';
    }
}

async function controlMedia(action) {
    try {
        await fetch(`http://127.0.0.1:5000/control/${action}`, { method: 'POST' });
        setTimeout(fetchData, 300);
    } catch (e) {
        console.error('Control error:', e);
    }
}

document.getElementById('btnPrev')?.addEventListener('click', () => controlMedia('prev'));
document.getElementById('btnNext')?.addEventListener('click', () => controlMedia('next'));
document.getElementById('btnPlayPause')?.addEventListener('click', () => {
    controlMedia(isPlaying ? 'pause' : 'play');
    isPlaying = !isPlaying;
    playbackClock.setPlaying(isPlaying);
    updatePlayPauseIcon();
});

// Close button - hides the miniplayer window via backend API
document.getElementById('miniplayerClose')?.addEventListener('click', async () => {
    try {
        await fetch('http://127.0.0.1:5000/miniplayer/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ show: false })
        });
    } catch (e) {
        console.error('Failed to close miniplayer:', e);
    }
});

function startPolling() {
    if (!pollInterval) {
        pollInterval = setInterval(fetchData, 2000);
    }
}

function stopPolling() {
    if (pollInterval) {
        clearInterval(pollInterval);
        pollInterval = null;
    }
}

// Poll every 2 seconds
startPolling();
fetchData();

window.onWindowVisibilityChanged = function(hidden) {
    isWindowHidden = hidden;
    if (hidden) {
        stopPolling();
    } else {
        lastPollTime = Date.now();
        if (!isAnimating && animateParticles) {
            lastFrame = performance.now();
            requestAnimationFrame(animateParticles);
        }
        if (!isTicking) {
            requestAnimationFrame(tick);
        }
        startPolling();
        fetchData();
    }
};

window.addEventListener('resize', () => {
    miniRenderer.measure();
    updateLyricsDisplay(true);
});
