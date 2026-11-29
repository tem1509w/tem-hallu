from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from cogs.music import MusicCog
from music.errors import UserError
from music.models import Track


class TypingContext:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(
        self, exc_type: object, exc: object, traceback: object
    ) -> None:
        return None


class MusicInfoCommandTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.track = Track(
            title="Song",
            artist="Lu",
            url="https://youtube.com/watch?v=id",
            platform="Spotify",
            source_url="https://open.spotify.com/track/trackid",
        )
        self.spotify_track = SimpleNamespace(
            album=SimpleNamespace(id="album-id"),
            artists=(SimpleNamespace(id="artist-id"),),
        )
        self.album_info = SimpleNamespace(
            name="Example album",
            artists=(SimpleNamespace(name="Lu"),),
            album_type="album",
            share_url="https://open.spotify.com/album/albumid",
            images=(SimpleNamespace(url="https://example.com/album.jpg"),),
            release_date=None,
            total_tracks=4,
            tracks=(),
            label="Example Records",
        )
        self.artist_info = SimpleNamespace(
            name="Lu",
            biography="Artist &#39;Bio&#39; &amp;#34;quote&amp;#34;",
            share_url="https://open.spotify.com/artist/artistid",
            images=(SimpleNamespace(url="https://example.com/artist.jpg"),),
            monthly_listeners=1000,
            followers=500,
            world_rank=20,
        )
        self.spotify = SimpleNamespace(
            get_track_metadata=AsyncMock(return_value=self.spotify_track),
            get_album_info=AsyncMock(return_value=self.album_info),
            get_artist_info=AsyncMock(return_value=self.artist_info),
        )
        bot = SimpleNamespace(
            config=SimpleNamespace(embed_color=0x123456),
            service=SimpleNamespace(),
            lastfm=None,
            spotify=self.spotify,
        )
        self.cog = MusicCog(bot)
        self.cog._get_player = AsyncMock(
            return_value=SimpleNamespace(current=self.track)
        )
        self.ctx = SimpleNamespace(
            interaction=None,
            typing=TypingContext,
            send=AsyncMock(),
        )

    async def test_album_command_shows_album_details(self) -> None:
        await MusicCog.album.callback(self.cog, self.ctx)

        view = self.ctx.send.await_args.kwargs["view"]
        components = view.to_components()[0]["components"]
        self.assertEqual([item["type"] for item in components], [10, 12, 10])
        self.assertIn("Example album", components[0]["content"])
        self.assertEqual(
            components[1]["items"][0]["media"]["url"],
            "https://example.com/album.jpg",
        )
        self.assertIn("**Số track:** 4", components[2]["content"])
        self.assertIn(self.album_info.share_url, components[2]["content"])
        self.spotify.get_album_info.assert_awaited_once_with("album-id")

    async def test_album_command_explains_single_release(self) -> None:
        self.album_info.album_type = "single"

        with self.assertRaisesRegex(UserError, "single"):
            await MusicCog.album.callback(self.cog, self.ctx)

        self.ctx.send.assert_not_awaited()

    async def test_artist_command_shows_primary_artist_details(self) -> None:
        await MusicCog.artist.callback(self.cog, self.ctx)

        view = self.ctx.send.await_args.kwargs["view"]
        components = view.to_components()[0]["components"]
        self.assertEqual([item["type"] for item in components], [10, 12, 10])
        self.assertIn("Lu", components[0]["content"])
        self.assertEqual(
            components[1]["items"][0]["media"]["url"],
            "https://example.com/artist.jpg",
        )
        self.assertIn("Artist 'Bio' \"quote\"", components[2]["content"])
        self.assertIn(self.artist_info.share_url, components[2]["content"])
        self.spotify.get_artist_info.assert_awaited_once_with("artist-id")


if __name__ == "__main__":
    unittest.main()
