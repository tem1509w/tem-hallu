from __future__ import annotations

import asyncio
import unittest
from collections import deque
from types import SimpleNamespace

from music.models import Track
from music.player import GuildPlayer
from music.queue import GuildQueue
from music.resolver import MusicResolver, parse_search_request
from music.spotify import SpotifyTrack


class FakeSpotify:
    def __init__(self, tracks: list[SpotifyTrack] | None = None) -> None:
        self.tracks = tracks or []

    async def search_tracks(
        self, query: str, *, limit: int = 1
    ) -> list[SpotifyTrack]:
        return self.tracks[:limit]


def spotify_track(**overrides: object) -> SpotifyTrack:
    values: dict[str, object] = {
        "title": "Elegie",
        "artists": "RPT MCK",
        "duration": 90,
        "url": "https://open.spotify.com/track/abc",
        "primary_artist": "RPT MCK",
        "album": "HVL",
    }
    values.update(overrides)
    return SpotifyTrack(**values)  # type: ignore[arg-type]


def youtube_track(**overrides: object) -> Track:
    values: dict[str, object] = {
        "title": "Elegie",
        "artist": "MCK // Nger",
        "url": "https://www.youtube.com/watch?v=X_mlfWmepCA",
        "platform": "YouTube",
        "duration": 90,
    }
    values.update(overrides)
    return Track(**values)  # type: ignore[arg-type]


class SpotifyAudioScoringTests(unittest.TestCase):
    """Những luật ghép track quyết định "đúng hay sai" của bot."""

    def test_artist_only_in_channel_is_accepted(self) -> None:
        # Spotify ghi "RPT MCK", YouTube chỉ có channel "MCK // Nger".
        best = MusicResolver._best_spotify_audio_match(
            spotify_track(), [youtube_track()]
        )
        self.assertIsNotNone(best)

    def test_identical_title_with_wrong_artist_is_rejected(self) -> None:
        candidate = youtube_track(artist="Haziel")
        self.assertIsNone(
            MusicResolver._best_spotify_audio_match(
                spotify_track(), [candidate]
            )
        )

    def test_cover_is_rejected(self) -> None:
        candidate = youtube_track(
            title="Elegie (Cover)", artist="Some Cover Channel"
        )
        self.assertIsNone(
            MusicResolver._best_spotify_audio_match(
                spotify_track(), [candidate]
            )
        )

    def test_duration_mismatch_is_rejected(self) -> None:
        candidate = youtube_track(duration=3600)
        self.assertIsNone(
            MusicResolver._best_spotify_audio_match(
                spotify_track(), [candidate]
            )
        )

    def test_wrong_title_is_rejected(self) -> None:
        candidate = youtube_track(title="Nguyễn Văn Mười")
        self.assertIsNone(
            MusicResolver._best_spotify_audio_match(
                spotify_track(), [candidate]
            )
        )

    def test_noise_labels_do_not_break_title_match(self) -> None:
        score = MusicResolver._title_match_score(
            "Elegie", "RPT MCK - Elegie (Official Music Video)"
        )
        self.assertGreaterEqual(score, 0.9)

    def test_diacritics_are_folded_for_artist_match(self) -> None:
        score = MusicResolver._artist_match_score(
            "Son Tung M-TP", "SƠN TÙNG M-TP"
        )
        self.assertEqual(score, 1.0)

    def test_topic_channel_wins_on_equal_metadata(self) -> None:
        plain = youtube_track(artist="RPT MCK")
        topic = youtube_track(
            artist="RPT MCK - Topic",
            url="https://www.youtube.com/watch?v=topic",
        )
        best = MusicResolver._best_spotify_audio_match(
            spotify_track(), [plain, topic]
        )
        self.assertIs(best, topic)


class SearchRequestTests(unittest.TestCase):
    """Tách truy vấn thành nền tảng / nghệ sĩ / tên bài."""

    def test_platform_prefix_and_artist_split(self) -> None:
        request = parse_search_request("sp RPT MCK - Elegie")
        self.assertEqual(request.platform, "spotify")
        self.assertEqual(request.artist, "RPT MCK")
        self.assertEqual(request.title, "Elegie")
        self.assertEqual(request.query, "RPT MCK Elegie")

    def test_default_platform_keeps_free_text(self) -> None:
        request = parse_search_request("elegie rpt mck")
        self.assertEqual(request.platform, "auto")
        self.assertIsNone(request.artist)
        self.assertIsNone(request.title)
        self.assertEqual(request.query, "elegie rpt mck")

    def test_soundcloud_prefix(self) -> None:
        self.assertEqual(
            parse_search_request("sc elegie").platform, "soundcloud"
        )

    def test_explicit_platform_argument_is_kept(self) -> None:
        request = parse_search_request("Elegie", platform="youtube")
        self.assertEqual(request.platform, "youtube")

    def test_unknown_platform_falls_back_to_auto(self) -> None:
        self.assertEqual(
            parse_search_request("Elegie", platform="tiktok").platform,
            "auto",
        )


class ResolverSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_uses_flat_results_and_ranks_them(self) -> None:
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            FakeSpotify(),  # type: ignore[arg-type]
        )
        calls: list[tuple[str, dict[str, object]]] = []

        async def fake_dump(target: str, **kwargs: object) -> dict[str, object]:
            calls.append((target, kwargs))
            return {
                "entries": [
                    {
                        "id": "bad",
                        "title": "Unrelated",
                        "channel": "Other",
                        "duration": 200,
                        "url": "https://www.youtube.com/watch?v=bad",
                        "ie_key": "Youtube",
                    },
                    {
                        "id": "good",
                        "title": "RPT MCK - Elegie",
                        "channel": "MCK // Nger",
                        "duration": 90,
                        "url": "https://www.youtube.com/watch?v=good",
                        "ie_key": "Youtube",
                    },
                ]
            }

        resolver._dump_info = fake_dump  # type: ignore[assignment]
        request = parse_search_request("elegie")
        results = await resolver.search(
            request, requester_id=1, requester_name="user", limit=5
        )

        self.assertEqual([track.identifier for track in results], ["good", "bad"])
        self.assertTrue(calls[0][0].startswith("ytsearch"))
        self.assertIs(calls[0][1].get("flat_playlist"), True)


class FakeVoice:
    def __init__(self) -> None:
        self.played: list[object] = []

    def is_connected(self) -> bool:
        return True

    def play(self, source: object, after: object = None) -> None:
        self.played.append(source)


class FakeDatabase:
    async def add_history(self, *args: object, **kwargs: object) -> int:
        return 42

    async def finish_history(self, *args: object, **kwargs: object) -> None:
        return None


class FakeLastfm:
    can_scrobble = False


class FakeResolver:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def extract_stream_url(self, track: Track) -> str:
        self.calls.append(track.url)
        return f"https://cdn.example/{len(self.calls)}"


def make_player(
    *,
    prefetched: tuple[str, str] | None = None,
    resolver: FakeResolver | None = None,
    queue_tracks: tuple[Track, ...] = (),
) -> tuple[GuildPlayer, list[str]]:
    player = GuildPlayer.__new__(GuildPlayer)
    player._closed = False
    player._background = set()
    player._loop = asyncio.get_running_loop()
    player._audio_token = 0
    player._volume = 80
    player._paused = False
    player._session = None
    player._queue_repeat_tracks = deque()
    player._prefetched = prefetched
    player._prefetch_task = None
    player._prefetch_for = None
    player.queue = GuildQueue(10)
    for track in queue_tracks:
        player.queue.add(track)
    player._voice = FakeVoice()
    player.resolver = resolver or FakeResolver()
    player.database = FakeDatabase()
    player.lastfm = FakeLastfm()
    player.guild = SimpleNamespace(id=1)
    player.config = SimpleNamespace(ffmpeg_path="ffmpeg")
    played: list[str] = []
    player._play_source_locked = (  # type: ignore[method-assign]
        lambda session, url, **kwargs: played.append(url)
    )
    return player, played


class PrefetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_cached_stream_is_used_without_resolving(self) -> None:
        track = youtube_track()
        resolver = FakeResolver()
        player, played = make_player(
            prefetched=(track.url, "https://cdn.example/cached"),
            resolver=resolver,
        )

        await player._start_new_track_locked(track)
        await asyncio.sleep(0)

        self.assertEqual(played, ["https://cdn.example/cached"])
        self.assertEqual(resolver.calls, [])
        self.assertIsNone(player._prefetched)

    async def test_prefetch_warms_the_next_queued_track(self) -> None:
        track = youtube_track()
        next_track = youtube_track(
            title="Next", url="https://www.youtube.com/watch?v=next"
        )
        resolver = FakeResolver()
        player, played = make_player(
            resolver=resolver, queue_tracks=(next_track,)
        )

        await player._start_new_track_locked(track)
        await asyncio.sleep(0.05)

        self.assertEqual(played, ["https://cdn.example/1"])
        self.assertEqual(
            resolver.calls, [track.url, next_track.url]
        )
        self.assertEqual(
            player._prefetched, (next_track.url, "https://cdn.example/2")
        )

    async def test_stop_clears_prefetched_stream(self) -> None:
        track = youtube_track()
        player, _ = make_player(
            prefetched=(track.url, "https://cdn.example/cached")
        )

        player._cancel_prefetch_locked()

        self.assertIsNone(player._prefetched)
