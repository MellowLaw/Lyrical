// These controls are enabled only inside the native desktop window.
(() => {
    const controls = document.getElementById('windowControls');
    const maximize = document.getElementById('windowMaximize');
    const handles = document.getElementById('windowResizeHandles');
    let api;

    window.onNativeWindowStateChanged = ({ maximized, fullscreen }) => {
        const expanded = Boolean(maximized || fullscreen);
        maximize.title = expanded ? 'Restore' : 'Maximize';
        maximize.setAttribute('aria-label', maximize.title);
        document.getElementById('windowMaximizeIcon').toggleAttribute('hidden', expanded);
        document.getElementById('windowRestoreIcon').toggleAttribute('hidden', !expanded);
        handles.hidden = expanded;
        document.getElementById('windowDragRegion').classList.toggle('pywebview-drag-region', !expanded);
    };

    async function invoke(action, ...args) {
        if (!api) return;
        try {
            const state = await api[action](...args);
            if (state && typeof state.maximized === 'boolean') {
                window.onNativeWindowStateChanged(state);
            }
        } catch (error) {
            console.error(`Window ${action} failed:`, error);
        }
    }

    document.getElementById('windowMinimize').addEventListener('click', () => invoke('minimize'));
    maximize.addEventListener('click', () => invoke('toggle_maximize'));
    document.getElementById('windowClose').addEventListener('click', () => invoke('close'));
    document.getElementById('windowDragRegion').addEventListener('dblclick', () => invoke('toggle_maximize'));
    let drag;
    async function flushResize(current) {
        if (current.busy) return;
        current.busy = true;
        try {
            if (!await current.ready) return;
            while (current.pending) {
                const delta = current.pending;
                current.pending = null;
                await api.resize(...delta);
            }
            if (current.finished) await api.end_resize();
        } catch (error) {
            console.error('Window resize failed:', error);
        } finally {
            current.busy = false;
            if (current.finished && drag === current) drag = null;
        }
    }
    function updateResize(event, finished = false) {
        if (!drag || event.pointerId !== drag.id) return;
        drag.pending = [(event.screenX - drag.x) * drag.ratio,
                        (event.screenY - drag.y) * drag.ratio];
        drag.finished = finished;
        flushResize(drag);
    }
    handles.addEventListener('pointerdown', event => {
        const edge = event.target.dataset.resize;
        if (event.button !== 0 || !edge || !api || drag) return;
        event.preventDefault();
        handles.setPointerCapture(event.pointerId);
        drag = { id: event.pointerId, x: event.screenX, y: event.screenY,
                 ratio: window.devicePixelRatio || 1, finished: false,
                 ready: api.begin_resize(edge) };
    });
    handles.addEventListener('pointermove', event => updateResize(event));
    handles.addEventListener('pointerup', event => updateResize(event, true));
    handles.addEventListener('pointercancel', event => updateResize(event, true));
    handles.addEventListener('lostpointercapture', event => {
        if (drag && !drag.finished && event.pointerId === drag.id) {
            drag.finished = true;
            flushResize(drag);
        }
    });

    async function connect() {
        api = window.pywebview?.api;
        if (!api?.get_state) return;
        controls.hidden = false;
        handles.hidden = false;
        document.body.classList.add('desktop-window');
        try {
            window.onNativeWindowStateChanged(await api.get_state());
        } catch (error) {
            console.error('Could not read window state:', error);
        }
    }
    window.addEventListener('pywebviewready', connect);
    if (window.pywebview?.api) connect();
})();
