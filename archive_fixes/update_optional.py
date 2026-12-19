import re

with open('cogs/problems.py', 'r', encoding='utf-8') as f:
    text = f.read()

old_str = "async def request_problem(self, interaction: discord.Interaction, topic: str = None, min_difficulty: app_commands.Range[int, 1, 10] = 5, max_difficulty: app_commands.Range[int, 1, 10] = 10, problem_type: str = None):"
new_str = "async def request_problem(self, interaction: discord.Interaction, topic: str = None, min_difficulty: int = 1, max_difficulty: int = 10, problem_type: str = None):"

text = text.replace(old_str, new_str)
with open('cogs/problems.py', 'w', encoding='utf-8') as f:
    f.write(text)

