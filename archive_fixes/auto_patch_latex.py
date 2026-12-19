import re

def rewrite_cogs():
    with open("cogs/problems.py", "r", encoding="utf-8") as f:
        content = f.read()

    # Add missing import
    if "from latex_renderer import" not in content:
        content = content.replace("from utils import", "from latex_renderer import render_latex_to_bytesio\nfrom utils import")

    # Replace Hint
    old_hint = """        # TEXit render hint
        hint_text = hints[next_hint - 1]
        await interaction.response.send_message(f"💡 Hint {next_hint}:\\n~, {hint_text}", ephemeral=False)"""
    new_hint = """        await interaction.response.defer(ephemeral=False)
        hint_text = hints[next_hint - 1]
        try:
            import asyncio
            buf = await asyncio.to_thread(render_latex_to_bytesio, hint_text)
            await interaction.followup.send(f"💡 Hint {next_hint}:", file=discord.File(fp=buf, filename="hint.png"))
        except Exception:
            await interaction.followup.send(f"💡 Hint {next_hint}:\\n{hint_text}")"""
    content = content.replace(old_hint, new_hint)

    # Replace Solution
    old_sol = """        await interaction.response.send_message(f"📖 Official Solution:\\n~, {sol}", ephemeral=False)"""
    new_sol = """        await interaction.response.defer(ephemeral=False)
        try:
            import asyncio
            buf = await asyncio.to_thread(render_latex_to_bytesio, sol)
            await interaction.followup.send(f"📖 Official Solution:", file=discord.File(fp=buf, filename="solution.png"))
        except Exception:
            await interaction.followup.send(f"📖 Official Solution:\\n{sol}")"""
    content = content.replace(old_sol, new_sol)

    # Replace slash commands interactions
    slash_blocks = re.findall(r"await interaction\.channel\.send\(f\"~, \{prob_text\}\"\)\n\s+await asyncio\.sleep\(1\)", content)
    slash_replacement = """try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, prob_text)
            await interaction.channel.send(file=discord.File(fp=buf, filename="problem.png"))
        except Exception:
            await interaction.channel.send(prob_text)"""
    content = re.sub(r"await interaction\.channel\.send\(f\"~, \{prob_text\}\"\)\n\s+await asyncio\.sleep\(1\)", slash_replacement, content)
    content = re.sub(r"await interaction\.channel\.send\(f\"~, {prob_text}\"\)\n\s+await asyncio\.sleep\(1\)", slash_replacement, content)

    slash_cmd_replacement = """try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, prob_text)
            await ctx.send(file=discord.File(fp=buf, filename="problem.png"))
        except Exception:
            await ctx.send(prob_text)"""
    content = re.sub(r"await ctx\.send\(f\"~, \{prob_text\}\"\)\n\s+await asyncio\.sleep\(1\)", slash_cmd_replacement, content)
    content = re.sub(r"await ctx\.send\(f\"~, {prob_text}\"\)\n\s+await asyncio\.sleep\(1\)", slash_cmd_replacement, content)

    # Ensure we didn't miss sleep wait comments
    content = re.sub(r"await interaction\.channel\.send\(f\"~, {prob_text}\"\)\n\s+await asyncio\.sleep\(1\) # wait for render", slash_replacement, content)

    with open("cogs/problems.py", "w", encoding="utf-8") as f:
        f.write(content)

if __name__ == "__main__":
    rewrite_cogs()