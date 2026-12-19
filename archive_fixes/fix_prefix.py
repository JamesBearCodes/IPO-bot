import re

with open('cogs/problems.py', 'r', encoding='utf-8') as f:
    text = f.read()

# Fix the!problem prefix command to make args optional with the 5..10 and None defaults.
old_str = "async def cmd_problem(self, ctx, lower_limit: int, upper_limit: int, topic: str):"
new_str = "async def cmd_problem(self, ctx, lower_limit: int = 5, upper_limit: int = 10, topic: str = None):"

text = text.replace(old_str, new_str)
with open('cogs/problems.py', 'w', encoding='utf-8') as f:
    f.write(text)

