import re

with open('database.py', 'r', encoding='utf-8') as f:
    code = f.read()

# I want to find queries dealing with specific tables and fix `discord_id` -> `user_id`.
# A query looks like "SELECT ... FROM table WHERE discord_id = ?"
# But since they can be multi-line... let's just do a regex replace.

def replacer(match):
    table = match.group(1)
    rest = match.group(2)
    # inside rest, replace discord_id with user_id
    rest = rest.replace("discord_id", "user_id")
    return f"FROM {table}{rest}"

tables_with_user_id = ["focus_sessions", "daily_study", "problem_attempts", "problem_hint_views"]

for table in tables_with_user_id:
    # Match "FROM table " followed by anything up to a quote
    pattern = r"FROM\s+(" + table + r")\s([^\"\']*)"
    code = re.sub(pattern, replacer, code, flags=re.IGNORECASE | re.DOTALL)

with open('database.py', 'w', encoding='utf-8') as f:
    f.write(code)

