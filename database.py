"""
Database schema and async query helpers for the NSEP Prep Bot.
Uses aiosqlite with optimized connection PRAGMAs (WAL mode, bounded cache, mmap, foreign keys)
to minimize RAM and disk footprint while maximizing query throughput.
"""
import sys
from contextlib import asynccontextmanager
from pathlib import Path

# Ensure project root is always in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import aiosqlite
import asyncio
import json
import random
import statistics
from datetime import datetime, timezone
from typing import Any

from config import DB_PATH, BACKUPS_DIR, PROBLEMS_JSON_PATH, PROBLEMS_SQL_PATH


class _LoopAwareLock:
    """Thread and event-loop safe lock proxy to prevent 'bound to a different event loop' errors."""
    def __init__(self):
        self._locks = {}

    def _get_lock(self):
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop not in self._locks:
            self._locks[loop] = asyncio.Lock()
        return self._locks[loop]

    async def __aenter__(self):
        return await self._get_lock().__aenter__()

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return await self._get_lock().__aexit__(exc_type, exc_val, exc_tb)


_lock = _LoopAwareLock()
_expired_duels_for_cleanup: dict[int, dict] = {}


@asynccontextmanager
async def _connect():
    """
    Context manager yielding an aiosqlite connection with optimal PRAGMAs:
    - Foreign keys enforced
    - Bounded memory cache (-2000 KiB = ~2MB max page cache)
    - Memory-mapped I/O (64MB) for fast zero-copy reads
    - Temporary tables kept in memory (no disk churn)
    - Synchronous = NORMAL (safe in WAL mode, cuts fsync overhead)
    """
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await db.execute("PRAGMA synchronous = NORMAL")
        await db.execute("PRAGMA cache_size = -2000")
        await db.execute("PRAGMA temp_store = MEMORY")
        await db.execute("PRAGMA mmap_size = 67108864")
        yield db


# ── Schema ────────────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    discord_id       TEXT PRIMARY KEY,
    elo_rating       INTEGER NOT NULL DEFAULT 1000,
    matches_played   INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS problems (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    latex_text    TEXT NOT NULL,
    answer_latex  TEXT NOT NULL,
    subject       TEXT NOT NULL DEFAULT 'general',
    difficulty    TEXT NOT NULL DEFAULT 'medium',
    use_count     INTEGER NOT NULL DEFAULT 0,
    solve_count   INTEGER NOT NULL DEFAULT 0,
    created_by    TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    source        TEXT,
    source_problem TEXT,
    category      TEXT NOT NULL DEFAULT 'theory',
    is_multipart  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS duels (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id        TEXT NOT NULL,
    voice_channel_id  TEXT,
    arena_channel_id  TEXT,
    challenger_id     TEXT NOT NULL,
    opponent_id       TEXT NOT NULL,
    subject_filter    TEXT,
    difficulty_filter TEXT,
    status            TEXT NOT NULL DEFAULT 'pending',
    winner_id         TEXT,
    problem_id        INTEGER,
    best_of           INTEGER NOT NULL DEFAULT 1,
    challenger_score  INTEGER NOT NULL DEFAULT 0,
    opponent_score    INTEGER NOT NULL DEFAULT 0,
    current_round     INTEGER NOT NULL DEFAULT 1,
    used_problem_ids  TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    ended_at          TEXT,
    FOREIGN KEY (problem_id) REFERENCES problems(id)
);

CREATE TABLE IF NOT EXISTS duel_attempts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    duel_id          INTEGER NOT NULL,
    user_id          TEXT NOT NULL,
    round_number     INTEGER NOT NULL DEFAULT 1,
    attempt_number   INTEGER NOT NULL,
    submitted_answer TEXT NOT NULL,
    is_correct       INTEGER NOT NULL DEFAULT 0,
    submitted_at     TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (duel_id) REFERENCES duels(id)
);

CREATE TABLE IF NOT EXISTS duel_queue (
    user_id         TEXT PRIMARY KEY,
    channel_id      TEXT NOT NULL,
    guild_id        TEXT NOT NULL,
    subject_filter  TEXT,
    min_difficulty  INTEGER NOT NULL DEFAULT 1,
    max_difficulty  INTEGER NOT NULL DEFAULT 10,
    best_of         INTEGER NOT NULL DEFAULT 1,
    elo_snapshot    INTEGER NOT NULL DEFAULT 1000,
    joined_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS duel_tickets (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    duel_id         INTEGER NOT NULL,
    challenger_id   TEXT NOT NULL,
    opponent_id     TEXT NOT NULL,
    disputed_by     TEXT NOT NULL,
    problem_id      INTEGER NOT NULL,
    winner_solution TEXT,
    reason          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open',
    resolved_by     TEXT,
    resolution_note TEXT,
    resolved_at     TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (duel_id) REFERENCES duels(id),
    FOREIGN KEY (problem_id) REFERENCES problems(id)
);

CREATE TABLE IF NOT EXISTS problem_options (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id INTEGER NOT NULL,
    option_key TEXT NOT NULL CHECK(option_key IN ('A', 'B', 'C', 'D', 'E')),
    option_text TEXT NOT NULL,
    UNIQUE(problem_id, option_key),
    FOREIGN KEY(problem_id) REFERENCES problems(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS problem_hints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id INTEGER NOT NULL,
    hint_number INTEGER NOT NULL CHECK(hint_number BETWEEN 1 AND 3),
    hint_text TEXT NOT NULL,
    UNIQUE(problem_id, hint_number),
    FOREIGN KEY(problem_id) REFERENCES problems(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS problem_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    problem_id INTEGER NOT NULL,
    submitted_answer TEXT NOT NULL,
    is_correct INTEGER NOT NULL DEFAULT 0,
    time_taken_seconds INTEGER NOT NULL DEFAULT 0,
    hints_used INTEGER NOT NULL DEFAULT 0,
    attempted_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(problem_id) REFERENCES problems(id)
);

CREATE TABLE IF NOT EXISTS problem_hint_views (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    problem_id INTEGER NOT NULL,
    hint_number INTEGER NOT NULL CHECK(hint_number BETWEEN 1 AND 3),
    viewed_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, problem_id, hint_number),
    FOREIGN KEY(problem_id) REFERENCES problems(id)
);

CREATE TABLE IF NOT EXISTS problem_solution_views (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    problem_id INTEGER NOT NULL,
    viewed_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, problem_id),
    FOREIGN KEY(problem_id) REFERENCES problems(id)
);

CREATE TABLE IF NOT EXISTS problem_reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id  INTEGER NOT NULL,
    reporter_id TEXT NOT NULL,
    reason      TEXT NOT NULL,
    resolved    INTEGER NOT NULL DEFAULT 0,
    resolved_by TEXT,
    resolution  TEXT,
    resolved_at TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(problem_id) REFERENCES problems(id)
);

