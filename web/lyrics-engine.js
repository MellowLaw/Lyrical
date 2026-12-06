// Shared lyrics parser, optimized two-path renderer, and particle glow sprite helper.
// Used by both the main window (script.js) and the always-on-top miniplayer (miniplayer.js).

function parseWordTags(text) {
    const tagPattern = /<(\d{1,2}):(\d{2})\.(\d{2,3})>/;
    const parts = text.split(/(<\d{1,2}:\d{2}\.\d{2,3}>)/);
    if (parts.length < 3) return null;

    const segs = [];
    for (let p = 1; p < parts.length; p += 2) {
        const m = tagPattern.exec(parts[p]);
        const msStr = m[3];
        const t = parseInt(m[1], 10) * 60 + parseInt(m[2], 10) + parseInt(msStr, 10) / (msStr.length === 3 ? 1000 : 100);
        segs.push({ t, str: parts[p + 1] || '' });
    }
    if (parts[0]) segs[0].str = parts[0] + segs[0].str;

    let plainText = '';
    const letterTimings = [];
    for (let s = 0; s < segs.length; s++) {
        const seg = segs[s];
        if (seg.str === '') continue;
        const end = (s + 1 < segs.length) ? segs[s + 1].t : seg.t + 1.0;
        const dur = Math.max(0.001, end - seg.t);
        for (let c = 0; c < seg.str.length; c++) {
            letterTimings.push({
                start: seg.t + dur * (c / seg.str.length),
                end: seg.t + dur * ((c + 1) / seg.str.length)
            });
        }
        plainText += seg.str;
    }
    if (plainText.trim() === '') return null;

    const leading = plainText.length - plainText.trimStart().length;
    const trailing = plainText.length - plainText.trimEnd().length;
    plainText = plainText.slice(leading, plainText.length - trailing);
    letterTimings.splice(0, leading);
    if (trailing > 0) letterTimings.splice(letterTimings.length - trailing, trailing);

    return { plainText, letterTimings };
}

function parseLRC(lrcText) {
    const lines = lrcText.split('\n');
    const result = [];
    const timeRegEx = /\[(\d{1,3}):([0-5]\d)(?:\.(\d{1,3}))?\]/g;

    lines.forEach(line => {
        for (const match of line.matchAll(timeRegEx)) {
            const minutes = parseInt(match[1], 10);
            const seconds = parseInt(match[2], 10);
            const msStr = match[3] || '';
            const ms = parseInt(msStr || '0', 10);
            const time = minutes * 60 + seconds + (ms / (10 ** msStr.length));
            const text = line.replace(timeRegEx, '').trim();

            const enhanced = parseWordTags(text);
            const cleaned = enhanced ? enhanced.plainText : text.replace(/<\d{1,2}:\d{2}\.\d{2,3}>/g, '').trim();

            const isMusicMarker = /^[\s\u266A\u266B\u266C]+$/.test(cleaned) ||
                /^\[.*\]$/.test(cleaned) ||
                /^\(?(Instrumental|Music|Guitar|Solo|Beat|Break|Drop|Intro|Outro)\)?$/i.test(cleaned);

            if (cleaned && !isMusicMarker) {
                const entry = { time, text: cleaned, isHTML: false };
                if (enhanced) entry.letterTimings = enhanced.letterTimings;
                result.push(entry);
            }
        }
    });

    const sorted = result.sort((a, b) => a.time - b.time);
    if (sorted.length > 0 && sorted[0].time > 2) {
        sorted.unshift({ time: 0, text: '<div class="intro-dots"><span></span><span></span><span></span></div>', isHTML: true });
    }
    return sorted;
}

function createGlowSprite(rgbString, isEmitter = false) {
    if (typeof document === 'undefined') return null;
    const size = 32;
    const off = document.createElement('canvas');
    off.width = size;
    off.height = size;
    const octx = off.getContext && off.getContext('2d');
    if (!octx) return null;
    const half = size / 2;
    const coreColor = isEmitter ? '255, 255, 255' : rgbString;
    const grad = octx.createRadialGradient(half, half, 0, half, half, half);
    grad.addColorStop(0, `rgba(${coreColor}, 1)`);
    grad.addColorStop(0.28, `rgba(${coreColor}, 0.9)`);
    grad.addColorStop(0.55, `rgba(${rgbString}, 0.35)`);
    grad.addColorStop(1, `rgba(${rgbString}, 0)`);
    octx.fillStyle = grad;
    octx.fillRect(0, 0, size, size);
    return off;
}

