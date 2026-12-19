import re

with open('cogs/problems.py', 'r', encoding="utf-8") as f:
    text = f.read()

source_slash = """
    @app_commands.command(name="source", description="Find a problem by source name and problem number")
    @app_commands.describe(source="Source (e.g. Irodov)", source_problem="Problem number (e.g. 1.56)")
    async def slash_source(self, interaction: discord.Interaction, source: str, source_problem: str):
        problem = await db.get_problem_by_source(source, source_problem)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        embed = problem_embed(problem)
        view = ProblemView(problem)
        await interaction.response.send_message(embed=embed, view=view)
        
        prob_text = problem.get('latex_text', '')
        try:
            from latex_renderer import render_latex_to_bytesio
            buf = render_latex_to_bytesio(prob_text)
            file_attachment = discord.File(fp=buf, filename="problem_math.png")
            await interaction.channel.send(file=file_attachment)
        except Exception:
            await interaction.channel.send(prob_text)

    @app_commands.command(name="search", description="Search for a problem by ID")
    @app_commands.describe(problem_id="Numerical ID of the problem")
    async def slash_search(self, interaction: discord.Interaction, problem_id: int):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        embed = problem_embed(problem)
        view = ProblemView(problem)
        await interaction.response.send_message(embed=embed, view=view)
        
        prob_text = problem.get('latex_text', '')
        try:
            from latex_renderer import render_latex_to_bytesio
            buf = render_latex_to_bytesio(prob_text)
            file_attachment = discord.File(fp=buf, filename="problem_math.png")
            await interaction.channel.send(file=file_attachment)
        except Exception:
            await interaction.channel.send(prob_text)
"""

if "def slash_source" not in text:
    text = text.replace("async def setup(bot):", source_slash + "\n\nasync def setup(bot):")
    with open('cogs/problems.py', 'w', encoding="utf-8") as f:
        f.write(text)