CREATE TABLE IF NOT EXISTS approved_sources (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    added_by TEXT NOT NULL,
    added_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS problem_ratings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    problem_id INTEGER NOT NULL,
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 10),
    rated_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, problem_id),
    FOREIGN KEY(problem_id) REFERENCES problems(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS curated_problems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id INTEGER NOT NULL,
    curate_type TEXT NOT NULL CHECK(curate_type IN ('daily', 'weekly', 'monthly')),
    sequence_id INTEGER NOT NULL,
    curated_by TEXT NOT NULL,
    curated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(curate_type, sequence_id),
    FOREIGN KEY(problem_id) REFERENCES problems(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS problem_bookmarks (
    user_id    TEXT NOT NULL,
    problem_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, problem_id),
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS pending_problems (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    custom_problem_id   INTEGER,
    latex_text          TEXT NOT NULL,
    answer_latex        TEXT NOT NULL DEFAULT '',
    official_solution   TEXT NOT NULL DEFAULT '',
    subject             TEXT NOT NULL,
    difficulty          INTEGER NOT NULL CHECK(difficulty BETWEEN 1 AND 10),
    problem_type        TEXT NOT NULL DEFAULT 'subjective',
    options_json        TEXT,
    correct_option      TEXT,
    numeric_answer      REAL,
    numeric_tolerance   REAL,
    numeric_unit        TEXT,
    hints_json          TEXT,
    optical_image_enabled INTEGER NOT NULL DEFAULT 0,
    image_url           TEXT,
    solution_image_url  TEXT,
    source              TEXT,
    source_problem      TEXT,
    sources_json        TEXT,
    created_by          TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'pending',
    reviewed_by         TEXT,
    review_reason       TEXT,
    verified_problem_id INTEGER,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    reviewed_at         TEXT,
    category            TEXT NOT NULL DEFAULT 'theory',
    parts_json          TEXT
);

-- Performance and covering indexes
CREATE INDEX IF NOT EXISTS idx_problems_browse ON problems(subject, difficulty, id);
CREATE INDEX IF NOT EXISTS idx_problems_diff_int ON problems(CAST(difficulty AS INTEGER), subject, id);
CREATE INDEX IF NOT EXISTS idx_problems_source ON problems(source, source_problem);
CREATE INDEX IF NOT EXISTS idx_users_elo ON users(elo_rating DESC);
CREATE INDEX IF NOT EXISTS idx_problem_attempts_user ON problem_attempts(user_id, attempted_at DESC);
CREATE INDEX IF NOT EXISTS idx_problem_attempts_problem ON problem_attempts(problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_attempts_user_solved ON problem_attempts(user_id, is_correct, problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_hint_views_problem ON problem_hint_views(problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_hint_views_user ON problem_hint_views(user_id);
CREATE INDEX IF NOT EXISTS idx_problem_ratings_problem ON problem_ratings(problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_bookmarks_user ON problem_bookmarks(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_curated_problems_problem ON curated_problems(problem_id);
CREATE INDEX IF NOT EXISTS idx_duels_status ON duels(status);
CREATE INDEX IF NOT EXISTS idx_duels_challenger ON duels(challenger_id, status);
CREATE INDEX IF NOT EXISTS idx_duels_opponent ON duels(opponent_id, status);
CREATE INDEX IF NOT EXISTS idx_duels_channel ON duels(channel_id, status);
CREATE INDEX IF NOT EXISTS idx_duels_voice ON duels(voice_channel_id, status);
CREATE INDEX IF NOT EXISTS idx_duel_attempts_lookup ON duel_attempts(duel_id, user_id, is_correct);
CREATE INDEX IF NOT EXISTS idx_duel_queue_guild ON duel_queue(guild_id, joined_at);
CREATE INDEX IF NOT EXISTS idx_duel_tickets_status ON duel_tickets(status);
CREATE INDEX IF NOT EXISTS idx_duel_tickets_duel ON duel_tickets(duel_id, status);
CREATE INDEX IF NOT EXISTS idx_problem_reports_resolved ON problem_reports(resolved);
CREATE INDEX IF NOT EXISTS idx_problem_options_problem ON problem_options(problem_id);
CREATE INDEX IF NOT EXISTS idx_problem_hints_problem ON problem_hints(problem_id);
CREATE INDEX IF NOT EXISTS idx_pending_problems_status ON pending_problems(status, id);

CREATE TABLE IF NOT EXISTS problem_marks (
    user_id    TEXT NOT NULL,
    problem_id INTEGER NOT NULL,
    status     TEXT NOT NULL CHECK(status IN ('solved', 'todo', 'skipped')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, problem_id),
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_problem_marks_user ON problem_marks(user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS problem_sources (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id     INTEGER NOT NULL,
    source         TEXT NOT NULL,
    source_problem TEXT,
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_problem_sources_unique
    ON problem_sources(problem_id, LOWER(source), LOWER(COALESCE(source_problem, '')));
CREATE INDEX IF NOT EXISTS idx_problem_sources_lookup
    ON problem_sources(LOWER(source), LOWER(COALESCE(source_problem, '')));

CREATE TABLE IF NOT EXISTS problem_parts (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id         INTEGER NOT NULL,
    part_order         INTEGER NOT NULL,
    part_label         TEXT NOT NULL,
    statement          TEXT NOT NULL,
    problem_type       TEXT NOT NULL DEFAULT 'subjective',
    final_answer       TEXT NOT NULL DEFAULT '',
    options_json       TEXT,
    correct_option     TEXT,
    numeric_answer     REAL,
    numeric_tolerance  REAL,
    numeric_unit       TEXT,
    official_solution  TEXT NOT NULL DEFAULT '',
    hints_json         TEXT,
    image_url          TEXT,
    solution_image_url TEXT,
    points             REAL,
    UNIQUE(problem_id, part_order),
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_problem_parts_problem ON problem_parts(problem_id, part_order);

CREATE TABLE IF NOT EXISTS problem_part_attempts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          TEXT NOT NULL,
    problem_id       INTEGER NOT NULL,
    part_id          INTEGER NOT NULL,
    submitted_answer TEXT NOT NULL,
    is_correct       INTEGER NOT NULL DEFAULT 0,
    hints_used       INTEGER NOT NULL DEFAULT 0,
    attempted_at     TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE,
    FOREIGN KEY (part_id) REFERENCES problem_parts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_part_attempts_user_prob
    ON problem_part_attempts(user_id, problem_id, part_id, is_correct);

CREATE TABLE IF NOT EXISTS problem_part_hint_views (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL,
    problem_id  INTEGER NOT NULL,
    part_id     INTEGER NOT NULL,
    hint_number INTEGER NOT NULL CHECK(hint_number BETWEEN 1 AND 3),
    viewed_at   TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, part_id, hint_number),
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE,
    FOREIGN KEY (part_id) REFERENCES problem_parts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS problem_part_solution_views (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    TEXT NOT NULL,
    problem_id INTEGER NOT NULL,
    part_id    INTEGER NOT NULL,
    viewed_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, part_id),
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE,
    FOREIGN KEY (part_id) REFERENCES problem_parts(id) ON DELETE CASCADE
);
"""


# ── Connection & Initialization ──────────────────────────────────────────────

async def init_db():
    """Create all tables, set persistent storage PRAGMAs, and run safe migrations."""
    async with _lock:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("PRAGMA journal_mode = WAL")
            await db.execute("PRAGMA auto_vacuum = INCREMENTAL")
            await db.executescript(SCHEMA)
            await db.commit()

            cur = await db.execute("PRAGMA table_info(problems)")
            problem_cols = {row[1] for row in await cur.fetchall()}
            additions = {
                "problem_type": "TEXT NOT NULL DEFAULT 'subjective'",
                "official_solution": "TEXT NOT NULL DEFAULT ''",
                "correct_option": "TEXT",
                "numeric_answer": "REAL",
                "numeric_tolerance": "REAL",
                "numeric_unit": "TEXT",
                "optical_image_enabled": "INTEGER NOT NULL DEFAULT 0",
                "image_url": "TEXT",
                "solution_image_url": "TEXT",
                "source": "TEXT",
                "source_problem": "TEXT",
                "category": "TEXT NOT NULL DEFAULT 'theory'",
                "is_multipart": "INTEGER NOT NULL DEFAULT 0",
            }
            for column, definition in additions.items():
                if column not in problem_cols:
                    await db.execute(f"ALTER TABLE problems ADD COLUMN {column} {definition}")

            cur = await db.execute("PRAGMA table_info(duels)")
            duel_cols = {row[1] for row in await cur.fetchall()}
            duel_additions = {
                "started_at": "TEXT",
                "winner_solution": "TEXT",
                "solution_submitted_at": "TEXT",
                "solution_status": "TEXT DEFAULT 'none'",
                "arena_channel_id": "TEXT",
                "best_of": "INTEGER NOT NULL DEFAULT 1",
                "challenger_score": "INTEGER NOT NULL DEFAULT 0",
                "opponent_score": "INTEGER NOT NULL DEFAULT 0",
                "current_round": "INTEGER NOT NULL DEFAULT 1",
                "used_problem_ids": "TEXT NOT NULL DEFAULT ''",
            }
            for column, definition in duel_additions.items():
                if column not in duel_cols:
                    await db.execute(f"ALTER TABLE duels ADD COLUMN {column} {definition}")

            cur = await db.execute("PRAGMA table_info(duel_attempts)")
            attempt_cols = {row[1] for row in await cur.fetchall()}
            if "round_number" not in attempt_cols:
                await db.execute("ALTER TABLE duel_attempts ADD COLUMN round_number INTEGER NOT NULL DEFAULT 1")
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_duel_attempts_round ON duel_attempts(duel_id, user_id, round_number, is_correct)"
            )

            cur_pend = await db.execute("PRAGMA table_info(pending_problems)")
            pend_cols = {row[1] for row in await cur_pend.fetchall()}
            if "sources_json" not in pend_cols:
                await db.execute("ALTER TABLE pending_problems ADD COLUMN sources_json TEXT")
            if "category" not in pend_cols:
                await db.execute("ALTER TABLE pending_problems ADD COLUMN category TEXT NOT NULL DEFAULT 'theory'")
            if "parts_json" not in pend_cols:
                await db.execute("ALTER TABLE pending_problems ADD COLUMN parts_json TEXT")

            # Migrate problem_options CHECK constraint to allow 'E' (5-option MCQs like F=ma)
            po_sql_row = await (await db.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='problem_options'"
            )).fetchone()
            if po_sql_row and po_sql_row[0] and "'E'" not in po_sql_row[0]:
                await db.execute("PRAGMA foreign_keys = OFF")
                await db.execute("""
                    CREATE TABLE problem_options_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        problem_id INTEGER NOT NULL,
                        option_key TEXT NOT NULL CHECK(option_key IN ('A', 'B', 'C', 'D', 'E')),
                        option_text TEXT NOT NULL,
                        UNIQUE(problem_id, option_key),
                        FOREIGN KEY(problem_id) REFERENCES problems(id) ON DELETE CASCADE
                    )
                """)
                await db.execute(
                    "INSERT INTO problem_options_new (id, problem_id, option_key, option_text) "
                    "SELECT id, problem_id, option_key, option_text FROM problem_options"
                )
                await db.execute("DROP TABLE problem_options")
                await db.execute("ALTER TABLE problem_options_new RENAME TO problem_options")
                await db.execute("CREATE INDEX IF NOT EXISTS idx_problem_options_problem ON problem_options(problem_id)")
                await db.execute("PRAGMA foreign_keys = ON")

            # Backfill normalized problem_sources table for any existing problems
            await db.execute(
                "INSERT OR IGNORE INTO problem_sources (problem_id, source, source_problem) "
                "SELECT id, COALESCE(NULLIF(TRIM(source), ''), 'Original'), NULLIF(TRIM(source_problem), '') "
                "FROM problems p "
                "WHERE NOT EXISTS (SELECT 1 FROM problem_sources ps WHERE ps.problem_id = p.id)"
            )

            # Drop deprecated cloud image upload queue table if present
            await db.execute("DROP TABLE IF EXISTS image_upload_queue")

            await db.execute("UPDATE problems SET difficulty = '3' WHERE lower(difficulty) = 'easy'")
            await db.execute("UPDATE problems SET difficulty = '6' WHERE lower(difficulty) = 'medium'")
            await db.execute("UPDATE problems SET difficulty = '9' WHERE lower(difficulty) = 'hard'")
            await db.execute("UPDATE duels SET status = 'pending' WHERE status = 'countdown'")

            cur_s = await db.execute("SELECT count(*) FROM approved_sources")
            s_count = (await cur_s.fetchone())[0]
            if s_count == 0:
                defaults = [
                    "Irodov", "Krotov", "NSEP", "INPhO", "IPhO", "APhO", "EuPhO",
                    "F=ma", "USAPhO", "CPhO", "NBPhO", "USA TST", "GPhO", "WoPhO", "ISPhO",
                    "BPhO", "IZhO", "RMPh", "PanPhO", "AuPhO", "OPhO", "BAUPC", "Physics Cup", "UPhO", "Fyziklani",
                    "Pathfinder", "HC Verma", "Original",
                ]
                await db.executemany(
                    "INSERT OR IGNORE INTO approved_sources (name, added_by) VALUES (?, 'system')",
                    [(s,) for s in defaults]
                )
            else:
                for s_def in (
                    "Original", "IPhO", "APhO", "EuPhO", "F=ma", "USAPhO", "CPhO",
                    "NBPhO", "USA TST", "GPhO", "WoPhO", "ISPhO",
                    "BPhO", "IZhO", "RMPh", "PanPhO", "AuPhO", "OPhO", "BAUPC", "Physics Cup", "UPhO", "Fyziklani",
                ):
                    await db.execute("INSERT OR IGNORE INTO approved_sources (name, added_by) VALUES (?, 'system')", (s_def,))

            await db.execute("DROP TABLE IF EXISTS xp_log")
            await db.execute("DROP INDEX IF EXISTS idx_users_xp")
            p_count = (await (await db.execute("SELECT count(*) FROM problems")).fetchone())[0]
            await db.commit()

    if p_count == 0 and PROBLEMS_JSON_PATH.exists():
        await import_problems_from_json()
    elif not PROBLEMS_JSON_PATH.exists() or not PROBLEMS_SQL_PATH.exists():
        await sync_problems_to_files()


async def get_conn() -> aiosqlite.Connection:
    """Get a fresh connection with PRAGMAs configured."""
    db = await aiosqlite.connect(DB_PATH)
    await db.execute("PRAGMA foreign_keys = ON")
    await db.execute("PRAGMA synchronous = NORMAL")
    await db.execute("PRAGMA cache_size = -2000")
    await db.execute("PRAGMA temp_store = MEMORY")
    await db.execute("PRAGMA mmap_size = 67108864")
    return db


async def vacuum_db() -> None:
    """Reclaim unused disk space and optimize B-tree indexes (keeps problem IDs permanent)."""
    async with _lock:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("PRAGMA incremental_vacuum")
            await db.execute("PRAGMA optimize")


# ── User helpers ─────────────────────────────────────────────────────────────

async def get_or_create_user(discord_id: str, username: str = "") -> dict[str, Any]:
    uid = str(discord_id)
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await db.execute("SELECT * FROM users WHERE discord_id = ?", (uid,))
            user = await row.fetchone()
            if not user:
                await db.execute("INSERT OR IGNORE INTO users (discord_id) VALUES (?)", (uid,))
                await db.commit()
                row = await db.execute("SELECT * FROM users WHERE discord_id = ?", (uid,))
                user = await row.fetchone()
            return dict(user)


async def ensure_users_exist(user_ids: list[str]) -> None:
    if not user_ids:
        return
    async with _lock:
        async with _connect() as db:
            await db.executemany(
                "INSERT OR IGNORE INTO users (discord_id) VALUES (?)",
                [(str(uid),) for uid in user_ids]
            )
            await db.commit()


async def get_user(discord_id: str) -> dict[str, Any] | None:
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await db.execute("SELECT * FROM users WHERE discord_id = ?", (str(discord_id),))
            user = await row.fetchone()
            return dict(user) if user else None


async def update_elo(discord_id: str, new_elo: int, won: bool = True) -> None:
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "UPDATE users SET elo_rating = ?, matches_played = matches_played + 1, "
                "updated_at = datetime('now') WHERE discord_id = ?",
                (new_elo, str(discord_id)),
            )
            await db.commit()


# ── Problem helpers ──────────────────────────────────────────────────────────

def _normalize_sources_list(
    sources: list[Any] | None = None,
    source: str | None = None,
    source_problem: str | None = None,
) -> list[tuple[str, str | None]]:
    """Normalize and deduplicate one or more (source, source_problem) pairs."""
    from utils import parse_sources_input

    raw_pairs: list[tuple[str, str | None]] = []
    if sources:
        for entry in sources:
            if isinstance(entry, dict):
                s_name = (entry.get("source") or "").strip()
                s_num = (entry.get("source_problem") or "").strip() or None
            elif isinstance(entry, (tuple, list)):
                s_name = (entry[0] or "").strip() if len(entry) > 0 and entry[0] else ""
                s_num = (entry[1] or "").strip() if len(entry) > 1 and entry[1] else None
            else:
                raw_pairs.extend(parse_sources_input(str(entry)))
                continue
            if s_name:
                raw_pairs.append((s_name, s_num))
    else:
        raw_pairs = parse_sources_input(source, source_problem)

    deduped: list[tuple[str, str | None]] = []
    seen: set[tuple[str, str]] = set()
    for name, num in raw_pairs:
        c_name = (name or "").strip() or "Original"
        c_num = num.strip() if num and num.strip() else None
        key = (c_name.lower(), (c_num or "").lower())
        if key not in seen:
            seen.add(key)
            deduped.append((c_name, c_num))
    return deduped or [("Original", None)]


async def _attach_sources_conn(con: aiosqlite.Connection, items: list[dict]) -> list[dict]:
    """Batch-attach `sources` list to problem dicts in a single SQL query."""
    if not items:
        return items
    pids = list({int(it["id"]) for it in items if it.get("id") is not None})
    if not pids:
        return items
    placeholders = ",".join("?" * len(pids))
    cur = await con.execute(
        f"SELECT problem_id, source, source_problem FROM problem_sources "
        f"WHERE problem_id IN ({placeholders}) ORDER BY id ASC",
        pids,
    )
    rows = await cur.fetchall()
    sources_map: dict[int, list[dict]] = {}
    for row in rows:
        pid_val, src_name, src_num = int(row[0]), row[1], row[2]
        sources_map.setdefault(pid_val, []).append({"source": src_name, "source_problem": src_num})
    for it in items:
        pid_val = int(it["id"]) if it.get("id") is not None else None
        if pid_val is not None and pid_val in sources_map:
            it["sources"] = sources_map[pid_val]
        else:
            fallback_name = (it.get("source") or "").strip() or "Original"
            fallback_num = (it.get("source_problem") or "").strip() or None
            it["sources"] = [{"source": fallback_name, "source_problem": fallback_num}]
    return items


async def _sync_problem_sources_conn(
    con: aiosqlite.Connection,
    pid: int,
    pairs: list[tuple[str, str | None]],
) -> None:
    clean_pairs = _normalize_sources_list(sources=pairs)
    await con.execute("DELETE FROM problem_sources WHERE problem_id = ?", (pid,))
    await con.executemany(
        "INSERT OR IGNORE INTO problem_sources (problem_id, source, source_problem) VALUES (?, ?, ?)",
        [(pid, s_name, s_num) for s_name, s_num in clean_pairs],
    )
    primary_source, primary_num = clean_pairs[0]
    await con.execute(
        "UPDATE problems SET source = ?, source_problem = ? WHERE id = ?",
        (primary_source, primary_num, pid),
    )


async def _check_duplicate_sources_conn(
    con: aiosqlite.Connection,
    pairs: list[tuple[str, str | None]],
    *,
    exclude_problem_id: int | None = None,
    check_pending: bool = False,
) -> None:
    for s_name, s_num in pairs:
        if not s_num or s_name.lower() == "original":
            continue
        if exclude_problem_id is not None:
            existing = await (await con.execute(
                "SELECT problem_id FROM problem_sources "
                "WHERE LOWER(source) = LOWER(?) AND LOWER(COALESCE(source_problem, '')) = LOWER(?) "
                "AND problem_id != ? LIMIT 1",
                (s_name, s_num, int(exclude_problem_id)),
            )).fetchone()
        else:
            existing = await (await con.execute(
                "SELECT problem_id FROM problem_sources "
                "WHERE LOWER(source) = LOWER(?) AND LOWER(COALESCE(source_problem, '')) = LOWER(?) LIMIT 1",
                (s_name, s_num),
            )).fetchone()
        if existing:
            raise ValueError(f"A problem from {s_name} #{s_num} already exists as Problem #{existing[0]}.")

        if check_pending:
            pend_rows = await (await con.execute(
                "SELECT id, source, source_problem, sources_json FROM pending_problems WHERE status = 'pending'"
            )).fetchall()
            target_key = (s_name.lower(), s_num.lower())
            for prow in pend_rows:
                pend_id, p_src, p_num, p_sjson = prow[0], prow[1], prow[2], prow[3]
                if p_sjson:
                    try:
                        p_pairs = _normalize_sources_list(sources=json.loads(p_sjson))
                    except Exception:
                        p_pairs = _normalize_sources_list(source=p_src, source_problem=p_num)
                else:
                    p_pairs = _normalize_sources_list(source=p_src, source_problem=p_num)
                if any((pn.lower(), (pp or "").lower()) == target_key for pn, pp in p_pairs):
                    raise ValueError(
                        f"A problem from {s_name} #{s_num} is already pending verification (Submission #{pend_id})."
                    )


async def get_problem_sources(problem_id: int) -> list[dict]:
    async with _lock:
        async with _connect() as con:
            cur = await con.execute(
                "SELECT source, source_problem FROM problem_sources WHERE problem_id = ? ORDER BY id ASC",
                (int(problem_id),),
            )
            rows = await cur.fetchall()
            if rows:
                return [{"source": r[0], "source_problem": r[1]} for r in rows]
            p_row = await (await con.execute(
                "SELECT source, source_problem FROM problems WHERE id = ?", (int(problem_id),)
            )).fetchone()
            if not p_row:
                return []
            return [{"source": p_row[0] or "Original", "source_problem": p_row[1]}]


async def set_problem_sources(
    problem_id: int,
    sources: list[Any],
) -> list[dict]:
    clean_pairs = _normalize_sources_list(sources=sources)
    async with _lock:
        async with _connect() as con:
            exists = await (await con.execute("SELECT 1 FROM problems WHERE id = ?", (int(problem_id),))).fetchone()
            if not exists:
                raise ValueError(f"Problem #{problem_id} not found.")
            await _check_duplicate_sources_conn(con, clean_pairs, exclude_problem_id=int(problem_id))
            await _sync_problem_sources_conn(con, int(problem_id), clean_pairs)
            await con.commit()
    await sync_problems_to_files()
    return [{"source": s_name, "source_problem": s_num} for s_name, s_num in clean_pairs]


async def add_problem_source(
    problem_id: int,
    source: str,
    source_problem: str | None = None,
) -> list[dict]:
    new_pairs = _normalize_sources_list(source=source, source_problem=source_problem)
    async with _lock:
        async with _connect() as con:
            exists = await (await con.execute("SELECT 1 FROM problems WHERE id = ?", (int(problem_id),))).fetchone()
            if not exists:
                raise ValueError(f"Problem #{problem_id} not found.")
            cur = await con.execute(
                "SELECT source, source_problem FROM problem_sources WHERE problem_id = ? ORDER BY id ASC",
                (int(problem_id),),
            )
            existing_pairs = [(r[0], r[1]) for r in await cur.fetchall()]
            merged = _normalize_sources_list(sources=existing_pairs + new_pairs)
            await _check_duplicate_sources_conn(con, new_pairs, exclude_problem_id=int(problem_id))
            await _sync_problem_sources_conn(con, int(problem_id), merged)
            await con.commit()
    await sync_problems_to_files()
    return [{"source": s_name, "source_problem": s_num} for s_name, s_num in merged]


async def add_problem(latex_text: str, answer_latex: str, subject: str,
                      difficulty: str, created_by: str) -> int:
    async with _lock:
        async with _connect() as db:
            row = await db.execute(
                "INSERT INTO problems (latex_text, answer_latex, subject, difficulty, created_by, source) "
                "VALUES (?, ?, ?, ?, ?, 'Original') RETURNING id",
                (latex_text, answer_latex, subject.lower(), str(difficulty).lower(), created_by),
            )
            pid = (await row.fetchone())[0]
            await _sync_problem_sources_conn(db, pid, [("Original", None)])
            await db.commit()
    await sync_problems_to_files()
    return pid


def _normalize_category(category: str | None) -> str:
    raw = (category or "theory").strip().lower()
    if raw in ("exp", "experiment", "experimental", "lab", "practical"):
        return "experimental"
    return "theory"


def _normalize_parts_list(parts: list[dict] | None) -> list[dict]:
    """Validate and normalize an ordered list of subparts for a multi-part problem."""
    if not parts:
        return []
    from utils import sanitize_image_ref, parse_mcq_answers
    normalized: list[dict] = []
    for idx, raw in enumerate(parts, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"Subpart #{idx} must be an object.")
        part_label = str(raw.get("label") or raw.get("part_label") or f"({chr(96 + idx) if idx <= 26 else idx})").strip()
        statement = str(raw.get("statement") or raw.get("latex_text") or "").strip()
        if not statement:
            raise ValueError(f"Subpart {part_label} is missing its statement.")
        ptype = str(raw.get("problem_type") or "subjective").strip().lower()
        if ptype not in ("subjective", "numerical", "mcq"):
            raise ValueError(f"Subpart {part_label} has unsupported problem_type '{ptype}'. Use subjective, numerical, or mcq.")
        final_answer = str(raw.get("final_answer") or raw.get("answer_latex") or "").strip()
        official_solution = str(raw.get("official_solution") or "").strip()

        raw_opts = raw.get("options")
        options_dict: dict[str, str] | None = None
        if isinstance(raw_opts, dict) and raw_opts:
            options_dict = {str(k).upper(): str(v).strip() for k, v in raw_opts.items()}
        elif isinstance(raw_opts, list) and raw_opts:
            options_dict = {chr(65 + i): str(v.get("text") if isinstance(v, dict) else v).strip() for i, v in enumerate(raw_opts)}
        elif raw.get("options_json"):
            try:
                loaded_opts = json.loads(raw["options_json"]) if isinstance(raw["options_json"], str) else raw["options_json"]
                if isinstance(loaded_opts, dict) and loaded_opts:
                    options_dict = {str(k).upper(): str(v).strip() for k, v in loaded_opts.items()}
                elif isinstance(loaded_opts, list) and loaded_opts:
                    options_dict = {chr(65 + i): str(v).strip() for i, v in enumerate(loaded_opts)}
            except Exception:
                options_dict = None

        correct_option = raw.get("correct_option")
        if ptype == "mcq":
            if not options_dict or len(options_dict) not in (4, 5):
                raise ValueError(f"MCQ subpart {part_label} requires 4 or 5 options.")
            parsed_mcq = parse_mcq_answers(str(correct_option or final_answer or ""))
            if not parsed_mcq or any(opt not in "ABCDE" for opt in parsed_mcq):
                raise ValueError(f"MCQ subpart {part_label} correct_option must be chosen from A, B, C, D, E.")
            correct_option = ", ".join(parsed_mcq)
            final_answer = correct_option

        num_ans = raw.get("numeric_answer")
        num_tol = raw.get("numeric_tolerance")
        num_unit = raw.get("numeric_unit")
        if ptype == "numerical":
            if num_ans is None:
                raise ValueError(f"Numerical subpart {part_label} requires numeric_answer.")
            num_ans = float(num_ans)
            if num_tol is None:
                # Default 2% relative tolerance when omitted
                num_tol = max(abs(num_ans) * 0.02, 1e-3) if num_ans != 0 else 1e-3
            else:
                num_tol = float(num_tol)
                if num_tol < 0:
                    raise ValueError(f"Numerical subpart {part_label} tolerance must be non-negative.")
            num_unit = str(num_unit).strip() if num_unit is not None and str(num_unit).strip() else None
        else:
            num_ans = float(num_ans) if num_ans is not None else None
            num_tol = float(num_tol) if num_tol is not None else None
            num_unit = str(num_unit).strip() if num_unit is not None and str(num_unit).strip() else None

        hints_raw = raw.get("hints")
        if hints_raw is None and raw.get("hints_json"):
            try:
                hints_raw = json.loads(raw["hints_json"]) if isinstance(raw["hints_json"], str) else raw["hints_json"]
            except Exception:
                hints_raw = []
        clean_hints = [
            str(h.get("text") if isinstance(h, dict) else h).strip()
            for h in (hints_raw or [])
            if h and str(h.get("text") if isinstance(h, dict) else h).strip()
        ][:3]

        pts_raw = raw.get("points")
        points = float(pts_raw) if pts_raw is not None and str(pts_raw).strip() != "" else None

        normalized.append({
            "part_order": int(raw.get("part_order") or idx),
            "part_label": part_label,
            "statement": statement,
            "problem_type": ptype,
            "final_answer": final_answer,
            "options_json": json.dumps(options_dict, ensure_ascii=False) if options_dict else None,
            "correct_option": str(correct_option).strip() if correct_option else None,
            "numeric_answer": num_ans,
            "numeric_tolerance": num_tol,
            "numeric_unit": num_unit,
            "official_solution": official_solution,
            "hints_json": json.dumps(clean_hints, ensure_ascii=False) if clean_hints else None,
            "image_url": sanitize_image_ref(raw.get("image_url")),
            "solution_image_url": sanitize_image_ref(raw.get("solution_image_url")),
            "points": points,
        })
    # Re-index part_order sequentially 1..N sorted by requested order
    normalized.sort(key=lambda item: item["part_order"])
    for idx, item in enumerate(normalized, 1):
        item["part_order"] = idx
    return normalized


def _format_part_row(row: Any) -> dict:
    d = dict(row)
    d["hints"] = json.loads(d["hints_json"]) if d.get("hints_json") else []
    d["options"] = json.loads(d["options_json"]) if d.get("options_json") else {}
    d["label"] = d.get("part_label") or f"({d.get('part_order', 1)})"
    d["answer_latex"] = d.get("final_answer") or ""
    return d


async def _sync_problem_parts_conn(
    con: aiosqlite.Connection,
    pid: int,
    parts: list[dict] | None,
) -> list[dict]:
    clean_parts = _normalize_parts_list(parts)
    await con.execute("DELETE FROM problem_parts WHERE problem_id = ?", (pid,))
    if clean_parts:
        await con.executemany(
            """INSERT INTO problem_parts (
                   problem_id, part_order, part_label, statement, problem_type,
                   final_answer, options_json, correct_option,
                   numeric_answer, numeric_tolerance, numeric_unit,
                   official_solution, hints_json, image_url, solution_image_url, points
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    pid,
                    p["part_order"],
                    p["part_label"],
                    p["statement"],
                    p["problem_type"],
                    p["final_answer"],
                    p["options_json"],
                    p["correct_option"],
                    p["numeric_answer"],
                    p["numeric_tolerance"],
                    p["numeric_unit"],
                    p["official_solution"],
                    p["hints_json"],
                    p["image_url"],
                    p["solution_image_url"],
                    p["points"],
                )
                for p in clean_parts
            ],
        )
        await con.execute("UPDATE problems SET is_multipart = 1 WHERE id = ?", (pid,))
    else:
        await con.execute("UPDATE problems SET is_multipart = 0 WHERE id = ?", (pid,))
    return clean_parts


async def _attach_parts_conn(db: aiosqlite.Connection, items: list[dict]) -> list[dict]:
    if not items:
        return items
    pids = [int(it["id"]) for it in items if it.get("id") is not None]
    if not pids:
        return items
    placeholders = ",".join("?" * len(pids))
    cur = await db.execute(
        f"SELECT * FROM problem_parts WHERE problem_id IN ({placeholders}) ORDER BY problem_id ASC, part_order ASC",
        pids,
    )
    rows = await cur.fetchall()
    parts_map: dict[int, list[dict]] = {}
    for r in rows:
        pr = _format_part_row(r)
        parts_map.setdefault(int(pr["problem_id"]), []).append(pr)
    for it in items:
        plist = parts_map.get(int(it["id"]), [])
        it["parts"] = plist
        it["part_count"] = len(plist)
        if plist:
            it["is_multipart"] = 1
    return items


async def get_problem(pid: int) -> dict | None:
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await db.execute("SELECT * FROM problems WHERE id = ?", (pid,))
            p = await row.fetchone()
            if not p:
                return None
            result = dict(p)
            await _attach_sources_conn(db, [result])
            await _attach_parts_conn(db, [result])
            return result


async def get_problem_parts(problem_id: int) -> list[dict]:
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM problem_parts WHERE problem_id = ? ORDER BY part_order ASC",
                (int(problem_id),),
            )).fetchall()
            return [_format_part_row(r) for r in rows]


async def get_problem_part(part_id: int) -> dict | None:
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                "SELECT * FROM problem_parts WHERE id = ?",
                (int(part_id),),
            )).fetchone()
            return _format_part_row(row) if row else None


async def get_part_hint_view_count(user_id: str, part_id: int) -> int:
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(
                "SELECT COUNT(*) FROM problem_part_hint_views WHERE user_id = ? AND part_id = ?",
                (str(user_id), int(part_id)),
            )).fetchone()
            return int(row[0]) if row else 0


async def record_part_hint_view(user_id: str, problem_id: int, part_id: int, hint_number: int) -> None:
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "INSERT OR IGNORE INTO problem_part_hint_views (user_id, problem_id, part_id, hint_number) VALUES (?, ?, ?, ?)",
                (str(user_id), int(problem_id), int(part_id), max(1, min(3, int(hint_number)))),
            )
            await db.commit()


async def record_part_solution_view(user_id: str, problem_id: int, part_id: int) -> None:
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "INSERT OR IGNORE INTO problem_part_solution_views (user_id, problem_id, part_id) VALUES (?, ?, ?)",
                (str(user_id), int(problem_id), int(part_id)),
            )
            await db.commit()


