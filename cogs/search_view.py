from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

import discord

from music.embeds import error_embed
from music.errors import UserError
from music.models import Track
from music.utils import truncate

_PLATFORM_CHOICES: tuple[tuple[str, str], ...] = (
    ("youtube", "YouTube"),
    ("spotify", "Spotify"),
    ("soundcloud", "SoundCloud"),
)
_PLATFORM_LABELS = {value: label for value, label in _PLATFORM_CHOICES}
_PLATFORM_LABELS["auto"] = "Tự động"

PickCallback = Callable[[discord.Interaction, Track], Awaitable[discord.Embed]]
PlatformCallback = Callable[[discord.Interaction, str], Awaitable[list[Track]]]

logger = logging.getLogger(__name__)


def platform_label(platform: str) -> str:
    return _PLATFORM_LABELS.get(platform, "Tự động")


def search_results_embed(
    *,
    query: str,
    platform: str,
    results: list[Track],
    color: int,
    note: str | None = None,
) -> discord.Embed:
    embed = discord.Embed(
        title="🔎 Kết quả tìm kiếm",
        description=(
            f"**{truncate(query, 150)}**\n"
            f"Nguồn: **{platform_label(platform)}** · "
            f"{len(results)} ứng viên"
        ),
        color=color,
    )
    lines: list[str] = []
    for index, track in enumerate(results, start=1):
        lines.append(
            f"`{index:02d}.` **{truncate(track.title, 90)}** — "
            f"{truncate(track.artist, 50)} `[{track.duration_text}]` "
            f"· {track.platform}"
        )
    if lines:
        embed.add_field(name="Ứng viên", value="\n".join(lines), inline=False)
    if note:
        embed.add_field(name="Lưu ý", value=note, inline=False)
    embed.set_footer(
        text="Chọn bài trong menu bên dưới để phát • đổi nguồn bằng menu đầu tiên"
    )
    return embed


class TrackSearchView(discord.ui.View):
    """Search box: chọn nguồn + chọn bài để phát."""

    def __init__(
        self,
        *,
        results: list[Track],
        author_id: int,
        platform: str,
        query: str,
        color: int,
        on_pick: PickCallback,
        on_platform: PlatformCallback,
        timeout: float = 180.0,
    ) -> None:
        super().__init__(timeout=timeout)
        self.results: list[Track] = list(results)
        self.author_id = author_id
        self.platform = platform
        self.query = query
        self.color = color
        self.on_pick = on_pick
        self.on_platform = on_platform
        self.message: discord.Message | discord.WebhookMessage | None = None

        self.platform_select = discord.ui.Select(
            placeholder="Nguồn tìm kiếm",
            options=self._platform_options(),
            row=0,
        )
        self.platform_select.callback = self._handle_platform
        self.add_item(self.platform_select)

        self.track_select = discord.ui.Select(
            placeholder="Chọn bài để phát…",
            options=self._track_options(),
            row=1,
        )
        self.track_select.callback = self._handle_pick
        self.add_item(self.track_select)

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def _platform_options(self) -> list[discord.SelectOption]:
        return [
            discord.SelectOption(
                label=label,
                value=value,
                default=value == self.platform,
            )
            for value, label in _PLATFORM_CHOICES
        ]

    def _track_options(self) -> list[discord.SelectOption]:
        options: list[discord.SelectOption] = []
        for index, track in enumerate(self.results[:25]):
            options.append(
                discord.SelectOption(
                    label=truncate(track.title, 95) or "Không rõ",
                    description=truncate(
                        f"{track.artist} • {track.duration_text} • {track.platform}",
                        95,
                    ),
                    value=str(index),
                )
            )
        if not options:
            options.append(
                discord.SelectOption(
                    label="Không có kết quả", value="empty", description=None
                )
            )
        return options

    def _apply_results(self, results: list[Track]) -> None:
        self.results = list(results)
        self.track_select.options = self._track_options()
        self.platform_select.options = self._platform_options()

    def _disable(self) -> None:
        self.platform_select.disabled = True
        self.track_select.disabled = True

    async def _refresh_message(self) -> None:
        if self.message is None:
            return
        embed = search_results_embed(
            query=self.query,
            platform=self.platform,
            results=self.results,
            color=self.color,
        )
        try:
            await self.message.edit(embed=embed, view=self)
        except (discord.NotFound, discord.HTTPException):
            pass

    # ------------------------------------------------------------------
    # Interactions
    # ------------------------------------------------------------------
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "Chỉ người mở tìm kiếm này mới chọn được.", ephemeral=True
        )
        return False

    async def _handle_pick(self, interaction: discord.Interaction) -> None:
        try:
            index = int(self.track_select.values[0])
        except (IndexError, ValueError):
            index = -1
        if not 0 <= index < len(self.results):
            await interaction.response.send_message(
                "Kết quả này không còn hợp lệ, hãy tìm lại.", ephemeral=True
            )
            return

        track = self.results[index]
        await interaction.response.defer()
        try:
            embed = await self.on_pick(interaction, track)
        except UserError as exc:
            await interaction.followup.send(
                embed=error_embed(str(exc)), ephemeral=True
            )
            return
        except Exception:
            logger.exception("Không phát được bài đã chọn trong search box.")
            await interaction.followup.send(
                embed=error_embed("Không phát được bài này. Thử lại sau."),
                ephemeral=True,
            )
            return

        self._disable()
        if self.message is not None:
            try:
                await self.message.edit(embed=embed, view=self)
            except (discord.NotFound, discord.HTTPException):
                pass
        self.stop()

    async def _handle_platform(self, interaction: discord.Interaction) -> None:
        platform = self.platform_select.values[0]
        if platform == self.platform:
            await interaction.response.defer()
            return
        await interaction.response.defer()
        try:
            results = await self.on_platform(interaction, platform)
        except UserError as exc:
            await interaction.followup.send(
                embed=error_embed(str(exc)), ephemeral=True
            )
            return
        except Exception:
            logger.exception("Không đổi được nguồn tìm kiếm.")
            await interaction.followup.send(
                embed=error_embed("Không đổi được nguồn tìm kiếm."),
                ephemeral=True,
            )
            return
        self.platform = platform
        self._apply_results(results)
        await self._refresh_message()

    async def on_timeout(self) -> None:
        self._disable()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except (discord.NotFound, discord.HTTPException):
                pass
