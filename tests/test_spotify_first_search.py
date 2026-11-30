from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from music.embeds import now_playing_embed
from music.errors import ResolverError, SpotifyError
from music.models import Resolution, Track
from music.resolver import MusicResolver
from music.spotify import SpotifyTrack


def _youtube_payload(
    *,
    title: str = "Artist - Song (Official Audio)",
    artist: str = "Artist",
    duration: int = 200,
    video_id: str = "youtube-id",
) -> dict[str, object]:
    return {
        "id": video_id,
        "title": title,
        "artist": artist,
        "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
        "extractor_key": "Youtube",
        "duration": duration,
    }


class FakeSpotify:
    def __init__(
        self, tracks: list[SpotifyTrack], error: Exception | None = None
    ) -> None:
        self.tracks = tracks
        self.error = error
        self.queries: list[str] = []

    async def search_tracks(
        self, query: str, *, limit: int = 1
    ) -> list[SpotifyTrack]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.tracks[:limit]


class SpotifyFirstSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_spotify_metadata_is_used_only_for_matching_youtube_audio(self) -> None:
        spotify = FakeSpotify(
            [
                SpotifyTrack(
                    title="Song",
                    artists="Artist",
                    duration=200,
                    url="https://open.spotify.com/track/spotify-id",
                    primary_artist="Artist",
                    album="Album",
                )
            ]
        )
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(return_value=_youtube_payload())

        result = await resolver.resolve(
            "Song Artist", requester_id=5, requester_name="user"
        )

        self.assertEqual(spotify.queries, ["Song Artist"])
        self.assertEqual(
            resolver._dump_info.await_args.args[0],
            "ytsearch15:Song Artist",
        )
        self.assertIsInstance(result, Resolution)
        self.assertEqual(result.tracks[0].title, "Song")
        self.assertEqual(result.tracks[0].platform, "YouTube")
        self.assertEqual(result.tracks[0].metadata_platform, "Spotify")
        self.assertEqual(result.tracks[0].primary_artist, "Artist")
        self.assertEqual(result.tracks[0].album, "Album")
        self.assertEqual(result.tracks[0].history_values()["platform"], "YouTube")

    async def test_more_relevant_youtube_result_wins_without_spotify_metadata(self) -> None:
        spotify = FakeSpotify(
            [
                SpotifyTrack(
                    title="Wrong Song",
                    artists="Different Artist",
                    duration=200,
                    url="https://open.spotify.com/track/wrong-id",
                )
            ]
        )
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(
            return_value=_youtube_payload(
                title="Correct Song (Official Audio)", artist="Artist"
            )
        )

        result = await resolver.resolve(
            "Correct Song Artist", requester_id=5, requester_name="user"
        )

        self.assertEqual(spotify.queries, ["Correct Song Artist"])
        self.assertEqual(result.tracks[0].title, "Correct Song (Official Audio)")
        self.assertIsNone(result.tracks[0].metadata_platform)
        self.assertIsNone(result.tracks[0].source_url)
        self.assertEqual(
            resolver._dump_info.await_args.args[0],
            "ytsearch15:Correct Song Artist",
        )

    async def test_lower_ranked_youtube_result_is_not_played_when_spotify_matches_better(self) -> None:
        spotify = FakeSpotify(
            [
                SpotifyTrack(
                    title="Song",
                    artists="Artist",
                    duration=200,
                    url="https://open.spotify.com/track/spotify-id",
                    primary_artist="Artist",
                )
            ]
        )
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        unmatched = _youtube_payload(
            title="Song Cover", artist="Different Artist", duration=200
        )
        resolver._dump_info = AsyncMock(return_value=unmatched)

        with self.assertRaisesRegex(ResolverError, r"Spotify khớp truy vấn hơn"):
            await resolver.resolve(
                "Song Artist", requester_id=5, requester_name="user"
            )

        self.assertEqual(resolver._dump_info.await_count, 3)

    async def test_spotify_audio_matches_artist_in_youtube_title(self) -> None:
        spotify = FakeSpotify(
            [
                SpotifyTrack(
                    title="Song",
                    artists="Artist",
                    duration=200,
                    url="https://open.spotify.com/track/spotify-id",
                    primary_artist="Artist",
                )
            ]
        )
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(
            return_value=_youtube_payload(
                title="Artist - Song (Official Audio)",
                artist="Unknown Channel",
            )
        )

        result = await resolver.resolve(
            "Song Artist", requester_id=5, requester_name="user"
        )

        self.assertEqual(result.tracks[0].identifier, "youtube-id")
        self.assertEqual(result.tracks[0].metadata_platform, "Spotify")

    async def test_youtube_suffix_searches_youtube_only(self) -> None:
        spotify = FakeSpotify([])
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(return_value=_youtube_payload())

        result = await resolver.resolve(
            "Song Artist **yt", requester_id=5, requester_name="user"
        )

        self.assertEqual(spotify.queries, [])
        self.assertEqual(
            resolver._dump_info.await_args.args[0],
            "ytsearch15:Song Artist",
        )
        self.assertEqual(result.tracks[0].title, "Artist - Song (Official Audio)")

    async def test_youtube_search_ranks_multiple_candidates(self) -> None:
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            FakeSpotify([]),  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(
            return_value={
                "entries": [
                    _youtube_payload(
                        title="Unrelated Result",
                        artist="Other",
                        video_id="unrelated-id",
                    ),
                    _youtube_payload(
                        title="Exact Song (Official Audio)",
                        artist="Artist",
                        video_id="matching-id",
                    ),
                ]
            }
        )

        result = await resolver.resolve(
            "Exact Song Artist **yt", requester_id=5, requester_name="user"
        )

        self.assertEqual(result.tracks[0].identifier, "matching-id")

    async def test_spotify_suffix_uses_spotify_metadata_and_matched_youtube_audio(self) -> None:
        spotify = FakeSpotify(
            [
                SpotifyTrack(
                    title="Song",
                    artists="Artist",
                    duration=200,
                    url="https://open.spotify.com/track/spotify-id",
                    primary_artist="Artist",
                )
            ]
        )
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(return_value=_youtube_payload())

        result = await resolver.resolve(
            "Song Artist **sp", requester_id=5, requester_name="user"
        )

        self.assertEqual(spotify.queries, ["Song Artist"])
        self.assertEqual(
            resolver._dump_info.await_args.args[0],
            "ytsearch12:Artist Song",
        )
        self.assertEqual(result.tracks[0].metadata_platform, "Spotify")
        self.assertEqual(result.tracks[0].title, "Song")

    async def test_spotify_suffix_does_not_fall_back_to_youtube_search(self) -> None:
        spotify = FakeSpotify([])
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(return_value=_youtube_payload())

        with self.assertRaises(ResolverError):
            await resolver.resolve(
                "Unknown Artist **sp", requester_id=5, requester_name="user"
            )

        resolver._dump_info.assert_not_awaited()

    async def test_spotify_search_error_falls_back_to_youtube(self) -> None:
        spotify = FakeSpotify([], error=SpotifyError("public search unavailable"))
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(return_value=_youtube_payload())

        result = await resolver.resolve(
            "Song Artist", requester_id=5, requester_name="user"
        )

        self.assertEqual(result.tracks[0].platform, "YouTube")
        self.assertIsNone(result.tracks[0].metadata_platform)

    async def test_malformed_spotify_url_returns_no_result(self) -> None:
        spotify = FakeSpotify([])
        resolver = MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )
        resolver._dump_info = AsyncMock(return_value=_youtube_payload())

        for invalid_query in (
            "https://open.spotify.com/not-a-track/id",
            "spotify:track:",
        ):
            with self.subTest(query=invalid_query):
                with self.assertRaises(ResolverError):
                    await resolver.resolve(
                        invalid_query,
                        requester_id=5,
                        requester_name="user",
                    )

        self.assertEqual(spotify.queries, [])
        resolver._dump_info.assert_not_awaited()


