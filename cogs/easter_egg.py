from discord.ext import commands

# Add one-liner easter eggs here -> "command_name": "bot reply"
EASTER_EGGS = {
    "icarus": "yea the cat guy",
    # "another": "reply here",
}


class EasterEggs(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._registered: list[str] = []

    def _make_callback(self, reply: str):
        @commands.cooldown(1, 5, commands.BucketType.channel)
        async def callback(ctx: commands.Context):
            await ctx.reply(reply, mention_author=False)
        return callback

    async def cog_load(self):
        for name, reply in EASTER_EGGS.items():
            if self.bot.get_command(name) is not None:
                continue  # never overwrite a real bot command
            cmd = commands.Command(
                self._make_callback(reply),
                name=name,
                hidden=True,  # keeps !help clean
            )
            self.bot.add_command(cmd)
            self._registered.append(name)

    async def cog_unload(self):
        for name in self._registered:
            self.bot.remove_command(name)


async def setup(bot: commands.Bot):
    await bot.add_cog(EasterEggs(bot))
