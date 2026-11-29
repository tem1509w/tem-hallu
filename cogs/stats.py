from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands

from music.embeds import base_embed, history_embed
from music.errors import LastfmError, UserError
from music.utils import format_listen_time, format_number, truncate
from .helpers import defer_interaction, require_guild, send_embed

if TYPE_CHECKING:
    from bot import MusicBot

logger = logging.getLogger(__name__)
_LINK_TOKEN_TTL = 600


class StatsCog(commands.Cog, name="Stats"):
    def __init__(self, bot: "MusicBot") -> None:
        self.bot = bot
        self.config = bot.config
        self.database = bot.database
        self.lastfm = bot.lastfm
        self._pending_lastfm: dict[int, tuple[str, float]] = {}

    @staticmethod
    def _top_tracks_text(rows: list[dict[str, object]]) -> str:
        if not rows:
            return "Chưa có dữ liệu."
        lines = []
        for index, row in enumerate(rows, start=1):
            title = truncate(str(row.get("title") or ""), 68)
            artist = truncate(str(row.get("artist") or "Không rõ"), 40)
            plays = int(row.get("plays") or 0)
            lines.append(f"`{index}.` **{title}** — {artist} · {plays} lượt")
        return "\n".join(lines)

    async def _fetch_lastfm_profile(
        self, ctx: commands.Context, username: str
    ) -> tuple[dict[str, Any] | None, str | None]:
        if not self.lastfm.can_query:
            return None, None
        try:
            if ctx.interaction:
                return await self.lastfm.get_user_info(username), None
            async with ctx.typing():
                return await self.lastfm.get_user_info(username), None
        except LastfmError as exc:
            return None, str(exc)
        except Exception:
            logger.exception("Lỗi lấy Last.fm user info.")
            return None, "Không lấy được dữ liệu Last.fm."

    @commands.hybrid_group(
        name="lastfm",
        aliases=["fm"],
        description="Liên kết tài khoản Last.fm hoặc xem thống kê cá nhân.",
        invoke_without_command=True,
    )
    async def lastfm_command(self, ctx: commands.Context) -> None:
        guild = require_guild(ctx)
        if ctx.interaction:
            await defer_interaction(ctx)

        user_id = ctx.author.id
        personal = await self.database.get_user_stats(guild.id, user_id)
        server = await self.database.get_guild_stats(guild.id)
        account = await self.lastfm.get_linked_account(user_id)

        user_info = None
        remote_error = None
        username = account["username"] if account else None
        if username:
            user_info, remote_error = await self._fetch_lastfm_profile(ctx, username)

        profile_url = (
            self.lastfm.profile_url(username)
            if username
            else None
        )
        if isinstance(user_info, dict):
            profile_url = str(user_info.get("url") or profile_url or "") or None

        embed = base_embed(
            title=f"🎧 Last.fm • {username}" if username else "🎧 Last.fm cá nhân",
            color=self.config.embed_color,
        )
        if profile_url:
            embed.url = profile_url

        playcount = user_info.get("playcount") if user_info else None
        try:
            total_scrobbles = format_number(int(playcount))
        except (TypeError, ValueError):
            total_scrobbles = str(playcount or "Không truy vấn")

        embed.add_field(
            name="Tổng scrobble Last.fm",
            value=f"**{total_scrobbles}**",
            inline=True,
        )
        embed.add_field(
            name="Lượt phát của bạn",
            value=f"**{format_number(personal.total_plays)}**",
            inline=True,
        )
        embed.add_field(
            name="Scrobble từ bot của bạn",
            value=f"**{format_number(personal.scrobbled_plays)}**",
            inline=True,
        )
        embed.add_field(
            name="Thời gian nghe của bạn",
            value=format_listen_time(personal.listen_seconds),
            inline=True,
        )
        embed.add_field(
            name="Tài khoản liên kết",
            value=username or "Chưa liên kết — dùng `/lastfm link`.",
            inline=True,
        )
        embed.add_field(
            name="Tổng server",
            value=(
                f"{format_number(server.total_plays)} lượt phát · "
                f"{format_number(server.scrobbled_plays)} scrobble từ bot"
            ),
            inline=True,
        )
        if not account:
            embed.add_field(
                name="Liên kết tài khoản",
                value="Dùng `/lastfm link`, cấp quyền ở Last.fm rồi chạy `/lastfm finish`.",
                inline=False,
            )
        elif not self.lastfm.can_scrobble:
            embed.add_field(
                name="Scrobble chưa bật",
                value="Cần cấu hình `LASTFM_API_KEY` và `LASTFM_API_SECRET`.",
                inline=False,
            )
        if remote_error:
            embed.add_field(
                name="Lỗi Last.fm",
                value=truncate(remote_error, 300),
                inline=False,
            )
        if username and not self.lastfm.can_query:
            embed.add_field(
                name="Chưa cấu hình Last.fm API key",
                value="Đặt `LASTFM_API_KEY` để xem tổng playcount trên Last.fm.",
                inline=False,
            )
        embed.add_field(
            name="Top bài hát của bạn",
            value=self._top_tracks_text(personal.top_tracks),
            inline=False,
        )
        embed.set_footer(
            text=(
                "Chỉ scrobble vào tài khoản Last.fm đã liên kết với người yêu cầu; "
                "không dùng tài khoản chung làm dự phòng."
            )
        )
        await send_embed(ctx, embed)

    @lastfm_command.command(
        name="link", description="Liên kết tài khoản Last.fm cá nhân."
    )
    async def lastfm_link(self, ctx: commands.Context) -> None:
        await defer_interaction(ctx, ephemeral=True)
        token, auth_url = await self.lastfm.begin_auth()
        self._pending_lastfm[ctx.author.id] = (
            token,
            time.monotonic() + _LINK_TOKEN_TTL,
        )
        embed = base_embed(
            title="🔗 Liên kết Last.fm",
            description=(
                f"[Mở Last.fm để cấp quyền]({auth_url}), sau đó chạy "
                f"`/lastfm finish` hoặc `{self.config.prefix}lastfm finish`."
            ),
            color=self.config.embed_color,
        )
        if ctx.interaction:
            await send_embed(ctx, embed, ephemeral=True)
            return
        if ctx.guild is None:
            await send_embed(ctx, embed)
            return
        try:
            await ctx.author.send(embed=embed)
        except discord.Forbidden as exc:
            raise UserError(
                "Không thể gửi DM. Hãy bật nhận tin nhắn từ thành viên server "
                "rồi thử lại; link xác thực không được gửi công khai."
            ) from exc
        await ctx.send("Đã gửi link xác thực Last.fm riêng qua DM.")

    @lastfm_command.command(
        name="finish", description="Hoàn tất liên kết Last.fm sau khi cấp quyền."
    )
    async def lastfm_finish(self, ctx: commands.Context) -> None:
        await defer_interaction(ctx, ephemeral=True)
        pending = self._pending_lastfm.get(ctx.author.id)
        if pending is None or pending[1] <= time.monotonic():
            self._pending_lastfm.pop(ctx.author.id, None)
            raise UserError("Không có yêu cầu liên kết còn hiệu lực. Hãy chạy `/lastfm link`.")

        username, session_key = await self.lastfm.finish_auth(pending[0])
        await self.database.save_lastfm_account(
            ctx.author.id, username, session_key
        )
        self._pending_lastfm.pop(ctx.author.id, None)
        await send_embed(
            ctx,
            base_embed(
                title="✅ Đã liên kết Last.fm",
                description="Tài khoản Last.fm đã được liên kết riêng với Discord của bạn.",
                color=self.config.embed_color,
            ),
            ephemeral=True,
        )

    @lastfm_command.command(
        name="unlink", description="Gỡ tài khoản Last.fm đã liên kết."
    )
    async def lastfm_unlink(self, ctx: commands.Context) -> None:
        removed = await self.database.delete_lastfm_account(ctx.author.id)
        message = (
            "Đã gỡ liên kết Last.fm. Bot sẽ không gửi scrobble mới từ bạn."
            if removed
            else "Bạn chưa liên kết tài khoản Last.fm."
        )
        await send_embed(
            ctx,
            base_embed(
                title="Last.fm",
                description=message,
                color=self.config.embed_color,
            ),
            ephemeral=True,
        )

    @commands.hybrid_command(
        name="stats",
        description="Xem thống kê cá nhân và tổng lượt phát của server.",
    )
    async def stats_command(self, ctx: commands.Context) -> None:
        guild = require_guild(ctx)
        personal = await self.database.get_user_stats(guild.id, ctx.author.id)
        server = await self.database.get_guild_stats(guild.id)
        embed = base_embed(
            title=f"📊 Thống kê • {ctx.author.display_name}",
            description=guild.name,
            color=self.config.embed_color,
        )
        embed.add_field(
            name="Cá nhân · lượt phát",
            value=f"**{format_number(personal.total_plays)}**",
            inline=True,
        )
        embed.add_field(
            name="Cá nhân · scrobble",
            value=f"**{format_number(personal.scrobbled_plays)}**",
            inline=True,
        )
        embed.add_field(
            name="Cá nhân · thời gian nghe",
            value=format_listen_time(personal.listen_seconds),
            inline=True,
        )
        embed.add_field(
            name="Top bài hát cá nhân",
            value=self._top_tracks_text(personal.top_tracks),
            inline=False,
        )
        embed.add_field(
            name="Server · lượt phát",
            value=f"**{format_number(server.total_plays)}**",
            inline=True,
        )
        embed.add_field(
            name="Server · scrobble",
            value=f"**{format_number(server.scrobbled_plays)}**",
            inline=True,
        )
        embed.add_field(
            name="Server · thời gian nghe",
            value=format_listen_time(server.listen_seconds),
            inline=True,
        )
        embed.add_field(
            name="Top bài hát server",
            value=self._top_tracks_text(server.top_tracks),
            inline=False,
        )
        await send_embed(ctx, embed)

    @commands.hybrid_command(
        name="history",
        description="Xem lịch sử phát gần đây của riêng bạn.",
    )
    async def history_command(self, ctx: commands.Context) -> None:
        guild = require_guild(ctx)
        rows = await self.database.recent_user_history(
            guild.id, ctx.author.id, limit=10
        )
        await send_embed(ctx, history_embed(rows, color=self.config.embed_color))


async def setup(bot: "MusicBot") -> None:
    await bot.add_cog(StatsCog(bot))