async def has_user_viewed_part_solution(user_id: str, part_id: int) -> bool:
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(
                "SELECT 1 FROM problem_part_solution_views WHERE user_id = ? AND part_id = ? LIMIT 1",
                (str(user_id), int(part_id)),
            )).fetchone()
            return bool(row)


async def has_user_solved_part(user_id: str, part_id: int) -> bool:
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(
                "SELECT 1 FROM problem_part_attempts WHERE user_id = ? AND part_id = ? AND is_correct = 1 LIMIT 1",
                (str(user_id), int(part_id)),
            )).fetchone()
            return bool(row)


async def get_user_part_statuses(user_id: str, problem_id: int) -> dict[int, dict]:
    """Return per-part progress map for a user on a multi-part problem."""
    uid = str(user_id)
    pid = int(problem_id)
    async with _lock:
        async with _connect() as db:
            statuses: dict[int, dict] = {}
            att_rows = await (await db.execute(
                "SELECT part_id, MAX(is_correct) AS solved, COUNT(*) AS attempts "
                "FROM problem_part_attempts WHERE user_id = ? AND problem_id = ? GROUP BY part_id",
                (uid, pid),
            )).fetchall()
            for part_id, solved, attempts in att_rows:
                statuses[int(part_id)] = {
                    "solved": bool(solved),
                    "attempted": attempts > 0,
                    "attempts": int(attempts),
                    "hints_used": 0,
                    "viewed_solution": False,
                }
            hv_rows = await (await db.execute(
                "SELECT part_id, COUNT(*) FROM problem_part_hint_views "
                "WHERE user_id = ? AND problem_id = ? GROUP BY part_id",
                (uid, pid),
            )).fetchall()
            for part_id, cnt in hv_rows:
                entry = statuses.setdefault(int(part_id), {
                    "solved": False, "attempted": False, "attempts": 0, "hints_used": 0, "viewed_solution": False,
                })
                entry["hints_used"] = int(cnt)
            sv_rows = await (await db.execute(
                "SELECT part_id FROM problem_part_solution_views WHERE user_id = ? AND problem_id = ?",
                (uid, pid),
            )).fetchall()
            for (part_id,) in sv_rows:
                entry = statuses.setdefault(int(part_id), {
                    "solved": False, "attempted": False, "attempts": 0, "hints_used": 0, "viewed_solution": False,
                })
                entry["viewed_solution"] = True
            return statuses


async def record_part_attempt(
    user_id: str,
    problem_id: int,
    part_id: int,
    answer: str,
    correct: bool,
    hints_used: int = 0,
) -> tuple[int, bool]:
    """
    Record an attempt on a subpart. If all graded subparts of `problem_id` are now solved,
    also records a parent problem_attempts success row (if not already recorded).
    Returns (attempt_id, all_graded_parts_solved).
    """
    uid = str(user_id)
    pid = int(problem_id)
    part_id_i = int(part_id)
    async with _lock:
        async with _connect() as db:
            row = await db.execute(
                "INSERT INTO problem_part_attempts (user_id, problem_id, part_id, submitted_answer, is_correct, hints_used) "
                "VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                (uid, pid, part_id_i, answer, int(correct), max(0, int(hints_used))),
            )
            attempt_id = (await row.fetchone())[0]

            all_solved = False
            if correct:
                graded_rows = await (await db.execute(
                    "SELECT id FROM problem_parts WHERE problem_id = ? AND ("
                    "  problem_type = 'mcq' "
                    "  OR (problem_type = 'numerical' AND numeric_answer IS NOT NULL) "
                    "  OR (TRIM(COALESCE(final_answer, '')) != '')"
                    ")",
                    (pid,),
                )).fetchall()
                graded_ids = {int(r[0]) for r in graded_rows}
                if graded_ids:
                    solved_rows = await (await db.execute(
                        "SELECT DISTINCT part_id FROM problem_part_attempts "
                        "WHERE user_id = ? AND problem_id = ? AND is_correct = 1",
                        (uid, pid),
                    )).fetchall()
                    solved_ids = {int(r[0]) for r in solved_rows}
                    if graded_ids.issubset(solved_ids):
                        all_solved = True
                        already = await (await db.execute(
                            "SELECT 1 FROM problem_attempts WHERE user_id = ? AND problem_id = ? AND is_correct = 1 LIMIT 1",
                            (uid, pid),
                        )).fetchone()
                        if not already:
                            total_hints_row = await (await db.execute(
                                "SELECT COUNT(*) FROM problem_part_hint_views WHERE user_id = ? AND problem_id = ?",
                                (uid, pid),
                            )).fetchone()
                            total_hints = int(total_hints_row[0]) if total_hints_row else 0
                            await db.execute(
                                "INSERT INTO problem_attempts (user_id, problem_id, submitted_answer, is_correct, time_taken_seconds, hints_used) "
                                "VALUES (?, ?, ?, 1, 0, ?)",
                                (uid, pid, "[all parts solved]", total_hints),
                            )
                            await db.execute(
                                "UPDATE problems SET use_count = use_count + 1, solve_count = solve_count + 1 WHERE id = ?",
                                (pid,),
                            )
            await db.commit()
            return attempt_id, all_solved


async def _pick_random_problem(db: aiosqlite.Connection, where_sql: str, params: list, join_sql: str = "") -> dict | None:
    """
    O(1)-sort-free random problem selection: queries only integer primary keys
    instead of sorting full text payloads with SQLite's ORDER BY RANDOM().
    """
    id_query = f"SELECT p.id FROM problems p {join_sql} WHERE {where_sql}"
    cur = await db.execute(id_query, params)
    rows = await cur.fetchall()
    if not rows:
        return None
    chosen_id = random.choice(rows)[0]
    row = await db.execute("SELECT * FROM problems WHERE id = ?", (chosen_id,))
    choice = await row.fetchone()
    if not choice:
        return None
    await db.execute("UPDATE problems SET use_count = use_count + 1 WHERE id = ?", (chosen_id,))
    await db.commit()
    result = dict(choice)
    await _attach_sources_conn(db, [result])
    await _attach_parts_conn(db, [result])
    return result


async def pick_problem(subject: str | None, difficulty: str | None,
                       exclude_ids: list[int] | None = None,
                       category: str | None = None,
                       exclude_multipart: bool = False) -> dict | None:
    """Pick a random problem matching optional filters without O(N log N) random sorting."""
    where_clauses = ["1=1"]
    params: list = []
    if subject:
        where_clauses.append("p.subject = ?")
        params.append(subject.lower())
    if difficulty is not None:
        where_clauses.append("p.difficulty = ?")
        params.append(str(difficulty).lower())
    if category:
        where_clauses.append("LOWER(COALESCE(p.category, 'theory')) = ?")
        params.append(_normalize_category(category))
    if exclude_multipart:
        where_clauses.append("COALESCE(p.is_multipart, 0) = 0")
    if exclude_ids:
        placeholders = ",".join("?" * len(exclude_ids))
        where_clauses.append(f"p.id NOT IN ({placeholders})")
        params.extend(exclude_ids)

    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            return await _pick_random_problem(db, " AND ".join(where_clauses), params)


async def pick_problem_range(subject: str, min_difficulty: int, max_difficulty: int,
                             category: str | None = None) -> dict | None:
    """Pick a random problem matching a topic and D1-D10 difficulty range."""
    where_sql = "p.subject = ? AND CAST(p.difficulty AS INTEGER) BETWEEN ? AND ?"
    params: list = [subject.lower(), int(min_difficulty), int(max_difficulty)]
    if category:
        where_sql += " AND LOWER(COALESCE(p.category, 'theory')) = ?"
        params.append(_normalize_category(category))

    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            return await _pick_random_problem(db, where_sql, params)


async def pick_unsolved_or_random_problem(
    user_id: str | None = None,
    subject: str | None = None,
    min_difficulty: int = 1,
    max_difficulty: int = 10,
    problem_type: str | None = None,
    exclude_id: int | None = None,
    category: str | None = None,
) -> dict | None:
    """
    Pick a random problem with index-friendly lookup (NOT EXISTS + ID-only sampling).
    Prefers problems the user hasn't solved yet; falls back to any matching problem.
    """
    where_clauses = ["CAST(p.difficulty AS INTEGER) BETWEEN ? AND ?"]
    params: list = [int(min_difficulty), int(max_difficulty)]

    if subject:
        where_clauses.append("p.subject = ?")
        params.append(subject.lower())
    if problem_type:
        where_clauses.append("p.problem_type = ?")
        params.append(problem_type.lower())
    if category:
        where_clauses.append("LOWER(COALESCE(p.category, 'theory')) = ?")
        params.append(_normalize_category(category))
    if exclude_id is not None:
        where_clauses.append("p.id != ?")
        params.append(int(exclude_id))

    base_where = " AND ".join(where_clauses)

    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row

            if user_id:
                unsolved_where = (
                    f"{base_where} AND NOT EXISTS ("
                    f"SELECT 1 FROM problem_attempts pa WHERE pa.problem_id = p.id AND pa.user_id = ? AND pa.is_correct = 1"
                    f") AND NOT EXISTS ("
                    f"SELECT 1 FROM problem_marks pm WHERE pm.problem_id = p.id AND pm.user_id = ? AND pm.status IN ('solved', 'skipped')"
                    f")"
                )
                choice = await _pick_random_problem(db, unsolved_where, params + [str(user_id), str(user_id)])
                if choice:
                    return choice

            return await _pick_random_problem(db, base_where, params)


async def list_problems(subject: str | None = None, difficulty: str | None = None,
                        limit: int = 25, offset: int = 0) -> tuple[list[dict], int]:
    base_where = "WHERE 1=1"
    params: list = []
    if subject:
        base_where += " AND subject = ?"
        params.append(subject.lower())
    if difficulty is not None:
        base_where += " AND difficulty = ?"
        params.append(str(difficulty).lower())

    count_query = f"SELECT count(*) FROM problems {base_where}"
    data_query = (
        f"SELECT *, (CASE WHEN use_count > 0 THEN CAST(solve_count AS REAL)/use_count ELSE 0 END) as solve_rate "
        f"FROM problems {base_where} ORDER BY id LIMIT ? OFFSET ?"
    )

    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await db.execute(count_query, params)
            total = (await row.fetchone())[0]
            row = await db.execute(data_query, params + [limit, offset])
            rows = await row.fetchall()
            items = [dict(r) for r in rows]
            await _attach_sources_conn(db, items)
            return items, total


async def pick_problem_by_rating(
    subject: str | None = None,
    min_difficulty: int = 1,
    max_difficulty: int = 10,
    min_rating: float = 1.0,
    min_ratings_count: int = 0,
    user_id: str | None = None,
    category: str | None = None,
) -> dict | None:
    """
    Pick a random problem filtered by community MEDIAN rating.
    - When min_rating > 1.0 or min_ratings_count > 0, excludes unrated problems.
    - Prefers unsolved problems for user; falls back to solved problems still meeting the rating filter.
    """
    where_clauses = ["CAST(p.difficulty AS INTEGER) BETWEEN ? AND ?"]
    params: list = [int(min_difficulty), int(max_difficulty)]
    if subject:
        where_clauses.append("p.subject = ?")
        params.append(subject.lower())
    if category:
        where_clauses.append("LOWER(COALESCE(p.category, 'theory')) = ?")
        params.append(_normalize_category(category))
    base_where = " AND ".join(where_clauses)

    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            cand_rows = await (await db.execute(f"SELECT p.id FROM problems p WHERE {base_where}", params)).fetchall()
            if not cand_rows:
                return None
            cand_ids = [r[0] for r in cand_rows]

            # Fetch ratings for candidate problems and compute median per problem
            rating_rows = await (await db.execute("SELECT problem_id, rating FROM problem_ratings")).fetchall()
            ratings_by_pid: dict[int, list[int]] = {}
            for pid, val in rating_rows:
                ratings_by_pid.setdefault(pid, []).append(val)

            require_rated = (min_ratings_count > 0 or float(min_rating) > 1.0)
            eligible_ids: list[int] = []
            for pid in cand_ids:
                r_list = ratings_by_pid.get(pid, [])
                if not r_list:
                    if not require_rated:
                        eligible_ids.append(pid)
                else:
                    med = float(statistics.median(r_list))
                    if med >= float(min_rating) and len(r_list) >= int(min_ratings_count):
                        eligible_ids.append(pid)

            # Relax min_ratings_count only (still enforce min_rating!) if nothing matched
            if not eligible_ids and min_ratings_count > 0:
                for pid in cand_ids:
                    r_list = ratings_by_pid.get(pid, [])
                    if r_list and float(statistics.median(r_list)) >= float(min_rating):
                        eligible_ids.append(pid)

            if not eligible_ids:
                return None

            chosen_pool = eligible_ids
            if user_id:
                solved_rows = await (await db.execute(
                    "SELECT DISTINCT problem_id FROM problem_attempts WHERE user_id = ? AND is_correct = 1 "
                    "UNION "
                    "SELECT problem_id FROM problem_marks WHERE user_id = ? AND status IN ('solved', 'skipped')",
                    (str(user_id), str(user_id)),
                )).fetchall()
                solved_set = {r[0] for r in solved_rows}
                unsolved_pool = [pid for pid in eligible_ids if pid not in solved_set]
                if unsolved_pool:
                    chosen_pool = unsolved_pool

            chosen_id = random.choice(chosen_pool)
            row = await db.execute("SELECT * FROM problems WHERE id = ?", (chosen_id,))
            choice = await row.fetchone()
            if not choice:
                return None
            await db.execute("UPDATE problems SET use_count = use_count + 1 WHERE id = ?", (chosen_id,))
            await db.commit()
            result = dict(choice)
            await _attach_sources_conn(db, [result])
            await _attach_parts_conn(db, [result])
            return result


async def increment_solve_count(problem_id: int) -> None:
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "UPDATE problems SET solve_count = solve_count + 1 WHERE id = ?",
                (problem_id,),
            )
            await db.commit()


# ── Duel helpers ─────────────────────────────────────────────────────────────

async def create_duel(channel_id: str, challenger_id: str, opponent_id: str,
                      subject_filter: str | None, difficulty_filter: str | None,
                      problem_id: int, best_of: int = 1) -> int:
    if best_of not in (1, 3, 5):
        best_of = 1
    used_ids = str(problem_id) if problem_id else ""
    async with _lock:
        async with _connect() as db:
            row = await db.execute(
                "INSERT INTO duels (channel_id, challenger_id, opponent_id, "
                "subject_filter, difficulty_filter, problem_id, best_of, used_problem_ids, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending') RETURNING id",
                (str(channel_id), str(challenger_id), str(opponent_id),
                 subject_filter, difficulty_filter, problem_id, best_of, used_ids),
            )
            did = (await row.fetchone())[0]
            await db.commit()
            return did


async def get_duel(duel_id: int) -> dict | None:
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await db.execute("SELECT * FROM duels WHERE id = ?", (duel_id,))
            d = await row.fetchone()
            return dict(d) if d else None


