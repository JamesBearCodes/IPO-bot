import re

with open('cogs/problems.py', 'r', encoding="utf-8") as f:
    text = f.read()

def replace_hint(match):
    return """        await interaction.response.send_message(f"💡 Hint {next_hint}:\n~, {hint_text}", ephemeral=False)"""

text = re.sub(r"        try:.*?await interaction\.response\.send_message\(f\"💡 Hint.*?ephemeral=False\)", replace_hint, text, flags=re.DOTALL)

def replace_sol(match):
    return """        await interaction.response.send_message(f"📖 Official Solution:\n~, {sol}", ephemeral=False)"""

text = re.sub(r"        try:.*?await interaction\.response\.send_message\(f\"📖 Official Solution.*?ephemeral=False\)", replace_sol, text, flags=re.DOTALL)

def replace_prob(match):
    return r"""        if prob_text:
            await interaction.channel.send(f"~, {prob_text}")"""

text = re.sub(r"        try:.*?await interaction\.channel\.send\(prob_text\)", replace_prob, text, flags=re.DOTALL)

with open('cogs/problems.py', 'w', encoding="utf-8") as f:
    f.write(text)

