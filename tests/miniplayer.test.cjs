const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function loadPlayer() {
    const elements = new Map();
    function element() {
        return {
            children: [], style: {}, ownText: '', className: '', offsetTop: 0, clientHeight: 44,
            get textContent() { return this.ownText + this.children.map(c => c.textContent).join(''); },
            set textContent(value) { this.ownText = value; },
            get classList() {
                const node = this;
                return {
                    add(name) { node.className += ' ' + name; },
                    remove(...names) { node.className = node.className.split(' ').filter(n => !names.includes(n)).join(' '); }
                };
            },
            set innerHTML(value) { this.children = []; this.html = value; },
            get innerHTML() { return this.html || ''; },
            get innerText() { return this.textContent; },
            appendChild(child) {
                child.offsetTop = this.children.length * 52;
                this.children.push(child);
                if (child.id) elements.set(child.id, child);
            },
            querySelectorAll(selector) {
                const found = [];
                function visit(node) {
                    for (const child of node.children) {
                        if (child.className.split(' ').includes(selector.slice(1))) found.push(child);
                        visit(child);
                    }
                }
                visit(this);
                return found;
            },
            getBoundingClientRect() { return { left: 0, top: 0, width: 10, height: 10 }; },
            addEventListener() {}
        };
    }
    elements.set('miniplayerContainer', element());
    elements.set('miniplayerBg', element());
    elements.get('miniplayerContainer').parentElement = { clientHeight: 300 };
    const context = vm.createContext({
        document: { getElementById: id => elements.get(id) || null, createElement: element },
        window: { addEventListener() {} }, performance, Date, console, requestAnimationFrame() {}, setInterval() {},
        clearInterval() {}, fetch: async () => ({ ok: false })
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/playback-clock.js'), 'utf8'), context);
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/lyrics-engine.js'), 'utf8'), context);
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/miniplayer.js'), 'utf8'), context);
    return { context, elements, run: code => vm.runInContext(code, context) };
}

test('whole-second, short fraction and repeated timestamps remain usable',()=>{
    const player=loadPlayer();
    const parsed=JSON.parse(player.run(`JSON.stringify(parseLRC('[0:01]First\\n[00:02.5]Second\\n[00:03.05][00:05]Repeat'))`));
    assert.deepEqual(parsed.map(line=>line.time),[1,2.5,3.05,5]);assert.deepEqual(parsed.map(line=>line.text),['First','Second','Repeat','Repeat']);
});

test('screenshot-style word tags are hidden in all three displayed lines', () => {
    const player = loadPlayer();
    player.run(`
        parsedLyrics = parseLRC('[00:20.000]<00:20.000>We were <00:23.000>both young<00:24.000>\\n[00:24.000]<00:24.335>there <00:26.765>on <00:27.113>a <00:27.336>balcony <00:27.847>in <00:28.218>summer<00:29.007>\\n[00:30.000]<00:30.000>air<00:31.000>');
        currentPosition = 27.5;
        updateLyricsDisplay();
    `);
    const lines = player.elements.get('miniplayerContainer').children.filter(line => !line.html);
    assert.equal(lines.length, 3);
    assert.equal(lines[0].textContent, 'We were both young');
    assert.equal(lines[1].innerText, 'there on a balcony in summer');
    assert.equal(lines[2].textContent, 'air');
    assert.equal(player.run('parsedLyrics[2].letterTimings.length'), lines[1].querySelectorAll('.lyric-letter').length);
});

test('word sweep follows real timing and finishes at the trailing end tag', () => {
    const player = loadPlayer();
    player.run(`parsedLyrics = parseLRC('[00:01.000]<00:01.000>A<00:05.000>B<00:06.000>'); currentPosition = 3; updateLyricsDisplay();`);
    const letters = player.elements.get('miniplayerContainer').children.find(line => line.className.split(' ').includes('active')).querySelectorAll('.lyric-letter');
    assert.equal(letters[0].style.webkitTextFillColor, 'transparent');
    assert.equal(letters[1].style.color, 'rgba(255, 255, 255, 0.4)');
    player.run('currentPosition = 5.5; updateLyricsDisplay();');
    assert.equal(letters[0].style.color, '#ffffff');
    assert.equal(letters[1].style.webkitTextFillColor, 'transparent');
    player.run('currentPosition = 6; updateLyricsDisplay();');
    assert.ok(letters.every(letter => letter.style.color === '#ffffff'));
});

test('single word tags, whitespace, metadata and ordinary LRC remain supported', () => {
    const player = loadPlayer();
    const result = JSON.parse(player.run(`JSON.stringify(parseLRC('[ar:Artist]\\n[00:02.50] Plain line \\n[00:04.000]  <00:04.000> word  \\n[00:06.000]<00:06.000>(Instrumental)<00:07.000>\\n[00:08.000]<00:08.000><00:09.000>'))`));
    assert.equal(result.length, 3); // intro dots and two lyric lines
    assert.equal(result[0].isHTML, true);
    assert.equal(result[1].time, 2.5);
    assert.equal(result[1].text, 'Plain line');
    assert.equal(result[1].letterTimings, undefined);
    assert.equal(result[2].text, 'word');
    assert.equal(result[2].letterTimings.length, 4);
});

test('ordinary LRC still renders using the estimated sweep', () => {
    const player = loadPlayer();
    player.run(`parsedLyrics = parseLRC('[00:01.00]Hello\\n[00:05.00]World'); currentPosition = 2; updateLyricsDisplay();`);
    assert.equal(player.elements.get('miniplayerContainer').children.find(line => line.className.split(' ').includes('active')).innerText, 'Hello');
});

test('paused polling renders newly received lyrics without an animation tick', async () => {
    const player = loadPlayer();
    await new Promise(setImmediate); // Let the initial serialized request finish.
    player.context.fetch = async () => ({ ok: true, json: async () => ({
        title: 'Test', artist: 'Artist', position: 2, is_playing: false,
        lyrics: '[00:01.000]<00:01.000>Hello<00:03.000>'
    }) });
    await player.run('fetchData()');
    assert.equal(player.elements.get('miniplayerContainer').children.find(line => line.className.split(' ').includes('active')).innerText, 'Hello');
    assert.equal(player.run('isPlaying'), false);
});


test('line changes retain elements with a gentle cascade, depth and scale', () => {
    const player = loadPlayer();
    player.run(`parsedLyrics = parseLRC('[00:01.00]First line\\n[00:05.00]Second line\\n[00:09.00]Third line'); currentPosition = 2; updateLyricsDisplay();`);
    const lines = [...player.elements.get('miniplayerContainer').children];
    player.run('currentPosition = 6; updateLyricsDisplay();');
    assert.equal(player.elements.get('miniplayerContainer').children[1], lines[1]);
    assert.ok(lines[0].className.includes('past'));
    assert.equal(lines[0].style.filter, 'none');
    assert.ok(lines[1].className.includes('active'));
    assert.match(lines[1].style.transform, /scale\(1.02\)/);
    assert.equal(lines[1].style.filter, 'none');
    assert.equal(lines[2].style.filter, 'blur(0.7px)');
    assert.equal(lines[2].style.transitionDelay, '0s, 0.025s, 0s, 0.025s');
    player.run('currentPosition = 2; updateLyricsDisplay();');
    assert.ok(lines[0].className.includes('active'));
    assert.ok(!lines[1].className.includes('active'));
});

test('letter swell rolls off after the last sung letter', () => {
    const player = loadPlayer();
    player.run(`parsedLyrics = parseLRC('[00:01.000]<00:01.000>AB<00:03.000>'); currentPosition = 2; updateLyricsDisplay();`);
    const letters = player.elements.get('miniplayerContainer').querySelectorAll('.lyric-letter');
    assert.match(letters[1].style.transform, /translateY/);
    player.run('currentPosition = 4; updateLyricsDisplay();');
    assert.ok(letters.every(letter => letter.style.transform === ''));
    assert.ok(letters.every(letter => letter.style.color === '#ffffff'));
});