async def update_duel_channels(duel_id: int, channel_id: str | None = None, voice_channel_id: str | None = None) -> None:
    async with _lock:
        async with _connect() as db:
            if channel_id and voice_channel_id:
                await db.execute(
                    "UPDATE duels SET channel_id = ?, voice_channel_id = ? WHERE id = ?",
                    (str(channel_id), str(voice_channel_id), duel_id),
                )
            elif channel_id:
                await db.execute(
                    "UPDATE duels SET channel_id = ? WHERE id = ?",
                    (str(channel_id), duel_id),
                )
            elif voice_channel_id:
                await db.execute(
                    "UPDATE duels SET voice_channel_id = ? WHERE id = ?",
                    (str(voice_channel_id), duel_id),
                )
            await db.commit()


async def set_duel_status(duel_id: int, status: str) -> None:
    async with _lock:
        async with _connect() as db:
            await db.execute("UPDATE duels SET status = ? WHERE id = ?", (status, duel_id))
            await db.commit()


async def record_attempt(duel_id: int, user_id: str, attempt_number: int,
                         answer: str, correct: bool, round_number: int = 1) -> None:
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "INSERT INTO duel_attempts (duel_id, user_id, round_number, attempt_number, "
                "submitted_answer, is_correct) VALUES (?, ?, ?, ?, ?, ?)",
                (duel_id, str(user_id), round_number, attempt_number, answer, int(correct)),
            )
            await db.commit()


async def get_duel_attempt_count(duel_id: int, user_id: str, round_number: int | None = None) -> int:
    async with _lock:
        async with _connect() as db:
            if round_number is not None:
                row = await db.execute(
                    "SELECT count(*) FROM duel_attempts WHERE duel_id = ? AND user_id = ? AND round_number = ?",
                    (duel_id, str(user_id), round_number),
                )
            else:
                row = await db.execute(
                    "SELECT count(*) FROM duel_attempts WHERE duel_id = ? AND user_id = ?",
                    (duel_id, str(user_id)),
                )
            return (await row.fetchone())[0]


async def get_duel_incorrect_attempt_count(duel_id: int, user_id: str, round_number: int | None = None) -> int:
    async with _lock:
        async with _connect() as db:
            if round_number is not None:
                row = await db.execute(
                    "SELECT count(*) FROM duel_attempts WHERE duel_id = ? AND user_id = ? AND round_number = ? AND is_correct = 0",
                    (duel_id, str(user_id), round_number),
                )
            else:
                row = await db.execute(
                    "SELECT count(*) FROM duel_attempts WHERE duel_id = ? AND user_id = ? AND is_correct = 0",
                    (duel_id, str(user_id)),
                )
            return (await row.fetchone())[0]


async def end_duel(duel_id: int, winner_id: str | None, drawn: bool = False) -> None:
    now = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "UPDATE duels SET status = 'ended', winner_id = ?, ended_at = ? "
                "WHERE id = ?",
                (str(winner_id) if winner_id else None, now, duel_id),
            )
            await db.commit()


async def end_duel_solution_pending(duel_id: int, winner_id: str) -> None:
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "UPDATE duels SET status = 'solution_pending', winner_id = ? WHERE id = ?",
                (str(winner_id), duel_id),
            )
            await db.commit()


async def cancel_duel(duel_id: int, expected_statuses: tuple[str, ...] | None = None) -> bool:
    now = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as db:
            if expected_statuses:
                placeholders = ",".join("?" * len(expected_statuses))
                cur = await db.execute(
                    f"UPDATE duels SET status = 'cancelled', ended_at = ? WHERE id = ? AND status IN ({placeholders})",
                    [now, duel_id, *expected_statuses],
                )
            else:
                cur = await db.execute(
                    "UPDATE duels SET status = 'cancelled', ended_at = ? WHERE id = ? AND status IN ('pending', 'active', 'solution_pending')",
                    (now, duel_id),
                )
            await db.commit()
            return cur.rowcount > 0


async def record_draw_match(user_id_1: str, user_id_2: str) -> None:
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "UPDATE users SET matches_played = matches_played + 1, "
                "updated_at = datetime('now') WHERE discord_id IN (?, ?)",
                (str(user_id_1), str(user_id_2)),
            )
            await db.commit()


def pop_expired_duels_for_cleanup() -> list[dict]:
    """Drain any expired duels buffered from inline cleanup checks so Discord channels are never orphaned."""
    items = list(_expired_duels_for_cleanup.values())
    _expired_duels_for_cleanup.clear()
    return items


async def cleanup_stale_duels(pending_expiry: int = 120, active_expiry: int = 3600) -> list[dict]:
    """
    Finds duels that are pending > 120s or active/solution_pending > 3600s,
    marks them as 'expired', and returns the expired duel dicts for channel cleanup.
    Skips disputed duels waiting for moderator ticket resolution.
    Evaluates timestamps directly in Python to ensure 100% reliability regardless of SQLite format.
    """
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    now_ts = now_dt.timestamp()

    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM duels WHERE status IN ('pending', 'active', 'solution_pending') "
                "AND NOT (status = 'solution_pending' AND COALESCE(solution_status, 'none') = 'disputed')"
            )
            rows = await cur.fetchall()
            expired_ids = []
            expired_duels = []
            for r in rows:
                d = dict(r)
                status = d.get("status")
                ts_str = d.get("started_at") if status in ("active", "solution_pending") and d.get("started_at") else d.get("created_at")
                if not ts_str:
                    expired_ids.append(d["id"])
                    expired_duels.append(d)
                    continue

                try:
                    clean_ts = str(ts_str).replace("Z", "+00:00").strip()
                    if "T" in clean_ts:
                        dt = datetime.fromisoformat(clean_ts)
                    else:
                        dt = datetime.strptime(clean_ts, "%Y-%m-%d %H:%M:%S")
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    age_seconds = now_ts - dt.timestamp()
                except Exception:
                    age_seconds = 999999

                limit = pending_expiry if status == "pending" else active_expiry
                if age_seconds > limit:
                    expired_ids.append(d["id"])
                    expired_duels.append(d)

            if expired_ids:
                placeholders = ",".join("?" * len(expired_ids))
                await db.execute(
                    f"UPDATE duels SET status = 'expired', ended_at = ? WHERE id IN ({placeholders})",
                    [now_iso] + expired_ids,
                )
                await db.commit()
                for d in expired_duels:
                    _expired_duels_for_cleanup[d["id"]] = d
            return expired_duels


async def get_active_duel_for_user(user_id: str) -> dict | None:
    await cleanup_stale_duels()
    uid = str(user_id)
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await db.execute(
                "SELECT * FROM duels WHERE (challenger_id = ? OR opponent_id = ?) "
                "AND status IN ('active', 'solution_pending', 'pending') "
                "ORDER BY CASE status WHEN 'active' THEN 1 WHEN 'solution_pending' THEN 2 ELSE 3 END, id DESC LIMIT 1",
                (uid, uid),
            )
            d = await row.fetchone()
            return dict(d) if d else None


async def activate_duel(duel_id: int, channel_id: str, voice_channel_id: str | None = None,
                        arena_channel_id: str | None = None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as db:
            await db.execute(
                "UPDATE duels SET status = 'active', channel_id = ?, voice_channel_id = ?, "
                "arena_channel_id = ?, started_at = ? WHERE id = ?",
                (str(channel_id), str(voice_channel_id) if voice_channel_id else None,
                 str(arena_channel_id) if arena_channel_id else None, now, duel_id),
            )
            await db.commit()


async def advance_duel_round(duel_id: int, round_winner_id: str, next_problem_id: int) -> dict | None:
    """Record a round win and advance a Best-of-N duel to the next problem."""
    now = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM duels WHERE id = ?", (duel_id,))).fetchone()
            if not row:
                return None
            d = dict(row)
            c_score = int(d.get("challenger_score") or 0)
            o_score = int(d.get("opponent_score") or 0)
            if str(round_winner_id) == str(d["challenger_id"]):
                c_score += 1
            else:
                o_score += 1
            next_round = int(d.get("current_round") or 1) + 1
            used_raw = (d.get("used_problem_ids") or "").strip()
            used_parts = [p for p in used_raw.split(",") if p]
            if str(next_problem_id) not in used_parts:
                used_parts.append(str(next_problem_id))
            await db.execute(
                "UPDATE duels SET challenger_score = ?, opponent_score = ?, current_round = ?, "
                "problem_id = ?, used_problem_ids = ?, status = 'active', winner_id = NULL, "
                "winner_solution = NULL, solution_submitted_at = NULL, solution_status = 'none', "
                "started_at = ? WHERE id = ?",
                (c_score, o_score, next_round, next_problem_id, ",".join(used_parts), now, duel_id),
            )
            await db.commit()
            updated = await (await db.execute("SELECT * FROM duels WHERE id = ?", (duel_id,))).fetchone()
            return dict(updated) if updated else None


async def set_duel_series_score(duel_id: int, round_winner_id: str) -> dict | None:
    """Increment score on the final winning round before ending the series."""
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM duels WHERE id = ?", (duel_id,))).fetchone()
            if not row:
                return None
            d = dict(row)
            c_score = int(d.get("challenger_score") or 0)
            o_score = int(d.get("opponent_score") or 0)
            if str(round_winner_id) == str(d["challenger_id"]):
                c_score += 1
            else:
                o_score += 1
            await db.execute(
                "UPDATE duels SET challenger_score = ?, opponent_score = ? WHERE id = ?",
                (c_score, o_score, duel_id),
            )
            await db.commit()
            updated = await (await db.execute("SELECT * FROM duels WHERE id = ?", (duel_id,))).fetchone()
            return dict(updated) if updated else None


async def get_duel_history(user_id: str, limit: int = 10) -> list[dict]:
    uid = str(user_id)
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM duels WHERE (challenger_id = ? OR opponent_id = ?) "
                "AND status IN ('ended', 'cancelled', 'expired') "
                "ORDER BY id DESC LIMIT ?",
                (uid, uid, limit),
            )).fetchall()
            return [dict(r) for r in rows]


async def get_duel_by_channel(channel_id: int | str) -> dict | None:
    """Get an active duel by text, arena, or voice channel ID."""
    await cleanup_stale_duels()
    cid = str(channel_id)
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await db.execute(
                "SELECT * FROM duels WHERE (channel_id = ? OR voice_channel_id = ? OR arena_channel_id = ?) "
                "AND status IN ('active', 'solution_pending', 'pending') "
                "ORDER BY CASE status WHEN 'active' THEN 1 WHEN 'solution_pending' THEN 2 ELSE 3 END, id DESC LIMIT 1",
                (cid, cid, cid),
            )
            d = await row.fetchone()
            return dict(d) if d else None


async def get_pending_duel_for_opponent(opponent_id: str) -> dict | None:
    await cleanup_stale_duels()
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await db.execute(
                "SELECT * FROM duels WHERE opponent_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
                (str(opponent_id),),
            )
            d = await row.fetchone()
            return dict(d) if d else None


async def has_duel_problem(subject: str | None = None, min_difficulty: int = 1, max_difficulty: int = 10) -> bool:
    """Read-only check whether at least one auto-gradable duel problem exists (does not increment use_count)."""
    where_clauses = [
        "CAST(p.difficulty AS INTEGER) BETWEEN ? AND ?",
        "(p.problem_type = 'mcq' OR COALESCE(TRIM(p.answer_latex), '') != '' OR p.numeric_answer IS NOT NULL)",
    ]
    params: list = [int(min_difficulty), int(max_difficulty)]
    if subject:
        where_clauses.append("p.subject = ?")
        params.append(subject.lower())
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(f"SELECT 1 FROM problems p WHERE {' AND '.join(where_clauses)} LIMIT 1", params)).fetchone()
            return bool(row)


async def pick_duel_problem(subject: str | None = None, min_difficulty: int = 1, max_difficulty: int = 10,
                            exclude_ids: list[int] | None = None) -> dict | None:
    """Pick a random auto-gradable problem matching optional topic, D1-D10 difficulty range, and excluded IDs."""
    where_clauses = [
        "CAST(p.difficulty AS INTEGER) BETWEEN ? AND ?",
        "LOWER(COALESCE(p.category, 'theory')) = 'theory'",
        "COALESCE(p.is_multipart, 0) = 0",
        "(p.problem_type = 'mcq' OR COALESCE(TRIM(p.answer_latex), '') != '' OR p.numeric_answer IS NOT NULL)",
    ]
    params: list = [int(min_difficulty), int(max_difficulty)]
    if subject:
        where_clauses.append("p.subject = ?")
        params.append(subject.lower())
    clean_excludes = [int(x) for x in (exclude_ids or []) if x is not None]
    if clean_excludes:
        placeholders = ",".join("?" * len(clean_excludes))
        where_clauses.append(f"p.id NOT IN ({placeholders})")
        params.extend(clean_excludes)
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            return await _pick_random_problem(db, " AND ".join(where_clauses), params)


async def pick_random_problem_by_source(source_name: str) -> dict | None:
    """Pick a random problem matching any of its sources (case-insensitive substring)."""
    pattern = f"%{source_name.strip().lower()}%"
    where_sql = (
        "(EXISTS (SELECT 1 FROM problem_sources ps WHERE ps.problem_id = p.id AND LOWER(ps.source) LIKE ?) "
        "OR LOWER(p.source) LIKE ?)"
    )
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            return await _pick_random_problem(db, where_sql, [pattern, pattern])


async def get_expired_duels() -> list[dict]:
    return await cleanup_stale_duels()


# ── Leaderboard & Reports ───────────────────────────────────────────────────

async def get_leaderboard(limit: int = 10) -> list[dict]:
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT discord_id, elo_rating, matches_played "
                "FROM users ORDER BY elo_rating DESC LIMIT ?", (limit,)
            )).fetchall()
            return [dict(r) for r in rows]


async def get_problem_stats(pid: int) -> dict:
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(
                "SELECT use_count, solve_count FROM problems WHERE id = ?", (pid,)
            )).fetchone()
    if not row:
        return {}
    used, solved = row
    return {
        "times_used": used,
        "times_solved": solved,
        "solve_rate": round(solved / used * 100, 1) if used > 0 else 0.0,
    }


async def create_problem_report(problem_id: int, reporter_id: str, reason: str) -> int:
    async with _lock:
        async with _connect() as db:
            row = await db.execute(
                "INSERT INTO problem_reports (problem_id, reporter_id, reason) "
                "VALUES (?, ?, ?) RETURNING id",
                (problem_id, str(reporter_id), reason),
            )
            rid = (await row.fetchone())[0]
            await db.commit()
            return rid


async def get_open_reports() -> list[dict]:
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM problem_reports WHERE resolved = 0 ORDER BY id ASC"
            )).fetchall()
            return [dict(r) for r in rows]


async def resolve_report(rid: int, resolved_by: str, action: str) -> tuple[bool, int | None]:
    """Resolve an open problem report. Returns (found_and_resolved, deleted_problem_id)."""
    now = datetime.now(timezone.utc).isoformat()
    deleted_pid = None
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(
                "SELECT problem_id, resolved FROM problem_reports WHERE id = ?", (rid,)
            )).fetchone()
            if not row or row[1]:
                return False, None
            if action == "delete_problem":
                deleted_pid = row[0]
            cur = await db.execute(
                "UPDATE problem_reports SET resolved = 1, resolved_by = ?, "
                "resolution = ?, resolved_at = ? WHERE id = ? AND resolved = 0",
                (str(resolved_by), action, now, rid),
            )
            await db.commit()
            if cur.rowcount == 0:
                return False, None
    if deleted_pid is not None:
        await delete_problem_db(deleted_pid)
    return True, deleted_pid


async def _delete_problem_rows_conn(db: aiosqlite.Connection, pid: int) -> None:
    await db.execute("DELETE FROM problem_part_hint_views WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_part_solution_views WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_part_attempts WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_parts WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_options WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_hints WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_sources WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_attempts WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_hint_views WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_reports WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_solution_views WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_ratings WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_bookmarks WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM problem_marks WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM curated_problems WHERE problem_id = ?", (pid,))
    await db.execute("DELETE FROM duel_tickets WHERE problem_id = ?", (pid,))
    # Preserve completed duel match history while detaching deleted problem references
    await db.execute(
        "UPDATE duels SET problem_id = NULL WHERE problem_id = ? AND status IN ('ended', 'cancelled', 'expired')",
        (pid,),
    )
    active_duel_rows = await (await db.execute(
        "SELECT id FROM duels WHERE problem_id = ? AND status NOT IN ('ended', 'cancelled', 'expired')",
        (pid,),
    )).fetchall()
    for (did,) in active_duel_rows:
        await db.execute("DELETE FROM duel_attempts WHERE duel_id = ?", (did,))
        await db.execute("DELETE FROM duels WHERE id = ?", (did,))
    await db.execute("UPDATE pending_problems SET verified_problem_id = NULL WHERE verified_problem_id = ?", (pid,))
    await db.execute("DELETE FROM problems WHERE id = ?", (pid,))


async def _resequence_internal(con: aiosqlite.Connection) -> bool:
    """
    Shift problem IDs down cleanly to contiguous 1..N whenever gaps exist,
    updating all referencing child tables without FK constraint failures.
    """
    rows = await (await con.execute("SELECT id FROM problems ORDER BY id ASC")).fetchall()
    old_ids = [int(r[0]) for r in rows]
    if not old_ids:
        await con.execute("DELETE FROM sqlite_sequence WHERE name = 'problems'")
        await con.commit()
        return False
    if old_ids == list(range(1, len(old_ids) + 1)):
        return False

    mapping = {old_id: new_id for new_id, old_id in enumerate(old_ids, 1) if old_id != new_id}
    # PRAGMA foreign_keys only takes effect outside a transaction
    await con.commit()
    await con.execute("PRAGMA foreign_keys = OFF")
    try:
        child_tables = (
            "problem_options",
            "problem_hints",
            "problem_sources",
            "problem_attempts",
            "problem_hint_views",
            "problem_solution_views",
            "problem_reports",
            "problem_ratings",
            "problem_bookmarks",
            "problem_marks",
            "curated_problems",
            "duel_tickets",
            "duels",
        )
        for old_id, new_id in mapping.items():
            await con.execute("UPDATE problems SET id = ? WHERE id = ?", (new_id, old_id))
            for tbl in child_tables:
                await con.execute(f"UPDATE {tbl} SET problem_id = ? WHERE problem_id = ?", (new_id, old_id))
            await con.execute(
                "UPDATE pending_problems SET verified_problem_id = ? WHERE verified_problem_id = ?",
                (new_id, old_id),
            )

        duel_rows = await (await con.execute(
            "SELECT id, used_problem_ids FROM duels WHERE COALESCE(TRIM(used_problem_ids), '') != ''"
        )).fetchall()
        for did, used_raw in duel_rows:
            parts = [p.strip() for p in str(used_raw).split(",") if p.strip()]
            changed = False
            remapped = []
            for p in parts:
                if p.isdigit() and int(p) in mapping:
                    remapped.append(str(mapping[int(p)]))
                    changed = True
                else:
                    remapped.append(p)
            if changed:
                await con.execute(
                    "UPDATE duels SET used_problem_ids = ? WHERE id = ?",
                    (",".join(remapped), did),
                )

        max_id = len(old_ids)
        seq_row = await (await con.execute("SELECT 1 FROM sqlite_sequence WHERE name = 'problems'")).fetchone()
        if seq_row:
            await con.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'problems'", (max_id,))
        else:
            await con.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('problems', ?)", (max_id,))
        await con.commit()
    finally:
        await con.execute("PRAGMA foreign_keys = ON")
    return True


