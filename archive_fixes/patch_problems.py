import re

def update_problems_file():
    with open("cogs/problems.py", "r", encoding="utf-8") as f:
        content = f.read()

    # Fix request_problem (slash command)
    old_request = """        import random
        problem = random.choice(valid)
        embed = problem_embed(problem)
        view = ProblemView(problem)
        await interaction.response.send_message(embed=embed, view=view)

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await interaction.channel.send(f"~, {prob_text}")"""

    new_request = """        import random
        import asyncio
        problem = random.choice(valid)
        embed = problem_embed(problem)
        view = ProblemView(problem)

        await interaction.response.defer()

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await interaction.channel.send(f"~, {prob_text}")
            await asyncio.sleep(1) # wait for render

        await interaction.followup.send(embed=embed, view=view)"""

    content = content.replace(old_request, new_request)

    # Fix cmd_problem (prefix)
    old_cmd = """        import random
        problem = random.choice(valid)
        embed = problem_embed(problem)
        view = ProblemView(problem)
        await ctx.send(embed=embed, view=view)

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await ctx.send(f"~, {prob_text}")"""

    new_cmd = """        import random
        import asyncio
        problem = random.choice(valid)
        embed = problem_embed(problem)
        view = ProblemView(problem)

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await ctx.send(f"~, {prob_text}")
            await asyncio.sleep(1)

        await ctx.send(embed=embed, view=view)"""

    content = content.replace(old_cmd, new_cmd)

    # Fix cmd_source
    old_src = """        embed = problem_embed(problem)
        view = ProblemView(problem)
        await ctx.send(embed=embed, view=view)

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await ctx.send(f"~, {prob_text}")"""

    new_src = """        import asyncio
        embed = problem_embed(problem)
        view = ProblemView(problem)

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await ctx.send(f"~, {prob_text}")
            await asyncio.sleep(1)

        await ctx.send(embed=embed, view=view)"""

    content = content.replace(old_src, new_src)

    # Fix cmd_search
    old_search = """        embed = problem_embed(problem)
        view = ProblemView(problem)
        await ctx.send(embed=embed, view=view)

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await ctx.send(f"~, {prob_text}")"""

    content = content.replace(old_search, new_src) # same replacement

    # Fix slash_source
    old_slash_src = """        embed = problem_embed(problem)
        view = ProblemView(problem)
        await interaction.response.send_message(embed=embed, view=view)

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await interaction.channel.send(f"~, {prob_text}")"""

    new_slash_src = """        import asyncio
        embed = problem_embed(problem)
        view = ProblemView(problem)

        await interaction.response.defer()

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await interaction.channel.send(f"~, {prob_text}")
            await asyncio.sleep(1)

        await interaction.followup.send(embed=embed, view=view)"""

    content = content.replace(old_slash_src, new_slash_src)

    # Fix slash_search
    old_slash_search = """        embed = problem_embed(problem)
        view = ProblemView(problem)
        await interaction.response.send_message(embed=embed, view=view)

        prob_text = problem.get('latex_text', '')
        if prob_text:
            await interaction.channel.send(f"~, {prob_text}")"""

    content = content.replace(old_slash_search, new_slash_src) # same replacement

    with open("cogs/problems.py", "w", encoding="utf-8") as f:
        f.write(content)

if __name__ == "__main__":
    update_problems_file()