from __future__ import annotations

import asyncio
import importlib.util
import logging
import shutil
import sys

import discord
from dotenv import load_dotenv

from bot import MusicBot
from config import Config, ConfigError


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        force=True,
    )
    logging.getLogger("discord").setLevel(logging.WARNING)


def log_dependency_warnings(config: Config) -> None:
    logger = logging.getLogger("startup")
    if shutil.which(config.ffmpeg_path) is None:
        logger.warning(
            "Không tìm thấy FFmpeg tại '%s'. Kiểm tra FFMPEG_PATH hoặc cài FFmpeg.",
            config.ffmpeg_path,
        )
    if shutil.which(config.ytdlp_path) is None:
        if importlib.util.find_spec("yt_dlp") is not None:
            logger.info(
                "Không tìm thấy executable '%s'; resolver sẽ dùng `python -m yt_dlp`.",
                config.ytdlp_path,
            )
        else:
            logger.warning(
                "Không tìm thấy yt-dlp tại '%s' và module yt_dlp chưa cài. "
                "Cài package hoặc đặt YTDLP_PATH.",
                config.ytdlp_path,
            )
    if not config.lastfm_auth_configured:
        logger.warning(
            "Last.fm linking/scrobbling chưa sẵn sàng. Cần LASTFM_API_KEY và "
            "LASTFM_API_SECRET; từng người dùng liên kết tài khoản trong bot."
        )
    if config.spotify_configured:
        logger.info(
            "Spotify: tìm kiếm dùng catalog công khai; link Spotify dùng Web API."
        )
    else:
        logger.info(
            "Spotify: tìm kiếm catalog công khai và đọc link nhúng; không cần Web API key."
        )


async def run() -> None:
    load_dotenv()
    try:
        config = Config.from_env()
    except ConfigError as exc:
        print(f"Lỗi cấu hình: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    configure_logging(config.log_level)
    log_dependency_warnings(config)
    bot = MusicBot(config)
    try:
        await bot.start(config.token)
    except discord.LoginFailure:
        logging.getLogger("startup").error(
            "Đăng nhập thất bại: DISCORD_TOKEN không hợp lệ."
        )
    except discord.PrivilegedIntentsRequired:
        logging.getLogger("startup").error(
            "Thiếu privileged intent. Bật Message Content Intent trong "
            "Discord Developer Portal."
        )
    finally:
        if not bot.is_closed():
            await bot.close()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
