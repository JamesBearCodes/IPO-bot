import re

with open('database.py', 'r', encoding='utf-8') as f:
    text = f.read()

# Remove everything after the first `async def get_user_problem_solved_count`
idx = text.find('async def get_user_problem_solved_count(discord_id: str) -> int:')
if idx == -1:
    idx = text.find('async def get_user_problem_solved_count')

if idx != -1:
    text = text[:idx]

append = """
async def get_user_problem_solved_count(user_id: str) -> int:
    import aiosqlite
    from config import DB_PATH
    async with _lock:
        async with aiosqlite.connect(DB_PATH) as con:
            cursor = await con.execute(
                "SELECT COUNT(DISTINCT problem_id) FROM problem_attempts WHERE user_id = ? AND is_correct = 1",
                (str(user_id),)
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

async def get_user_hint_taken_count(user_id: str) -> int:
    import aiosqlite
    from config import DB_PATH
    async with _lock:
        async with aiosqlite.connect(DB_PATH) as con:
            cursor = await con.execute(
                "SELECT COUNT(*) FROM problem_hint_views WHERE user_id = ?",
                (str(user_id),)
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

async def update_problem_image(problem_id: int, image_url: str) -> bool:
    import aiosqlite
    from config import DB_PATH
    async with _lock:
        async with aiosqlite.connect(DB_PATH) as con:
            cursor = await con.execute("UPDATE problems SET image_url = ?, optical_image_enabled = 1 WHERE id = ?", (image_url, problem_id))
            await con.commit()
            return cursor.rowcount > 0

async def get_problem_by_source(source: str, source_problem: str) -> dict | None:
    import aiosqlite
    from config import DB_PATH
    async with _lock:
        async with aiosqlite.connect(DB_PATH) as con:
            con.row_factory = aiosqlite.Row
            cursor = await con.execute(
                "SELECT * FROM problems WHERE source = ? AND source_problem = ?", (source, source_problem)
            )
            row = await cursor.fetchone()
            return dict(row) if row else None
"""
with open('database.py', 'w', encoding='utf-8') as f:
    f.write(text + append)
