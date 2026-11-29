from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp
from spotify_scraper import (
    Album as SpotifyCatalogueAlbum,
    Artist as SpotifyCatalogueArtist,
    AsyncSpotifyClient,
    SpotifyScraperError,
    Track as SpotifyCatalogueTrack,
)

from config import Config
from .errors import SpotifyError

logger = logging.getLogger(__name__)

SPOTIFY_URL_RE = re.compile(
    r"^https?://open\.spotify\.com/(?:intl-[A-Za-z-]+/)?"
    r"(track|album|playlist|artist)/([A-Za-z0-9]+)/?(?:[?#].*)?$",
    re.IGNORECASE,
)
SPOTIFY_URI_RE = re.compile(
    r"^spotify:(track|album|playlist|artist):([A-Za-z0-9]+)$", re.IGNORECASE
)

# Trang nhúng công khai: không cần Client ID/Secret. Spotify yêu cầu tài khoản
# Premium cho app ở development mode, nên đây là đường dự phòng khi chưa có
# credentials. Dữ liệu nằm trong JSON __NEXT_DATA__ của trang.
_EMBED_URL = "https://open.spotify.com/embed/{kind}/{spotify_id}"
_NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
    re.DOTALL,
)
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _as_text(value: object) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    return None


def _dig(data: object, *keys: str) -> object:
    current = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def parse_spotify_url(value: str) -> tuple[str, str] | None:
    text = value.strip()
    match = SPOTIFY_URL_RE.fullmatch(text) or SPOTIFY_URI_RE.fullmatch(text)
    if not match:
        return None
    return match.group(1).lower(), match.group(2)


@dataclass(slots=True)
class SpotifyTrack:
    title: str
    artists: str
    duration: int | None
    url: str
    thumbnail: str | None = None
    primary_artist: str | None = None
    album: str | None = None


@dataclass(slots=True)
class SpotifyCollection:
    kind: str
    title: str
    tracks: list[SpotifyTrack] = field(default_factory=list)
    truncated: bool = False


