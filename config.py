import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

# ── Bot Identity ──

# .env uses DISCORD_BOT_TOKEN (see .env.example / SETUP.txt); DISCORD_TOKEN is
# accepted too for backwards compatibility if you had it set another way.
DISCORD_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "") or os.getenv("DISCORD_TOKEN", "")
GUILD_ID = int(os.getenv("GUILD_ID", "0"))

# ── Channel / Role IDs ──
MOD_CHANNEL_ID = int(os.getenv("MOD_CHANNEL_ID", "0"))
VERIFIERS_CHANNEL_ID = int(os.getenv("VERIFIERS_CHANNEL_ID", "0"))
VERIFIERS_ROLE_ID = int(os.getenv("VERIFIERS_ROLE_ID", "0"))
BOT_PINGS_CHANNEL_ID = int(os.getenv("BOT_PINGS_CHANNEL_ID", "0"))
DAILY_CHANNEL_ID = int(os.getenv("DAILY_CHANNEL_ID", "0"))
DAILY_ROLE_ID = int(os.getenv("DAILY_ROLE_ID", "0"))
REPORTS_CHANNEL_ID = int(os.getenv("REPORTS_CHANNEL_ID", "0"))
FIXERS_ROLE_ID = int(os.getenv("FIXERS_ROLE_ID", "0"))
BOT_LOG_CHANNEL_ID = int(os.getenv("BOT_LOG_CHANNEL_ID", "0"))
BOT_LOG_CHANNEL_NAME = os.getenv("BOT_LOG_CHANNEL_NAME", "botlog_bot").strip() or "botlog_bot"
LOG_COMMANDS = os.getenv("LOG_COMMANDS", "true").strip().lower() in ("1", "true", "yes", "on")
SYNC_COMMANDS_ON_STARTUP = os.getenv("SYNC_COMMANDS_ON_STARTUP", "true").strip().lower() in ("1", "true", "yes", "on")
ADMIN_ROLE_IDS = [
    int(r) for r in os.getenv("ADMIN_ROLE_IDS", "").split(",") if r.strip()
]

# ── Bot Command Allowlist (for automated testing) ──
ALLOW_BOT_COMMANDS = os.getenv("ALLOW_BOT_COMMANDS", "false").strip().lower() in ("1", "true", "yes", "on")
ALLOWED_BOT_IDS = {
    int(r.strip()) for r in os.getenv("ALLOWED_BOT_IDS", "").split(",") if r.strip().isdigit()
}

# ── Elo Constants ──
DEFAULT_ELO = 1000
K_FACTOR_LOW = 40
K_FACTOR_HIGH = 20
ELO_MATCH_THRESHOLD = 15  # matches below this get K=40

# ── Duel Constants ──
DUEL_EXPIRY_SECONDS = 3600  # 1 hour
MAX_ATTEMPTS = 3
COUNTDOWN_SECONDS = 10

# ── Paths ──
ASSETS_DIR = BASE_DIR / "assets"
COUNTDOWN_DIR = ASSETS_DIR / "countdown"
DIAGRAMS_DIR = ASSETS_DIR / "diagrams"
TEMP_DIR = BASE_DIR / "temp"
LATEX_DIR = TEMP_DIR / "latex"
DB_PATH = TEMP_DIR / "nsep.db"
BACKUPS_DIR = BASE_DIR / "backups"
PROBLEMS_JSON_PATH = BASE_DIR / "problems.json"
PROBLEMS_SQL_PATH = BASE_DIR / "problems.sql"


for d in [ASSETS_DIR, COUNTDOWN_DIR, DIAGRAMS_DIR, TEMP_DIR, LATEX_DIR, BACKUPS_DIR]:
    d.mkdir(parents=True, exist_ok=True)


