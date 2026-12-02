from __future__ import annotations

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from music.player import GuildPlayer


class FakeVoiceChannel:
    id = 123
    name = "voice"


class FakeVoiceClient:
    def __init__(self) -> None:
        self.connected = True

    def is_connected(self) -> bool:
        return self.connected


class Voice247Tests(unittest.IsolatedAsyncioTestCase):
    async def test_health_check_reconnects_if_disconnect_event_was_missed(self) -> None:
        player = GuildPlayer.__new__(GuildPlayer)
        player._closed = False
        player.auto_247 = True
        player.desired_channel_id = 123
        player.config = SimpleNamespace(reconnect_max_delay_seconds=60)
        player.guild = SimpleNamespace(
            id=1, get_channel=lambda channel_id: FakeVoiceChannel()
        )
        player._voice = FakeVoiceClient()
        player._reconnect_wakeup = asyncio.Event()
        player._lock = asyncio.Lock()
        player._session = None
        player._reconnect_task = None
        player._background = set()
        connected = asyncio.Event()

        async def reconnect(channel: FakeVoiceChannel) -> None:
            player._voice.connected = True
            connected.set()

        async def play_next(*, announce: bool) -> None:
            return None

        player._ensure_voice_locked = reconnect
        player._play_next_locked = play_next

        with (
            patch("music.player.discord.VoiceChannel", FakeVoiceChannel),
            patch("music.player._VOICE_HEALTH_CHECK_INTERVAL_SECONDS", 0.01),
        ):
            task = asyncio.create_task(player._reconnect_loop())
            player._reconnect_task = task
            await asyncio.sleep(0)
            player._voice.connected = False

            await asyncio.wait_for(connected.wait(), timeout=1)

            self.assertFalse(task.done())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task


if __name__ == "__main__":
    unittest.main()
