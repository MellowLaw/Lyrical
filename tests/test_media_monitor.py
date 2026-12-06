import asyncio
import unittest
from types import SimpleNamespace
from media_monitor import MediaMonitor


class Events:
    def __init__(self):
        self.handlers = {}

    def __getattr__(self, name):
        if name.startswith('add_'):
            def add(handler):
                self.handlers[name[4:]] = handler
                return name[4:]
            return add
        if name.startswith('remove_'):
            return lambda token: self.handlers.pop(token, None)
        raise AttributeError(name)

    def fire(self, name):
        self.handlers[name](self, None)


class Session(Events):
    def __init__(self, source, playing=True):
        super().__init__()
        self.source_app_user_model_id = source
        self.playing = playing

    def get_playback_info(self):
        return SimpleNamespace(playback_status=4 if self.playing else 5)


class Manager(Events):
    def __init__(self):
        super().__init__()
        self.sessions = [Session('Music'), Session('Browser')]
        self.current = self.sessions[0]

    def get_sessions(self):
        return self.sessions

    def get_current_session(self):
        return self.current


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = Manager()
        self.preferred = ''
        self.factories = 0
        self.updates = []

        async def factory():
            self.factories += 1
            await asyncio.sleep(0)
            return self.manager

        async def read(session):
            return {'source': session.source_app_user_model_id}

        self.monitor = MediaMonitor(factory, read, self.updates.append, lambda: self.preferred)

    async def asyncTearDown(self):
        await self.monitor.stop()

    async def test_both_windows_share_one_manager_and_monitor(self):
        await asyncio.gather(self.monitor.start(), self.monitor.start())
        self.assertEqual(self.factories, 1)
        self.assertEqual(self.monitor.snapshot, {'source': 'Music'})

    async def test_start_reads_an_already_playing_session_without_waiting_for_events(self):
        await self.monitor.start()
        self.assertEqual(self.updates, [{'source': 'Music'}])
        self.assertTrue(self.manager.current.playing)

    async def test_selected_app_is_used_and_missing_app_does_not_fall_back(self):
        self.preferred = 'Browser'
        await self.monitor.start()
        self.assertIs(await self.monitor.get_session(), self.manager.sessions[1])
        self.preferred = 'Closed app'
        await self.monitor.refresh()
        self.assertIsNone(self.monitor.snapshot)

    async def test_events_refresh_and_old_session_subscriptions_are_removed(self):
        await self.monitor.start()
        old = self.manager.current
        self.manager.current = self.manager.sessions[1]
        self.manager.fire('current_session_changed')
        async def wait_for_browser():
            while self.monitor.snapshot != {'source': 'Browser'}:
                await asyncio.sleep(.005)
        # Windows scheduling can exceed 30 ms; still require event delivery
        # before the monitor's 500 ms polling fallback.
        await asyncio.wait_for(wait_for_browser(), timeout=.3)
        self.assertEqual(self.monitor.snapshot, {'source': 'Browser'})
        self.assertEqual(old.handlers, {})
        self.assertIn('timeline_properties_changed', self.manager.current.handlers)

    async def test_fallback_detects_apps_that_do_not_send_events(self):
        await self.monitor.start()
        self.manager.current = None
        await asyncio.sleep(.55)
        self.assertIsNone(self.monitor.snapshot)
        self.assertIsNone(self.updates[-1])