async def delete_problem_db(pid: int) -> bool:
    """
    Deletes problem `pid` and all its references. Problem IDs remain permanent (never resequenced).
    """
    async with _lock:
        async with _connect() as db:
            check = await (await db.execute("SELECT 1 FROM problems WHERE id = ?", (pid,))).fetchone()
            if not check:
                return False

            await _delete_problem_rows_conn(db, pid)
            await db.commit()

    await sync_problems_to_files()
    return True


# ── Approved Sources helpers ─────────────────────────────────────────────────

async def get_approved_sources() -> list[str]:
    async with _lock:
        async with _connect() as db:
            cur = await db.execute("SELECT name FROM approved_sources ORDER BY name ASC")
            rows = await cur.fetchall()
            return [r[0] for r in rows]


async def add_approved_source(name: str, added_by: str) -> bool:
    async with _lock:
        async with _connect() as db:
            try:
                await db.execute(
                    "INSERT INTO approved_sources (name, added_by) VALUES (?, ?)",
                    (name.strip(), str(added_by))
                )
                await db.commit()
                return True
            except Exception:
                return False


async def remove_approved_source(name: str, delete_problems: bool = False) -> tuple[bool, int]:
    """
    Remove a source from approved sources.
    When delete_problems=True, unlinks that source from all problems; problems that still have
    another source are kept (updating their primary source), while problems left with no sources are deleted.
    """
    target = name.strip()
    async with _lock:
        async with _connect() as db:
            cur = await db.execute(
                "DELETE FROM approved_sources WHERE LOWER(name) = LOWER(?)",
                (target,)
            )
            deleted_source = cur.rowcount > 0
            deleted_problems = 0
            if delete_problems:
                affected_rows = await (await db.execute(
                    "SELECT DISTINCT problem_id FROM problem_sources WHERE LOWER(source) = LOWER(?) "
                    "UNION SELECT id FROM problems WHERE LOWER(source) = LOWER(?)",
                    (target, target),
                )).fetchall()
                affected_pids = [int(r[0]) for r in affected_rows]
                if affected_pids:
                    await db.execute("DELETE FROM problem_sources WHERE LOWER(source) = LOWER(?)", (target,))
                    for pid in affected_pids:
                        rem = await (await db.execute(
                            "SELECT source, source_problem FROM problem_sources WHERE problem_id = ? ORDER BY id ASC LIMIT 1",
                            (pid,),
                        )).fetchone()
                        if rem:
                            await db.execute(
                                "UPDATE problems SET source = ?, source_problem = ? WHERE id = ?",
                                (rem[0], rem[1], pid),
                            )
                        else:
                            await _delete_problem_rows_conn(db, pid)
                            deleted_problems += 1
            await db.commit()
    if delete_problems and (deleted_problems > 0 or affected_pids):
        await sync_problems_to_files()
    return deleted_source, deleted_problems


async def is_approved_source(name: str) -> bool:
    async with _lock:
        async with _connect() as db:
            cur = await db.execute(
                "SELECT 1 FROM approved_sources WHERE LOWER(name) = LOWER(?) LIMIT 1",
                (name.strip(),)
            )
            row = await cur.fetchone()
            return bool(row)


# ── Problem-bank v2 helpers ──────────────────────────────────────────────────

def _validate_and_prepare_problem(
    *,
    problem_type: str,
    difficulty: int,
    final_answer: str,
    options: list[str] | None = None,
    correct_option: str | None = None,
    numeric_answer: float | None = None,
    numeric_tolerance: float | None = None,
    hints: list[str] | None = None,
    source: str | None = None,
    source_problem: str | None = None,
    problem_id: int | None = None,
    parts: list[dict] | None = None,
) -> tuple[str, str | None, list[str], str, str | None]:
    if problem_type not in {"subjective", "mcq", "numerical", "multipart"}:
        raise ValueError("Unsupported problem type")
    if problem_type == "multipart" and not parts:
        raise ValueError("Multipart problems require at least one subpart in 'parts'")
    if not 1 <= int(difficulty) <= 10:
        raise ValueError("Difficulty must be D1-D10 (1-10)")
    if problem_id is not None and int(problem_id) < 1:
        raise ValueError("Problem ID must be a positive integer")
    if problem_type == "mcq":
        if not options or len(options) not in (4, 5):
            raise ValueError("MCQ problems require 4 or 5 options")
        from utils import parse_mcq_answers
        parsed_opts = parse_mcq_answers(correct_option or final_answer or "")
        if not parsed_opts or any(opt not in "ABCDE" for opt in parsed_opts):
            raise ValueError("MCQ correct option(s) must be chosen from A, B, C, D, E")
        correct_option = ", ".join(parsed_opts)
        final_answer = correct_option
    if problem_type == "numerical" and (numeric_answer is None or numeric_tolerance is None or numeric_tolerance < 0):
        raise ValueError("Numerical problems require an answer and non-negative tolerance")

    if source and source.strip():
        clean_source = source.strip()
        clean_source_prob = source_problem.strip() if source_problem and source_problem.strip() else None
    else:
        clean_source = "Original"
        clean_source_prob = source_problem.strip() if source_problem and source_problem.strip() else None

    clean_hints = [h.strip() for h in (hints or []) if h and h.strip()][:3]
    return final_answer, correct_option, clean_hints, clean_source, clean_source_prob


async def _insert_problem_conn(
    con: aiosqlite.Connection,
    *,
    statement: str,
    subject: str,
    difficulty: int,
    problem_type: str,
    final_answer: str,
    official_solution: str,
    created_by: str,
    options: list[str] | None = None,
    correct_option: str | None = None,
    numeric_answer: float | None = None,
    numeric_tolerance: float | None = None,
    numeric_unit: str | None = None,
    hints: list[str] | None = None,
    optical_image_enabled: bool = False,
    image_url: str | None = None,
    solution_image_url: str | None = None,
    source: str | None = None,
    source_problem: str | None = None,
    sources: list[Any] | None = None,
    problem_id: int | None = None,
    category: str = "theory",
    parts: list[dict] | None = None,
) -> int:
    clean_category = _normalize_category(category)
    clean_parts_in = parts if parts else None
    if clean_parts_in and problem_type not in ("multipart", "subjective", "numerical", "mcq"):
        problem_type = "multipart"
    is_multipart = 1 if clean_parts_in else 0
    if clean_parts_in and problem_type == "subjective":
        problem_type = "multipart"

    clean_pairs = _normalize_sources_list(sources=sources, source=source, source_problem=source_problem)
    primary_source, primary_num = clean_pairs[0]
    final_answer, correct_option, clean_hints, clean_source, clean_source_prob = _validate_and_prepare_problem(
        problem_type=problem_type,
        difficulty=difficulty,
        final_answer=final_answer,
        options=options,
        correct_option=correct_option,
        numeric_answer=numeric_answer,
        numeric_tolerance=numeric_tolerance,
        hints=hints,
        source=primary_source,
        source_problem=primary_num,
        problem_id=problem_id,
        parts=clean_parts_in,
    )
    await _check_duplicate_sources_conn(con, clean_pairs)

    stored_img = image_url if (optical_image_enabled or image_url) else None
    if problem_id is not None:
        pid_int = int(problem_id)
        exists = await (await con.execute("SELECT 1 FROM problems WHERE id = ?", (pid_int,))).fetchone()
        if exists:
            raise ValueError(f"Problem #{pid_int} already exists.")
        row = await con.execute(
            "INSERT INTO problems (id, latex_text, answer_latex, subject, difficulty, created_by, "
            "problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance, "
            "numeric_unit, optical_image_enabled, image_url, solution_image_url, source, source_problem, "
            "category, is_multipart) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (pid_int, statement, final_answer, subject.lower(), str(difficulty), str(created_by),
             problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance,
             numeric_unit, int(optical_image_enabled), stored_img, solution_image_url, clean_source, clean_source_prob,
             clean_category, is_multipart),
        )
        pid = (await row.fetchone())[0]
        seq_row = await (await con.execute("SELECT seq FROM sqlite_sequence WHERE name = 'problems'")).fetchone()
        if not seq_row:
            await con.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('problems', ?)", (pid,))
        elif pid > seq_row[0]:
            await con.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'problems'", (pid,))
    else:
        row = await con.execute(
            "INSERT INTO problems (latex_text, answer_latex, subject, difficulty, created_by, "
            "problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance, "
            "numeric_unit, optical_image_enabled, image_url, solution_image_url, source, source_problem, "
            "category, is_multipart) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (statement, final_answer, subject.lower(), str(difficulty), str(created_by),
             problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance,
             numeric_unit, int(optical_image_enabled), stored_img, solution_image_url, clean_source, clean_source_prob,
             clean_category, is_multipart),
        )
        pid = (await row.fetchone())[0]

    await _sync_problem_sources_conn(con, pid, clean_pairs)
    if options:
        await con.executemany(
            "INSERT INTO problem_options (problem_id, option_key, option_text) VALUES (?, ?, ?)",
            [(pid, chr(65 + i), option.strip()) for i, option in enumerate(options)],
        )
    if clean_hints:
        await con.executemany(
            "INSERT INTO problem_hints (problem_id, hint_number, hint_text) VALUES (?, ?, ?)",
            [(pid, i, hint) for i, hint in enumerate(clean_hints, 1)],
        )
    if clean_parts_in:
        await _sync_problem_parts_conn(con, pid, clean_parts_in)
    return pid


async def create_problem_v2(*, statement: str, subject: str, difficulty: int,
                            problem_type: str, final_answer: str,
                            official_solution: str, created_by: str,
                            options: list[str] | None = None,
                            correct_option: str | None = None,
                            numeric_answer: float | None = None,
                            numeric_tolerance: float | None = None,
                            numeric_unit: str | None = None,
                            hints: list[str] | None = None,
                            optical_image_enabled: bool = False,
                            image_url: str | None = None,
                            solution_image_url: str | None = None,
                            source: str | None = None,
                            source_problem: str | None = None,
                            sources: list[Any] | None = None,
                            problem_id: int | None = None,
                            category: str = "theory",
                            parts: list[dict] | None = None) -> int:
    """Create a typed problem and its related rows atomically."""
    async with _lock:
        async with _connect() as con:
            pid = await _insert_problem_conn(
                con,
                statement=statement,
                subject=subject,
                difficulty=difficulty,
                problem_type=problem_type,
                final_answer=final_answer,
                official_solution=official_solution,
                created_by=created_by,
                options=options,
                correct_option=correct_option,
                numeric_answer=numeric_answer,
                numeric_tolerance=numeric_tolerance,
                numeric_unit=numeric_unit,
                hints=hints,
                optical_image_enabled=optical_image_enabled,
                image_url=image_url,
                solution_image_url=solution_image_url,
                source=source,
                source_problem=source_problem,
                sources=sources,
                problem_id=problem_id,
                category=category,
                parts=parts,
            )
            await con.commit()
    await sync_problems_to_files()
    return pid


async def get_problem_options(problem_id: int) -> list[dict]:
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            rows = await (await con.execute(
                "SELECT option_key, option_text FROM problem_options WHERE problem_id = ? ORDER BY option_key", (problem_id,)
            )).fetchall()
            return [dict(row) for row in rows]


async def get_problem_hints(problem_id: int) -> list[str]:
    async with _lock:
        async with _connect() as con:
            rows = await (await con.execute(
                "SELECT hint_text FROM problem_hints WHERE problem_id = ? ORDER BY hint_number", (problem_id,)
            )).fetchall()
            return [row[0] for row in rows]


async def record_problem_attempt(user_id: str, problem_id: int, answer: str,
                                 correct: bool, time_taken_seconds: int, hints_used: int) -> int:
    async with _lock:
        async with _connect() as con:
            row = await con.execute(
                "INSERT INTO problem_attempts (user_id, problem_id, submitted_answer, is_correct, time_taken_seconds, hints_used) "
                "VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                (str(user_id), problem_id, answer, int(correct), max(0, time_taken_seconds), max(0, hints_used)),
            )
            attempt_id = (await row.fetchone())[0]
            await con.execute("UPDATE problems SET use_count = use_count + 1, solve_count = solve_count + ? WHERE id = ?", (int(correct), problem_id))
            await con.commit()
            return attempt_id


async def get_problem_attempt_stats(problem_id: int) -> dict:
    async with _lock:
        async with _connect() as con:
            row = await (await con.execute(
                "SELECT count(*), coalesce(sum(is_correct), 0), coalesce(avg(time_taken_seconds), 0) "
                "FROM problem_attempts WHERE problem_id = ?", (problem_id,)
            )).fetchone()
            hint_row = await (await con.execute(
                "SELECT count(*), count(DISTINCT user_id) FROM problem_hint_views WHERE problem_id = ?", (problem_id,)
            )).fetchone()
    attempted, solved, avg_seconds = row
    hint_views, hint_users = hint_row
    return {"times_attempted": attempted, "times_solved": solved,
            "solve_rate": round(solved / attempted * 100, 1) if attempted else 0.0,
            "average_seconds": round(avg_seconds), "hints_revealed": hint_views,
            "users_used_hints": hint_users}


async def record_problem_hint_view(user_id: str, problem_id: int, hint_number: int) -> None:
    async with _lock:
        async with _connect() as con:
            await con.execute(
                "INSERT OR IGNORE INTO problem_hint_views (user_id, problem_id, hint_number) VALUES (?, ?, ?)",
                (str(user_id), problem_id, hint_number),
            )
            await con.commit()


async def get_problem_hint_view_count(user_id: str, problem_id: int) -> int:
    async with _lock:
        async with _connect() as con:
            row = await (await con.execute(
                "SELECT count(*) FROM problem_hint_views WHERE user_id = ? AND problem_id = ?", (str(user_id), problem_id)
            )).fetchone()
            return row[0]


async def record_problem_solution_view(user_id: str, problem_id: int) -> None:
    async with _lock:
        async with _connect() as con:
            await con.execute(
                "INSERT OR IGNORE INTO problem_solution_views (user_id, problem_id) VALUES (?, ?)",
                (str(user_id), problem_id),
            )
            await con.commit()


async def has_user_viewed_solution(user_id: str, problem_id: int) -> bool:
    async with _lock:
        async with _connect() as con:
            row = await (await con.execute(
                "SELECT 1 FROM problem_solution_views WHERE user_id = ? AND problem_id = ? LIMIT 1",
                (str(user_id), problem_id),
            )).fetchone()
            return bool(row)


async def has_user_solved_problem(user_id: str, problem_id: int) -> bool:
    uid = str(user_id)
    async with _lock:
        async with _connect() as con:
            row = await (await con.execute(
                "SELECT 1 FROM problem_attempts WHERE user_id = ? AND problem_id = ? AND is_correct = 1 "
                "UNION ALL "
                "SELECT 1 FROM problem_marks WHERE user_id = ? AND problem_id = ? AND status = 'solved' "
                "LIMIT 1",
                (uid, problem_id, uid, problem_id),
            )).fetchone()
            return bool(row)


async def set_problem_mark(user_id: str, problem_id: int, status: str) -> str:
    """
    Set personal MODS-style problem status ('solved', 'todo', 'skipped', or 'clear').
    Returns normalized final status ('solved', 'todo', 'skipped', or 'cleared').
    """
    norm = (status or "").strip().lower()
    if norm in ("clear", "none", "unmark", "remove"):
        async with _lock:
            async with _connect() as con:
                await con.execute(
                    "DELETE FROM problem_marks WHERE user_id = ? AND problem_id = ?",
                    (str(user_id), int(problem_id)),
                )
                await con.commit()
        return "cleared"
    if norm not in ("solved", "todo", "skipped"):
        raise ValueError("Status must be one of: `solved`, `todo`, `skipped`, or `clear`.")
    async with _lock:
        async with _connect() as con:
            await con.execute(
                """INSERT INTO problem_marks (user_id, problem_id, status, updated_at)
                   VALUES (?, ?, ?, datetime('now'))
                   ON CONFLICT(user_id, problem_id) DO UPDATE SET
                       status = excluded.status,
                       updated_at = datetime('now')""",
                (str(user_id), int(problem_id), norm),
            )
            await con.commit()
    return norm