class LyricsRenderer {
    constructor(config) {
        this.lineClass = config.lineClass || 'lyric-line';
        this.idPrefix = config.idPrefix || 'line-';
        this.anchorRatio = config.anchorRatio ?? 0.32;
        this.activeScale = config.activeScale ?? 1.05;
        this.pastOffset = config.pastOffset ?? -28;
        this.pastScale = config.pastScale ?? 0.95;
        this.futureOffset = config.futureOffset ?? 20;
        this.futureScale = config.futureScale ?? 0.95;
        this.cascadeStep = config.cascadeStep ?? 0.045;
        this.cascadeMax = config.cascadeMax ?? 0.4;
        this.swellLift = config.swellLift ?? 3;
        this.swellScale = config.swellScale ?? 0.12;
        this.maxBlurLines = config.maxBlurLines ?? 6;
        this.addFiller = Boolean(config.addFiller);
        this.getViewportHeight = config.getViewportHeight || (() => window.innerHeight);

        this.container = null;
        this.parsedLyrics = [];
        this.lineNodes = [];
        this.letterSpansByLine = [];
        this.letterStatesByLine = [];
        this.lineTextLengths = [];
        this.lineOffsets = [];
        this.lineHeights = [];
        this.lastActiveIndex = -2;
        this.layoutDirty = true;
    }

    reset() {
        this.parsedLyrics = [];
        this.lineNodes = [];
        this.letterSpansByLine = [];
        this.letterStatesByLine = [];
        this.lineTextLengths = [];
        this.lineOffsets = [];
        this.lineHeights = [];
        this.lastActiveIndex = -2;
        this.layoutDirty = true;
    }

    render(container, parsedLyrics) {
        this.container = container;
        this.parsedLyrics = parsedLyrics || [];
        this.lineNodes = [];
        this.letterSpansByLine = [];
        this.letterStatesByLine = [];
        this.lineTextLengths = [];
        this.lineOffsets = [];
        this.lineHeights = [];
        this.lastActiveIndex = -2;
        this.layoutDirty = true;

        container.innerHTML = '';

        const useFragment = typeof document.createDocumentFragment === 'function';
        const target = useFragment ? document.createDocumentFragment() : container;

        for (let index = 0; index < this.parsedLyrics.length; index++) {
            const line = this.parsedLyrics[index];
            const div = document.createElement('div');
            div.className = this.lineClass;
            div.id = `${this.idPrefix}${index}`;

            const spans = [];
            const states = [];
            if (line.isHTML) {
                div.innerHTML = line.text;
            } else {
                const words = line.text.split(' ');
                for (let wi = 0; wi < words.length; wi++) {
                    const wordSpan = document.createElement('span');
                    wordSpan.className = 'lyric-word';
                    const word = words[wi];
                    for (let ci = 0; ci < word.length; ci++) {
                        const span = document.createElement('span');
                        span.className = 'lyric-letter';
                        span.textContent = word[ci];
                        wordSpan.appendChild(span);
                        spans.push(span);
                        states.push({ phase: -1, swelled: false });
                    }
                    if (wi < words.length - 1) {
                        const space = document.createElement('span');
                        space.className = 'lyric-letter lyric-space';
                        space.textContent = ' ';
                        wordSpan.appendChild(space);
                        spans.push(space);
                        states.push({ phase: -1, swelled: false });
                    }
                    div.appendChild(wordSpan);
                }
            }

            target.appendChild(div);
            this.lineNodes.push(div);
            this.letterSpansByLine.push(spans);
            this.letterStatesByLine.push(states);
            this.lineTextLengths.push(line.isHTML ? 0 : line.text.length);
        }

        if (this.addFiller) {
            const filler = document.createElement('div');
            filler.style.height = '50vh';
            target.appendChild(filler);
        }

        if (useFragment) {
            container.appendChild(target);
        }

        this.measure();
    }

    measure() {
        const len = this.lineNodes.length;
        this.lineOffsets = new Array(len);
        this.lineHeights = new Array(len);
        for (let i = 0; i < len; i++) {
            this.lineOffsets[i] = this.lineNodes[i].offsetTop || 0;
            this.lineHeights[i] = this.lineNodes[i].clientHeight || 0;
        }
        this.layoutDirty = true;
    }

