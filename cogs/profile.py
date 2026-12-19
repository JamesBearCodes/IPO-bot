import discord
from discord import app_commands
from discord.ext import commands
from utils import k_factor
import database as db


class ProfileCog(commands.Cog, name="Profile"):
    def __init__(self, bot):
        self.bot = bot

    async def _build_profile_embed(self, target: discord.Member | discord.User) -> discord.Embed:
        data = await db.get_or_create_user(str(target.id), target.display_name)
        stats = await db.get_user_summary_stats(str(target.id))
        embed = discord.Embed(title=f"Profile — {target.display_name}", color=discord.Color.blurple())
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Duel Elo", value=str(data["elo_rating"]), inline=True)
        embed.add_field(name="Matches", value=str(data["matches_played"]), inline=True)
        embed.add_field(name="Problems Solved", value=str(stats["solved"]), inline=True)
        embed.add_field(name="Problems Attempted", value=str(stats["attempted"]), inline=True)
        embed.add_field(name="To-Do Queue", value=str(stats.get("todo", 0)), inline=True)
        embed.add_field(name="Hints Used", value=str(stats["hints"]), inline=True)
        return embed

    async def _build_elo_embed(self, target: discord.Member | discord.User) -> discord.Embed:
        data = await db.get_or_create_user(str(target.id), target.display_name)
        embed = discord.Embed(
            title=f"Elo Rating — {target.display_name}",
            color=discord.Color.gold(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Rating", value=f"**{data['elo_rating']}**", inline=True)
        embed.add_field(name="Matches Played", value=str(data["matches_played"]), inline=True)
        k = k_factor(data["matches_played"])
        embed.add_field(name="K-Factor", value=str(k), inline=True)
        return embed

    async def _build_leaderboard_embed(self) -> discord.Embed | None:
        leaders = await db.get_leaderboard(limit=10)
        if not leaders:
            return None
        embed = discord.Embed(title="Elo Leaderboard", color=discord.Color.gold())
        desc = [
            f"**{i}.** <@{row['discord_id']}> — **{row['elo_rating']}** Elo ({row['matches_played']} matches)"
            for i, row in enumerate(leaders, 1)
        ]
        embed.description = "\n".join(desc)
        return embed

    @app_commands.command(name="profile", description="View your or someone's profile")
    @app_commands.describe(user="User to inspect (defaults to yourself)")
    async def profile(self, interaction: discord.Interaction, user: discord.Member = None):
        target = user or interaction.user
        embed = await self._build_profile_embed(target)
        await interaction.response.send_message(embed=embed)

    @commands.command(name="profile")
    async def cmd_profile(self, ctx, user: discord.Member = None):
        """View your or someone's profile. Usage: !profile [@user]"""
        target = user or ctx.author
        embed = await self._build_profile_embed(target)
        await ctx.send(embed=embed)

    @app_commands.command(name="elo", description="Show a player's Elo rating")
    @app_commands.describe(user="Player to check (defaults to yourself)")
    async def elo(self, interaction: discord.Interaction, user: discord.Member = None):
        target = user or interaction.user
        embed = await self._build_elo_embed(target)
        await interaction.response.send_message(embed=embed)

    @commands.command(name="elo")
    async def cmd_elo(self, ctx, user: discord.Member = None):
        """Show a player's Elo rating. Usage: !elo [@user]"""
        target = user or ctx.author
        embed = await self._build_elo_embed(target)
        await ctx.send(embed=embed)

    @app_commands.command(name="eloleaderboard", description="Show the Elo leaderboard")
    async def eloleaderboard(self, interaction: discord.Interaction):
        embed = await self._build_leaderboard_embed()
        if not embed:
            return await interaction.response.send_message("No ranked players yet.", ephemeral=True)
        await interaction.response.send_message(embed=embed)

    @commands.command(name="eloleaderboard", aliases=["lb", "leaderboard"])
    async def cmd_eloleaderboard(self, ctx):
        """Show the Elo leaderboard. Usage: !eloleaderboard"""
        embed = await self._build_leaderboard_embed()
        if not embed:
            return await ctx.send("No ranked players yet.")
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(ProfileCog(bot))
