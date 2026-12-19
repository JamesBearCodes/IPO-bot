import re

with open('cogs/problems.py', 'r', encoding='utf-8') as f:
    code = f.read()

# Make limits optional in request_problem
code = re.sub(
    r'async def request_problem\(self, interaction: discord.Interaction, topic: str, min_difficulty: app_commands\.Range\[int, 1, 10\], max_difficulty: app_commands\.Range\[int, 1, 10\], problem_type: str = None\):',
    r'async def request_problem(self, interaction: discord.Interaction, topic: str, min_difficulty: int = 1, max_difficulty: int = 10, problem_type: str = None):',
    code
)

# Add prefix commands down at the bottom of ProblemCog
append_code = """
    @app_commands.command(name="addimage", description="Add an image to a problem")
    @app_commands.describe(problem_id="ID of the problem", image="The image file (PNG/JPG)")
    async def addimage(self, interaction: discord.Interaction, problem_id: int, image: discord.Attachment):
        if not image.content_type or not image.content_type.startswith('image/'):
            return await interaction.response.send_message("❌ Please upload a valid image file.", ephemeral=True)
            
        success = await db.update_problem_image(problem_id, image.url)
        if success:
            await interaction.response.send_message(f"✅ Image added successfully to Problem #{problem_id}.", ephemeral=False)
        else:
            await interaction.response.send_message(f"❌ Problem #{problem_id} not found.", ephemeral=True)

    @commands.command(name="problem")
    async def cmd_problem(self, ctx, lower_limit: int, upper_limit: int, topic: str):
        # We need to pick a problem the user hasn't seen recently if possible.
        rows, total = await db.list_problem_v2(subject=topic.lower(), user_id=str(ctx.author.id), solved=False, limit=100)
        valid = [r for r in rows if lower_limit <= int(r['difficulty']) <= upper_limit]
        if not valid:
            return await ctx.send("No unsolved problems found matching your criteria.")
        
        import random
        problem = random.choice(valid)
        embed = problem_embed(problem)
        view = ProblemView(problem)
        await ctx.send(embed=embed, view=view)
        
        prob_text = problem.get('latex_text', '')
        try:
            from latex_renderer import render_latex_to_bytesio
            buf = render_latex_to_bytesio(prob_text)
            file_attachment = discord.File(fp=buf, filename="problem_math.png")
            await ctx.send(file=file_attachment)
        except Exception:
            await ctx.send(prob_text)

    @commands.command(name="source")
    async def cmd_source(self, ctx, source: str, source_problem: str):
        problem = await db.get_problem_by_source(source, source_problem)
        if not problem:
            return await ctx.send("Problem not found.")
        embed = problem_embed(problem)
        view = ProblemView(problem)
        await ctx.send(embed=embed, view=view)
        
        prob_text = problem.get('latex_text', '')
        try:
            from latex_renderer import render_latex_to_bytesio
            buf = render_latex_to_bytesio(prob_text)
            file_attachment = discord.File(fp=buf, filename="problem_math.png")
            await ctx.send(file=file_attachment)
        except Exception:
            await ctx.send(prob_text)

    @commands.command(name="search")
    async def cmd_search(self, ctx, problem_id: int):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")
        embed = problem_embed(problem)
        view = ProblemView(problem)
        await ctx.send(embed=embed, view=view)
        
        prob_text = problem.get('latex_text', '')
        try:
            from latex_renderer import render_latex_to_bytesio
            buf = render_latex_to_bytesio(prob_text)
            file_attachment = discord.File(fp=buf, filename="problem_math.png")
            await ctx.send(file=file_attachment)
        except Exception:
            await ctx.send(prob_text)

"""

# Insert right before 'async def setup(bot):'
lines = code.split('\n')
for i, line in enumerate(lines):
    if 'async def setup(bot):' in line:
        lines.insert(i-1, append_code)
        break

with open('cogs/problems.py', 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines))
