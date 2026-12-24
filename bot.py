import datetime
import difflib
import hashlib
import os
import random
import sys
import traceback
from pathlib import Path
import discord
from discord.ext import commands
import database as db
from bot_logger import log_event, setup_bot_logger

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent
for p in [str(PROJECT_ROOT), str(PROJECT_ROOT / "db")]:
    if p not in sys.path:
        sys.path.insert(0, p)
os.chdir(PROJECT_ROOT)

from config import (
    DISCORD_TOKEN, GUILD_ID, ALLOW_BOT_COMMANDS, ALLOWED_BOT_IDS,
    LOG_COMMANDS, SYNC_COMMANDS_ON_STARTUP, TEMP_DIR,
)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

@bot.event
async def on_ready():
        setup_bot_logger(bot)
        if getattr(bot, "_startup_done", False):
            log_event("GATEWAY", f"Reconnected as {bot.user}")
            return
        bot._startup_done = True
        log_event("STARTUP", "Initializing database and startup tasks")
        await db.init_db()
        await db.cleanup_stale_duels()
        member_ids = [
            str(m.id)
            for guild in bot.guilds
            for m in guild.members
            if not m.bot
        ]
        if member_ids:
            await db.bulk_register_users(member_ids)
        if SYNC_COMMANDS_ON_STARTUP:
            try:
                sig_items = sorted(
                    f"{c.name}:{c.description}:{getattr(c, 'default_permissions', None)}"
                    for c in bot.tree.get_commands()
                )
                guild_ids = sorted(g.id for g in bot.guilds)
                tree_hash = hashlib.sha256(
                    f"{GUILD_ID}|{guild_ids}|{'||'.join(sig_items)}".encode("utf-8")
                ).hexdigest()
                hash_file = TEMP_DIR / ".command_tree_hash"
                prev_hash = hash_file.read_text(encoding="utf-8").strip() if hash_file.exists() else ""

                if tree_hash == prev_hash:
                    log_event("STARTUP", f"Slash commands unchanged ({len(sig_items)} commands); skipped redundant sync")
                elif GUILD_ID:
                    synced_targets = []
                    target_ids = list({GUILD_ID, *guild_ids})
                    for gid in target_ids:
                        try:
                            guild_obj = discord.Object(id=gid)
                            bot.tree.copy_global_to(guild=guild_obj)
                            synced = await bot.tree.sync(guild=guild_obj)
                            synced_targets.append(f"{gid} ({len(synced)})")
                        except discord.Forbidden:
                            log_event("STARTUP", f"403 Forbidden syncing to guild {gid}; re-invite bot with applications.commands scope", level="WARNING")
                        except Exception as gexc:
                            log_event("STARTUP", f"Failed syncing guild {gid}: {gexc}", level="WARNING")
                    if synced_targets:
                        hash_file.write_text(tree_hash, encoding="utf-8")
                        log_event("STARTUP", f"Synced slash commands to guilds: {', '.join(synced_targets)}")
                else:
                    synced = await bot.tree.sync()
                    hash_file.write_text(tree_hash, encoding="utf-8")
                    log_event("STARTUP", f"Synced {len(synced)} slash commands globally")
            except Exception as exc:
                log_event("STARTUP", f"Slash sync error: {exc}", level="ERROR")
        else:
            log_event("STARTUP", "Skipped slash sync (SYNC_COMMANDS_ON_STARTUP=false)")
        log_event("STARTUP", f"Logged in as {bot.user} (guilds: {len(bot.guilds)}, registered members: {len(member_ids)})")

@bot.event
async def on_member_join(member: discord.Member):
    if not member.bot:
        await db.get_or_create_user(str(member.id), member.display_name)
        log_event("MEMBER", f"Joined: {member} ({member.id}) in {member.guild.name}")


@bot.event
async def on_command(ctx: commands.Context):
    if not LOG_COMMANDS:
        return
    loc = f"#{getattr(ctx.channel, 'name', 'DM')}"
    content = (ctx.message.content or "").replace("\n", " ")[:180]
    log_event("CMD", f"{ctx.author} ({ctx.author.id}) in {loc}: {content}")


