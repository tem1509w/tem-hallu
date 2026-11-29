from __future__ import annotations

import asyncio
import difflib
import importlib.util
import ipaddress
import json
import logging
import re
import shutil
import socket
import sys
import unicodedata
from typing import Any
from urllib.parse import parse_qs, urlparse

from config import Config
from .errors import ResolverError
from .models import Resolution, Track, platform_label
from .spotify import SpotifyClient, SpotifyTrack, parse_spotify_url
from .utils import truncate

logger = logging.getLogger(__name__)

_SEARCH_SOURCE_SUFFIX = re.compile(r"\s+\*\*(yt|sp)$", re.IGNORECASE)
_SEARCH_RESULT_LIMIT = 5
_MIN_SEARCH_MATCH_SCORE = 0.45


class MusicResolver:
    def __init__(self, config: Config, spotify: SpotifyClient) -> None:
        self.config = config
        self.spotify = spotify
        self._cookies_warned = False
        self._ytdlp_module_fallback_logged = False

    async def resolve(
        self,
        query: str,
        *,
        requester_id: int | None,
        requester_name: str,
        playlist: bool = False,
    ) -> Resolution:
        query = query.strip()
        if not query:
            raise ResolverError("Bạn cần nhập tên bài hát hoặc link.")
        if len(query) > 500:
            raise ResolverError("Truy vấn quá dài (tối đa 500 ký tự).")
        if any(ord(char) < 32 for char in query):
            raise ResolverError("Truy vấn chứa ký tự không hợp lệ.")

        spotify_info = parse_spotify_url(query)
        if spotify_info is not None:
            return await self._resolve_spotify(
                query,
                kind=spotify_info[0],
                requester_id=requester_id,
                requester_name=requester_name,
                playlist=playlist,
            )
        if query.casefold().startswith("spotify:"):
            raise ResolverError("URI Spotify không hợp lệ.")

        search_source: str | None = None
        suffix_match = _SEARCH_SOURCE_SUFFIX.search(query)
        if suffix_match is not None:
            search_source = suffix_match.group(1).lower()
            query = query[: suffix_match.start()].strip()
            if not query:
                raise ResolverError("Bạn cần nhập tên bài hát trước **yt hoặc **sp.")
            if playlist:
                raise ResolverError("Tùy chọn **yt/**sp chỉ dùng khi tìm một bài hát.")

        is_url = urlparse(query).scheme.casefold() in {"http", "https"}
        if is_url:
            await self._assert_public_url(query)
            host = (urlparse(query).hostname or "").lower()
            if host == "spotify.com" or host.endswith(".spotify.com"):
                raise ResolverError("Link Spotify không hợp lệ.")
            if not playlist and self._looks_like_playlist_url(query):
                raise ResolverError(
                    "Đây có vẻ là link playlist/album. Hãy dùng /playlist để "
                    "thêm toàn bộ danh sách."
                )

        if not is_url and playlist:
            raise ResolverError(
                "Playlist cần một link hợp lệ (YouTube, SoundCloud, Bandcamp, "
                "Spotify...)."
            )

        if not is_url:
            if search_source == "yt":
                return await self._youtube_search_resolution(
                    query, requester_id=requester_id, requester_name=requester_name
                )

            if search_source == "sp":
                spotify_tracks = await self.spotify.search_tracks(
                    query, limit=_SEARCH_RESULT_LIMIT
                )
                relevant_spotify_tracks = [
                    track
                    for track in spotify_tracks
                    if self._track_search_score(
                        query, track.title, track.artists
                    )
                    >= _MIN_SEARCH_MATCH_SCORE
                ]
                if not relevant_spotify_tracks:
                    raise ResolverError("Không tìm thấy bài hát phù hợp trên Spotify.")
                best_spotify = max(
                    relevant_spotify_tracks,
                    key=lambda track: self._track_search_score(
                        query, track.title, track.artists
                    ),
                )
                return await self._match_spotify_tracks(
                    [best_spotify],
                    title=best_spotify.title,
                    requester_id=requester_id,
                    requester_name=requester_name,
                )

            return await self._search_both_sources(
                query, requester_id=requester_id, requester_name=requester_name
            )

        payload = await self._dump_info(
            query,
            playlist=playlist,
            no_playlist=not playlist,
            flat_playlist=playlist and self._looks_like_playlist_url(query),
        )
        return self._parse_payload(
            payload,
            requester_id=requester_id,
            requester_name=requester_name,
            playlist=playlist,
            is_search=False,
        )

    async def _search_both_sources(
        self,
        query: str,
        *,
        requester_id: int | None,
        requester_name: str,
    ) -> Resolution:
        async def search_spotify() -> tuple[list[SpotifyTrack], ResolverError | None]:
            try:
                return await self.spotify.search_tracks(
                    query, limit=_SEARCH_RESULT_LIMIT
                ), None
            except ResolverError as exc:
                logger.warning(
                    "Spotify search lỗi cho '%s': %s", query, exc
                )
                return [], exc

        async def search_youtube() -> tuple[list[Track], ResolverError | None]:
            try:
                return await self._search_youtube_tracks(
                    query,
                    requester_id=requester_id,
                    requester_name=requester_name,
                ), None
            except ResolverError as exc:
                logger.warning("YouTube search lỗi cho '%s': %s", query, exc)
                return [], exc

        (spotify_tracks, spotify_error), (youtube_tracks, youtube_error) = (
            await asyncio.gather(search_spotify(), search_youtube())
        )

        best_youtube = self._best_search_track(query, youtube_tracks)
        ranked_spotify = sorted(
            spotify_tracks,
            key=lambda track: self._track_search_score(
                query, track.title, track.artists
            ),
            reverse=True,
        )
        best_spotify = ranked_spotify[0] if ranked_spotify else None
        if (
            best_spotify is not None
            and self._track_search_score(
                query, best_spotify.title, best_spotify.artists
            )
            < _MIN_SEARCH_MATCH_SCORE
        ):
            best_spotify = None

        if best_spotify is None:
            if best_youtube is not None:
                return Resolution(
                    tracks=[best_youtube], title=best_youtube.title, requested=1
                )
            if youtube_error is not None:
                raise youtube_error
            if spotify_error is not None:
                raise spotify_error
            raise ResolverError("Không tìm thấy bài hát phù hợp.")

        spotify_score = self._track_search_score(
            query, best_spotify.title, best_spotify.artists
        )
        youtube_score = (
            self._track_search_score(
                query, best_youtube.title, best_youtube.artist
            )
            if best_youtube is not None
            else 0.0
        )
        if best_youtube is not None and youtube_score > spotify_score:
            return Resolution(
                tracks=[best_youtube], title=best_youtube.title, requested=1
            )

        matched_audio = self._best_spotify_audio_match(best_spotify, youtube_tracks)
        if matched_audio is None:
            try:
                targeted_tracks = await self._search_youtube_tracks(
                    f"{best_spotify.artists} - {best_spotify.title}",
                    requester_id=requester_id,
                    requester_name=requester_name,
                )
            except ResolverError as exc:
                logger.warning(
                    "Không tìm được audio YouTube cho Spotify '%s': %s",
                    best_spotify.title,
                    exc,
                )
            else:
                matched_audio = self._best_spotify_audio_match(
                    best_spotify, targeted_tracks
                )
        if matched_audio is not None:
            self._apply_spotify_metadata(matched_audio, best_spotify)
            return Resolution(
                tracks=[matched_audio], title=best_spotify.title, requested=1
            )

        if youtube_error is not None:
            raise youtube_error
        raise ResolverError(
            "Kết quả Spotify khớp truy vấn hơn nhưng không tìm được audio YouTube "
            "tương ứng. Thử thêm `**yt` nếu muốn tìm YouTube trực tiếp."
        )

    async def _youtube_search_resolution(
        self,
        query: str,
        *,
        requester_id: int | None,
        requester_name: str,
    ) -> Resolution:
        tracks = await self._search_youtube_tracks(
            query, requester_id=requester_id, requester_name=requester_name
        )
        best_track = self._best_search_track(query, tracks)
        if best_track is None:
            raise ResolverError("Không tìm thấy bài hát phù hợp trên YouTube.")
        return Resolution(tracks=[best_track], title=best_track.title, requested=1)

    async def _search_youtube_tracks(
        self,
        query: str,
        *,
        requester_id: int | None,
        requester_name: str,
    ) -> list[Track]:
        payload = await self._dump_info(
            f"ytsearch{_SEARCH_RESULT_LIMIT}:{query}",
            playlist=False,
            no_playlist=False,
            flat_playlist=False,
        )
        entries = payload.get("entries")
        candidates = entries if isinstance(entries, list) else [payload]
        tracks: list[Track] = []
        for entry in candidates:
            if not isinstance(entry, dict):
                continue
            track = self._track_from_info(
                entry,
                requester_id=requester_id,
                requester_name=requester_name,
            )
            if track is not None:
                tracks.append(track)
        return tracks

    @classmethod
    def _best_search_track(cls, query: str, tracks: list[Track]) -> Track | None:
        if not tracks:
            return None
        best_track = max(
            tracks,
            key=lambda track: cls._track_search_score(
                query, track.title, track.artist
            ),
        )
        if (
            cls._track_search_score(query, best_track.title, best_track.artist)
            < _MIN_SEARCH_MATCH_SCORE
        ):
            return None
        return best_track

    @staticmethod
    def _normalize_search_text(value: str) -> str:
        normalized = unicodedata.normalize("NFKD", value.casefold())
        without_marks = "".join(
            char for char in normalized if not unicodedata.combining(char)
        )
        return re.sub(r"[\W_]+", " ", without_marks, flags=re.UNICODE).strip()

    @classmethod
    def _search_match_score(cls, query: str, candidate: str) -> float:
        normalized_query = cls._normalize_search_text(query)
        normalized_candidate = cls._normalize_search_text(candidate)
        if not normalized_query or not normalized_candidate:
            return 0.0
        if f" {normalized_query} " in f" {normalized_candidate} ":
            return 1.0
        phrase_similarity = difflib.SequenceMatcher(
            None, normalized_query, normalized_candidate
        ).ratio()
        return phrase_similarity

    @classmethod
    def _track_search_score(cls, query: str, title: str, artist: str) -> float:
        return max(
            cls._search_match_score(query, title),
            cls._search_match_score(query, f"{artist} {title}"),
            cls._search_match_score(query, f"{title} {artist}"),
        )

    @classmethod
    def _spotify_audio_match_score(
        cls, spotify_track: SpotifyTrack, youtube_track: Track
    ) -> float | None:
        title_score = cls._search_match_score(
            spotify_track.title, youtube_track.title
        )

        primary_artist = (
            spotify_track.primary_artist
            or spotify_track.artists.split(",", maxsplit=1)[0].strip()
        )
        artist_score = max(
            cls._artist_match_score(primary_artist, youtube_track.artist),
            cls._search_match_score(primary_artist, youtube_track.title),
        )
        duration_score = 0.0
        if spotify_track.duration and youtube_track.duration:
            duration_delta = abs(spotify_track.duration - youtube_track.duration)
            duration_score = max(
                0.0, 1.0 - duration_delta / max(20, spotify_track.duration * 0.15)
            )

        if title_score < 0.72 or artist_score < 0.72:
            return None
        return 0.72 * title_score + 0.18 * artist_score + 0.10 * duration_score

    @classmethod
    def _artist_match_score(cls, expected: str, candidate: str) -> float:
        expected_tokens = set(cls._normalize_search_text(expected).split())
        candidate_tokens = set(cls._normalize_search_text(candidate).split())
        if not expected_tokens or not candidate_tokens:
            return 0.0
        overlap = len(expected_tokens & candidate_tokens)
        recall = overlap / len(expected_tokens)
        precision = overlap / len(candidate_tokens)
        if recall + precision == 0:
            return 0.0
        token_f1 = 2 * recall * precision / (recall + precision)
        phrase_similarity = difflib.SequenceMatcher(
            None,
            cls._normalize_search_text(expected),
            cls._normalize_search_text(candidate),
        ).ratio()
        return max(token_f1, phrase_similarity)

    @classmethod
    def _best_spotify_audio_match(
        cls, spotify_track: SpotifyTrack, candidates: list[Track]
    ) -> Track | None:
        scored = [
            (cls._spotify_audio_match_score(spotify_track, track), track)
            for track in candidates
        ]
        matches = [(score, track) for score, track in scored if score is not None]
        if not matches:
            return None
        return max(matches, key=lambda match: match[0])[1]

    async def extract_stream_url(self, track: Track) -> str:
        args = self._base_args()
        args.extend(
            [
                "--no-playlist",
                "--format",
                "bestaudio/best",
                "--get-url",
                "--socket-timeout",
                "15",
                track.url,
            ]
        )
        output = await self._run_process(
            args, timeout=self.config.stream_timeout_seconds
        )
        for line in output.splitlines():
            url = line.strip()
            if url.startswith(("http://", "https://")):
                return url
        raise ResolverError(
            f"Không lấy được luồng âm thanh cho **{truncate(track.title, 80)}**."
        )

    async def _resolve_spotify(
        self,
        url: str,
        *,
        kind: str,
        requester_id: int | None,
        requester_name: str,
        playlist: bool,
    ) -> Resolution:
        if kind not in {"track", "artist"} and not playlist:
            raise ResolverError(
                "Đây là link album/playlist Spotify. Hãy dùng /playlist để thêm "
                "toàn bộ danh sách."
            )
        collection = await self.spotify.resolve(
            url, self.config.max_playlist_size
        )
        if not collection.tracks:
            raise ResolverError("Không tìm thấy bài hát nào trong nội dung Spotify.")

        return await self._match_spotify_tracks(
            collection.tracks,
            title=collection.title,
            truncated=collection.truncated,
            requester_id=requester_id,
            requester_name=requester_name,
        )

    async def _match_spotify_tracks(
        self,
        spotify_tracks: list[SpotifyTrack],
        *,
        title: str | None,
        requester_id: int | None,
        requester_name: str,
        truncated: bool = False,
    ) -> Resolution:
        semaphore = asyncio.Semaphore(4)

        async def match_one(spotify_track: SpotifyTrack) -> Track | None:
            query = f"{spotify_track.artists} - {spotify_track.title}"
            async with semaphore:
                try:
                    candidates = await self._search_youtube_tracks(
                        query,
                        requester_id=requester_id,
                        requester_name=requester_name,
                    )
                except ResolverError as exc:
                    logger.warning("Không ghép được Spotify '%s': %s", query, exc)
                    return None

            track = self._best_spotify_audio_match(spotify_track, candidates)
            if track is None:
                return None

            self._apply_spotify_metadata(track, spotify_track)
            return track

        results = await asyncio.gather(
            *(match_one(item) for item in spotify_tracks),
            return_exceptions=True,
        )
        tracks: list[Track] = []
        failed = 0
        for result in results:
            if isinstance(result, Track):
                tracks.append(result)
            else:
                if isinstance(result, Exception):
                    logger.warning("Lỗi ghép Spotify: %s", result)
                failed += 1

        if not tracks:
            raise ResolverError(
                "Không tìm được nguồn phát phù hợp cho nội dung Spotify này."
            )
        return Resolution(
            tracks=tracks,
            title=title,
            truncated=truncated,
            failed=failed,
            requested=len(spotify_tracks),
        )

    @staticmethod
    def _apply_spotify_metadata(track: Track, spotify_track: SpotifyTrack) -> None:
        track.title = spotify_track.title
        track.artist = spotify_track.artists
        track.duration = spotify_track.duration
        track.source_url = spotify_track.url
        track.thumbnail = spotify_track.thumbnail or track.thumbnail
        track.primary_artist = spotify_track.primary_artist
        track.album = spotify_track.album
        track.metadata_platform = "Spotify"
        track.is_live = False

    def _parse_payload(
        self,
        payload: dict[str, Any],
        *,
        requester_id: int | None,
        requester_name: str,
        playlist: bool,
        is_search: bool,
    ) -> Resolution:
        entries = payload.get("entries")
        is_collection = isinstance(entries, list)

        if playlist and not is_collection:
            track = self._track_from_info(
                payload,
                requester_id=requester_id,
                requester_name=requester_name,
            )
            if track is None:
                raise ResolverError("Không đọc được thông tin bài hát.")
            return Resolution(
                tracks=[track],
                title=track.title,
                requested=1,
            )

        if is_collection:
            if not playlist and not is_search:
                raise ResolverError(
                    "Link này là playlist/album. Hãy dùng /playlist để thêm toàn bộ."
                )
            selected_entries = (
                entries[: self.config.max_playlist_size]
                if playlist
                else entries[:1]
            )
            tracks: list[Track] = []
            failed = 0
            for entry in selected_entries:
                if not isinstance(entry, dict):
                    failed += 1
                    continue
                track = self._track_from_info(
                    entry,
                    requester_id=requester_id,
                    requester_name=requester_name,
                )
                if track is None:
                    failed += 1
                else:
                    tracks.append(track)
            if not tracks:
                raise ResolverError("Không tìm thấy bài hát nào có thể phát.")
            total = payload.get("playlist_count")
            if not isinstance(total, int):
                total = len(entries)
            truncated = playlist and (
                total > self.config.max_playlist_size
                or len(entries) > self.config.max_playlist_size
            )
            return Resolution(
                tracks=tracks,
                title=payload.get("title") if playlist else None,
                truncated=truncated,
                failed=failed,
                requested=total,
            )

        track = self._track_from_info(
            payload,
            requester_id=requester_id,
            requester_name=requester_name,
        )
        if track is None:
            raise ResolverError("Không đọc được thông tin bài hát.")
        return Resolution(tracks=[track], title=track.title, requested=1)

    def _track_from_info(
        self,
        info: dict[str, Any],
        *,
        requester_id: int | None,
        requester_name: str,
    ) -> Track | None:
        title = info.get("track") or info.get("title")
        if not isinstance(title, str) or not title.strip():
            return None
        title = title.strip()

        artist = (
            info.get("artist")
            or info.get("creator")
            or info.get("album_artist")
            or info.get("uploader")
            or info.get("channel")
            or "Không rõ"
        )
        artist = str(artist).strip() or "Không rõ"

        webpage_url = info.get("webpage_url") or info.get("original_url")
        raw_url = info.get("url")
        if not webpage_url and isinstance(raw_url, str) and raw_url.startswith(
            ("http://", "https://")
        ):
            webpage_url = raw_url
        extractor = str(
            info.get("ie_key") or info.get("extractor_key") or info.get("extractor") or ""
        )
        video_id = info.get("id")
        if (
            not webpage_url
            and video_id
            and ("youtube" in extractor.lower() or not extractor)
        ):
            webpage_url = f"https://www.youtube.com/watch?v={video_id}"
        if not isinstance(webpage_url, str) or not webpage_url.startswith(
            ("http://", "https://")
        ):
            return None

        duration: int | None = None
        raw_duration = info.get("duration")
        if isinstance(raw_duration, (int, float)) and raw_duration > 0:
            duration = int(round(raw_duration))

        live_status = str(info.get("live_status") or "")
        is_live = bool(info.get("is_live")) or live_status == "is_live"

        thumbnail = info.get("thumbnail")
        if not isinstance(thumbnail, str) or not thumbnail.startswith(
            ("http://", "https://")
        ):
            thumbnail = self._pick_thumbnail(info.get("thumbnails"))

        return Track(
            title=title,
            artist=artist,
            url=webpage_url,
            platform=platform_label(extractor or None),
            duration=duration,
            thumbnail=thumbnail,
            is_live=is_live,
            requester_id=requester_id,
            requester_name=requester_name,
            identifier=str(video_id) if video_id else None,
        )

    async def _dump_info(
        self,
        target: str,
        *,
        playlist: bool,
        no_playlist: bool,
        flat_playlist: bool,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        args = self._base_args()
        args.extend(
            [
                "--dump-single-json",
                "--skip-download",
                "--socket-timeout",
                "15",
            ]
        )
        if no_playlist:
            args.append("--no-playlist")
        if playlist:
            args.extend(["--playlist-end", str(self.config.max_playlist_size)])
        if flat_playlist:
            args.append("--flat-playlist")
        args.append(target)

        output = await self._run_process(
            args, timeout=timeout or self.config.ytdlp_timeout_seconds
        )
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as exc:
            raise ResolverError("yt-dlp trả về dữ liệu không hợp lệ.") from exc
        if not isinstance(payload, dict):
            raise ResolverError("yt-dlp trả về dữ liệu không hợp lệ.")
        return payload

    def _base_args(self) -> list[str]:
        executable = self.config.ytdlp_path
        if shutil.which(executable) is not None:
            command = [executable]
        elif importlib.util.find_spec("yt_dlp") is not None:
            command = [sys.executable, "-m", "yt_dlp"]
            if not self._ytdlp_module_fallback_logged:
                logger.info(
                    "Không tìm thấy executable '%s'; dùng `python -m yt_dlp`.",
                    executable,
                )
                self._ytdlp_module_fallback_logged = True
        else:
            command = [executable]

        args = command + [
            "--ignore-config",
            "--no-warnings",
            "--no-progress",
            "--retries",
            "2",
            "--extractor-retries",
            "2",
        ]
        if self.config.ytdlp_cookies_file:
            if self.config.ytdlp_cookies_file.exists():
                args.extend(["--cookies", str(self.config.ytdlp_cookies_file)])
            elif not self._cookies_warned:
                self._cookies_warned = True
                logger.warning(
                    "YTDLP_COOKIES_FILE không tồn tại: %s",
                    self.config.ytdlp_cookies_file,
                )
        return args

    async def _run_process(self, args: list[str], *, timeout: int) -> str:
        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise ResolverError(
                "Không tìm thấy yt-dlp. Hãy cài đặt bằng "
                "`pip install -U yt-dlp` và kiểm tra YTDLP_PATH."
            ) from exc
        except OSError as exc:
            raise ResolverError(f"Không chạy được yt-dlp: {exc}") from exc

        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError as exc:
            process.kill()
            await process.communicate()
            raise ResolverError(
                "Lấy thông tin nhạc quá lâu. Thử lại hoặc kiểm tra kết nối mạng."
            ) from exc
        except asyncio.CancelledError:
            if process.returncode is None:
                process.kill()
                await process.communicate()
            raise

        stdout_text = stdout.decode("utf-8", errors="replace").strip()
        stderr_text = stderr.decode("utf-8", errors="replace").strip()
        if process.returncode != 0:
            detail = self._last_error_line(stderr_text)
            logger.warning(
                "yt-dlp thất bại (exit %s): %s", process.returncode, detail
            )
            raise ResolverError(
                "Không thể lấy nguồn nhạc."
                + (f" Chi tiết: {detail}" if detail else "")
            )
        if not stdout_text:
            raise ResolverError("yt-dlp không trả về dữ liệu.")
        return stdout_text

    async def _assert_public_url(self, url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ResolverError("Chỉ chấp nhận link http/https hợp lệ.")

        host = parsed.hostname.strip().rstrip(".").lower()
        if (
            host in {"localhost", "localhost.localdomain"}
            or host.endswith((".local", ".internal", ".localhost"))
        ):
            raise ResolverError("Không chấp nhận địa chỉ mạng nội bộ.")

        try:
            address = ipaddress.ip_address(host.split("%")[0])
        except ValueError:
            address = None

        if address is not None:
            if not address.is_global:
                raise ResolverError("Không chấp nhận địa chỉ IP nội bộ.")
            return

        loop = asyncio.get_running_loop()
        try:
            infos = await asyncio.wait_for(
                loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM),
                timeout=5,
            )
        except (OSError, asyncio.TimeoutError) as exc:
            raise ResolverError(
                "Không phân giải được tên miền của link này."
            ) from exc

        if not infos:
            raise ResolverError("Không phân giải được tên miền của link này.")
        for info in infos:
            raw_ip = info[4][0].split("%")[0]
            try:
                resolved = ipaddress.ip_address(raw_ip)
            except ValueError:
                continue
            if not resolved.is_global:
                raise ResolverError("Link trỏ tới địa chỉ mạng nội bộ.")

    @staticmethod
    def _looks_like_playlist_url(url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower()
        query = parse_qs(parsed.query)
        if "youtube.com" in host or host == "youtu.be":
            if path == "/playlist" or path.endswith("/playlist"):
                return True
            if "list" in query and "v" not in query:
                return True
        if "soundcloud.com" in host and "/sets/" in path:
            return True
        if "bandcamp.com" in host and "/album/" in path:
            return True
        return False

    @staticmethod
    def _pick_thumbnail(thumbnails: object) -> str | None:
        if not isinstance(thumbnails, list):
            return None
        usable = [
            item
            for item in thumbnails
            if isinstance(item, dict)
            and isinstance(item.get("url"), str)
            and item["url"].startswith(("http://", "https://"))
        ]
        if not usable:
            return None
        usable.sort(key=lambda item: int(item.get("width") or 0))
        return str(usable[-1]["url"])

    @staticmethod
    def _last_error_line(stderr_text: str) -> str:
        lines = [line.strip() for line in stderr_text.splitlines() if line.strip()]
        if not lines:
            return ""
        return truncate(lines[-1], 180)
