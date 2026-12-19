import re

with open("cogs/problems.py", "r", encoding="utf-8") as f:
    text = f.read()

# Add import if missing
if "from latex_renderer import render_latex_to_bytesio" not in text:
    text = text.replace("import discord", "import discord\nfrom latex_renderer import render_latex_to_bytesio")
if "import io" not in text:
    text = text.replace("import discord", "import discord\nimport io\nimport asyncio")

# we need to replace the await send(f"~, {prob_text}") with asyncio.to_thread wrapped rendering

def replace_command(old_pattern, text):
    pass
    
