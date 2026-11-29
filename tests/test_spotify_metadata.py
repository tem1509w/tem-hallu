from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from spotify_scraper import (
    AlbumRef,
    ArtistRef,
    Track as CatalogueTrack,
)

from music.errors import SpotifyError
from music.spotify import SpotifyClient


class SpotifyMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = SpotifyClient(SimpleNamespace(spotify_configured=False))

    def test_api_track_mapping_keeps_primary_artist_and_album(self) -> None:
        track = self.client._map_track(
            {
                "id": "track-id",
                "name": "Single",
                "artists": [{"name": "Lu"}, {"name": "Willistic"}],
                "album": {"name": "Sủa", "images": []},
                "duration_ms": 180_000,
                "external_urls": {
                    "spotify": "https://open.spotify.com/track/track-id"
                },
            }
        )

        self.assertIsNotNone(track)
        assert track is not None
        self.assertEqual(track.artists, "Lu, Willistic")
        self.assertEqual(track.primary_artist, "Lu")
        self.assertEqual(track.album, "Sủa")

    def test_public_catalogue_mapping_keeps_primary_artist_and_album(self) -> None:
        catalogue_track = CatalogueTrack(
            id="track-id",
            uri="spotify:track:track-id",
            name="Single",
            duration_ms=180_000,
            explicit=False,
            playable=True,
            preview_url=None,
            artists=(
                ArtistRef(name="Lu"),
                ArtistRef(name="Willistic"),
            ),
            images=(),
            release_date=None,
            album=AlbumRef(
                id="album-id",
                uri="spotify:album:album-id",
                name="Sủa",
            ),
        )

        track = self.client._map_catalogue_track(catalogue_track)

        self.assertIsNotNone(track)
        assert track is not None
        self.assertEqual(track.primary_artist, "Lu")
        self.assertEqual(track.album, "Sủa")

    def test_embed_mapping_extracts_artist_and_album_when_present(self) -> None:
        track = self.client._map_embed_track(
            {
                "name": "Single",
                "uri": "spotify:track:track-id",
                "artists": [{"name": "Lu"}, {"name": "Willistic"}],
                "albumOfTrack": {"name": "Sủa"},
            }
        )

        self.assertIsNotNone(track)
        assert track is not None
        self.assertEqual(track.primary_artist, "Lu")
        self.assertEqual(track.album, "Sủa")


class SpotifyMetadataLookupTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.client = SpotifyClient(SimpleNamespace(spotify_configured=False))
        self.track = CatalogueTrack(
            id="track-id",
            uri="spotify:track:track-id",
            name="Single",
            duration_ms=180_000,
            explicit=False,
            playable=True,
            preview_url=None,
            artists=(ArtistRef(name="Lu"),),
            images=(),
            release_date=None,
            album=None,
        )

    async def test_spotify_track_url_uses_exact_catalogue_track(self) -> None:
        public = SimpleNamespace(get_track=AsyncMock(return_value=self.track))
        with patch.object(self.client, "_get_public_client", return_value=public):
            result = await self.client.get_track_metadata(
                "https://open.spotify.com/track/trackid",
                title="Single",
                artist="Lu",
            )

        self.assertIs(result, self.track)
        public.get_track.assert_awaited_once_with("trackid")

    async def test_search_fallback_requires_exact_title_and_artist(self) -> None:
        public = SimpleNamespace(
            search=AsyncMock(return_value=SimpleNamespace(tracks=(self.track,)))
        )
        with patch.object(self.client, "_get_public_client", return_value=public):
            result = await self.client.get_track_metadata(
                "https://youtube.com/watch?v=id",
                title="Single",
                artist="Lu",
            )
            self.assertIs(result, self.track)

            with self.assertRaises(SpotifyError):
                await self.client.get_track_metadata(
                    "https://youtube.com/watch?v=id",
                    title="Single",
                    artist="Different artist",
                )


if __name__ == "__main__":
    unittest.main()