@bot.event
async def on_interaction(interaction: discord.Interaction):
    if not LOG_COMMANDS:
        return
    if interaction.type == discord.InteractionType.application_command and interaction.command:
        loc = f"#{getattr(interaction.channel, 'name', 'DM')}"
        log_event("SLASH", f"{interaction.user} ({interaction.user.id}) in {loc}: /{interaction.command.qualified_name}")


@bot.event
async def on_error(event_method: str, *args, **kwargs):
    tb = traceback.format_exc()
    log_event("ERROR", f"Unhandled exception in event {event_method}:\n{tb}", level="ERROR")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        if bot.user and message.author.id == bot.user.id:
            return
        if not (ALLOW_BOT_COMMANDS or message.author.id in ALLOWED_BOT_IDS):
            return
        ctx = await bot.get_context(message)
        if ctx.prefix is not None:
            await bot.invoke(ctx)
        return
    await bot.process_commands(message)

@bot.event
async def on_command_error(ctx, error):
    orig = getattr(error, "original", error)
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"Missing required argument: `{error.param.name}`\nUsage: `{ctx.prefix}{ctx.command.name} {ctx.command.signature}`")
    elif isinstance(error, commands.BadArgument):
        await ctx.send(f"Invalid argument for `{ctx.command.name}`.\nUsage: `{ctx.prefix}{ctx.command.name} {ctx.command.signature}`")
    elif isinstance(error, commands.CommandNotFound):
        invoked = (ctx.invoked_with or "").strip().lower()
        if len(invoked) >= 3 and invoked.isalpha():
            candidates = sorted(COMMAND_HELP.keys() | COMMAND_HELP_ALIASES.keys())
            matches = difflib.get_close_matches(invoked, candidates, n=2, cutoff=0.72)
            if matches:
                hint = " or ".join(f"`{ctx.prefix}{m}`" for m in matches)
                try:
                    await ctx.send(f"Unknown command `{ctx.prefix}{invoked}`. Did you mean {hint}? (Run `{ctx.prefix}help` for all commands.)")
                except Exception:
                    pass
    else:
        tb = "".join(traceback.format_exception(type(orig), orig, orig.__traceback__))
        log_event("ERROR", f"Prefix cmd !{ctx.command} by {ctx.author} ({ctx.author.id}) failed: {orig}\n{tb[-900:]}", level="ERROR")
        try:
            await ctx.send(f"Command failed: {orig}")
        except Exception:
            pass


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    orig = getattr(error, "original", error)
    cmd_name = interaction.command.qualified_name if interaction.command else "unknown"
    tb = "".join(traceback.format_exception(type(orig), orig, orig.__traceback__))
    log_event("ERROR", f"Slash cmd /{cmd_name} by {interaction.user} ({interaction.user.id}) failed: {orig}\n{tb[-900:]}", level="ERROR")
    msg = f"Command failed: {orig}"
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        pass


