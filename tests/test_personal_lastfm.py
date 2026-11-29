from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from music.errors import LastfmError
from music.lastfm import LastfmClient
from music.models import Track
from music.storage import Database


class FakeLastfmResponse:
    status = 200

    def __init__(self, username: str) -> None:
        self.username = username

    async def text(self) -> str:
        return json.dumps({"user": {"name": self.username, "playcount": "7"}})

    async def __aenter__(self) -> FakeLastfmResponse:
        return self

    async def __aexit__(
        self, _exc_type: object, _exc: object, _traceback: object
    ) -> None:
        _ = (_exc_type, _exc, _traceback)
        return None


class FakeLastfmSession:
    closed = False

    def __init__(self) -> None:
        self.usernames: list[str] = []
        self.urls: list[str] = []

    def get(self, _url: str, *, params: dict[str, str]) -> FakeLastfmResponse:
        self.urls.append(_url)
        self.usernames.append(params["user"])
        return FakeLastfmResponse(params["user"])


class PersonalLastfmTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.database = Database(Path(":memory:"))
        await self.database.initialize()

    async def asyncTearDown(self) -> None:
        await self.database.close()

    async def test_accounts_and_stats_are_scoped_to_discord_user(self) -> None:
        await self.database.save_lastfm_account(11, "lastfm-one", "key-one")
        await self.database.save_lastfm_account(22, "lastfm-two", "key-two")
        self.assertEqual(
            await self.database.get_lastfm_account(11),
            {"username": "lastfm-one", "session_key": "key-one"},
        )
        self.assertEqual(
            await self.database.get_lastfm_account(22),
            {"username": "lastfm-two", "session_key": "key-two"},
        )

        first = await self.database.add_history(7, 11, "First", "Artist", "Spotify", 180)
        second = await self.database.add_history(7, 22, "Second", "Artist", "Spotify", 200)
        await self.database.finish_history(first, 90, True)
        await self.database.finish_history(second, 180, True)

        stats = await self.database.get_user_stats(7, 11)
        history = await self.database.recent_user_history(7, 11)
        self.assertEqual(stats.total_plays, 1)
        self.assertEqual(stats.scrobbled_plays, 1)
        self.assertEqual(stats.listen_seconds, 90)
        self.assertEqual([row["title"] for row in history], ["First"])

        self.assertTrue(await self.database.delete_lastfm_account(11))
        self.assertIsNone(await self.database.get_lastfm_account(11))
        self.assertIsNotNone(await self.database.get_lastfm_account(22))

    async def test_scrobble_uses_requesters_session_and_rejects_unlinked_user(self) -> None:
        config = SimpleNamespace(
            lastfm_auth_configured=True,
            lastfm_primary_artist=False,
        )
        client = LastfmClient(config, self.database)
        payloads: list[dict[str, str]] = []

        async def signed_post(method: str, payload: dict[str, str]) -> dict[str, object]:
            self.assertEqual(method, "track.scrobble")
            payloads.append(payload)
            return {"scrobbles": {"@attr": {"accepted": "1", "ignored": "0"}}}

        client._signed_post = signed_post  # type: ignore[method-assign]
        await self.database.save_lastfm_account(11, "lastfm-one", "key-one")
        await self.database.save_lastfm_account(22, "lastfm-two", "key-two")

        for requester_id in (11, 22):
            track = Track(
                title="Song",
                artist="Artist",
                url="https://youtube.com/watch?v=id",
                platform="YouTube",
                requester_id=requester_id,
            )
            self.assertEqual(await client.scrobble(track, 123), 1)

        self.assertEqual([payload["sk"] for payload in payloads], ["key-one", "key-two"])
        unlinked = Track(
            title="Song",
            artist="Artist",
            url="https://youtube.com/watch?v=id",
            platform="YouTube",
            requester_id=33,
        )
        with self.assertRaises(LastfmError):
            await client.scrobble(unlinked, 123)
        self.assertEqual(len(payloads), 2)

    async def test_user_profile_cache_is_keyed_by_lastfm_username(self) -> None:
        config = SimpleNamespace(
            lastfm_can_query=True,
            lastfm_api_key="api-key",
        )
        client = LastfmClient(config, self.database)
        session = FakeLastfmSession()
        with patch.object(
            client, "_get_session", new=AsyncMock(return_value=session)
        ):
            first = await client.get_user_info("lastfm-one")
            second = await client.get_user_info("lastfm-two")

        self.assertEqual(first["name"], "lastfm-one")
        self.assertEqual(second["name"], "lastfm-two")
        self.assertEqual(session.usernames, ["lastfm-one", "lastfm-two"])
        self.assertEqual(
            session.urls,
            [
                "https://ws.audioscrobbler.com/2.0/",
                "https://ws.audioscrobbler.com/2.0/",
            ],
        )

    async def test_spotify_scrobble_uses_primary_artist_and_album(self) -> None:
        config = SimpleNamespace(
            lastfm_auth_configured=True,
            lastfm_primary_artist=False,
        )
        client = LastfmClient(config, self.database)
        requests: list[tuple[str, dict[str, str]]] = []

        async def signed_post(method: str, payload: dict[str, str]) -> dict[str, object]:
            requests.append((method, payload))
            if method == "track.scrobble":
                return {"scrobbles": {"@attr": {"accepted": "1", "ignored": "0"}}}
            return {}

        client._signed_post = signed_post  # type: ignore[method-assign]
        await self.database.save_lastfm_account(11, "lastfm-one", "key-one")
        track = Track(
            title="Single",
            artist="Lu, Willistic, datfitzx",
            url="https://youtube.com/watch?v=id",
            platform="YouTube",
            requester_id=11,
            source_url="https://open.spotify.com/track/id",
            primary_artist="Lu",
            album="Sủa",
            metadata_platform="Spotify",
        )

        await client.now_playing(track)
        self.assertEqual(await client.scrobble(track, 123), 1)
        self.assertEqual(len(requests), 2)
        for _, payload in requests:
            self.assertEqual(payload["artist"], "Lu")
            self.assertEqual(payload["album"], "Sủa")

        fallback_track = Track(
            title="Single",
            artist="Lu, Willistic, datfitzx",
            url="https://open.spotify.com/track/id",
            platform="Spotify",
        )
        self.assertEqual(client.artist_for_scrobble(fallback_track), "Lu")


if __name__ == "__main__":
    unittest.main()