async def get_problem_marks(user_id: str, status: str | None = None,
                            limit: int = 10, offset: int = 0) -> tuple[list[dict], int]:
    """Return paginated marked problems for a user filtered by optional status."""
    uid = str(user_id)
    where = ["m.user_id = ?"]
    params: list = [uid]
    if status:
        norm = status.strip().lower()
        if norm not in ("solved", "todo", "skipped"):
            raise ValueError("Status must be `solved`, `todo`, or `skipped`.")
        where.append("m.status = ?")
        params.append(norm)
    predicate = " AND ".join(where)
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            total_row = await (await con.execute(
                f"SELECT count(*) FROM problem_marks m WHERE {predicate}",
                params,
            )).fetchone()
            total = int(total_row[0]) if total_row else 0
            rows = await (await con.execute(
                f"SELECT p.*, m.status AS mark_status, m.updated_at AS marked_at "
                f"FROM problem_marks m "
                f"JOIN problems p ON p.id = m.problem_id "
                f"WHERE {predicate} "
                f"ORDER BY m.updated_at DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            )).fetchall()
            items = [dict(r) for r in rows]
            await _attach_sources_conn(con, items)
            return items, total


async def get_user_unrated_solved(user_id: str, limit: int = 10) -> tuple[list[dict], int]:
    """Return problems solved by user (auto-graded or marked solved) that they haven't rated yet."""
    uid = str(user_id)
    solved_union = (
        "SELECT problem_id FROM problem_attempts WHERE user_id = ? AND is_correct = 1 "
        "UNION "
        "SELECT problem_id FROM problem_marks WHERE user_id = ? AND status = 'solved'"
    )
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            total_row = await (await con.execute(
                f"SELECT count(*) FROM ({solved_union}) s "
                f"JOIN problems p ON p.id = s.problem_id "
                f"WHERE NOT EXISTS (SELECT 1 FROM problem_ratings pr WHERE pr.problem_id = p.id AND pr.user_id = ?)",
                (uid, uid, uid),
            )).fetchone()
            total = int(total_row[0]) if total_row else 0
            rows = await (await con.execute(
                f"SELECT p.* FROM ({solved_union}) s "
                f"JOIN problems p ON p.id = s.problem_id "
                f"WHERE NOT EXISTS (SELECT 1 FROM problem_ratings pr WHERE pr.problem_id = p.id AND pr.user_id = ?) "
                f"ORDER BY p.id ASC LIMIT ?",
                (uid, uid, uid, limit),
            )).fetchall()
            return [dict(r) for r in rows], total


async def pick_mock_problems(
    *,
    user_id: str | None = None,
    subject: str | None = None,
    min_difficulty: int = 1,
    max_difficulty: int = 10,
    count: int = 5,
    diverse_topics: bool = True,
    category: str | None = "theory",
) -> list[dict]:
    """
    Pick up to `count` distinct unsolved problems sorted easiest-to-hardest for a mock set.
    When `diverse_topics=True` and no single topic is locked, aims to spread across topics first.
    """
    where_clauses = ["CAST(p.difficulty AS INTEGER) BETWEEN ? AND ?"]
    params: list = [int(min_difficulty), int(max_difficulty)]
    if subject:
        where_clauses.append("p.subject = ?")
        params.append(subject.lower())
    if category:
        where_clauses.append("LOWER(COALESCE(p.category, 'theory')) = ?")
        params.append(_normalize_category(category))
    base_where = " AND ".join(where_clauses)
    target_n = max(1, min(10, int(count)))

    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            if user_id:
                uid = str(user_id)
                rows = await (await con.execute(
                    f"SELECT p.* FROM problems p WHERE {base_where} "
                    f"AND NOT EXISTS (SELECT 1 FROM problem_attempts pa WHERE pa.problem_id = p.id AND pa.user_id = ? AND pa.is_correct = 1) "
                    f"AND NOT EXISTS (SELECT 1 FROM problem_marks pm WHERE pm.problem_id = p.id AND pm.user_id = ? AND pm.status IN ('solved', 'skipped'))",
                    params + [uid, uid],
                )).fetchall()
                pool = [dict(r) for r in rows]
                if len(pool) < target_n:
                    all_rows = await (await con.execute(
                        f"SELECT p.* FROM problems p WHERE {base_where}",
                        params,
                    )).fetchall()
                    seen = {p["id"] for p in pool}
                    extra = [dict(r) for r in all_rows if r["id"] not in seen]
                    random.shuffle(extra)
                    pool.extend(extra)
            else:
                rows = await (await con.execute(f"SELECT p.* FROM problems p WHERE {base_where}", params)).fetchall()
                pool = [dict(r) for r in rows]

            if not pool:
                return []

            random.shuffle(pool)
            if diverse_topics and not subject and len(pool) > target_n:
                picked: list[dict] = []
                seen_subjects: set[str] = set()
                remainder: list[dict] = []
                for p in pool:
                    subj = p.get("subject") or ""
                    if subj not in seen_subjects and len(picked) < target_n:
                        seen_subjects.add(subj)
                        picked.append(p)
                    else:
                        remainder.append(p)
                if len(picked) < target_n:
                    picked.extend(remainder[: target_n - len(picked)])
            else:
                picked = pool[:target_n]

            picked.sort(key=lambda p: (int(p.get("difficulty") or 5), int(p["id"])))
            await _attach_sources_conn(con, picked)
            await _attach_parts_conn(con, picked)
            return picked


async def list_problem_v2(*, subject: str | None = None, difficulty: int | None = None,
                          problem_type: str | None = None, search: str | None = None,
                          user_id: str | None = None, solved: bool | None = None,
                          source: str | None = None, source_problem: str | None = None,
                          category: str | None = None,
                          limit: int = 5, offset: int = 0, random_order: bool = False) -> tuple[list[dict], int]:
    where, params = ["1=1"], []
    if subject:
        where.append("p.subject = ?"); params.append(subject.lower())
    if difficulty:
        where.append("CAST(p.difficulty AS INTEGER) = ?"); params.append(int(difficulty))
    if problem_type:
        where.append("p.problem_type = ?"); params.append(problem_type)
    if category:
        where.append("LOWER(COALESCE(p.category, 'theory')) = ?"); params.append(_normalize_category(category))
    if source and source_problem:
        where.append(
            "(EXISTS (SELECT 1 FROM problem_sources ps WHERE ps.problem_id = p.id "
            "AND LOWER(ps.source) = LOWER(?) AND LOWER(COALESCE(ps.source_problem, '')) = LOWER(?)) "
            "OR (LOWER(p.source) = LOWER(?) AND LOWER(COALESCE(p.source_problem, '')) = LOWER(?)))"
        )
        params.extend([source.strip(), source_problem.strip(), source.strip(), source_problem.strip()])
    elif source:
        where.append(
            "(EXISTS (SELECT 1 FROM problem_sources ps WHERE ps.problem_id = p.id AND LOWER(ps.source) = LOWER(?)) "
            "OR LOWER(p.source) = LOWER(?))"
        )
        params.extend([source.strip(), source.strip()])
    elif source_problem:
        where.append(
            "(EXISTS (SELECT 1 FROM problem_sources ps WHERE ps.problem_id = p.id AND LOWER(COALESCE(ps.source_problem, '')) = LOWER(?)) "
            "OR LOWER(COALESCE(p.source_problem, '')) = LOWER(?))"
        )
        params.extend([source_problem.strip(), source_problem.strip()])
    if search:
        where.append("(p.latex_text LIKE ? OR p.subject LIKE ?)"); params.extend([f"%{search}%", f"%{search}%"])
    if user_id and solved is not None:
        where.append(("EXISTS" if solved else "NOT EXISTS") + " (SELECT 1 FROM problem_attempts a WHERE a.problem_id=p.id AND a.user_id=? AND a.is_correct=1)")
        params.append(str(user_id))
    predicate = " AND ".join(where)
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            total = (await (await con.execute(f"SELECT count(*) FROM problems p WHERE {predicate}", params)).fetchone())[0]
            ordering = "RANDOM()" if random_order else "p.id DESC"
            rows = await (await con.execute(
                f"SELECT p.* FROM problems p WHERE {predicate} ORDER BY {ordering} LIMIT ? OFFSET ?", params + [limit, offset]
            )).fetchall()
            items = [dict(row) for row in rows]
            await _attach_sources_conn(con, items)
            await _attach_parts_conn(con, items)
            return items, total


async def get_my_problem_history(user_id: str, limit: int = 5, offset: int = 0) -> tuple[list[dict], int]:
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            total = (await (await con.execute("SELECT count(*) FROM problem_attempts WHERE user_id=?", (str(user_id),))).fetchone())[0]
            rows = await (await con.execute(
                "SELECT a.*, p.subject, p.difficulty, p.problem_type FROM problem_attempts a "
                "JOIN problems p ON p.id=a.problem_id WHERE a.user_id=? ORDER BY a.id DESC LIMIT ? OFFSET ?",
                (str(user_id), limit, offset),
            )).fetchall()
            return [dict(row) for row in rows], total


# ── Duel solution & dispute ticket helpers ───────────────────────────────────

async def save_duel_solution(duel_id: int, solution: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as con:
            await con.execute(
                "UPDATE duels SET winner_solution = ?, solution_submitted_at = ?, solution_status = 'submitted' WHERE id = ?",
                (solution, now, duel_id),
            )
            await con.commit()


async def create_duel_ticket(duel_id: int, disputed_by: str, reason: str) -> int:
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            row = await (await con.execute("SELECT * FROM duels WHERE id = ?", (duel_id,))).fetchone()
            if not row:
                raise ValueError("Duel not found")
            d = dict(row)
            cur = await con.execute(
                "INSERT INTO duel_tickets (duel_id, challenger_id, opponent_id, disputed_by, problem_id, winner_solution, reason) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
                (duel_id, d["challenger_id"], d["opponent_id"], str(disputed_by), d["problem_id"], d.get("winner_solution"), reason),
            )
            tid = (await cur.fetchone())[0]
            await con.execute(
                "UPDATE duels SET solution_status = 'disputed' WHERE id = ?",
                (duel_id,),
            )
            await con.commit()
            return tid


async def get_open_duel_tickets() -> list[dict]:
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            rows = await (await con.execute(
                "SELECT t.*, p.latex_text as problem_latex, p.answer_latex as problem_answer, p.subject "
                "FROM duel_tickets t "
                "LEFT JOIN problems p ON p.id = t.problem_id "
                "WHERE t.status = 'open' ORDER BY t.id ASC"
            )).fetchall()
            return [dict(r) for r in rows]


async def get_duel_ticket(ticket_id: int) -> dict | None:
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            row = await (await con.execute(
                "SELECT t.*, p.latex_text as problem_latex, p.answer_latex as problem_answer, p.subject "
                "FROM duel_tickets t "
                "LEFT JOIN problems p ON p.id = t.problem_id "
                "WHERE t.id = ?",
                (ticket_id,),
            )).fetchone()
            return dict(row) if row else None


async def resolve_duel_ticket(ticket_id: int, resolved_by: str, status: str, note: str = "") -> dict | None:
    now = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            row = await (await con.execute("SELECT * FROM duel_tickets WHERE id = ? AND status = 'open'", (ticket_id,))).fetchone()
            if not row:
                return None
            ticket = dict(row)
            cur = await con.execute(
                "UPDATE duel_tickets SET status = ?, resolved_by = ?, resolution_note = ?, resolved_at = ? WHERE id = ? AND status = 'open'",
                (status, str(resolved_by), note, now, ticket_id),
            )
            if cur.rowcount == 0:
                return None
            await con.execute(
                "UPDATE duels SET solution_status = ? WHERE id = ?",
                (status, ticket["duel_id"]),
            )
            await con.commit()
            ticket["status"] = status
            ticket["resolved_by"] = str(resolved_by)
            ticket["resolution_note"] = note
            ticket["resolved_at"] = now
            return ticket


# ── Readable JSON and SQL Export / Import ────────────────────────────────────

async def export_problems_to_json(filepath: Path | str | None = None) -> list[dict]:
    """
    Exports all problems, options, and hints to JSON with 3 batch queries instead of 2N+1 queries.
    Saves formatted JSON (indent=2) to PROBLEMS_JSON_PATH.
    """
    target_path = Path(filepath) if filepath else PROBLEMS_JSON_PATH
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            p_rows = await (await con.execute("SELECT * FROM problems ORDER BY id ASC")).fetchall()
            if not p_rows:
                problems_data = []
            else:
                opt_rows = await (await con.execute(
                    "SELECT problem_id, option_key, option_text FROM problem_options ORDER BY problem_id, option_key ASC"
                )).fetchall()
                options_map: dict[int, dict[str, str]] = {}
                for r in opt_rows:
                    options_map.setdefault(r["problem_id"], {})[r["option_key"]] = r["option_text"]

                hint_rows = await (await con.execute(
                    "SELECT problem_id, hint_number, hint_text FROM problem_hints ORDER BY problem_id, hint_number ASC"
                )).fetchall()
                hints_map: dict[int, list[str]] = {}
                for r in hint_rows:
                    hints_map.setdefault(r["problem_id"], []).append(r["hint_text"])

                src_rows = await (await con.execute(
                    "SELECT problem_id, source, source_problem FROM problem_sources ORDER BY problem_id, id ASC"
                )).fetchall()
                sources_map: dict[int, list[dict]] = {}
                for r in src_rows:
                    sources_map.setdefault(r["problem_id"], []).append({
                        "source": r["source"],
                        "source_problem": r["source_problem"],
                    })

                part_rows = await (await con.execute(
                    "SELECT * FROM problem_parts ORDER BY problem_id ASC, part_order ASC"
                )).fetchall()
                parts_map: dict[int, list[dict]] = {}
                for r in part_rows:
                    pr = _format_part_row(r)
                    part_export: dict[str, Any] = {
                        "part_order": pr["part_order"],
                        "label": pr["part_label"],
                        "statement": pr["statement"],
                        "problem_type": pr["problem_type"],
                        "final_answer": pr["final_answer"],
                        "official_solution": pr["official_solution"],
                        "hints": pr["hints"],
                    }
                    if pr["options"]:
                        part_export["options"] = pr["options"]
                    if pr.get("correct_option"):
                        part_export["correct_option"] = pr["correct_option"]
                    if pr.get("numeric_answer") is not None:
                        part_export["numeric_answer"] = pr["numeric_answer"]
                    if pr.get("numeric_tolerance") is not None:
                        part_export["numeric_tolerance"] = pr["numeric_tolerance"]
                    if pr.get("numeric_unit"):
                        part_export["numeric_unit"] = pr["numeric_unit"]
                    if pr.get("image_url"):
                        part_export["image_url"] = pr["image_url"]
                    if pr.get("solution_image_url"):
                        part_export["solution_image_url"] = pr["solution_image_url"]
                    if pr.get("points") is not None:
                        part_export["points"] = pr["points"]
                    parts_map.setdefault(int(pr["problem_id"]), []).append(part_export)

                problems_data = []
                for prow in p_rows:
                    p = dict(prow)
                    pid = p["id"]
                    try:
                        diff_val = int(p["difficulty"])
                    except (ValueError, TypeError):
                        diff_val = p.get("difficulty")

                    p_sources = sources_map.get(pid) or [{
                        "source": p.get("source") or "Original",
                        "source_problem": p.get("source_problem"),
                    }]
                    p_parts = parts_map.get(pid, [])
                    item = {
                        "id": pid,
                        "statement": p.get("latex_text") or "",
                        "subject": p.get("subject") or "general",
                        "category": _normalize_category(p.get("category")),
                        "difficulty": diff_val,
                        "problem_type": p.get("problem_type") or ("multipart" if p_parts else "subjective"),
                        "is_multipart": bool(p_parts or p.get("is_multipart")),
                        "final_answer": p.get("answer_latex") or "",
                        "official_solution": p.get("official_solution") or "",
                        "options": options_map.get(pid, {}),
                        "correct_option": p.get("correct_option"),
                        "numeric_answer": p.get("numeric_answer"),
                        "numeric_tolerance": p.get("numeric_tolerance"),
                        "numeric_unit": p.get("numeric_unit"),
                        "hints": hints_map.get(pid, []),
                        "optical_image_enabled": bool(p.get("optical_image_enabled", 0)),
                        "image_url": p.get("image_url"),
                        "solution_image_url": p.get("solution_image_url"),
                        "source": p_sources[0]["source"],
                        "source_problem": p_sources[0]["source_problem"],
                        "sources": p_sources,
                        "created_by": str(p.get("created_by") or ""),
                        "created_at": str(p.get("created_at") or ""),
                        "use_count": p.get("use_count", 0),
                        "solve_count": p.get("solve_count", 0),
                    }
                    if p_parts:
                        item["parts"] = p_parts
                    problems_data.append(item)

    json_content = json.dumps(problems_data, indent=2, ensure_ascii=False)
    def _write_json():
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(json_content, encoding="utf-8")
    await asyncio.to_thread(_write_json)
    return problems_data


async def export_problems_to_sql(filepath: Path | str | None = None, problems_data: list[dict] | None = None) -> str:
    """
    Exports all problems, options, hints, sources, and subparts to a human-readable SQL file containing
    clean INSERT statements. Reuses pre-fetched problems_data when provided.
    """
    target_path = Path(filepath) if filepath else PROBLEMS_SQL_PATH
    if problems_data is None:
        problems_data = await export_problems_to_json(filepath=None)

    lines = [
        "-- NSEP Bot Problems Readable SQL Dump",
        f"-- Generated at: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}",
        "-- You can inspect or execute these statements in any SQLite/SQL viewer.",
        "",
        "BEGIN TRANSACTION;",
        ""
    ]

    def esc(val):
        if val is None:
            return "NULL"
        if isinstance(val, (int, float)):
            return str(val)
        if isinstance(val, bool):
            return "1" if val else "0"
        s = str(val).replace("'", "''")
        return f"'{s}'"

    for p in problems_data:
        p_parts = p.get("parts") or []
        is_mp = 1 if (p_parts or p.get("is_multipart")) else 0
        cat = _normalize_category(p.get("category"))
        lines.append(
            f"INSERT OR REPLACE INTO problems (id, latex_text, answer_latex, subject, difficulty, use_count, solve_count, created_by, created_at, problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance, numeric_unit, optical_image_enabled, image_url, solution_image_url, source, source_problem, category, is_multipart) VALUES ("
            f"{p['id']}, {esc(p['statement'])}, {esc(p['final_answer'])}, {esc(p['subject'])}, {esc(p['difficulty'])}, {p['use_count']}, {p['solve_count']}, {esc(p['created_by'])}, {esc(p['created_at'])}, {esc(p['problem_type'])}, {esc(p['official_solution'])}, {esc(p['correct_option'])}, {esc(p['numeric_answer'])}, {esc(p['numeric_tolerance'])}, {esc(p['numeric_unit'])}, {1 if p['optical_image_enabled'] else 0}, {esc(p['image_url'])}, {esc(p.get('solution_image_url'))}, {esc(p.get('source'))}, {esc(p.get('source_problem'))}, {esc(cat)}, {is_mp});"
        )

        if p.get("options"):
            for key, opt_text in p["options"].items():
                lines.append(
                    f"INSERT OR REPLACE INTO problem_options (problem_id, option_key, option_text) VALUES ({p['id']}, {esc(key)}, {esc(opt_text)});"
                )

        if p.get("hints"):
            for h_idx, hint_text in enumerate(p["hints"], 1):
                lines.append(
                    f"INSERT OR REPLACE INTO problem_hints (problem_id, hint_number, hint_text) VALUES ({p['id']}, {h_idx}, {esc(hint_text)});"
                )
        for s_entry in (p.get("sources") or []):
            s_name = s_entry.get("source") or "Original"
            s_num = s_entry.get("source_problem")
            lines.append(
                f"INSERT OR IGNORE INTO problem_sources (problem_id, source, source_problem) VALUES ({p['id']}, {esc(s_name)}, {esc(s_num)});"
            )
        for pr_idx, pr in enumerate(p_parts, 1):
            p_opts_json = json.dumps(pr["options"], ensure_ascii=False) if pr.get("options") else None
            p_hints_json = json.dumps(pr["hints"], ensure_ascii=False) if pr.get("hints") else None
            lines.append(
                "INSERT OR REPLACE INTO problem_parts (problem_id, part_order, part_label, statement, problem_type, final_answer, options_json, correct_option, numeric_answer, numeric_tolerance, numeric_unit, official_solution, hints_json, image_url, solution_image_url, points) VALUES ("
                f"{p['id']}, {int(pr.get('part_order') or pr_idx)}, {esc(pr.get('label') or pr.get('part_label') or f'({pr_idx})')}, "
                f"{esc(pr.get('statement') or '')}, {esc(pr.get('problem_type') or 'subjective')}, {esc(pr.get('final_answer') or '')}, "
                f"{esc(p_opts_json)}, {esc(pr.get('correct_option'))}, {esc(pr.get('numeric_answer'))}, {esc(pr.get('numeric_tolerance'))}, "
                f"{esc(pr.get('numeric_unit'))}, {esc(pr.get('official_solution') or '')}, {esc(p_hints_json)}, "
                f"{esc(pr.get('image_url'))}, {esc(pr.get('solution_image_url'))}, {esc(pr.get('points'))});"
            )
        lines.append("")

    lines.append("COMMIT;")
    lines.append("")

    sql_content = "\n".join(lines)
    def _write_sql():
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(sql_content, encoding="utf-8")
    await asyncio.to_thread(_write_sql)
    return sql_content


async def import_problems_from_json_with_ids(filepath: Path | str | None = None) -> list[int]:
    """Imports problems from a JSON file into SQLite, returning the list of inserted problem IDs."""
    target_path = Path(filepath) if filepath else PROBLEMS_JSON_PATH
    if not target_path.exists():
        return []

    try:
        content = await asyncio.to_thread(target_path.read_text, encoding="utf-8")
        data = json.loads(content)
        if not isinstance(data, list):
            data = [data]
    except Exception as exc:
        print(f"[Problem Import] Error parsing JSON: {exc}")
        return []

    inserted_ids: list[int] = []
    async with _lock:
        async with _connect() as con:
            for item in data:
                if not isinstance(item, dict):
                    continue
                statement = item.get("statement") or item.get("latex_text") or ""
                final_answer = item.get("final_answer") or item.get("answer_latex") or ""
                subject = str(item.get("subject", "mechanics")).lower().strip() or "mechanics"
                category = _normalize_category(item.get("category"))
                raw_parts = item.get("parts") if isinstance(item.get("parts"), list) else None
                is_multipart = 1 if (raw_parts or item.get("is_multipart")) else 0
                try:
                    diff_int = max(1, min(10, int(item.get("difficulty", 5))))
                except (ValueError, TypeError):
                    diff_int = 5
                difficulty = str(diff_int)
                problem_type = str(item.get("problem_type", "multipart" if raw_parts else "subjective")).lower().strip()
                if problem_type not in ("subjective", "mcq", "numerical", "multipart"):
                    problem_type = "multipart" if raw_parts else "subjective"
                if raw_parts and problem_type == "subjective":
                    problem_type = "multipart"
                official_solution = item.get("official_solution", "")
                created_by = str(item.get("created_by", "bulk_import"))
                created_at = item.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                use_count = 0  # Reset on import
                solve_count = 0  # Reset on import
                correct_option = item.get("correct_option")
                numeric_answer = item.get("numeric_answer")
                numeric_tolerance = item.get("numeric_tolerance")
                numeric_unit = item.get("numeric_unit")
                from utils import sanitize_image_ref
                optical = int(bool(item.get("optical_image_enabled", False)))
                image_url = sanitize_image_ref(item.get("image_url"))
                solution_image_url = sanitize_image_ref(item.get("solution_image_url"))
                source_pairs = _normalize_sources_list(
                    sources=item.get("sources") if isinstance(item.get("sources"), list) else None,
                    source=item.get("source"),
                    source_problem=item.get("source_problem"),
                )
                source, source_problem = source_pairs[0]

                requested_id = item.get("id")
                use_explicit_id = False
                if isinstance(requested_id, int) and requested_id >= 1:
                    exists = await (await con.execute("SELECT 1 FROM problems WHERE id = ?", (requested_id,))).fetchone()
                    if not exists:
                        use_explicit_id = True

                if use_explicit_id:
                    cur = await con.execute(
                        "INSERT INTO problems (id, latex_text, answer_latex, subject, difficulty, use_count, solve_count, created_by, created_at, problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance, numeric_unit, optical_image_enabled, image_url, solution_image_url, source, source_problem, category, is_multipart) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                        (requested_id, statement, final_answer, subject, difficulty, use_count, solve_count, created_by, created_at, problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance, numeric_unit, optical, image_url, solution_image_url, source, source_problem, category, is_multipart)
                    )
                    pid = (await cur.fetchone())[0]
                    seq_row = await (await con.execute("SELECT seq FROM sqlite_sequence WHERE name = 'problems'")).fetchone()
                    if not seq_row:
                        await con.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('problems', ?)", (pid,))
                    elif pid > seq_row[0]:
                        await con.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'problems'", (pid,))
                else:
                    cur = await con.execute(
                        "INSERT INTO problems (latex_text, answer_latex, subject, difficulty, use_count, solve_count, created_by, created_at, problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance, numeric_unit, optical_image_enabled, image_url, solution_image_url, source, source_problem, category, is_multipart) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                        (statement, final_answer, subject, difficulty, use_count, solve_count, created_by, created_at, problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance, numeric_unit, optical, image_url, solution_image_url, source, source_problem, category, is_multipart)
                    )
                    pid = (await cur.fetchone())[0]
                inserted_ids.append(pid)

                await con.execute("DELETE FROM problem_options WHERE problem_id = ?", (pid,))
                opts = item.get("options")
                if isinstance(opts, dict):
                    for k, val in opts.items():
                        await con.execute(
                            "INSERT INTO problem_options (problem_id, option_key, option_text) VALUES (?, ?, ?)",
                            (pid, k.upper(), str(val))
                        )
                elif isinstance(opts, list):
                    for idx, val in enumerate(opts):
                        k = chr(65 + idx)
                        text = val.get("text") if isinstance(val, dict) else str(val)
                        key = val.get("key", k) if isinstance(val, dict) else k
                        await con.execute(
                            "INSERT INTO problem_options (problem_id, option_key, option_text) VALUES (?, ?, ?)",
                            (pid, key.upper(), text)
                        )

                await con.execute("DELETE FROM problem_hints WHERE problem_id = ?", (pid,))
                hints = item.get("hints") or []
                for h_idx, hint in enumerate(hints[:3], 1):
                    h_text = hint.get("text") if isinstance(hint, dict) else str(hint)
                    await con.execute(
                        "INSERT INTO problem_hints (problem_id, hint_number, hint_text) VALUES (?, ?, ?)",
                        (pid, h_idx, h_text)
                    )

                await _sync_problem_sources_conn(con, pid, source_pairs)
                if raw_parts:
                    await _sync_problem_parts_conn(con, pid, raw_parts)

            await con.commit()

    await sync_problems_to_files()
    return inserted_ids


async def import_problems_from_json(filepath: Path | str | None = None) -> int:
    """Imports problems from a JSON file into SQLite, auto-assigning IDs and ignoring unsafe parameters."""
    ids = await import_problems_from_json_with_ids(filepath)
    return len(ids)


def _write_daily_backup(problems_data: list[dict], keep_days: int = 14) -> None:
    """Write at most one JSON snapshot per UTC day under backups/ and prune older files."""
    if not problems_data:
        return
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    target = BACKUPS_DIR / f"problems_{today}.json"
    if not target.exists():
        target.write_text(json.dumps(problems_data, indent=2, ensure_ascii=False), encoding="utf-8")
    snapshots = sorted(BACKUPS_DIR.glob("problems_*.json"), key=lambda p: p.name)
    for old in snapshots[:-keep_days]:
        try:
            old.unlink()
        except Exception:
            pass


async def sync_problems_to_files():
    """Syncs the current state of problems in the database to readable JSON, SQL, and a daily local backup."""
    try:
        data = await export_problems_to_json()
        await export_problems_to_sql(problems_data=data)
        await asyncio.to_thread(_write_daily_backup, data)
    except Exception as e:
        try:
            from bot_logger import log_event
            log_event("BACKUP", f"Failed to sync problems to file: {e}", level="WARNING")
        except Exception:
            print(f"[Problem Sync] Warning: failed to sync problems to file: {e}")


# ── Profile stats helpers ───────────────────────────────────────────────────

async def get_user_problems_solved(user_id: str) -> int:
    async with _lock:
        async with _connect() as db:
            row = await db.execute(
                "SELECT COUNT(DISTINCT problem_id) FROM problem_attempts WHERE user_id = ? AND is_correct = 1",
                (str(user_id),)
            )
            res = await row.fetchone()
            return res[0] if res else 0


async def get_user_hints_taken(user_id: str) -> int:
    async with _lock:
        async with _connect() as db:
            row = await db.execute(
                "SELECT COUNT(*) FROM problem_hint_views WHERE user_id = ?",
                (str(user_id),)
            )
            res = await row.fetchone()
            return res[0] if res else 0


async def get_user_problems_attempted(user_id: str) -> int:
    async with _lock:
        async with _connect() as db:
            row = await db.execute(
                "SELECT COUNT(DISTINCT problem_id) FROM problem_attempts WHERE user_id = ?",
                (str(user_id),)
            )
            res = await row.fetchone()
            return res[0] if res else 0


get_user_problem_solved_count = get_user_problems_solved
get_user_hint_taken_count = get_user_hints_taken


async def get_user_summary_stats(user_id: str) -> dict:
    """Fetches solved (attempts + marked solved), attempted, hints taken, and to-do count."""
    uid = str(user_id)
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute("""
                SELECT
                    (SELECT COUNT(*) FROM (
                        SELECT problem_id FROM problem_attempts WHERE user_id = ? AND is_correct = 1
                        UNION
                        SELECT problem_id FROM problem_marks WHERE user_id = ? AND status = 'solved'
                    )),
                    (SELECT COUNT(DISTINCT problem_id) FROM problem_attempts WHERE user_id = ?),
                    (SELECT COUNT(*) FROM problem_hint_views WHERE user_id = ?),
                    (SELECT COUNT(*) FROM problem_marks WHERE user_id = ? AND status = 'todo')
            """, (uid, uid, uid, uid, uid))).fetchone()
            if not row:
                return {"solved": 0, "attempted": 0, "hints": 0, "todo": 0}
            return {
                "solved": row[0] or 0,
                "attempted": row[1] or 0,
                "hints": row[2] or 0,
                "todo": row[3] or 0,
            }


async def bulk_register_users(user_ids: list[str]) -> int:
    """Bulk register users in one atomic batch query."""
    if not user_ids:
        return 0
    async with _lock:
        async with _connect() as db:
            cur = await db.executemany(
                "INSERT OR IGNORE INTO users (discord_id) VALUES (?)",
                [(str(uid),) for uid in user_ids]
            )
            await db.commit()
            return cur.rowcount


async def update_problem_image(problem_id: int, image_url: str) -> bool:
    async with _lock:
        async with _connect() as con:
            cursor = await con.execute(
                "UPDATE problems SET image_url = ?, optical_image_enabled = 1 WHERE id = ?",
                (image_url, problem_id)
            )
            await con.commit()
            success = cursor.rowcount > 0
    if success:
        await sync_problems_to_files()
    return success


async def get_problem_by_source(source: str, source_problem: str) -> dict | None:
    s_clean = source.strip()
    sp_clean = source_problem.strip()
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            cursor = await con.execute(
                "SELECT p.* FROM problems p "
                "WHERE EXISTS ("
                "  SELECT 1 FROM problem_sources ps "
                "  WHERE ps.problem_id = p.id AND LOWER(ps.source) = LOWER(?) AND LOWER(COALESCE(ps.source_problem, '')) = LOWER(?)"
                ") OR (LOWER(p.source) = LOWER(?) AND LOWER(COALESCE(p.source_problem, '')) = LOWER(?)) "
                "LIMIT 1",
                (s_clean, sp_clean, s_clean, sp_clean),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            result = dict(row)
            await _attach_sources_conn(con, [result])
            await _attach_parts_conn(con, [result])
            return result


async def get_hardest_problem_by_source(source: str) -> dict | None:
    """Return a hardest single problem matching the given source (highest difficulty, lowest solve rate)."""
    s_clean = source.strip().lower()
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            cursor = await con.execute(
                "SELECT p.* FROM problems p "
                "WHERE (EXISTS ("
                "  SELECT 1 FROM problem_sources ps "
                "  WHERE ps.problem_id = p.id AND LOWER(ps.source) LIKE ?"
                ") OR LOWER(COALESCE(p.source, '')) LIKE ?) "
                "AND LOWER(COALESCE(p.source_problem, '')) NOT LIKE '%paper%' "
                "ORDER BY CAST(REPLACE(LOWER(COALESCE(p.difficulty, '0')), 'd', '') AS INTEGER) DESC, "
                "  (CASE WHEN p.use_count > 0 THEN CAST(p.solve_count AS REAL) / p.use_count ELSE 0.0 END) ASC, "
                "  RANDOM() "
                "LIMIT 1",
                (f"%{s_clean}%", f"%{s_clean}%"),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            result = dict(row)
            await _attach_sources_conn(con, [result])
            await _attach_parts_conn(con, [result])
            return result


async def remove_problem_image(problem_id: int) -> bool:
    async with _lock:
        async with _connect() as con:
            cursor = await con.execute(
                "UPDATE problems SET image_url = NULL, optical_image_enabled = 0 WHERE id = ?",
                (problem_id,)
            )
            await con.commit()
            success = cursor.rowcount > 0
    if success:
        await sync_problems_to_files()
    return success


async def update_problem_solution_image(problem_id: int, image_url: str) -> bool:
    async with _lock:
        async with _connect() as con:
            cursor = await con.execute(
                "UPDATE problems SET solution_image_url = ? WHERE id = ?",
                (image_url, problem_id)
            )
            await con.commit()
            success = cursor.rowcount > 0
    if success:
        await sync_problems_to_files()
    return success


async def rate_problem(user_id: str, problem_id: int, rating: int) -> bool:
    if not 1 <= rating <= 10:
        raise ValueError("Rating must be between 1 and 10")
    async with _lock:
        async with _connect() as db:
            exists = await db.execute("SELECT 1 FROM problems WHERE id = ?", (problem_id,))
            if not await exists.fetchone():
                raise ValueError(f"Problem #{problem_id} not found")
            await db.execute(
                """INSERT INTO problem_ratings(user_id, problem_id, rating, rated_at, updated_at)
                   VALUES(?, ?, ?, datetime('now'), datetime('now'))
                   ON CONFLICT(user_id, problem_id) DO UPDATE SET
                       rating = excluded.rating,
                       updated_at = datetime('now')""",
                (str(user_id), problem_id, rating)
            )
            await db.commit()
    return True


async def get_problem_rating_stats(problem_id: int) -> dict:
    async with _lock:
        async with _connect() as db:
            rows = await (await db.execute(
                "SELECT rating FROM problem_ratings WHERE problem_id = ? ORDER BY rating ASC",
                (problem_id,)
            )).fetchall()
    ratings = [r[0] for r in rows]
    count = len(ratings)
    med = round(float(statistics.median(ratings)), 2) if ratings else 0.0
    return {"rating_count": count, "median_rating": med, "average_rating": med}


async def get_next_curated_day(curate_type: str = "daily") -> int:
    """Return the next auto-incremented sequence number (previous max + 1) for a curated series."""
    if curate_type not in ('daily', 'weekly', 'monthly'):
        raise ValueError("Invalid curate type")
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(
                "SELECT COALESCE(MAX(sequence_id), 0) FROM curated_problems WHERE curate_type = ?",
                (curate_type,),
            )).fetchone()
            return int(row[0] if row and row[0] is not None else 0) + 1


async def get_latest_curated_problem(curate_type: str = "daily") -> dict | None:
    """Return the most recent curated problem (highest sequence_id) for the given series."""
    if curate_type not in ('daily', 'weekly', 'monthly'):
        raise ValueError("Invalid curate type")
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                """SELECT p.*, c.curate_type, c.sequence_id as day_id, c.curated_by
                   FROM curated_problems c
                   JOIN problems p ON p.id = c.problem_id
                   WHERE c.curate_type = ?
                   ORDER BY c.sequence_id DESC
                   LIMIT 1""",
                (curate_type,),
            )).fetchone()
            if not row:
                return None
            result = dict(row)
            await _attach_sources_conn(db, [result])
            await _attach_parts_conn(db, [result])
            return result


async def publish_new_daily_problem(
    *,
    statement: str,
    subject: str,
    difficulty: int,
    problem_type: str,
    final_answer: str,
    official_solution: str,
    created_by: str,
    options: list[str] | None = None,
    correct_option: str | None = None,
    numeric_answer: float | None = None,
    numeric_tolerance: float | None = None,
    numeric_unit: str | None = None,
    hints: list[str] | None = None,
    optical_image_enabled: bool = False,
    image_url: str | None = None,
    solution_image_url: str | None = None,
    source: str | None = None,
    source_problem: str | None = None,
    sources: list[Any] | None = None,
    category: str = "theory",
    parts: list[dict] | None = None,
) -> tuple[int, int]:
    """
    Atomically create a brand-new problem (rejecting duplicate statements/sources)
    and register it as the next daily problem (previous day + 1).
    Returns (problem_id, day_number).
    """
    clean_stmt = (statement or "").strip()
    if not clean_stmt:
        raise ValueError("Problem statement cannot be empty.")

    async with _lock:
        async with _connect() as con:
            if not clean_stmt.startswith("[Image-based problem"):
                dup = await (await con.execute(
                    "SELECT id FROM problems WHERE LOWER(TRIM(latex_text)) = LOWER(TRIM(?)) LIMIT 1",
                    (clean_stmt,),
                )).fetchone()
                if dup:
                    raise ValueError(
                        f"This problem already exists in the database as Problem #{dup[0]}. "
                        "Daily curation only accepts brand-new problems."
                    )

            pid = await _insert_problem_conn(
                con,
                statement=clean_stmt,
                subject=subject,
                difficulty=difficulty,
                problem_type=problem_type,
                final_answer=final_answer,
                official_solution=official_solution,
                created_by=created_by,
                options=options,
                correct_option=correct_option,
                numeric_answer=numeric_answer,
                numeric_tolerance=numeric_tolerance,
                numeric_unit=numeric_unit,
                hints=hints,
                optical_image_enabled=optical_image_enabled,
                image_url=image_url,
                solution_image_url=solution_image_url,
                source=source,
                source_problem=source_problem,
                sources=sources,
                problem_id=None,
                category=category,
                parts=parts,
            )

            seq_row = await (await con.execute(
                "SELECT COALESCE(MAX(sequence_id), 0) FROM curated_problems WHERE curate_type = 'daily'"
            )).fetchone()
            next_day = int(seq_row[0] if seq_row and seq_row[0] is not None else 0) + 1

            await con.execute(
                "INSERT INTO curated_problems (problem_id, curate_type, sequence_id, curated_by) "
                "VALUES (?, 'daily', ?, ?)",
                (pid, next_day, str(created_by)),
            )
            await con.commit()

    await sync_problems_to_files()
    return pid, next_day


async def curate_problem(problem_id: int, curate_type: str, sequence_id: int, curated_by: str) -> int:
    """Curate a problem for daily, weekly, or monthly schedule."""
    if curate_type not in ('daily', 'weekly', 'monthly'):
        raise ValueError("Invalid curate type")
    async with _lock:
        async with _connect() as db:
            await db.execute(
                """INSERT INTO curated_problems(problem_id, curate_type, sequence_id, curated_by)
                   VALUES(?, ?, ?, ?)
                   ON CONFLICT(curate_type, sequence_id) DO UPDATE SET
                       problem_id = excluded.problem_id,
                       curated_by = excluded.curated_by,
                       curated_at = datetime('now')""",
                (problem_id, curate_type, sequence_id, str(curated_by))
            )
            await db.commit()
    return sequence_id


async def get_curated_problem(curate_type: str, sequence_id: int) -> dict | None:
    """Get curated problem by type and sequence id (e.g. daily day 104)."""
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                """SELECT p.*, c.curate_type, c.sequence_id as day_id, c.curated_by
                   FROM curated_problems c
                   JOIN problems p ON p.id = c.problem_id
                   WHERE c.curate_type = ? AND c.sequence_id = ?""",
                (curate_type, sequence_id)
            )).fetchone()
            if not row:
                return None
            result = dict(row)
            await _attach_sources_conn(db, [result])
            await _attach_parts_conn(db, [result])
            return result