class SpotifyAudioVariantTests(unittest.IsolatedAsyncioTestCase):
    def _resolver(self, spotify: FakeSpotify) -> MusicResolver:
        return MusicResolver(
            SimpleNamespace(ytdlp_timeout_seconds=45),  # type: ignore[arg-type]
            spotify,  # type: ignore[arg-type]
        )

    async def test_instrumental_audio_is_not_used_for_original_track(self) -> None:
        spotify = FakeSpotify(
            [
                SpotifyTrack(
                    title="Song",
                    artists="Artist",
                    duration=200,
                    url="https://open.spotify.com/track/spotify-id",
                    primary_artist="Artist",
                )
            ]
        )
        resolver = self._resolver(spotify)
        resolver._dump_info = AsyncMock(
            return_value={
                "entries": [
                    _youtube_payload(
                        title="Song (Instrumental)",
                        artist="Artist",
                        video_id="instrumental-id",
                    ),
                    _youtube_payload(
                        title="Artist - Song (Official Audio)",
                        artist="Artist",
                        video_id="original-id",
                    ),
                ]
            }
        )

        result = await resolver.resolve(
            "Song Artist", requester_id=5, requester_name="user"
        )

        self.assertEqual(result.tracks[0].identifier, "original-id")

    async def test_variant_audio_is_used_when_spotify_track_is_that_variant(self) -> None:
        spotify = FakeSpotify(
            [
                SpotifyTrack(
                    title="Song (Remix)",
                    artists="Artist",
                    duration=200,
                    url="https://open.spotify.com/track/spotify-id",
                    primary_artist="Artist",
                )
            ]
        )
        resolver = self._resolver(spotify)
        resolver._dump_info = AsyncMock(
            return_value=_youtube_payload(
                title="Artist - Song (Remix)", video_id="remix-id"
            )
        )

        result = await resolver.resolve(
            "Song Remix Artist", requester_id=5, requester_name="user"
        )

        self.assertEqual(result.tracks[0].identifier, "remix-id")

    def test_official_audio_wins_when_scores_are_equal(self) -> None:
        spotify_track = SpotifyTrack(
            title="Song",
            artists="Artist",
            duration=200,
            url="https://open.spotify.com/track/spotify-id",
            primary_artist="Artist",
        )
        plain = Track(
            title="Artist - Song",
            artist="Artist",
            url="https://www.youtube.com/watch?v=plain-id",
            platform="YouTube",
            duration=200,
        )
        official = Track(
            title="Artist - Song (Official Audio)",
            artist="Artist",
            url="https://www.youtube.com/watch?v=official-id",
            platform="YouTube",
            duration=200,
        )

        best = MusicResolver._best_spotify_audio_match(
            spotify_track, [plain, official]
        )

        self.assertIs(best, official)


class TrackSourceDisplayTests(unittest.TestCase):
    def test_nowplaying_distinguishes_audio_and_metadata_sources(self) -> None:
        track = Track(
            title="Song",
            artist="Artist",
            url="https://youtube.com/watch?v=youtube-id",
            platform="YouTube",
            source_url="https://open.spotify.com/track/spotify-id",
            metadata_platform="Spotify",
        )

        embed = now_playing_embed(track, color=0x123456)
        fields = {field.name: field.value for field in embed.fields}

        self.assertEqual(fields["Nguồn phát"], "YouTube")
        self.assertEqual(
            fields["Metadata"],
            "[Spotify](https://open.spotify.com/track/spotify-id)",
        )
        self.assertEqual(embed.url, track.url)


if __name__ == "__main__":
    unittest.main()
