import re

with open('cogs/problems.py', 'r', encoding='utf-8') as f:
    text = f.read()

text = text.replace("subject=topic.lower()", "subject=topic.lower() if topic else None")

with open('cogs/problems.py', 'w', encoding='utf-8') as f:
    f.write(text)

