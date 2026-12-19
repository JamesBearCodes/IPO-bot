import re

def fix_indent():
    with open("cogs/problems.py", "r", encoding="utf-8") as f:
        content = f.read()

    broken_try = """            try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, prob_text)
            await interaction.channel.send(file=discord.File(fp=buf, filename="problem.png"))
        except Exception:
            await interaction.channel.send(prob_text)"""

    fixed_try = """            try:
                buf = await asyncio.to_thread(render_latex_to_bytesio, prob_text)
                await interaction.channel.send(file=discord.File(fp=buf, filename="problem.png"))
            except Exception:
                await interaction.channel.send(prob_text)"""

    content = content.replace(broken_try, fixed_try)

    broken_try2 = """            try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, prob_text)
            await ctx.send(file=discord.File(fp=buf, filename="problem.png"))
        except Exception:
            await ctx.send(prob_text)"""

    fixed_try2 = """            try:
                buf = await asyncio.to_thread(render_latex_to_bytesio, prob_text)
                await ctx.send(file=discord.File(fp=buf, filename="problem.png"))
            except Exception:
                await ctx.send(prob_text)"""

    content = content.replace(broken_try2, fixed_try2)

    with open("cogs/problems.py", "w", encoding="utf-8") as f:
        f.write(content)

if __name__ == "__main__":
    fix_indent()