# ── Problem Bookmarks ────────────────────────────────────────────────────────

async def is_problem_bookmarked(user_id: str, problem_id: int) -> bool:
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(
                "SELECT 1 FROM problem_bookmarks WHERE user_id = ? AND problem_id = ?",
                (str(user_id), problem_id),
            )).fetchone()
            return row is not None


async def toggle_problem_bookmark(user_id: str, problem_id: int) -> bool:
    """Toggle a bookmark for (user_id, problem_id). Returns True if bookmarked, False if removed."""
    uid = str(user_id)
    async with _lock:
        async with _connect() as db:
            row = await (await db.execute(
                "SELECT 1 FROM problem_bookmarks WHERE user_id = ? AND problem_id = ?",
                (uid, problem_id),
            )).fetchone()
            if row is not None:
                await db.execute(
                    "DELETE FROM problem_bookmarks WHERE user_id = ? AND problem_id = ?",
                    (uid, problem_id),
                )
                await db.commit()
                return False
            await db.execute(
                "INSERT INTO problem_bookmarks (user_id, problem_id) VALUES (?, ?)",
                (uid, problem_id),
            )
            await db.commit()
            return True


async def get_user_bookmarks(user_id: str, limit: int = 10, offset: int = 0) -> tuple[list[dict], int]:
    """Return paginated bookmarked problems along with total bookmark count."""
    uid = str(user_id)
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            total_row = await (await db.execute(
                "SELECT count(*) FROM problem_bookmarks WHERE user_id = ?",
                (uid,),
            )).fetchone()
            total = total_row[0] if total_row else 0
            rows = await (await db.execute(
                """SELECT p.*, b.created_at AS bookmarked_at,
                          EXISTS(
                              SELECT 1 FROM problem_attempts pa
                              WHERE pa.user_id = ? AND pa.problem_id = p.id AND pa.is_correct = 1
                          ) AS is_solved
                   FROM problem_bookmarks b
                   JOIN problems p ON p.id = b.problem_id
                   WHERE b.user_id = ?
                   ORDER BY b.created_at DESC
                   LIMIT ? OFFSET ?""",
                (uid, uid, limit, offset),
            )).fetchall()
            items = [dict(r) for r in rows]
            await _attach_sources_conn(db, items)
            return items, total


