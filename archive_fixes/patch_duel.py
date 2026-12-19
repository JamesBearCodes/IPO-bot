import re

def update_duel():
    with open("cogs/duel.py", "r", encoding="utf-8") as f:
        content = f.read()

    old_challenge = """    async def challenge(self, interaction: discord.Interaction, opponent: discord.Member,
                        subject: str = None, difficulty: app_commands.Range[int, 1, 10] = None):
        ch_id = interaction.user.id
        op_id = opponent.id
        if ch_id == op_id:
            return await interaction.response.send_message("You can't duel yourself.", ephemeral=True)
        if opponent.bot:
            return await interaction.response.send_message("No bots.", ephemeral=True)"""

    new_challenge = """    async def challenge(self, interaction: discord.Interaction, opponent: discord.Member,
                        subject: str = None, difficulty: app_commands.Range[int, 1, 10] = None):
        await interaction.response.defer()
        ch_id = interaction.user.id
        op_id = opponent.id
        if ch_id == op_id:
            return await interaction.followup.send("You can't duel yourself.", ephemeral=True)
        if opponent.bot:
            return await interaction.followup.send("No bots.", ephemeral=True)"""

    content = content.replace(old_challenge, new_challenge)

    old_return1 = """        if existing:
            return await interaction.response.send_message("You already have an active duel.", ephemeral=True)
        existing2 = await db.get_active_duel_for_user(str(op_id))
        if existing2:
            return await interaction.response.send_message(
                f"{opponent.display_name} already has an active duel.", ephemeral=True
            )"""

    new_return1 = """        if existing:
            return await interaction.followup.send("You already have an active duel.", ephemeral=True)
        existing2 = await db.get_active_duel_for_user(str(op_id))
        if existing2:
            return await interaction.followup.send(
                f"{opponent.display_name} already has an active duel.", ephemeral=True
            )"""

    content = content.replace(old_return1, new_return1)

    old_return2 = """            return await interaction.response.send_message(
                f"{msg} Add problems with `/addproblem` first!", ephemeral=True
            )"""

    new_return2 = """            return await interaction.followup.send(
                f"{msg} Add problems with `/addproblem` first!", ephemeral=True
            )"""

    content = content.replace(old_return2, new_return2)

    old_embed = """        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()"""

    new_embed = """        view.message = await interaction.followup.send(embed=embed, view=view)"""

    content = content.replace(old_embed, new_embed)

    with open("cogs/duel.py", "w", encoding="utf-8") as f:
        f.write(content)

if __name__ == "__main__":
    update_duel()