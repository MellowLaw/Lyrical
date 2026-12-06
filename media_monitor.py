"""One event-driven Windows media session reader shared by both windows."""
import asyncio
import logging


class MediaMonitor:
    def __init__(self, manager_factory, reader, on_update, preferred_source):
        self._factory = manager_factory
        self._reader = reader
        self._on_update = on_update
        self._preferred_source = preferred_source
        self._start_lock = asyncio.Lock()
        self._refresh_lock = asyncio.Lock()
        self._manager = None
        self._task = None
        self._session = None
        self._subscriptions = []
        self._manager_subscriptions = []
        self._changed = None
        self.snapshot = None
        self.sources = []

    async def start(self):
        async with self._start_lock:
            if self._task and not self._task.done():
                return
            self._manager = await self._factory()
            self._changed = asyncio.Event()
            loop = asyncio.get_running_loop()

            def changed(*_):
                loop.call_soon_threadsafe(self._changed.set)

            self._handler = changed
            for event in ('current_session_changed', 'sessions_changed'):
                self._subscribe(self._manager, event, self._manager_subscriptions)
            await self.refresh()
            self._task = asyncio.create_task(self._watch())


    def _subscribe(self, owner, event, subscriptions):
        try:
            token = getattr(owner, 'add_' + event)(self._handler)
            subscriptions.append((owner, event, token))
        except Exception as error:
            logging.info('Media event unavailable (%s): %s', event, error)

    def _unsubscribe(self, subscriptions):
        for owner, event, token in subscriptions:
            try:
                getattr(owner, 'remove_' + event)(token)
            except Exception:
                pass
        subscriptions.clear()

    async def get_session(self):
        if self._manager is None:
            await self.start()
        sessions = list(self._manager.get_sessions() or [])
        self.sources = sorted({s.source_app_user_model_id for s in sessions})
        preferred = self._preferred_source()
        if preferred:
            # A missing selected app must not silently redirect controls elsewhere.
            matches = [s for s in sessions if s.source_app_user_model_id == preferred]
            return next((s for s in matches if s.get_playback_info().playback_status == 4),
                        matches[0] if matches else None)
        return self._manager.get_current_session()

    async def refresh(self):
        if self._manager is None:
            await self.start()
            return
        async with self._refresh_lock:
            session = await self.get_session()
            if session != self._session:
                self._unsubscribe(self._subscriptions)
                self._session = session
                if session:
                    for event in ('media_properties_changed', 'playback_info_changed', 'timeline_properties_changed'):
                        self._subscribe(session, event, self._subscriptions)
            self.snapshot = await self._reader(session) if session else None
            self._on_update(self.snapshot)


    async def _watch(self):
        while True:
            try:
                await asyncio.wait_for(self._changed.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass  # Fallback for apps that don't reliably publish events.
            self._changed.clear()
            try:
                await self.refresh()
            except Exception:
                logging.exception('Could not refresh media session')
                self.snapshot = None
                self._on_update(None)

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._unsubscribe(self._subscriptions)
        self._unsubscribe(self._manager_subscriptions)