def _build_help_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Command Reference",
        description=(
            "**Quick Start:** `!daily` | `!search 1 5 mech` | `!problem 1` | `!mark 1 todo`\n"
            "Run `!help <command>` (e.g. `!help search`, `!help addproblem`) for usage & examples."
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Problems and Practice",
        value=(
            "`!problem <id>` — Open a problem by exact ID\n"
            "`!search [d1] [d2] [topic]` — Random unsolved theory problem (D1-D10)\n"
            "`!experiment [d1] [d2] [topic]` — Random unsolved experimental problem\n"
            "`!cproblem [args]` — Filter theory problems by median community rating\n"
            "`!problems [topic] [page]` — Browse the problem bank\n"
            "`!source <name> [num]` — Find by any source (`!sources`)\n"
            "`!daily` (`!potd`), `!weekly`, `!monthly` — Curated sets\n"
            "`!mock [preset|count] [args]` — Practice mock set"
        ),
        inline=False,
    )
    embed.add_field(
        name="Tracking and Proposals",
        value=(
            "`!mark <id> <solved|todo|skipped|clear>` | `!mylist [status]`\n"
            "`!rate <id> <1-10>` | `!unrated` — Community ratings\n"
            "`!bookmark <id>` | `!bookmarks` — Saved problems\n"
            "`!myproblems` | `!problem_stats <id>` | `!curator <id>` | `!report`\n"
            "`!addproblem` (text) | `/addproblem`, `/addimageproblem`, `/addmcq`\n"
            "`!edit <id> <field> <value>` | `/addimage`, `/deleteimage`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Duels (1v1 Arena)",
        value=(
            "`!duel @user [bo3|bo5] [criteria]` | `!queue` | `!leavequeue`\n"
            "`!accept` | `!reject` | `!submit <ans>` | `!solution <steps>`\n"
            "`!draw` | `!resign` | `!cancel` | `!duelstatus` | `!duelhistory`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Profile and Rankings",
        value="`!profile [@user]` | `!elo [@user]` | `!lb`",
        inline=False,
    )
    embed.set_footer(text="Try !help <command> or !help topics | Admins: /adminhelp")
    return embed


COMMAND_HELP: dict[str, dict] = {
    "help": {
        "usage": "`!help [command]` or `/help [command]`",
        "desc": "Show the command overview or detailed help for one command.",
        "examples": "`!help search`\n`!help addproblem`\n`!help /mock`",
    },
    "problem": {
        "usage": "`!problem <id>` or `/problem <id>`",
        "desc": "Open a specific problem by its exact numeric ID (including interactive multi-part navigation).",
        "examples": "`!problem 1`\n`!problem 12`",
    },
    "search": {
        "usage": "`!search [min_diff] [max_diff] [topic]` or `/search`",
        "desc": "Pick a random unsolved **theory** problem in difficulty D1-D10 and optional topic. Use `!experiment` for experimental problems.",
        "examples": "`!search`\n`!search 3 7 mech`\n`!search d1 d5 em`\n`!search waves`",
        "notes": "Topics: `mech` (`m`), `thermo` (`th`), `em`, `waves` (`wo`), `modern` (`mp`), `shm`, `fluids` (`fl`), `gravitation` (`gr`), `exp`.",
    },
    "experiment": {
        "usage": "`!experiment [min_diff] [max_diff] [topic]` or `/experiment`",
        "desc": "Pick a random unsolved **experimental** problem in difficulty D1-D10 and optional topic.",
        "examples": "`!experiment`\n`!experiment 8 10`\n`!experiment 7 10 exp`",
        "aliases": "experimental, exp",
    },
    "cproblem": {
        "usage": "`!cproblem [min_diff max_diff] [min_rating] [topic]` or `/cproblem`",
        "desc": "Pick a random problem filtered by community median rating (0-10) and difficulty.",
        "examples": "`!cproblem 7`\n`!cproblem 4 8 mech`\n`!cproblem 5 9 7.5 em`",
    },
    "problems": {
        "usage": "`!problems [topic] [page]` or `/problems`",
        "desc": "Browse the problem bank (10 per page). Slash version also filters by type, difficulty, source, and keyword.",
        "examples": "`!problems`\n`!problems 2`\n`!problems mech 1`",
    },
    "source": {
        "usage": "`!source <source_name> [problem_number]` or `/source`",
        "desc": "Find a problem matching any of its attached sources (case-insensitive).",
        "examples": "`!source Irodov`\n`!source Irodov 1.19`\n`!source \"HC Verma\" 12`",
        "notes": "Use `!sources` to list approved source names.",
    },
    "sources": {
        "usage": "`!sources` or `/sources`",
        "desc": "List all approved problem sources.",
        "examples": "`!sources`",
    },
    "topics": {
        "usage": "`!help topics`",
        "desc": "Valid physics topics and short aliases accepted by `!search`, `!cproblem`, `!problems`, `!mock`, `!addproblem`, and `!edit`.",
        "notes": (
            "- `mechanics`: `m`, `mech`, `kinematics`, `rotational`, `nlm`, `wep`\n"
            "- `thermodynamics`: `th`, `thermo`, `ktg`, `heat`\n"
            "- `electromagnetism`: `em`, `electrodynamics`, `electrostatics`, `magnetism`\n"
            "- `waves_optics`: `wo`, `waves`, `optics`, `wave`\n"
            "- `modern_physics`: `mp`, `modern`, `quantum`, `nuclear`, `atomic`\n"
            "- `shm`: `shm`, `oscillations`, `oscillation`\n"
            "- `fluids`: `fl`, `fluid`, `hydrodynamics`\n"
            "- `gravitation`: `gr`, `gravity`\n"
            "- `experimental_physics`: `exp`, `experimental`, `errors`"
        ),
    },
    "daily": {
        "usage": "`!daily [day_id]` (alias: `!potd`) or `/daily`",
        "desc": "Open the latest curated daily problem (or a specific Day number).",
        "examples": "`!daily`\n`!potd`\n`!daily 1`",
        "aliases": "potd",
    },
    "weekly": {
        "usage": "`!weekly [week_id]` or `/weekly`",
        "desc": "Open this week's curated weekly problem (or a specific ISO week).",
        "examples": "`!weekly`\n`!weekly 42`",
    },
    "monthly": {
        "usage": "`!monthly [YYYYMM]` or `/monthly`",
        "desc": "Open this month's curated monthly problem (or a specific YYYYMM ID).",
        "examples": "`!monthly`\n`!monthly 202612`",
    },
    "mock": {
        "usage": "`!mock [ipho|inpho|nsep]` or `!mock [count] [min_diff] [max_diff] [topic]`",
        "desc": "Generate a practice mock set of unsolved problems sorted easiest to hardest (1-8 problems).",
        "examples": "`!mock ipho`\n`!mock inpho`\n`!mock nsep`\n`!mock 3 mech`\n`!mock 4 3 7 em`",
    },
    "mark": {
        "usage": "`!mark <id> [solved|todo|skipped|clear]` (shortcuts: `!todo <id>`, `!solved <id>`)",
        "desc": "Track your personal status on a problem. Solved problems unlock `!rate` and are skipped in `!search`.",
        "examples": "`!mark 5 todo`\n`!solved 5`\n`!mark 5 clear`",
        "aliases": "todo, solved",
    },
    "mylist": {
        "usage": "`!mylist [todo|solved|skipped] [page]` or `/mylist`",
        "desc": "View your personal To-Do, Solved, or Skipped list.",
        "examples": "`!mylist`\n`!mylist solved`\n`!mylist skipped 2`",
        "aliases": "todolist, marks",
    },
    "rate": {
        "usage": "`!rate <id> <1-10>` or `/rate`",
        "desc": "Rate a problem you have solved from 1 to 10. Community score uses median.",
        "examples": "`!rate 12 8`",
    },
    "unrated": {
        "usage": "`!unrated` or `/unrated`",
        "desc": "List up to 10 solved problems you have not rated yet.",
        "examples": "`!unrated`",
    },
    "bookmark": {
        "usage": "`!bookmark <id>` (aliases: `!save`, `!unbookmark`) or `/bookmark`",
        "desc": "Toggle a problem in your personal bookmarks.",
        "examples": "`!bookmark 7`\n`!save 7`",
        "aliases": "save, unbookmark",
    },
    "bookmarks": {
        "usage": "`!bookmarks [page]` (alias: `!saved`) or `/bookmarks`",
        "desc": "List your bookmarked problems.",
        "examples": "`!bookmarks`\n`!saved 2`",
        "aliases": "saved",
    },
    "myproblems": {
        "usage": "`!myproblems` or `/myproblems`",
        "desc": "Show your 10 most recent auto-graded problem attempts.",
        "examples": "`!myproblems`",
    },
    "problem_stats": {
        "usage": "`!problem_stats <id>` (alias: `!pstats`) or `/problem_stats`",
        "desc": "View attempts, solve rate, hint usage, and median community rating for a problem.",
        "examples": "`!problem_stats 4`\n`!pstats 4`",
        "aliases": "pstats",
    },
    "curator": {
        "usage": "`!curator <id>` or `/curator`",
        "desc": "Show who proposed a problem without pinging them.",
        "examples": "`!curator 4`",
    },
    "report": {
        "usage": "`!report <id> <reason>` or `/report`",
        "desc": "Flag a typo, wrong answer, or formatting issue for problem fixers.",
        "examples": "`!report 3 Final answer should be 2g, not g`",
    },
    "addproblem": {
        "usage": "`!addproblem <statement> | <answer or blank> | <solution> | <topic> | <diff> [| <sources>] [| <hints>]`",
        "desc": "Submit a problem directly in chat (no modal form needed) into `#verifiers` for review. Attach an image if needed.",
        "examples": (
            "`!addproblem A ball falls from height h. Find speed. | sqrt(2gh) | By energy conservation mgh=mv^2/2. | mech | D2 | Irodov #1.1; Krotov #1.2 | Use energy conservation`\n"
            "`!addproblem Prove Kepler's 2nd law. |  | Angular momentum r x p is conserved. | gr | D5`"
        ),
        "notes": "Multiple sources: separate with `;` (e.g. `Irodov #1.19; Krotov #2.4`). Multiple hints: separate with `;;` (up to 3). Blank answer marks it as Proof / Derivation. Slash `/addproblem` opens a form.",
        "aliases": "propose, submitproblem",
    },
    "addimageproblem": {
        "usage": "`/addimageproblem <image>` (or attach an image to `!addproblem`)",
        "desc": "Submit an image-based problem into `#verifiers`.",
        "examples": "`/addimageproblem image:diagram.png`",
    },
    "addmcq": {
        "usage": "`/addmcq`",
        "desc": "Open a form to submit a 4-option single- or multi-correct MCQ into `#verifiers`.",
        "examples": "`/addmcq`",
    },
    "edit": {
        "usage": "`!edit <id> <field> <new_value>` or `/edit`",
        "desc": "Edit a problem you proposed (or any problem if you have the Problem Fixers role).",
        "examples": "`!edit 1 difficulty D6`\n`!edit 1 topic em`\n`!edit 1 sources Irodov #1.19; Krotov #2.4`",
        "notes": "Fields: `statement`, `answer`, `solution`, `difficulty`, `topic`, `sources`.",
    },
    "addimage": {
        "usage": "`/addimage <problem_id> <image>`",
        "desc": "Attach or replace the diagram image on a problem you proposed (stored locally).",
        "examples": "`/addimage problem_id:3 image:circuit.png`",
    },
    "deleteimage": {
        "usage": "`/deleteimage <problem_id>`",
        "desc": "Remove the diagram image from a problem you proposed.",
        "examples": "`/deleteimage problem_id:3`",
    },
    "addsolutionimage": {
        "usage": "`/addsolutionimage <problem_id> <image>`",
        "desc": "Attach a solution image to a problem you proposed (stored locally).",
        "examples": "`/addsolutionimage problem_id:3 image:sol.png`",
    },
    "profile": {
        "usage": "`!profile [@user]` or `/profile`",
        "desc": "Show Duel Elo, matches played, solved/attempted counts, To-Do queue, and hints used.",
        "examples": "`!profile`\n`!profile @friend`",
    },
    "elo": {
        "usage": "`!elo [@user]` or `/elo`",
        "desc": "Show a player's Duel Elo rating, matches played, and K-factor.",
        "examples": "`!elo`",
    },
    "eloleaderboard": {
        "usage": "`!eloleaderboard` (aliases: `!lb`, `!leaderboard`) or `/eloleaderboard`",
        "desc": "Display the top 10 Duel Elo leaderboard.",
        "examples": "`!lb`",
        "aliases": "lb, leaderboard",
    },
    "duel": {
        "usage": "`!duel @opponent [bo3|bo5] [criteria]` (alias: `!challenge`) or `/duel`",
        "desc": "Challenge another member to a timed 1v1 auto-graded problem duel.",
        "examples": "`!duel @friend`\n`!duel @friend bo3 d3 d7 mech`",
        "aliases": "challenge",
    },
    "queue": {
        "usage": "`!queue [bo3|bo5] [criteria]` (alias: `!q`) or `/queue`",
        "desc": "Join the matchmaking queue for your preferred difficulty range, topic, and format.",
        "examples": "`!queue`\n`!queue bo3 4 8 em`",
        "aliases": "q",
    },
    "leavequeue": {
        "usage": "`!leavequeue` (aliases: `!lq`, `!unqueue`) or `/leavequeue`",
        "desc": "Leave the duel matchmaking queue.",
        "examples": "`!leavequeue`",
        "aliases": "lq, unqueue",
    },
    "queuestatus": {
        "usage": "`!queuestatus` (alias: `!qs`) or `/queuestatus`",
        "desc": "View players currently waiting in the matchmaking queue.",
        "examples": "`!qs`",
        "aliases": "qs",
    },
    "accept": {
        "usage": "`!accept` or `/accept`",
        "desc": "Accept your pending incoming duel challenge.",
        "examples": "`!accept`",
    },
    "reject": {
        "usage": "`!reject` (alias: `!decline`) or `/reject`",
        "desc": "Decline your pending incoming duel challenge.",
        "examples": "`!reject`",
        "aliases": "decline",
    },
    "submit": {
        "usage": "`!submit <answer>` or `/submit`",
        "desc": "Submit an answer during an active duel.",
        "examples": "`!submit 4.9 m/s`",
    },
    "solution": {
        "usage": "`!solution <steps>` or `/solution`",
        "desc": "Submit your step-by-step derivation after winning a duel.",
        "examples": "`!solution Using conservation of energy...`",
    },
    "draw": {
        "usage": "`!draw` or `/draw`",
        "desc": "Offer or accept a draw in an active duel.",
        "examples": "`!draw`",
    },
    "resign": {
        "usage": "`!resign` (alias: `!surrender`) or `/surrender`",
        "desc": "Forfeit your active duel.",
        "examples": "`!resign`",
        "aliases": "surrender",
    },
    "cancel": {
        "usage": "`!cancel` or `/cancel`",
        "desc": "Cancel an outgoing pending duel challenge.",
        "examples": "`!cancel`",
    },
    "duelstatus": {
        "usage": "`!duelstatus [@user]` (alias: `!dstatus`) or `/duel_status`",
        "desc": "Show status, round, score, and elapsed time for an active or pending duel.",
        "examples": "`!duelstatus`",
        "aliases": "dstatus, duel_status",
    },
    "duelhistory": {
        "usage": "`!duelhistory [@user]` (alias: `!dhistory`) or `/duel_history`",
        "desc": "Show the 10 most recent completed, cancelled, or expired duels.",
        "examples": "`!duelhistory`",
        "aliases": "dhistory, duel_history",
    },
}

COMMAND_HELP_ALIASES: dict[str, str] = {}
for _cmd_name, _info in COMMAND_HELP.items():
    for _al in _info.get("aliases", "").split(","):
        _al_clean = _al.strip().lower()
        if _al_clean:
            COMMAND_HELP_ALIASES[_al_clean] = _cmd_name

_ADMIN_COMMAND_HELP: dict[str, dict] = {
    "verify": {
        "usage": "`!verify <submission_id>` or `/verify`",
        "desc": "Approve a pending submission from `#verifiers` and publish it to the problem bank.",
        "examples": "`!verify 4`",
    },
    "unverify": {
        "usage": "`!unverify <submission_id> <reason>` or `/unverify`",
        "desc": "Decline a pending submission and ping the proposer in `#bot-pings` with the reason.",
        "examples": "`!unverify 4 Missing boundary condition in solution`",
    },
    "unverified": {
        "usage": "`!unverified [page]` (alias: `!pending`) or `/unverified`",
        "desc": "List the 10 oldest pending submissions awaiting review.",
        "examples": "`!unverified`\n`!pending 2`",
        "aliases": "pending",
    },
    "deletesource": {
        "usage": "`!deletesource <name> [delete_problems=false]` or `/deletesource`",
        "desc": "Remove an approved source. When deleting problems, multi-source problems simply unlink that source.",
        "examples": "`!deletesource \"Mock 2025\"`",
        "aliases": "removesource",
    },
}


def _can_see_admin_help(user: discord.abc.User | discord.Member) -> bool:
    if getattr(user, "guild_permissions", None) and user.guild_permissions.administrator:
        return True
    role_names = {r.name.lower().replace("_", " ").replace("-", " ").strip() for r in getattr(user, "roles", [])}
    return any(n in role_names for n in ("verifier", "verifiers", "problem verifier", "problem verifiers"))


def _build_command_help_embed(raw_name: str, user: discord.abc.User | discord.Member) -> discord.Embed | str:
    key = raw_name.strip().lower().lstrip("!/")
    canonical = COMMAND_HELP_ALIASES.get(key, key)
    info = COMMAND_HELP.get(canonical)
    title_name = f"!{canonical}"
    if info is None:
        if key == "pending":
            key = "unverified"
        elif key == "removesource":
            key = "deletesource"
        if key in _ADMIN_COMMAND_HELP:
            if not _can_see_admin_help(user):
                return f"No public help entry for `{raw_name}`. Run `!help` for public commands (admins: `/adminhelp`)."
            info = _ADMIN_COMMAND_HELP[key]
            title_name = f"!{key} (Verifier / Admin)"
        else:
            return f"No help entry found for `{raw_name}`. Run `!help` to see all available commands."

    embed = discord.Embed(title=f"Help — {title_name}", description=info["desc"], color=discord.Color.blurple())
    embed.add_field(name="Usage", value=info["usage"], inline=False)
    if info.get("aliases"):
        embed.add_field(name="Aliases", value=", ".join(f"`{a.strip()}`" for a in info["aliases"].split(",")), inline=False)
    if info.get("examples"):
        embed.add_field(name="Examples", value=info["examples"], inline=False)
    if info.get("notes"):
        embed.add_field(name="Notes", value=info["notes"], inline=False)
    return embed


@bot.tree.command(name="help", description="Show commands or detailed help for one command")
@discord.app_commands.describe(command="Optional command name (e.g. search, addproblem, mock)")
async def slash_help(interaction: discord.Interaction, command: str = None):
    if command:
        res = _build_command_help_embed(command, interaction.user)
        if isinstance(res, str):
            return await interaction.response.send_message(res, ephemeral=True)
        return await interaction.response.send_message(embed=res, ephemeral=True)
    await interaction.response.send_message(embed=_build_help_embed(), ephemeral=True)


@bot.command(name="help")
async def cmd_help(ctx, command: str = None):
    """Show all commands or detailed help for a command. Usage: !help [command]"""
    if command:
        res = _build_command_help_embed(command, ctx.author)
        if isinstance(res, str):
            return await ctx.send(res)
        return await ctx.send(embed=res)
    await ctx.send(embed=_build_help_embed())


@bot.command(name="sync")
async def cmd_sync(ctx):
    """Force-sync slash commands to this server (Admin only)."""
    if not ctx.guild or not getattr(ctx.author, "guild_permissions", None) or not ctx.author.guild_permissions.administrator:
        return await ctx.send("Only server administrators can run `!sync`.")
    try:
        guild_obj = discord.Object(id=ctx.guild.id)
        bot.tree.copy_global_to(guild=guild_obj)
        synced = await bot.tree.sync(guild=guild_obj)
        log_event("SYNC", f"Manual !sync in guild {ctx.guild.id} synced {len(synced)} commands")
        await ctx.send(f"Synced **{len(synced)}** slash commands to this server. Press `Ctrl+R` in Discord if they don't appear immediately.")
    except discord.Forbidden:
        await ctx.send("403 Forbidden: re-invite the bot with both `bot` and `applications.commands` OAuth2 scopes.")
    except Exception as exc:
        await ctx.send(f"Sync failed: `{exc}`")


BIOLOGY_FACTS = [
    "Octopuses have three hearts: two pump blood to the gills, and one pumps it to the rest of the body.",
    "Human DNA stretched out from just one cell is about 2 meters long, yet it packs neatly into a microscopic nucleus.",
    "Bananas are botanically berries, while strawberries are not.",
    "Your liver is the only human internal organ capable of regenerating lost tissue from as little as 25% of its mass.",
    "Mitochondria carry their own small circular DNA, separate from the DNA in a cell's nucleus.",
    "A single mature oak tree can release more than 400 liters of water vapor into the air on a warm summer day through transpiration.",
    "Sharks have been around for over 400 million years—older than trees and Saturn's rings.",
    "Honeybees communicate the distance and direction of nearby flowers using a figure-eight 'waggle dance'.",
    "The human body contains roughly as many bacterial cells as human cells, mostly living peacefully in the gut.",
    "Axolotls can regrow entire lost limbs, parts of their heart, and even sections of their spinal cord without scarring.",
]


@bot.command(name="vdk", hidden=True)
async def cmd_vdk(ctx):
    """Easter egg: serve a hardest CPhO problem."""
    from cogs.problems import send_problem_presentation

    problem = await db.get_hardest_problem_by_source("CPhO")
    if not problem:
        return await ctx.send("No CPhO problems found in the database.")
    await send_problem_presentation(ctx, problem)


@bot.command(name="maha", hidden=True)
async def cmd_maha(ctx):
    """Easter egg: reply with 'son'."""
    await ctx.send("son")


@bot.command(name="dsd", hidden=True)
async def cmd_dsd(ctx):
    """Easter egg: share a random family-friendly biology fact."""
    await ctx.send(random.choice(BIOLOGY_FACTS))


@bot.command(name="karlos", hidden=True)
async def cmd_karlos(ctx):
    """Easter egg: ping the user who ran the command."""
    await ctx.send(ctx.author.mention)


@bot.command(name="jee", hidden=True)
async def cmd_jee(ctx):
    """Easter egg: timeout the command author for 1 minute."""
    if not ctx.guild or not isinstance(ctx.author, discord.Member):
        return await ctx.send("This command only works inside a server!")
    try:
        await ctx.author.timeout(
            datetime.timedelta(minutes=1),
            reason="Triggered !jee easter egg",
        )
        await ctx.send(f"{ctx.author.mention} has been muted for 1 minute. Good luck with JEE! 📚")
    except discord.Forbidden:
        await ctx.send(
            f"Couldn't mute {ctx.author.mention} — I either lack **Moderate Members** permission or your role is higher than mine."
        )
    except discord.HTTPException as exc:
        await ctx.send(f"Couldn't mute right now: `{exc}`")


@bot.command(name="akansha", hidden=True)
async def cmd_akansha(ctx):
    """Easter egg: Akansha's legendary study schedule."""
    await ctx.send("aaj me 16 ganthe inmo pyq 8 ganthe physics aur 0.1 sec sounga (not soungi lol)")


@bot.event
async def setup_hook():
    # Load all cogs
    initial_extensions = ['cogs.duel', 'cogs.problems', 'cogs.admin', 'cogs.profile']
    for ext in initial_extensions:
        try:
            await bot.load_extension(ext)
            log_event("STARTUP", f"Loaded extension {ext}")
        except Exception as e:
            log_event("STARTUP", f"Failed to load extension {ext}: {e}", level="ERROR")

def main():
    if not DISCORD_TOKEN:
        raise RuntimeError("Set DISCORD_BOT_TOKEN (or DISCORD_TOKEN) in your environment or .env file.")
    bot.run(DISCORD_TOKEN)

if __name__ == "__main__":
    main()