# ── Duel Matchmaking Queue ───────────────────────────────────────────────────

def _parse_iso_age_seconds(ts_str: str | None, now_ts: float) -> float:
    if not ts_str:
        return 999999.0
    try:
        clean_ts = str(ts_str).replace("Z", "+00:00").strip()
        dt = datetime.fromisoformat(clean_ts) if "T" in clean_ts else datetime.strptime(clean_ts, "%Y-%m-%d %H:%M:%S")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return now_ts - dt.timestamp()
    except Exception:
        return 999999.0


async def _purge_expired_queue_conn(db: aiosqlite.Connection, max_age_seconds: int = 900) -> list[dict]:
    now_ts = datetime.now(timezone.utc).timestamp()
    db.row_factory = aiosqlite.Row
    rows = await (await db.execute("SELECT * FROM duel_queue")).fetchall()
    expired = [dict(r) for r in rows if _parse_iso_age_seconds(r["joined_at"], now_ts) > max_age_seconds]
    if expired:
        ids = [e["user_id"] for e in expired]
        placeholders = ",".join("?" * len(ids))
        await db.execute(f"DELETE FROM duel_queue WHERE user_id IN ({placeholders})", ids)
        await db.commit()
    return expired


async def join_or_match_duel_queue(
    user_id: str,
    channel_id: str,
    guild_id: str,
    subject_filter: str | None,
    min_difficulty: int,
    max_difficulty: int,
    best_of: int,
    elo_snapshot: int,
    max_age_seconds: int = 900,
) -> dict:
    """
    Atomically try to pair user with a compatible queued opponent in the same guild.
    Returns {'matched': True, 'opponent': dict, 'subject_filter': ..., 'min_difficulty': int, 'max_difficulty': int, 'best_of': int}
    or {'matched': False}.
    """
    uid = str(user_id)
    gid = str(guild_id)
    now_iso = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            await _purge_expired_queue_conn(db, max_age_seconds=max_age_seconds)

            candidates = await (await db.execute(
                "SELECT q.* FROM duel_queue q WHERE q.guild_id = ? AND q.user_id != ? AND q.best_of = ? "
                "AND NOT EXISTS (SELECT 1 FROM duels d WHERE (d.challenger_id = q.user_id OR d.opponent_id = q.user_id) "
                "AND d.status IN ('active', 'solution_pending'))",
                (gid, uid, int(best_of)),
            )).fetchall()

            best_candidate = None
            best_score = None
            best_topic = None
            best_min_d = min_difficulty
            best_max_d = max_difficulty

            for row in candidates:
                c = dict(row)
                ov_min = max(int(min_difficulty), int(c["min_difficulty"]))
                ov_max = min(int(max_difficulty), int(c["max_difficulty"]))
                if ov_min > ov_max:
                    continue

                c_topic = c.get("subject_filter")
                if subject_filter == c_topic:
                    matched_topic = subject_filter
                elif subject_filter is None:
                    matched_topic = c_topic
                elif c_topic is None:
                    matched_topic = subject_filter
                else:
                    continue

                rank = (abs(int(c.get("elo_snapshot") or 1000) - int(elo_snapshot)), c.get("joined_at") or "")
                if best_score is None or rank < best_score:
                    best_score = rank
                    best_candidate = c
                    best_topic = matched_topic
                    best_min_d = ov_min
                    best_max_d = ov_max

            if best_candidate:
                await db.execute(
                    "DELETE FROM duel_queue WHERE user_id IN (?, ?)",
                    (uid, str(best_candidate["user_id"])),
                )
                await db.commit()
                return {
                    "matched": True,
                    "opponent": best_candidate,
                    "subject_filter": best_topic,
                    "min_difficulty": best_min_d,
                    "max_difficulty": best_max_d,
                    "best_of": int(best_of),
                }

            await db.execute(
                """INSERT INTO duel_queue
                   (user_id, channel_id, guild_id, subject_filter, min_difficulty, max_difficulty, best_of, elo_snapshot, joined_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                       channel_id = excluded.channel_id,
                       guild_id = excluded.guild_id,
                       subject_filter = excluded.subject_filter,
                       min_difficulty = excluded.min_difficulty,
                       max_difficulty = excluded.max_difficulty,
                       best_of = excluded.best_of,
                       elo_snapshot = excluded.elo_snapshot,
                       joined_at = excluded.joined_at""",
                (uid, str(channel_id), gid, subject_filter, int(min_difficulty), int(max_difficulty),
                 int(best_of), int(elo_snapshot), now_iso),
            )
            await db.commit()
            return {"matched": False}


async def leave_duel_queue(user_id: str) -> bool:
    uid = str(user_id)
    async with _lock:
        async with _connect() as db:
            cur = await db.execute("DELETE FROM duel_queue WHERE user_id = ?", (uid,))
            await db.commit()
            return cur.rowcount > 0


async def get_duel_queue_entry(user_id: str, max_age_seconds: int = 900) -> dict | None:
    uid = str(user_id)
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            await _purge_expired_queue_conn(db, max_age_seconds=max_age_seconds)
            row = await (await db.execute("SELECT * FROM duel_queue WHERE user_id = ?", (uid,))).fetchone()
            return dict(row) if row else None


async def get_guild_queue_snapshot(guild_id: str, max_age_seconds: int = 900) -> list[dict]:
    gid = str(guild_id)
    async with _lock:
        async with _connect() as db:
            db.row_factory = aiosqlite.Row
            await _purge_expired_queue_conn(db, max_age_seconds=max_age_seconds)
            rows = await (await db.execute(
                "SELECT * FROM duel_queue WHERE guild_id = ? ORDER BY joined_at ASC",
                (gid,),
            )).fetchall()
            return [dict(r) for r in rows]


# ── Pending Problem Verification Queue ───────────────────────────────────────

async def create_pending_problem(
    *,
    statement: str,
    subject: str,
    difficulty: int,
    problem_type: str,
    final_answer: str,
    official_solution: str,
    created_by: str,
    options: list[str] | None = None,
    correct_option: str | None = None,
    numeric_answer: float | None = None,
    numeric_tolerance: float | None = None,
    numeric_unit: str | None = None,
    hints: list[str] | None = None,
    optical_image_enabled: bool = False,
    image_url: str | None = None,
    solution_image_url: str | None = None,
    source: str | None = None,
    source_problem: str | None = None,
    sources: list[Any] | None = None,
    custom_problem_id: int | None = None,
    category: str = "theory",
    parts: list[dict] | None = None,
) -> int:
    """Queue a newly proposed problem into pending_problems for verifier approval."""
    clean_category = _normalize_category(category)
    clean_parts = _normalize_parts_list(parts) if parts else None
    if clean_parts and problem_type == "subjective":
        problem_type = "multipart"
    clean_pairs = _normalize_sources_list(sources=sources, source=source, source_problem=source_problem)
    primary_source, primary_num = clean_pairs[0]
    final_answer, correct_option, clean_hints, clean_source, clean_source_prob = _validate_and_prepare_problem(
        problem_type=problem_type,
        difficulty=difficulty,
        final_answer=final_answer,
        options=options,
        correct_option=correct_option,
        numeric_answer=numeric_answer,
        numeric_tolerance=numeric_tolerance,
        hints=hints,
        source=primary_source,
        source_problem=primary_num,
        problem_id=custom_problem_id,
        parts=clean_parts,
    )
    stored_img = image_url if (optical_image_enabled or image_url) else None
    opts_json = json.dumps([o.strip() for o in options]) if options else None
    hints_json = json.dumps(clean_hints) if clean_hints else None
    sources_json = json.dumps([{"source": s_name, "source_problem": s_num} for s_name, s_num in clean_pairs])
    parts_json = json.dumps(clean_parts, ensure_ascii=False) if clean_parts else None

    async with _lock:
        async with _connect() as con:
            if custom_problem_id is not None:
                exists_live = await (await con.execute(
                    "SELECT 1 FROM problems WHERE id = ?", (int(custom_problem_id),)
                )).fetchone()
                if exists_live:
                    raise ValueError(f"Problem #{int(custom_problem_id)} already exists.")
                exists_pend = await (await con.execute(
                    "SELECT id FROM pending_problems WHERE custom_problem_id = ? AND status = 'pending'",
                    (int(custom_problem_id),),
                )).fetchone()
                if exists_pend:
                    raise ValueError(f"Custom Problem ID #{int(custom_problem_id)} is already pending review (Submission #{exists_pend[0]}).")

            await _check_duplicate_sources_conn(con, clean_pairs, check_pending=True)

            row = await con.execute(
                """INSERT INTO pending_problems (
                       custom_problem_id, latex_text, answer_latex, official_solution, subject, difficulty,
                       problem_type, options_json, correct_option, numeric_answer, numeric_tolerance, numeric_unit,
                       hints_json, optical_image_enabled, image_url, solution_image_url, source, source_problem, sources_json, created_by, category, parts_json
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
                (
                    int(custom_problem_id) if custom_problem_id is not None else None,
                    statement,
                    final_answer,
                    official_solution,
                    subject.lower(),
                    int(difficulty),
                    problem_type,
                    opts_json,
                    correct_option,
                    numeric_answer,
                    numeric_tolerance,
                    numeric_unit,
                    hints_json,
                    int(optical_image_enabled),
                    stored_img,
                    solution_image_url,
                    clean_source,
                    clean_source_prob,
                    sources_json,
                    str(created_by),
                    clean_category,
                    parts_json,
                ),
            )
            pend_id = (await row.fetchone())[0]
            await con.commit()
            return pend_id


async def get_pending_problem(pending_id: int) -> dict | None:
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            row = await (await con.execute("SELECT * FROM pending_problems WHERE id = ?", (pending_id,))).fetchone()
            return dict(row) if row else None


async def list_pending_problems(status: str = "pending", limit: int = 20) -> list[dict]:
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            rows = await (await con.execute(
                "SELECT * FROM pending_problems WHERE status = ? ORDER BY id ASC LIMIT ?",
                (status, limit),
            )).fetchall()
            return [dict(r) for r in rows]


async def get_pending_problems_page(status: str = "pending", limit: int = 10, offset: int = 0) -> tuple[list[dict], int]:
    """Return a page of pending problems ordered oldest to newest along with total count."""
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            total_row = await (await con.execute(
                "SELECT count(*) FROM pending_problems WHERE status = ?",
                (status,),
            )).fetchone()
            total = total_row[0] if total_row else 0
            rows = await (await con.execute(
                "SELECT * FROM pending_problems WHERE status = ? ORDER BY id ASC LIMIT ? OFFSET ?",
                (status, limit, offset),
            )).fetchall()
            return [dict(r) for r in rows], total


async def count_user_pending_problems(user_id: str) -> int:
    """Count pending unverified submissions created by a specific user."""
    async with _lock:
        async with _connect() as con:
            row = await (await con.execute(
                "SELECT count(*) FROM pending_problems WHERE created_by = ? AND status = 'pending'",
                (str(user_id),),
            )).fetchone()
            return int(row[0]) if row else 0


async def delete_pending_problem(pending_id: int) -> bool:
    """Remove a pending submission (used to roll back failed #verifiers delivery)."""
    async with _lock:
        async with _connect() as con:
            cur = await con.execute("DELETE FROM pending_problems WHERE id = ? AND status = 'pending'", (pending_id,))
            await con.commit()
            return cur.rowcount > 0


async def approve_pending_problem(pending_id: int, reviewer_id: str) -> tuple[dict, int]:
    """Atomically verify a pending submission, insert it into problems, and sync files."""
    now = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            row = await (await con.execute(
                "SELECT * FROM pending_problems WHERE id = ?",
                (pending_id,),
            )).fetchone()
            if not row:
                raise ValueError(f"Pending submission #{pending_id} not found.")
            pend = dict(row)
            if pend["status"] != "pending":
                raise ValueError(f"Submission #{pending_id} was already {pend['status']}.")

            options = json.loads(pend["options_json"]) if pend.get("options_json") else None
            hints = json.loads(pend["hints_json"]) if pend.get("hints_json") else []
            sources = json.loads(pend["sources_json"]) if pend.get("sources_json") else None
            parts = json.loads(pend["parts_json"]) if pend.get("parts_json") else None
            live_pid = await _insert_problem_conn(
                con,
                statement=pend["latex_text"],
                subject=pend["subject"],
                difficulty=int(pend["difficulty"]),
                problem_type=pend["problem_type"],
                final_answer=pend["answer_latex"],
                official_solution=pend.get("official_solution") or "",
                created_by=pend["created_by"],
                options=options,
                correct_option=pend.get("correct_option"),
                numeric_answer=pend.get("numeric_answer"),
                numeric_tolerance=pend.get("numeric_tolerance"),
                numeric_unit=pend.get("numeric_unit"),
                hints=hints,
                optical_image_enabled=bool(pend.get("optical_image_enabled")),
                image_url=pend.get("image_url"),
                solution_image_url=pend.get("solution_image_url"),
                source=pend.get("source"),
                source_problem=pend.get("source_problem"),
                sources=sources,
                problem_id=pend.get("custom_problem_id"),
                category=pend.get("category") or "theory",
                parts=parts,
            )
            await con.execute(
                "UPDATE pending_problems SET status = 'verified', reviewed_by = ?, reviewed_at = ?, verified_problem_id = ? WHERE id = ?",
                (str(reviewer_id), now, live_pid, pending_id),
            )
            await con.commit()
    await sync_problems_to_files()
    return pend, live_pid


async def reject_pending_problem(pending_id: int, reviewer_id: str, reason: str) -> dict:
    """Atomically mark a pending submission as rejected with reason."""
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValueError("A rejection reason is required.")
    now = datetime.now(timezone.utc).isoformat()
    async with _lock:
        async with _connect() as con:
            con.row_factory = aiosqlite.Row
            row = await (await con.execute(
                "SELECT * FROM pending_problems WHERE id = ?",
                (pending_id,),
            )).fetchone()
            if not row:
                raise ValueError(f"Pending submission #{pending_id} not found.")
            pend = dict(row)
            if pend["status"] != "pending":
                raise ValueError(f"Submission #{pending_id} was already {pend['status']}.")
            await con.execute(
                "UPDATE pending_problems SET status = 'rejected', reviewed_by = ?, review_reason = ?, reviewed_at = ? WHERE id = ?",
                (str(reviewer_id), clean_reason, now, pending_id),
            )
            await con.commit()
            pend["status"] = "rejected"
            pend["reviewed_by"] = str(reviewer_id)
            pend["review_reason"] = clean_reason
            pend["reviewed_at"] = now
            return pend