    _resetLineLetters(lineIndex, color) {
        if (lineIndex < 0 || lineIndex >= this.letterSpansByLine.length) return;
        const spans = this.letterSpansByLine[lineIndex];
        const states = this.letterStatesByLine[lineIndex];
        for (let w = 0; w < spans.length; w++) {
            const sp = spans[w];
            sp.style.color = color;
            sp.style.textShadow = 'none';
            sp.style.background = 'none';
            sp.style.webkitTextFillColor = 'initial';
            sp.style.transform = '';
            states[w].phase = -1;
            states[w].swelled = false;
        }
    }

    _findActiveIndex(lyricPosition) {
        const n = this.parsedLyrics.length;
        if (n === 0) return -1;
        let lo = 0;
        let hi = n - 1;
        let ans = -1;
        while (lo <= hi) {
            const mid = (lo + hi) >> 1;
            if (lyricPosition >= this.parsedLyrics[mid].time) {
                ans = mid;
                lo = mid + 1;
            } else {
                hi = mid - 1;
            }
        }
        return ans;
    }

    update(lyricPosition, options = {}) {
        const parsed = this.parsedLyrics;
        if (parsed.length === 0 || this.lineNodes.length === 0) return null;

        const accentColor = options.accentColor || '180, 255, 230';
        const forceLayout = Boolean(options.forceLayout) || this.layoutDirty;
        const needKaraokeRect = Boolean(options.needKaraokeRect);

        const activeIndex = this._findActiveIndex(lyricPosition);
        const lineChanged = activeIndex !== this.lastActiveIndex;

        // --- PATH A: Line change or layout refresh (runs once every few seconds, NOT 60fps) ---
        if (lineChanged || forceLayout) {
            const prevIndex = this.lastActiveIndex;
            this.lastActiveIndex = activeIndex;
            this.layoutDirty = false;

            let targetY = 0;
            if (activeIndex !== -1 && this.lineNodes[activeIndex]) {
                const offsetTop = this.lineOffsets[activeIndex] || this.lineNodes[activeIndex].offsetTop || 0;
                const clientHeight = this.lineHeights[activeIndex] || this.lineNodes[activeIndex].clientHeight || 0;
                const vpHeight = this.getViewportHeight() || 0;
                targetY = offsetTop - (vpHeight * this.anchorRatio) + (clientHeight / 2);
            }

            // Reset only the previously active line's letter styles
            if (prevIndex >= 0 && prevIndex !== activeIndex) {
                const resetColor = prevIndex < activeIndex ? 'rgba(255, 255, 255, 0.15)' : 'rgba(255, 255, 255, 0.4)';
                this._resetLineLetters(prevIndex, resetColor);
            }

            for (let i = 0; i < this.lineNodes.length; i++) {
                const node = this.lineNodes[i];
                node.classList.remove('active', 'past');

                const cascadeDelay = (activeIndex !== -1 && i > activeIndex)
                    ? Math.min((i - activeIndex) * this.cascadeStep, this.cascadeMax)
                    : 0;

                if (i === activeIndex) {
                    node.classList.add('active');
                    node.style.filter = 'none';
                    node.style.transform = `translateY(${-targetY}px) scale(${this.activeScale})`;
                } else if (i < activeIndex) {
                    node.classList.add('past');
                    // Past lines fade out above the active line; skip GPU blur on them
                    node.style.filter = 'none';
                    node.style.transform = `translateY(${-targetY + this.pastOffset}px) scale(${this.pastScale})`;
                } else {
                    const dist = activeIndex === -1 ? 0 : (i - activeIndex);
                    if (activeIndex === -1 || dist > this.maxBlurLines) {
                        node.style.filter = 'none';
                    } else {
                        node.style.filter = `blur(${Math.min(dist * 0.7, 3.5)}px)`;
                    }
                    node.style.transform = `translateY(${-targetY + this.futureOffset}px) scale(${this.futureScale})`;
                }
                node.style.transitionDelay = `0s, ${cascadeDelay}s, 0s, ${cascadeDelay}s`;
            }

            // On initial render or seek to a new active line, ensure its letters start clean
            if (activeIndex >= 0) {
                const states = this.letterStatesByLine[activeIndex];
                for (let w = 0; w < states.length; w++) {
                    states[w].phase = -1;
                }
            }
        }

        // --- PATH B: 60fps karaoke sweep on the single active line ONLY ---
        if (activeIndex < 0 || parsed[activeIndex].isHTML) {
            return null;
        }

        const letterSpans = this.letterSpansByLine[activeIndex];
        const letterStates = this.letterStatesByLine[activeIndex];
        if (!letterSpans || letterSpans.length === 0) return null;

        let exactChar;
        const timings = parsed[activeIndex].letterTimings;
        if (timings && timings.length === letterSpans.length) {
            exactChar = -1;
            for (let w = 0; w < timings.length; w++) {
                if (lyricPosition < timings[w].start) { exactChar = w; break; }
                if (lyricPosition < timings[w].end) {
                    exactChar = w + (lyricPosition - timings[w].start) / Math.max(0.001, timings[w].end - timings[w].start);
                    break;
                }
            }
            if (exactChar === -1) {
                const lineEnd = timings[timings.length - 1].end;
                exactChar = timings.length + Math.min(5, (lyricPosition - lineEnd) * 10);
            }
        } else {
            let crawlDuration = 4.0;
            if (activeIndex + 1 < parsed.length) {
                crawlDuration = Math.max(0.1, parsed[activeIndex + 1].time - parsed[activeIndex].time);
            }
            let maxCrawl = this.lineTextLengths[activeIndex] / 3.0;
            maxCrawl = Math.max(maxCrawl, 2.5);
            crawlDuration = Math.min(crawlDuration, maxCrawl);

            let progress = (lyricPosition - parsed[activeIndex].time) / crawlDuration;
            progress = Math.max(0, progress);
            exactChar = Math.min(progress * letterSpans.length, letterSpans.length + 5);
        }

        const activeLetterIdx = Math.floor(exactChar);
        const fraction = exactChar - activeLetterIdx;
        let karaokeRect = null;

        for (let w = 0; w < letterSpans.length; w++) {
            const sp = letterSpans[w];
            const st = letterStates[w];

            const distFromSweep = Math.abs(w - exactChar);
            if (distFromSweep < 3) {
                const influence = 1 - distFromSweep / 3;
                const ease = influence * influence * (3 - 2 * influence);
                if (ease > 0.01) {
                    sp.style.transform = `translateY(${(-this.swellLift * ease).toFixed(2)}px) scale(${(1 + this.swellScale * ease).toFixed(3)})`;
                    st.swelled = true;
                } else if (st.swelled) {
                    sp.style.transform = '';
                    st.swelled = false;
                }
            } else if (st.swelled) {
                sp.style.transform = '';
                st.swelled = false;
            }

            if (w < activeLetterIdx) {
                if (st.phase !== 1) {
                    sp.style.color = '#ffffff';
                    sp.style.textShadow = '0 0 20px rgba(255, 255, 255, 0.6)';
                    sp.style.background = 'none';
                    sp.style.webkitTextFillColor = 'initial';
                    st.phase = 1;
                }
            } else if (w > activeLetterIdx) {
                if (st.phase !== 0) {
                    sp.style.color = 'rgba(255, 255, 255, 0.4)';
                    sp.style.textShadow = 'none';
                    sp.style.background = 'none';
                    sp.style.webkitTextFillColor = 'initial';
                    st.phase = 0;
                }
            } else {
                sp.style.background = `linear-gradient(to right, #ffffff 0%, #ffffff 42%, rgba(${accentColor}, 1) 50%, rgba(255, 255, 255, 0.4) 58%, rgba(255, 255, 255, 0.4) 100%)`;
                sp.style.backgroundSize = '200% 100%';
                sp.style.backgroundPosition = `${100 - (fraction * 100)}% 0%`;
                sp.style.webkitBackgroundClip = 'text';
                sp.style.webkitTextFillColor = 'transparent';
                sp.style.textShadow = `0 0 16px rgba(${accentColor}, 0.4)`;
                st.phase = 2;

                if (needKaraokeRect && sp.textContent.trim() !== '' &&
                    (!timings || !timings[w] || (lyricPosition >= timings[w].start && lyricPosition < timings[w].end))) {
                    karaokeRect = sp.getBoundingClientRect();
                }
            }
        }

        return karaokeRect;
    }
}

if (typeof module !== 'undefined') {
    module.exports = { parseWordTags, parseLRC, createGlowSprite, LyricsRenderer };
}
