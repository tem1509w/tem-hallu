from __future__ import annotations

from collections import deque
import unittest

from music.models import Track
from music.player import GuildPlayer
from music.queue import LoopMode


def _player_state() -> GuildPlayer:
    player = GuildPlayer.__new__(GuildPlayer)
    player.loop_mode = LoopMode.OFF
    player._track_plays_remaining = None
    player._queue_cycles_remaining = None
    player._queue_loop_snapshot = None
    player._queue_cycle_tracks_remaining = None
    player._queue_repeat_tracks = deque()
    return player


class LoopCountTests(unittest.TestCase):
    def test_track_count_includes_first_play(self) -> None:
        player = _player_state()
        player.loop_mode = LoopMode.TRACK
        player._track_plays_remaining = 3

        self.assertTrue(player._advance_track_loop_locked())
        self.assertEqual(player._track_plays_remaining, 2)
        self.assertTrue(player._advance_track_loop_locked())
        self.assertEqual(player._track_plays_remaining, 1)
        self.assertFalse(player._advance_track_loop_locked())
        self.assertIs(player.loop_mode, LoopMode.OFF)

    def test_queue_count_repeats_whole_snapshot(self) -> None:
        tracks = [
            Track(str(index), "artist", "url", "youtube")
            for index in range(3)
        ]
        player = _player_state()
        player.loop_mode = LoopMode.QUEUE
        player._queue_cycles_remaining = 2
        player._queue_loop_snapshot = tuple(tracks)
        player._queue_cycle_tracks_remaining = len(tracks)

        for _ in tracks:
            player._advance_queue_loop_locked()

        self.assertEqual(player._queue_cycles_remaining, 1)
        self.assertEqual(list(player._queue_repeat_tracks), tracks)

        for _ in tracks:
            player._advance_queue_loop_locked()

        self.assertIs(player.loop_mode, LoopMode.OFF)
        self.assertFalse(player._queue_repeat_tracks)


if __name__ == "__main__":
    unittest.main()