class SpotifyClient:
    API_ROOT = "https://api.spotify.com/v1"
    TOKEN_URL = "https://accounts.spotify.com/api/token"

    def __init__(self, config: Config) -> None:
        self.config = config
        self._session: aiohttp.ClientSession | None = None
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._public_client: AsyncSpotifyClient | None = None

    @property
    def configured(self) -> bool:
        return self.config.spotify_configured

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=18),
                headers={"User-Agent": "RuMusicBot/1.0"},
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None
        if self._public_client is not None:
            await self._public_client.aclose()
            self._public_client = None

    def _get_public_client(self) -> AsyncSpotifyClient:
        if self._public_client is None:
            self._public_client = AsyncSpotifyClient(
                timeout=12,
                locale="en-US",
                max_concurrency=2,
            )
        return self._public_client

    @staticmethod
    def _map_catalogue_track(result: SpotifyCatalogueTrack) -> SpotifyTrack | None:
        title = result.name.strip()
        if not title:
            return None
        artists = [
            artist.name.strip()
            for artist in result.artists
            if artist.name.strip()
        ]
        images = list(result.images)
        if not images and result.album is not None:
            images = list(result.album.images)
        thumbnail = next(
            (
                image.url
                for image in reversed(images)
                if image.url.startswith("https://")
            ),
            None,
        )
        return SpotifyTrack(
            title=title,
            artists=", ".join(artists) or "Không rõ",
            duration=max(0, result.duration_ms // 1000),
            url=result.url,
            thumbnail=thumbnail,
            primary_artist=artists[0] if artists else None,
            album=(
                result.album.name.strip()
                if result.album and result.album.name.strip()
                else None
            ),
        )

    async def search_tracks(
        self, query: str, *, limit: int = 1
    ) -> list[SpotifyTrack]:
        try:
            results = await self._get_public_client().search(
                query,
                types=("track",),
                limit=max(1, min(limit, 10)),
            )
        except SpotifyScraperError as exc:
            raise SpotifyError(f"Spotify public search failed: {exc}") from exc

        tracks: list[SpotifyTrack] = []
        for result in results.tracks:
            track = self._map_catalogue_track(result)
            if track is not None:
                tracks.append(track)
        return tracks

    async def get_track_metadata(
        self, source_url: str, *, title: str, artist: str
    ) -> SpotifyCatalogueTrack:
        parsed = parse_spotify_url(source_url)
        if parsed is not None and parsed[0] == "track":
            try:
                return await self._get_public_client().get_track(parsed[1])
            except SpotifyScraperError as exc:
                raise SpotifyError(
                    f"Không tải được thông tin track Spotify: {exc}"
                ) from exc

        wanted_title = self._normalize_metadata_text(title)
        wanted_artists = {
            self._normalize_metadata_text(name)
            for name in artist.split(",")
            if name.strip()
        }
        query = f"{artist} {title}".strip()
        try:
            results = await self._get_public_client().search(
                query, types=("track",), limit=10
            )
        except SpotifyScraperError as exc:
            raise SpotifyError(f"Không tìm được track trên Spotify: {exc}") from exc

        for candidate in results.tracks:
            if self._normalize_metadata_text(candidate.name) != wanted_title:
                continue
            if any(
                self._normalize_metadata_text(candidate_artist.name)
                in wanted_artists
                for candidate_artist in candidate.artists
            ):
                return candidate

        raise SpotifyError(
            "Không tìm thấy track Spotify khớp chính xác với bài đang phát. "
            "Thử phát bằng link Spotify rồi chạy lại lệnh."
        )

    async def get_album_info(self, album_id: str) -> SpotifyCatalogueAlbum:
        try:
            return await self._get_public_client().get_album(album_id)
        except SpotifyScraperError as exc:
            raise SpotifyError(
                f"Không tải được thông tin album Spotify: {exc}"
            ) from exc

    async def get_artist_info(self, artist_id: str) -> SpotifyCatalogueArtist:
        try:
            return await self._get_public_client().get_artist(artist_id)
        except SpotifyScraperError as exc:
            raise SpotifyError(
                f"Không tải được thông tin nghệ sĩ Spotify: {exc}"
            ) from exc

    @staticmethod
    def _normalize_metadata_text(value: str) -> str:
        return " ".join(value.casefold().split())

    async def _get_token(self, *, force: bool = False) -> str:
        if not self.configured:
            raise SpotifyError(
                "Chưa cấu hình Spotify. Cần SPOTIFY_CLIENT_ID và "
                "SPOTIFY_CLIENT_SECRET trong .env."
            )
        now = time.monotonic()
        if not force and self._token and now < self._token_expires_at - 60:
            return self._token

        session = await self._get_session()
        assert self.config.spotify_client_id is not None
        assert self.config.spotify_client_secret is not None
        try:
            async with session.post(
                self.TOKEN_URL,
                data={"grant_type": "client_credentials"},
                auth=aiohttp.BasicAuth(
                    self.config.spotify_client_id,
                    self.config.spotify_client_secret,
                ),
            ) as response:
                payload = await response.json(content_type=None)
                if response.status >= 400:
                    message = payload.get("error_description") or payload.get("error")
                    raise SpotifyError(
                        f"Không lấy được Spotify access token: {message or response.status}"
                    )
        except aiohttp.ClientError as exc:
            raise SpotifyError(f"Không kết nối được Spotify: {exc}") from exc
        except TimeoutError as exc:
            raise SpotifyError("Spotify phản hồi quá chậm.") from exc

        token = payload.get("access_token")
        if not isinstance(token, str) or not token:
            raise SpotifyError("Spotify không trả về access token.")
        expires_in = int(payload.get("expires_in", 3600))
        self._token = token
        self._token_expires_at = now + expires_in
        return token

    async def _api_get(
        self, path: str, params: dict[str, str | int] | None = None
    ) -> dict[str, Any]:
        session = await self._get_session()
        for attempt in range(2):
            token = await self._get_token(force=attempt == 1)
            try:
                async with session.get(
                    f"{self.API_ROOT}{path}",
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                ) as response:
                    if response.status == 401 and attempt == 0:
                        self._token = None
                        continue
                    payload = await response.json(content_type=None)
                    if response.status >= 400:
                        detail = ""
                        if isinstance(payload, dict):
                            detail = str(
                                payload.get("error", {}).get("message")
                                if isinstance(payload.get("error"), dict)
                                else payload.get("error", "")
                            )
                        if response.status == 404:
                            raise SpotifyError("Không tìm thấy nội dung Spotify.")
                        if response.status == 429:
                            raise SpotifyError(
                                "Spotify đang giới hạn tần suất. Thử lại sau ít phút."
                            )
                        raise SpotifyError(
                            f"Spotify API lỗi {response.status}"
                            + (f": {detail}" if detail else ".")
                        )
                    if not isinstance(payload, dict):
                        raise SpotifyError("Spotify trả về dữ liệu không hợp lệ.")
                    return payload
            except aiohttp.ClientError as exc:
                raise SpotifyError(f"Không kết nối được Spotify: {exc}") from exc
            except TimeoutError as exc:
                raise SpotifyError("Spotify phản hồi quá chậm.") from exc

        raise SpotifyError("Không thể xác thực với Spotify.")

    async def resolve(self, url: str, max_tracks: int) -> SpotifyCollection:
        parsed = parse_spotify_url(url)
        if parsed is None:
            raise SpotifyError("Link Spotify không hợp lệ.")
        kind, spotify_id = parsed
        if not self.configured:
            return await self._resolve_public(kind, spotify_id, max_tracks)

        if kind == "track":
            data = await self._api_get(f"/tracks/{spotify_id}")
            track = self._map_track(data)
            if track is None:
                raise SpotifyError("Không đọc được thông tin bài hát Spotify.")
            return SpotifyCollection(kind=kind, title=track.title, tracks=[track])

        if kind == "album":
            album = await self._api_get(f"/albums/{spotify_id}")
            fallback_image = self._first_image(album.get("images"))
            tracks, truncated = await self._paginate_tracks(
                f"/albums/{spotify_id}/tracks",
                max_tracks,
                fallback_image,
            )
            return SpotifyCollection(
                kind=kind,
                title=str(album.get("name") or "Spotify album"),
                tracks=tracks,
                truncated=truncated,
            )

        if kind == "artist":
            artist = await self._api_get(f"/artists/{spotify_id}")
            top_tracks = await self._api_get(
                f"/artists/{spotify_id}/top-tracks",
                params={"market": "US"},
            )
            fallback_image = self._first_image(artist.get("images"))
            tracks: list[SpotifyTrack] = []
            raw_tracks = top_tracks.get("tracks")
            if isinstance(raw_tracks, list):
                for track_data in raw_tracks:
                    if not isinstance(track_data, dict):
                        continue
                    mapped = self._map_track(track_data, fallback_image)
                    if mapped is not None:
                        tracks.append(mapped)
                    if len(tracks) >= max_tracks:
                        break
            if not tracks:
                raise SpotifyError(
                    "Không tìm thấy bài hát phổ biến nào của nghệ sĩ Spotify."
                )
            return SpotifyCollection(
                kind=kind,
                title=str(artist.get("name") or "Spotify artist"),
                tracks=tracks,
                truncated=len(tracks) < len(raw_tracks),
            )

        playlist = await self._api_get(
            f"/playlists/{spotify_id}",
            params={
                "fields": "name,images,tracks(total),external_urls",
            },
        )
        fallback_image = self._first_image(playlist.get("images"))
        tracks, truncated = await self._paginate_tracks(
            f"/playlists/{spotify_id}/tracks",
            max_tracks,
            fallback_image,
        )
        return SpotifyCollection(
            kind=kind,
            title=str(playlist.get("name") or "Spotify playlist"),
            tracks=tracks,
            truncated=truncated,
        )

    async def _paginate_tracks(
        self,
        path: str,
        max_tracks: int,
        fallback_image: str | None,
    ) -> tuple[list[SpotifyTrack], bool]:
        tracks: list[SpotifyTrack] = []
        offset = 0
        total: int | None = None
        truncated = False

        while len(tracks) < max_tracks:
            limit = min(100, max_tracks - len(tracks))
            page = await self._api_get(
                path,
                params={"limit": limit, "offset": offset},
            )
            items = page.get("items")
            if not isinstance(items, list):
                break
            if total is None:
                total = int(page.get("total") or len(items) + offset)
            if len(items) == 0:
                break

            for item in items:
                track_data = item.get("track", item) if isinstance(item, dict) else None
                if not isinstance(track_data, dict):
                    continue
                if track_data.get("type") not in {None, "track"}:
                    continue
                mapped = self._map_track(track_data, fallback_image)
                if mapped is not None:
                    tracks.append(mapped)
                if len(tracks) >= max_tracks:
                    break

            offset += len(items)
            if not page.get("next"):
                break
            await asyncio.sleep(0)

        if total is not None:
            truncated = total > len(tracks)
        return tracks, truncated

    def _map_track(
        self, data: dict[str, Any], fallback_image: str | None = None
    ) -> SpotifyTrack | None:
        title = data.get("name")
        if not isinstance(title, str) or not title.strip():
            return None
        artists_data = data.get("artists")
        artists: list[str] = []
        if isinstance(artists_data, list):
            for artist in artists_data:
                if isinstance(artist, dict) and artist.get("name"):
                    artists.append(str(artist["name"]))
        artist_text = ", ".join(artists) if artists else "Không rõ"

        album = data.get("album")
        thumbnail = fallback_image
        album_title = None
        if isinstance(album, dict):
            thumbnail = self._first_image(album.get("images")) or thumbnail
            album_title = _as_text(album.get("name"))

        external = data.get("external_urls")
        spotify_url = None
        if isinstance(external, dict) and external.get("spotify"):
            spotify_url = str(external["spotify"])
        spotify_id = data.get("id")
        if not spotify_url and spotify_id:
            spotify_url = f"https://open.spotify.com/track/{spotify_id}"
        if not spotify_url:
            return None

        duration_ms = data.get("duration_ms")
        duration = (
            max(0, int(duration_ms) // 1000)
            if isinstance(duration_ms, (int, float))
            else None
        )
        return SpotifyTrack(
            title=title.strip(),
            artists=artist_text,
            duration=duration,
            url=spotify_url,
            thumbnail=thumbnail,
            primary_artist=artists[0] if artists else None,
            album=album_title,
        )

    @staticmethod
    def _first_image(images: object) -> str | None:
        if not isinstance(images, list):
            return None
        for image in reversed(images):
            if not isinstance(image, dict):
                continue
            url = image.get("url")
            if isinstance(url, str) and url.startswith("https://"):
                return url
        return None

    # ------------------------------------------------------------------
    # Chế độ công khai: đọc trang nhúng, không cần SPOTIFY_CLIENT_ID/SECRET
    # ------------------------------------------------------------------

    async def _fetch_embed(self, kind: str, spotify_id: str) -> dict[str, Any]:
        session = await self._get_session()
        url = _EMBED_URL.format(kind=kind, spotify_id=spotify_id)
        try:
            async with session.get(
                url, headers=_BROWSER_HEADERS, allow_redirects=True
            ) as response:
                if response.status == 404:
                    raise SpotifyError(
                        "Không tìm thấy nội dung Spotify (link sai hoặc đã bị xoá)."
                    )
                if response.status >= 400:
                    raise SpotifyError(
                        f"Spotify trả về lỗi {response.status}. Thử lại sau."
                    )
                html = await response.text()
        except aiohttp.ClientError as exc:
            raise SpotifyError(
                f"Không kết nối được tới Spotify: {exc}"
            ) from exc
        except TimeoutError as exc:
            raise SpotifyError("Spotify phản hồi quá chậm.") from exc

        match = _NEXT_DATA_RE.search(html)
        if match is None:
            raise SpotifyError(
                "Không đọc được metadata Spotify. Link có thể ở chế độ riêng tư "
                "hoặc Spotify đã đổi cấu trúc trang nhúng."
            )
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError as exc:
            raise SpotifyError("Metadata Spotify không hợp lệ.") from exc

        entity = _dig(payload, "props", "pageProps", "state", "data", "entity")
        if not isinstance(entity, dict):
            raise SpotifyError("Spotify không trả về dữ liệu cho link này.")
        return entity

    async def _resolve_public(
        self, kind: str, spotify_id: str, max_tracks: int
    ) -> SpotifyCollection:
        if kind == "track":
            try:
                public_track = await self._get_public_client().get_track(spotify_id)
            except SpotifyScraperError as exc:
                logger.warning(
                    "Không lấy được metadata Spotify công khai cho track %s; "
                    "fallback sang trang nhúng: %s",
                    spotify_id,
                    exc,
                )
            else:
                track = self._map_catalogue_track(public_track)
                if track is not None:
                    return SpotifyCollection(
                        kind=kind, title=track.title, tracks=[track]
                    )

            entity = await self._fetch_embed(kind, spotify_id)
            track = self._map_embed_track(entity)
            if track is None:
                raise SpotifyError("Không đọc được thông tin bài hát Spotify.")
            return SpotifyCollection(kind=kind, title=track.title, tracks=[track])

        entity = await self._fetch_embed(kind, spotify_id)
        cover = self._embed_image(
            _dig(entity, "coverArt", "sources")
        ) or self._embed_image(_dig(entity, "visualIdentity", "image"))
        artist_names = self._embed_artist_names(entity.get("artists"))
        album_artist = ", ".join(artist_names) or _as_text(entity.get("subtitle"))
        album_primary_artist = artist_names[0] if artist_names else None
        title = (
            _as_text(entity.get("name"))
            or _as_text(entity.get("title"))
            or "Spotify"
        )
        fallback_album = title if kind == "album" else None

        raw_items = entity.get("trackList")
        if not isinstance(raw_items, list):
            raise SpotifyError(
                "Không đọc được danh sách bài của nội dung Spotify này."
            )

        tracks: list[SpotifyTrack] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            if item.get("entityType") not in {None, "track"}:
                continue
            mapped = self._map_embed_track(
                item,
                fallback_image=cover,
                fallback_artist=album_artist,
                fallback_primary_artist=album_primary_artist,
                fallback_album=fallback_album,
            )
            if mapped is not None:
                tracks.append(mapped)
            if len(tracks) >= max_tracks:
                break

        if not tracks:
            raise SpotifyError("Không tìm thấy bài hát nào trong nội dung Spotify.")
        return SpotifyCollection(
            kind=kind,
            title=title,
            tracks=tracks,
            truncated=len(tracks) < len(raw_items),
        )

    def _map_embed_track(
        self,
        data: dict[str, Any],
        fallback_image: str | None = None,
        fallback_artist: str | None = None,
        fallback_primary_artist: str | None = None,
        fallback_album: str | None = None,
    ) -> SpotifyTrack | None:
        title = _as_text(data.get("title")) or _as_text(data.get("name"))
        if title is None:
            return None

        artist_names = self._embed_artist_names(data.get("artists"))
        artist_text = ", ".join(artist_names)
        if not artist_text:
            artist_text = (
                _as_text(data.get("subtitle")) or fallback_artist or "Không rõ"
            )

        track_id: str | None = None
        uri = data.get("uri")
        if isinstance(uri, str) and uri.startswith("spotify:track:"):
            track_id = uri[len("spotify:track:") :]
        elif isinstance(data.get("id"), str):
            track_id = str(data["id"])

        url = data.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            if not track_id:
                return None
            url = f"https://open.spotify.com/track/{track_id}"

        duration_ms = data.get("duration")
        duration = None
        if isinstance(duration_ms, (int, float)) and not isinstance(
            duration_ms, bool
        ):
            duration = max(0, int(duration_ms) // 1000)

        thumbnail = fallback_image or self._embed_image(
            _dig(data, "visualIdentity", "image")
        )
        album_data = data.get("albumOfTrack") or data.get("album")
        album_title = (
            _as_text(_dig(album_data, "name"))
            or _as_text(_dig(album_data, "title"))
            or fallback_album
        )
        return SpotifyTrack(
            title=title,
            artists=artist_text,
            duration=duration,
            url=url,
            thumbnail=thumbnail,
            primary_artist=(
                artist_names[0]
                if artist_names
                else fallback_primary_artist
            ),
            album=album_title,
        )

    @staticmethod
    def _embed_artist_names(value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [
            str(item["name"]).strip()
            for item in value
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and item["name"].strip()
        ]

    @staticmethod
    def _embed_image(sources: object) -> str | None:
        if not isinstance(sources, list):
            return None
        candidates = [
            item
            for item in sources
            if isinstance(item, dict)
            and isinstance(item.get("url"), str)
            and item["url"].startswith("https://")
        ]
        if not candidates:
            return None

        def area(item: dict[str, Any]) -> int:
            height = item.get("height") or item.get("maxHeight") or 0
            width = item.get("width") or item.get("maxWidth") or 0
            if not isinstance(height, (int, float)):
                height = 0
            if not isinstance(width, (int, float)):
                width = 0
            return int(height) * int(width)

        return str(max(candidates, key=area)["url"])
