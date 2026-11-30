from __future__ import annotations

import discord
from discord.ext import commands

from music.embeds import error_embed
from music.errors import UserError


def require_guild(ctx: commands.Context) -> discord.Guild:
    if ctx.guild is None:
        raise UserError("Lệnh này chỉ dùng được trong server.")
    return ctx.guild


async def defer_interaction(
    ctx: commands.Context, *, ephemeral: bool = False
) -> None:
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.interaction.response.defer(ephemeral=ephemeral)


async def send_embed(
    ctx: commands.Context,
    embed: discord.Embed,
    *,
    ephemeral: bool = False,
) -> None:
    if ctx.interaction:
        if ctx.interaction.response.is_done():
            await ctx.interaction.followup.send(embed=embed, ephemeral=ephemeral)
        else:
            await ctx.interaction.response.send_message(
                embed=embed, ephemeral=ephemeral
            )
        return
    await ctx.send(embed=embed)


async def send_layout_view(
    ctx: commands.Context,
    view: discord.ui.LayoutView,
    *,
    ephemeral: bool = False,
) -> None:
    if ctx.interaction:
        if ctx.interaction.response.is_done():
            await ctx.interaction.followup.send(view=view, ephemeral=ephemeral)
        else:
            await ctx.interaction.response.send_message(
                view=view, ephemeral=ephemeral
            )
        return
    await ctx.send(view=view)


async def send_view_embed(
    ctx: commands.Context,
    embed: discord.Embed,
    view: discord.ui.View,
    *,
    ephemeral: bool = False,
) -> discord.Message | discord.WebhookMessage | discord.InteractionMessage:
    """Gửi embed kèm view, trả về message để view cập nhật lại."""

    if ctx.interaction:
        if ctx.interaction.response.is_done():
            return await ctx.interaction.followup.send(
                embed=embed, view=view, ephemeral=ephemeral
            )
        await ctx.interaction.response.send_message(
            embed=embed, view=view, ephemeral=ephemeral
        )
        return await ctx.interaction.original_response()
    return await ctx.send(embed=embed, view=view)


async def send_error(ctx: commands.Context, message: str) -> None:
    await send_embed(ctx, error_embed(message), ephemeral=True)
