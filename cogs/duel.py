"""
NSEP Discord Bot — Duel & Challenge Cog.

Features:
  - Commands: /duel and /challenge (slash commands & prefix commands: !duel, !challenge)
  - Acceptance: Interactive buttons and prefix commands (!accept, !reject / !decline)
  - Dedicated text arena channel and voice channel with contestants muted (speak=False)
  - Problem presented with built-in Matplotlib LaTeX render
  - Attempt limits per problem type:
      * Subjective: 7 incorrect attempts max -> automatically lost
      * Numerical:  3 incorrect attempts max -> automatically lost
      * MCQ:        1 incorrect attempt max  -> automatically lost
  - In-duel commands:
      * !draw   - Ping opponent; if both !draw, duel ends as DRAW with 0 Elo change
      * !resign - Resign immediately; opponent wins and gains Elo
      * !submit - Submit answer via text or via 'Submit Answer' button modal
  - Auto-expiry: Stale pending duels (>120s) and abandoned active duels (>1h) are auto-expired
"""
import sys
import os
import re
import asyncio
from datetime import datetime, timezone
from pathlib import Path

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.ui import Button, Modal, TextInput, View

from config import (
    DEFAULT_ELO, DUEL_EXPIRY_SECONDS, COUNTDOWN_SECONDS, MOD_CHANNEL_ID, ADMIN_ROLE_IDS
)
import database as db
from bot_logger import log_event
from latex_renderer import render_latex_to_bytesio
from utils import (
    normalize_answer, is_correct_problem_answer, compute_elo, k_factor,
    human_duration, problem_embed, resolve_local_image
)
from cogs.problems import parse_problem_args, resolve_topic, build_rendered_problem_text

# ── In-Memory State ──────────────────────────────────────────────────────────

# duel_id -> set of user IDs who agreed to draw
_draw_agreements: dict[int, set[int]] = {}

# duel_id -> asyncio.Lock (prevents race conditions)
_duel_locks: dict[int, asyncio.Lock] = {}

# duel_id -> temporary arena text channel ID
_active_arena_channels: dict[int, int] = {}

# duel_id -> SubmitSolutionView waiting for solution
_pending_solution_views: dict[int, "SubmitSolutionView"] = {}


def _cleanup_duel_resources(duel_id: int):
    """Purge in-memory state for a completed or cancelled duel to prevent memory leaks."""
    _duel_locks.pop(duel_id, None)
    _draw_agreements.pop(duel_id, None)
    _active_arena_channels.pop(duel_id, None)
    view = _pending_solution_views.pop(duel_id, None)
    if view:
        view.solution_submitted = True
        view.stop()


def _schedule_channel_cleanup(*channels: discord.abc.GuildChannel | None, delay: float = 15.0):
    """Schedules non-blocking asynchronous channel deletion to avoid blocking command loops."""
    async def _cleanup():
        try:
            await asyncio.sleep(delay)
            for ch in channels:
                if ch:
                    try:
                        await ch.delete(reason="Duel ended / arena cleanup")
                    except Exception:
                        pass
        except Exception:
            pass
    asyncio.create_task(_cleanup())


def _get_duel_lock(duel_id: int) -> asyncio.Lock:
    lock = _duel_locks.get(duel_id)
    if lock is None:
        lock = asyncio.Lock()
        _duel_locks[duel_id] = lock
    return lock


def get_max_attempts(problem_type: str | None) -> int:
    """
    Attempt limits based on problem type:
      - Subjective: 7 incorrect attempts max
      - Numerical:  3 incorrect attempts max
      - MCQ:        1 incorrect attempt max
    """
    ptype = (problem_type or "subjective").lower()
    if ptype == "subjective":
        return 7
    elif ptype == "numerical":
        return 3
    elif ptype == "mcq":
        return 1
    return 7


def parse_duel_criteria(criteria_str: str | None) -> tuple[int, int, str | None]:
    """
    Parses criteria string like '1 10', 'mechanics 5 8', 'm 3 7'.
    Returns (min_diff, max_diff, topic).
    """
    if not criteria_str:
        return 1, 10, None
    raw = criteria_str.strip()
    if raw.startswith("!problem"):
        raw = raw[len("!problem"):].strip()
    elif raw.startswith("/problem"):
        raw = raw[len("/problem"):].strip()

    tokens = [t for t in raw.split() if t]
    return parse_problem_args(*tokens)


def parse_duel_criteria_with_format(criteria_str: str | None, default_best_of: int = 1) -> tuple[int, int, str | None, int]:
    """
    Parse criteria plus optional Bo1/Bo3/Bo5 token (e.g. 'bo3 3 7 mechanics').
    Returns (min_diff, max_diff, topic, best_of).
    """
    best_of = default_best_of if default_best_of in (1, 3, 5) else 1
    if not criteria_str:
        return 1, 10, None, best_of
    raw = criteria_str.strip()
    if raw.startswith("!problem"):
        raw = raw[len("!problem"):].strip()
    elif raw.startswith("/problem"):
        raw = raw[len("/problem"):].strip()

    remaining: list[str] = []
    for tok in raw.split():
        low = tok.lower()
        if low in ("bo1", "bo3", "bo5"):
            best_of = int(low[2:])
        else:
            remaining.append(tok)
    min_d, max_d, topic = parse_problem_args(*remaining)
    return min_d, max_d, topic, best_of


async def safe_respond(
    interaction: discord.Interaction,
    content: str | None = None,
    embed: discord.Embed | None = None,
    view: discord.ui.View | None = None,
    ephemeral: bool = False,
):
    """
    Responds safely to a Discord interaction without raising:
      - AttributeError: 'NoneType' object has no attribute 'is_finished' (when view=None)
      - TypeError: expected view parameter to be of type View or LayoutView, not NoneType
      - HTTPException: 40060 (already acknowledged)
      - NotFound: 10062 (unknown interaction)
    """
    kwargs = {"ephemeral": ephemeral}
    if content is not None:
        kwargs["content"] = str(content)
    if embed is not None:
        kwargs["embed"] = embed
    if view is not None:
        kwargs["view"] = view

    try:
        if interaction.response.is_done():
            return await interaction.followup.send(**kwargs)
        else:
            return await interaction.response.send_message(**kwargs)
    except (discord.NotFound, discord.HTTPException, discord.InteractionResponded):
        try:
            if interaction.response.is_done():
                return await interaction.followup.send(**kwargs)
        except Exception:
            pass
        try:
            ch_kwargs = {}
            if content is not None:
                ch_kwargs["content"] = str(content)
            if embed is not None:
                ch_kwargs["embed"] = embed
            if view is not None:
                ch_kwargs["view"] = view
            if interaction.channel and ch_kwargs:
                return await interaction.channel.send(**ch_kwargs)
        except Exception:
            pass


# ── Database Duel Helpers ───────────────────────────────────────────────────

async def _get_duel_by_id(did: int) -> dict | None:
    return await db.get_duel(did)


async def _end_duel_db(duel_id: int, winner_id: str | None, drawn: bool):
    await db.end_duel(duel_id, winner_id, drawn)
    _cleanup_duel_resources(duel_id)


async def _finalize_win(bot: commands.Bot, channel: discord.abc.Messageable, duel: dict,
                        winner_id: int, loser_id: int, voice_channel: discord.VoiceChannel | None,
                        reason_msg: str = "", force_series_end: bool = False):
    if duel.get("status") not in ("active", "solution_pending"):
        return

    best_of = int(duel.get("best_of") or 1)
    needed_wins = (best_of // 2) + 1

    if not force_series_end and best_of > 1:
        ch_id = str(duel["challenger_id"])
        op_id = str(duel["opponent_id"])
        c_score = int(duel.get("challenger_score") or 0) + (1 if str(winner_id) == ch_id else 0)
        o_score = int(duel.get("opponent_score") or 0) + (1 if str(winner_id) == op_id else 0)
        winner_score = c_score if str(winner_id) == ch_id else o_score

        if winner_score < needed_wins:
            diff_str = duel.get("difficulty_filter") or "1-10"
            try:
                parts = [int(x) for x in str(diff_str).split("-")]
                min_d, max_d = (parts[0], parts[1]) if len(parts) == 2 else (1, 10)
            except Exception:
                min_d, max_d = 1, 10
            subject_filter = duel.get("subject_filter")
            used_ids = [int(x) for x in str(duel.get("used_problem_ids") or "").split(",") if x.strip().isdigit()]
            if duel.get("problem_id") and int(duel["problem_id"]) not in used_ids:
                used_ids.append(int(duel["problem_id"]))

            next_problem = await db.pick_duel_problem(
                subject=subject_filter, min_difficulty=min_d, max_difficulty=max_d, exclude_ids=used_ids
            )
            if not next_problem and subject_filter:
                next_problem = await db.pick_duel_problem(
                    subject=None, min_difficulty=min_d, max_difficulty=max_d, exclude_ids=used_ids
                )

            if next_problem:
                _draw_agreements.pop(duel["id"], None)
                _pending_solution_views.pop(duel["id"], None)
                updated = await db.advance_duel_round(duel["id"], str(winner_id), next_problem["id"])
                next_round = updated["current_round"] if updated else int(duel.get("current_round") or 1) + 1
                score_str = f"<@{ch_id}> **{c_score}** - **{o_score}** <@{op_id}>"
                cur_r = int(duel.get("current_round") or 1)
                round_embed = discord.Embed(
                    title=f"Round {cur_r} Complete",
                    description=(
                        f"{reason_msg}\n\n"
                        f"**Series Score (Best of {best_of}, first to {needed_wins}):** {score_str}\n"
                        f"Preparing Round {next_round}..."
                    ),
                    color=discord.Color.blue(),
                )
                await channel.send(embed=round_embed)
                vc = voice_channel
                if not vc and duel.get("voice_channel_id"):
                    vc = bot.get_channel(int(duel["voice_channel_id"]))
                asyncio.create_task(
                    present_duel_problem(
                        channel,
                        next_problem,
                        duel["id"],
                        bot,
                        vc,
                        round_num=next_round,
                        best_of=best_of,
                        score_text=f"{c_score} - {o_score}",
                    )
                )
                return

        # Series concluded by reaching needed wins (or problem pool exhausted)
        duel = await db.set_duel_series_score(duel["id"], str(winner_id)) or duel

    p_w = await db.get_or_create_user(str(winner_id), "")
    p_l = await db.get_or_create_user(str(loser_id), "")
    k_w = k_factor(p_w["matches_played"] if p_w else 0)
    k_l = k_factor(p_l["matches_played"] if p_l else 0)
    w_old = p_w["elo_rating"] if p_w else DEFAULT_ELO
    l_old = p_l["elo_rating"] if p_l else DEFAULT_ELO
    new_w, new_l = compute_elo(w_old, l_old, k_w, k_l)

    await db.update_elo(str(winner_id), new_w, won=True)
    await db.update_elo(str(loser_id),  new_l, won=False)

    arena_id = duel.get("arena_channel_id") or _active_arena_channels.get(duel["id"])
    arena_ch = bot.get_channel(int(arena_id)) if arena_id else None
    if not voice_channel and duel.get("voice_channel_id"):
        voice_channel = bot.get_channel(int(duel["voice_channel_id"]))
    _schedule_channel_cleanup(voice_channel, arena_ch, delay=15.0)

    await _end_duel_db(duel["id"], str(winner_id), drawn=False)

    try:
        w_user = await bot.fetch_user(winner_id)
        l_user = await bot.fetch_user(loser_id)
        w_name = w_user.display_name
        w_mention = w_user.mention
        l_mention = l_user.mention
    except Exception:
        w_name = f"Player {winner_id}"
        w_mention = f"<@{winner_id}>"
        l_mention = f"<@{loser_id}>"

    series_line = ""
    if best_of > 1:
        cs = int(duel.get("challenger_score") or 0)
        os_ = int(duel.get("opponent_score") or 0)
        series_line = f"\n**Final Series Score (Best of {best_of}):** <@{duel['challenger_id']}> **{cs}** - **{os_}** <@{duel['opponent_id']}>"

    embed = discord.Embed(
        title=f"{w_name} wins the Duel",
        description=(
            f"{reason_msg}{series_line}\n\n"
            f"**{w_mention}:** {w_old} -> **{new_w}** ({'+' if new_w >= w_old else ''}{new_w - w_old} Elo)\n"
            f"**{l_mention}:** {l_old} -> **{new_l}** ({'+' if new_l >= l_old else ''}{new_l - l_old} Elo)"
        ),
        color=discord.Color.green(),
    )
    await channel.send(embed=embed)


async def _resolve_draw(bot: commands.Bot, duel_id: int, channel: discord.abc.Messageable,
                        reason: str, voice_channel: discord.VoiceChannel | None = None):
    duel = await _get_duel_by_id(duel_id)
    if not duel or duel["status"] not in ("active", "solution_pending"):
        return

    # User requirement: "nobody gets any elo" -> 0 Elo change
    await db.record_draw_match(str(duel["challenger_id"]), str(duel["opponent_id"]))

    arena_id = duel.get("arena_channel_id") or _active_arena_channels.get(duel_id)
    arena_ch = bot.get_channel(int(arena_id)) if arena_id else None
    if not voice_channel and duel.get("voice_channel_id"):
        voice_channel = bot.get_channel(int(duel["voice_channel_id"]))
    _schedule_channel_cleanup(voice_channel, arena_ch, delay=15.0)

    await _end_duel_db(duel_id, None, drawn=True)

    embed = discord.Embed(
        title="Duel Ended in a Draw",
        description=f"{reason}\n\nBoth players receive **0 Elo** change.",
        color=discord.Color.blue()
    )
    await channel.send(embed=embed)


# ── Arena Creation & Problem Presentation ───────────────────────────────────

async def create_duel_arena(guild: discord.Guild, challenger: discord.Member, opponent: discord.Member):
    """
    Creates a dedicated text arena channel and voice channel.
    Both contestants are given speak=False in the voice channel (muted).
    """
    vc = None
    arena_channel = None
    vc_error = ""

    # 1. Voice channel (contestants muted with speak=False)
    try:
        vc_overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=False, speak=False),
            guild.me: discord.PermissionOverwrite(
                manage_channels=True, view_channel=True, connect=True, speak=True, mute_members=True, move_members=True
            ),
            challenger: discord.PermissionOverwrite(view_channel=True, connect=True, speak=False),
            opponent: discord.PermissionOverwrite(view_channel=True, connect=True, speak=False),
        }
        vc_name = f"Duel: {challenger.display_name[:10]} vs {opponent.display_name[:10]}"
        vc = await guild.create_voice_channel(vc_name, overwrites=vc_overwrites)
    except discord.Forbidden:
        vc_error = "\nNote: Bot lacks 'Manage Channels' permission to create voice channels."
        vc = None
    except discord.HTTPException as exc:
        vc_error = f"\nNote: Could not create duel voice channel ({exc.text or exc})."
        vc = None

    # 2. Text arena channel
    clean_c = re.sub(r"[^a-zA-Z0-9]", "", challenger.display_name[:8]).lower() or "c"
    clean_o = re.sub(r"[^a-zA-Z0-9]", "", opponent.display_name[:8]).lower() or "o"
    text_name = f"duel-{clean_c}-vs-{clean_o}"
    try:
        text_overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True, embed_links=True, attach_files=True
            ),
            challenger: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
            opponent: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        }
        arena_channel = await guild.create_text_channel(text_name, overwrites=text_overwrites)
    except (discord.Forbidden, discord.HTTPException):
        arena_channel = None

    return arena_channel, vc, vc_error


async def present_duel_problem(channel: discord.TextChannel, problem: dict, duel_id: int,
                               bot: commands.Bot, vc: discord.VoiceChannel | None = None,
                               round_num: int = 1, best_of: int = 1, score_text: str | None = None):
    """
    Renders problem, counts down, embeds rules and AnswerView.
    """
    # 1. Countdown
    prefix_hdr = f"Round {round_num}/{best_of} — " if best_of > 1 else ""
    countdown_msg = await channel.send(f"{prefix_hdr}Duel begins in **3** seconds...")
    for sec in [2, 1]:
        await asyncio.sleep(1)
        try:
            await countdown_msg.edit(content=f"{prefix_hdr}Duel begins in **{sec}** seconds...")
        except Exception:
            pass
    await asyncio.sleep(1)
    try:
        go_label = "**GO. First correct answer wins this round.**" if best_of > 1 else "**GO. First correct answer wins.**"
        await countdown_msg.edit(content=f"{prefix_hdr}{go_label}")
    except Exception:
        pass

    # 2. Render LaTeX problem to PNG
    prob_text = await build_rendered_problem_text(problem)
    if prob_text:
        try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, prob_text, heading=f"Problem #{problem['id']}")
            await channel.send(file=discord.File(fp=buf, filename="problem.png"))
        except Exception as e:
            print(f"LaTeX rendering notice: {e}")

    # 3. Problem embed with rules and attempt limits
    ptype = (problem.get("problem_type") or "subjective").lower()
    max_att = get_max_attempts(ptype)
    series_header = f"**Round:** {round_num} of Best-of-{best_of} (Score: {score_text})\n" if best_of > 1 and score_text else ""

    embed = discord.Embed(
        title=f"Problem #{problem['id']}",
        description=(
            f"{series_header}"
            f"**Topic:** ||{problem['subject'].replace('_', ' ').title()}||\n"
            f"**Difficulty:** ||D{problem['difficulty']}||\n"
            f"**Type:** {ptype.title()}"
        ),
        color=discord.Color.gold(),
    )
    embed.add_field(
        name="Attempt Limits",
        value=(
            f"Each player has **{max_att} attempts** max for this **{ptype}** problem.\n"
            f"If you make {max_att} incorrect attempts, you automatically lose."
        ),
        inline=False,
    )
    embed.add_field(
        name="How to Submit",
        value="Click **Submit Answer** below or type `!submit <answer>` in this channel.",
        inline=False,
    )
    embed.add_field(
        name="In-Duel Commands",
        value="- `!draw` to offer/accept a draw (0 Elo change)\n- `!resign` to forfeit (opponent wins)",
        inline=False,
    )
    embed.set_footer(text=f"Duel #{duel_id} • 1 hour time limit")

    diag_file = None
    img_ref = problem.get("image_url")
    if img_ref:
        local_path = resolve_local_image(img_ref)
        if local_path:
            diag_file = discord.File(str(local_path), filename=local_path.name)
            embed.set_image(url=f"attachment://{local_path.name}")
        elif str(img_ref).startswith(("http://", "https://")):
            embed.set_image(url=img_ref)

    view = AnswerView(duel_id=duel_id, problem=problem, bot=bot, vc=vc)
    if diag_file:
        msg = await channel.send(embed=embed, file=diag_file, view=view)
    else:
        msg = await channel.send(embed=embed, view=view)
    view.message = msg


# ── Shared Answer Submission Logic ──────────────────────────────────────────

async def process_answer_submission(bot: commands.Bot, duel_id: int, user: discord.User | discord.Member,
                                    answer_str: str, channel: discord.abc.Messageable,
                                    interaction: discord.Interaction | None = None):
    """
    Processes an answer submitted via modal or !submit command.
    Applies attempt limits:
      - Subjective: 7 incorrect attempts max -> automatically lost
      - Numerical:  3 incorrect attempts max -> automatically lost
      - MCQ:        1 incorrect attempt max  -> automatically lost
    """
    async with _get_duel_lock(duel_id):
        duel = await _get_duel_by_id(duel_id)
        if not duel or duel["status"] != "active":
            msg = "This duel is no longer active."
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)

        uid = str(user.id)
        if uid not in (str(duel["challenger_id"]), str(duel["opponent_id"])):
            msg = "You are not a participant in this duel."
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)

        problem = await db.get_problem(duel["problem_id"])
        if not problem:
            msg = "Error retrieving problem data."
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)

        ptype = (problem.get("problem_type") or "subjective").lower()
        max_att = get_max_attempts(ptype)
        round_num = int(duel.get("current_round") or 1)

        past_incorrect = await db.get_duel_incorrect_attempt_count(duel_id, uid, round_number=round_num)
        if past_incorrect >= max_att:
            msg = f"You have already exhausted all {max_att} attempts for this round!"
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)

        # Check correctness using official validator
        is_correct = is_correct_problem_answer(problem, answer_str)
        attempt_num = past_incorrect + 1
        await db.record_attempt(duel_id, uid, attempt_num, answer_str, is_correct, round_number=round_num)

        vc = None
        if duel.get("voice_channel_id"):
            vc = bot.get_channel(int(duel["voice_channel_id"]))

        if is_correct:
            # Player solved the problem
            await db.end_duel_solution_pending(duel_id, uid)
            winner_id = int(uid)
            loser_id = int(duel["opponent_id"]) if winner_id == int(duel["challenger_id"]) else int(duel["challenger_id"])

            winner_user = await bot.fetch_user(winner_id)
            opponent_user = await bot.fetch_user(loser_id)

            if interaction:
                await safe_respond(interaction, f"**Correct!** Your answer `{answer_str}` matched!", ephemeral=True)

            embed = discord.Embed(
                title="Correct Answer Submitted",
                description=(
                    f"**{winner_user.mention}** submitted the correct answer on attempt **{attempt_num}**!\n\n"
                    f"**Next Step:** {winner_user.mention} must provide their step-by-step solution within **5 minutes** (via button below or `!solution <steps>`).\n"
                    f"Once submitted, {opponent_user.mention} can review and accept it or raise an objection ticket."
                ),
                color=discord.Color.gold(),
            )
            solution_view = SubmitSolutionView(
                duel_id=duel_id,
                winner=winner_user,
                opponent=opponent_user,
                duel=duel,
                problem=problem,
                vc=vc,
                bot=bot
            )
            _pending_solution_views[duel_id] = solution_view
            msg = await channel.send(embed=embed, view=solution_view)
            solution_view.message = msg

        else:
            new_incorrect = past_incorrect + 1
            if new_incorrect >= max_att:
                # EXHAUSTED ATTEMPTS -> AUTOMATIC LOSS
                loser_id = int(uid)
                winner_id = int(duel["opponent_id"]) if loser_id == int(duel["challenger_id"]) else int(duel["challenger_id"])

                if interaction:
                    await safe_respond(interaction, f"Incorrect! You have reached {max_att} incorrect attempt(s) and automatically lost.", ephemeral=True)

                await _finalize_win(
                    bot=bot,
                    channel=channel,
                    duel=duel,
                    winner_id=winner_id,
                    loser_id=loser_id,
                    voice_channel=vc,
                    reason_msg=(
                        f"<@{loser_id}> made **{new_incorrect}/{max_att}** incorrect attempts "
                        f"on this **{ptype}** problem and has automatically **LOST** by attempt exhaustion!"
                    )
                )
            else:
                remaining = max_att - new_incorrect
                if interaction:
                    await safe_respond(interaction, f"Incorrect! **{remaining}** attempt(s) remaining.", ephemeral=True)
                await channel.send(
                    f"{user.mention} submitted an incorrect answer (`{answer_str[:60]}`). **{remaining}** attempt(s) remaining."
                )


# ── Challenge View (Accept / Decline) ────────────────────────────────────────

class ChallengeView(View):
    def __init__(self, duel_id: int, challenger: discord.User | discord.Member,
                 challenged: discord.User | discord.Member, cog: "DuelCog"):
        super().__init__(timeout=120)
        self.duel_id = duel_id
        self.challenger = challenger
        self.challenged = challenged
        self.cog = cog
        self.message: discord.Message | None = None

    async def on_timeout(self):
        cancelled = False
        async with _get_duel_lock(self.duel_id):
            duel = await _get_duel_by_id(self.duel_id)
            if duel and duel["status"] == "pending":
                cancelled = await db.cancel_duel(self.duel_id, expected_statuses=("pending",))
        if cancelled:
            _cleanup_duel_resources(self.duel_id)
        if self.message and cancelled:
            try:
                await self.message.edit(
                    content=(
                        f"Challenge from {self.challenger.mention} to "
                        f"{self.challenged.mention} expired (no response in 2 minutes)."
                    ),
                    view=None,
                )
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.green)
    async def accept(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.challenged.id:
            return await safe_respond(interaction, "Only the challenged player can accept.", ephemeral=True)
        duel = await _get_duel_by_id(self.duel_id)
        if not duel or duel["status"] != "pending":
            return await safe_respond(interaction, "This duel is no longer available.", ephemeral=True)

        self.stop()
        await self.cog.execute_duel_accept(interaction.channel, duel, interaction.user, interaction=interaction)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.red)
    async def decline(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.challenged.id:
            return await safe_respond(interaction, "Only the challenged player can decline.", ephemeral=True)
        async with _get_duel_lock(self.duel_id):
            cancelled = await db.cancel_duel(self.duel_id, expected_statuses=("pending",))
            if not cancelled:
                return await safe_respond(interaction, "This duel is no longer pending.", ephemeral=True)
            _cleanup_duel_resources(self.duel_id)
        self.stop()
        if not interaction.response.is_done():
            await interaction.response.edit_message(
                content=f"{self.challenged.display_name} declined the duel.", view=None
            )
        else:
            await interaction.followup.send(f"{self.challenged.display_name} declined the duel.")


# ── Answer View & Modal ──────────────────────────────────────────────────────

class AnswerModal(Modal, title="Submit Your Answer"):
    answer_text = TextInput(
        label="Your Answer",
        placeholder="e.g. 42 or A or \\frac{1}{2}mv^2",
        max_length=500,
        required=True,
    )

    def __init__(self, duel_id: int, bot: commands.Bot, channel: discord.abc.Messageable):
        super().__init__(timeout=120)
        self.duel_id = duel_id
        self.bot = bot
        self.channel = channel

    async def on_submit(self, interaction: discord.Interaction):
        await process_answer_submission(
            bot=self.bot,
            duel_id=self.duel_id,
            user=interaction.user,
            answer_str=self.answer_text.value.strip(),
            channel=self.channel,
            interaction=interaction
        )


class AnswerView(View):
    def __init__(self, duel_id: int, problem: dict, bot: commands.Bot, vc: discord.VoiceChannel | None = None):
        super().__init__(timeout=DUEL_EXPIRY_SECONDS)
        self.duel_id = duel_id
        self.problem = problem
        self.bot = bot
        self.voice_channel = vc
        self.message: discord.Message | None = None

    @discord.ui.button(label="Submit Answer", style=discord.ButtonStyle.blurple)
    async def submit_btn(self, interaction: discord.Interaction, _):
        duel = await _get_duel_by_id(self.duel_id)
        if not duel or duel["status"] != "active":
            return await safe_respond(interaction, "This duel is not active.", ephemeral=True)
        uid = str(interaction.user.id)
        if uid not in (str(duel["challenger_id"]), str(duel["opponent_id"])):
            return await safe_respond(interaction, "You are not in this duel.", ephemeral=True)

        round_num = int(duel.get("current_round") or 1)
        current_problem = await db.get_problem(duel["problem_id"]) or self.problem
        max_att = get_max_attempts(current_problem.get("problem_type"))
        past_incorrect = await db.get_duel_incorrect_attempt_count(self.duel_id, uid, round_number=round_num)
        if past_incorrect >= max_att:
            return await safe_respond(interaction, f"You have exhausted all {max_att} attempts for this round!", ephemeral=True)

        modal = AnswerModal(duel_id=self.duel_id, bot=self.bot, channel=interaction.channel)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="Agree to Draw", style=discord.ButtonStyle.secondary)
    async def draw_btn(self, interaction: discord.Interaction, _):
        async with _get_duel_lock(self.duel_id):
            duel = await _get_duel_by_id(self.duel_id)
            if not duel or duel["status"] != "active":
                return await safe_respond(interaction, "Duel has ended.", ephemeral=True)
            uid = interaction.user.id
            if str(uid) not in (str(duel["challenger_id"]), str(duel["opponent_id"])):
                return await safe_respond(interaction, "You are not in this duel.", ephemeral=True)

            _draw_agreements.setdefault(self.duel_id, set()).add(uid)
            other_uid = int(duel["opponent_id"]) if uid == int(duel["challenger_id"]) else int(duel["challenger_id"])

            if len(_draw_agreements[self.duel_id]) >= 2:
                await safe_respond(interaction, "Draw accepted!", ephemeral=True)
                await _resolve_draw(self.bot, self.duel_id, interaction.channel, "Both players agreed to a draw.", self.voice_channel)
            else:
                await safe_respond(interaction, "Draw offer noted — waiting for opponent.", ephemeral=True)
                await interaction.channel.send(
                    f"{interaction.user.mention} has offered a draw! <@{other_uid}>, type `!draw` or click **Agree to Draw** to accept."
                )

    @discord.ui.button(label="Resign", style=discord.ButtonStyle.danger)
    async def resign_btn(self, interaction: discord.Interaction, _):
        async with _get_duel_lock(self.duel_id):
            duel = await _get_duel_by_id(self.duel_id)
            if not duel or duel["status"] != "active":
                return await safe_respond(interaction, "Duel has ended.", ephemeral=True)
            uid = interaction.user.id
            if str(uid) not in (str(duel["challenger_id"]), str(duel["opponent_id"])):
                return await safe_respond(interaction, "You are not in this duel.", ephemeral=True)

            winner_id = int(duel["opponent_id"]) if uid == int(duel["challenger_id"]) else int(duel["challenger_id"])
            await safe_respond(interaction, "You resigned from the duel.", ephemeral=True)
            await _finalize_win(
                bot=self.bot,
                channel=interaction.channel,
                duel=duel,
                winner_id=winner_id,
                loser_id=uid,
                voice_channel=self.voice_channel,
                reason_msg=f"{interaction.user.mention} resigned from the duel.",
                force_series_end=True,
            )


# ── Solution Submission & Dispute Verification ──────────────────────────────

class SubmitSolutionModal(Modal, title="Submit Your Solution"):
    solution_text = TextInput(
        label="Step-by-Step Solution / Derivation",
        style=discord.TextStyle.paragraph,
        placeholder="Provide your full steps / derivation / reasoning...",
        max_length=2000,
        required=True,
    )

    def __init__(self, duel_id: int, winner: discord.User, opponent: discord.User,
                 duel: dict, problem: dict, vc: discord.VoiceChannel | None,
                 bot: commands.Bot, parent_view: "SubmitSolutionView"):
        super().__init__(timeout=300)
        self.duel_id = duel_id
        self.winner = winner
        self.opponent = opponent
        self.duel = duel
        self.problem = problem
        self.vc = vc
        self.bot = bot
        self.parent_view = parent_view

    async def on_submit(self, interaction: discord.Interaction):
        async with _get_duel_lock(self.duel_id):
            current = await _get_duel_by_id(self.duel_id)
            if not current or current["status"] != "solution_pending":
                return await safe_respond(interaction, "This duel is no longer awaiting a solution.", ephemeral=True)
            if current.get("solution_status") in ("submitted", "disputed"):
                return await safe_respond(interaction, "Solution has already been submitted for this duel.", ephemeral=True)
            await db.save_duel_solution(self.duel_id, self.solution_text.value)
            self.parent_view.solution_submitted = True
            self.parent_view.stop()
            _pending_solution_views.pop(self.duel_id, None)

        await safe_respond(interaction, "Solution submitted! Displaying for opponent review...", ephemeral=True)

        embed = discord.Embed(
            title="Winner Solution Submitted",
            description=(
                f"**Submitted by:** {self.winner.mention}\n"
                f"**Problem #{self.problem['id']}** ({self.problem['subject'].replace('_', ' ').title()} - D{self.problem['difficulty']})\n\n"
                f"**Solution / Steps:**\n```\n{self.solution_text.value[:1800]}\n```"
            ),
            color=discord.Color.teal(),
        )
        embed.set_footer(text=f"{self.opponent.display_name} has 3 minutes to review. Accept or Object by opening a ticket.")

        review_view = SolutionReviewView(
            duel_id=self.duel_id,
            winner=self.winner,
            opponent=self.opponent,
            duel=self.duel,
            problem=self.problem,
            vc=self.vc,
            solution_text=self.solution_text.value,
            bot=self.bot,
        )
        msg = await interaction.channel.send(
            content=f"{self.opponent.mention}, please review {self.winner.mention}'s solution below:",
            embed=embed,
            view=review_view,
        )
        review_view.message = msg


class SubmitSolutionView(View):
    def __init__(self, duel_id: int, winner: discord.User, opponent: discord.User,
                 duel: dict, problem: dict, vc: discord.VoiceChannel | None, bot: commands.Bot):
        super().__init__(timeout=300)
        self.duel_id = duel_id
        self.winner = winner
        self.opponent = opponent
        self.duel = duel
        self.problem = problem
        self.vc = vc
        self.bot = bot
        self.solution_submitted = False
        self.message: discord.Message | None = None

    @discord.ui.button(label="Submit Solution", style=discord.ButtonStyle.green)
    async def submit_btn(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.winner.id:
            return await safe_respond(interaction, "Only the winner can submit the solution.", ephemeral=True)
        modal = SubmitSolutionModal(self.duel_id, self.winner, self.opponent, self.duel, self.problem, self.vc, self.bot, self)
        await interaction.response.send_modal(modal)

    async def on_timeout(self):
        async with _get_duel_lock(self.duel_id):
            current = await _get_duel_by_id(self.duel_id)
            if (
                not self.solution_submitted
                and self.message
                and current
                and current["status"] == "solution_pending"
                and current.get("solution_status", "none") == "none"
            ):
                _pending_solution_views.pop(self.duel_id, None)
                try:
                    embed = discord.Embed(
                        title="Solution Time Expired",
                        description=(
                            f"{self.winner.mention} did not submit a solution within 5 minutes.\n"
                            f"{self.opponent.mention} can now object and open a ticket for moderator review."
                        ),
                        color=discord.Color.red(),
                    )
                    dispute_view = NoSolutionDisputeView(self.duel_id, self.winner, self.opponent, self.problem, self.vc, self.bot)
                    msg = await self.message.channel.send(embed=embed, view=dispute_view)
                    dispute_view.message = msg
                except Exception as exc:
                    print(f"Error on solution timeout: {exc}")


class NoSolutionDisputeView(View):
    def __init__(self, duel_id: int, winner: discord.User, opponent: discord.User,
                 problem: dict, vc: discord.VoiceChannel | None, bot: commands.Bot):
        super().__init__(timeout=180)
        self.duel_id = duel_id
        self.winner = winner
        self.opponent = opponent
        self.problem = problem
        self.vc = vc
        self.bot = bot
        self.reviewed = False
        self.message: discord.Message | None = None

    async def on_timeout(self):
        if not self.reviewed and self.message:
            try:
                await self.message.edit(view=None)
            except Exception:
                pass

    @discord.ui.button(label="Object / Open Ticket (No Solution)", style=discord.ButtonStyle.danger)
    async def object_no_sol(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.opponent.id:
            return await safe_respond(interaction, "Only the opponent can raise an objection ticket.", ephemeral=True)
        modal = DisputeTicketModal(self.duel_id, self.winner, self.opponent, self.problem, "(No solution provided within time limit)", self.vc, self.bot, self)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="Forgive and Accept Win", style=discord.ButtonStyle.secondary)
    async def accept_anyway(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.opponent.id:
            return await safe_respond(interaction, "Only the opponent can accept.", ephemeral=True)
        async with _get_duel_lock(self.duel_id):
            duel = await _get_duel_by_id(self.duel_id)
            if not duel or duel["status"] != "solution_pending":
                return await safe_respond(interaction, "This duel has already been finalized.", ephemeral=True)
            self.reviewed = True
            self.stop()
            await safe_respond(interaction, "Win accepted.", ephemeral=True)
            await _finalize_win(self.bot, interaction.channel, duel, self.winner.id, self.opponent.id, self.vc, "Opponent accepted win without written solution.")


class SolutionReviewView(View):
    def __init__(self, duel_id: int, winner: discord.User, opponent: discord.User,
                 duel: dict, problem: dict, vc: discord.VoiceChannel | None,
                 solution_text: str, bot: commands.Bot):
        super().__init__(timeout=180)
        self.duel_id = duel_id
        self.winner = winner
        self.opponent = opponent
        self.duel = duel
        self.problem = problem
        self.vc = vc
        self.solution_text = solution_text
        self.bot = bot
        self.reviewed = False
        self.message: discord.Message | None = None

    @discord.ui.button(label="Accept Solution", style=discord.ButtonStyle.green)
    async def accept_btn(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.opponent.id:
            return await safe_respond(interaction, "Only the opponent can accept the solution.", ephemeral=True)
        async with _get_duel_lock(self.duel_id):
            latest_duel = await _get_duel_by_id(self.duel_id)
            if not latest_duel or latest_duel["status"] != "solution_pending":
                return await safe_respond(interaction, "This duel has already been finalized.", ephemeral=True)
            self.reviewed = True
            self.stop()
            await safe_respond(interaction, "Solution accepted.", ephemeral=True)
            await _finalize_win(self.bot, interaction.channel, latest_duel, self.winner.id, self.opponent.id, self.vc, "Solution verified and accepted by opponent.")

    @discord.ui.button(label="Object / Open Ticket", style=discord.ButtonStyle.danger)
    async def object_btn(self, interaction: discord.Interaction, _):
        if interaction.user.id != self.opponent.id:
            return await safe_respond(interaction, "Only the opponent can object.", ephemeral=True)
        modal = DisputeTicketModal(self.duel_id, self.winner, self.opponent, self.problem, self.solution_text, self.vc, self.bot, self)
        await interaction.response.send_modal(modal)

    async def on_timeout(self):
        async with _get_duel_lock(self.duel_id):
            if not self.reviewed and self.message:
                latest_duel = await _get_duel_by_id(self.duel_id)
                if not latest_duel or latest_duel["status"] != "solution_pending" or latest_duel.get("solution_status") == "disputed":
                    return
                self.reviewed = True
                try:
                    await _finalize_win(self.bot, self.message.channel, latest_duel, self.winner.id, self.opponent.id, self.vc, "Auto-accepted (no objection filed within 3 minutes).")
                except Exception as exc:
                    print(f"Error on auto-finalize: {exc}")


class DisputeTicketModal(Modal, title="Open Duel Dispute Ticket"):
    reason_input = TextInput(
        label="Why is the solution wrong or invalid?",
        style=discord.TextStyle.paragraph,
        placeholder="Explain why the solution is wrong, missing steps, or invalid...",
        max_length=1000,
        required=True,
    )

    def __init__(self, duel_id: int, winner: discord.User, opponent: discord.User,
                 problem: dict, solution_text: str | None, vc: discord.VoiceChannel | None,
                 bot: commands.Bot, parent_view: View | None = None):
        super().__init__(timeout=180)
        self.duel_id = duel_id
        self.winner = winner
        self.opponent = opponent
        self.problem = problem
        self.solution_text = solution_text or "(No solution submitted)"
        self.vc = vc
        self.bot = bot
        self.parent_view = parent_view

    async def on_submit(self, interaction: discord.Interaction):
        async with _get_duel_lock(self.duel_id):
            duel = await _get_duel_by_id(self.duel_id)
            if not duel or duel["status"] != "solution_pending":
                return await safe_respond(interaction, "This duel has already been finalized.", ephemeral=True)
            if duel.get("solution_status") == "disputed":
                return await safe_respond(interaction, "A dispute ticket is already open for this duel.", ephemeral=True)

            if self.parent_view:
                self.parent_view.reviewed = True
                self.parent_view.stop()

            tid = await db.create_duel_ticket(self.duel_id, str(self.opponent.id), self.reason_input.value)
            log_event("DUEL", f"Dispute ticket #{tid} opened on Duel #{self.duel_id} by {self.opponent} ({self.opponent.id})")

        embed = discord.Embed(
            title="Duel Dispute Ticket Created",
            description=(
                f"**Ticket #{tid}** has been opened by {self.opponent.mention}.\n"
                f"**Reason:** {self.reason_input.value}\n\n"
                "A moderator has been notified to inspect the problem and solution."
            ),
            color=discord.Color.red(),
        )
        await safe_respond(interaction, embed=embed)

        guild = interaction.guild
        admin_ch = None
        if MOD_CHANNEL_ID and guild:
            admin_ch = guild.get_channel(MOD_CHANNEL_ID)
        if not admin_ch and guild:
            admin_ch = next(
                (ch for ch in guild.text_channels
                 if "admin" in ch.name.lower() or "mod" in ch.name.lower() or "ticket" in ch.name.lower()),
                None,
            )

        ticket_embed = discord.Embed(
            title=f"Duel Dispute Ticket #{tid}",
            description=(
                f"**Duel ID:** #{self.duel_id}\n"
                f"**Claimed Winner:** {self.winner.mention} (`{self.winner.id}`)\n"
                f"**Disputing Opponent:** {self.opponent.mention} (`{self.opponent.id}`)\n"
                f"**Channel:** {interaction.channel.mention}\n\n"
                f"**Problem #{self.problem['id']}** ({self.problem['subject'].replace('_', ' ').title()} - D{self.problem['difficulty']})\n"
                f"**Correct Answer:** `{self.problem['answer_latex']}`\n\n"
                f"**Dispute Reason:**\n{self.reason_input.value}\n\n"
                f"**Winner's Solution:**\n```\n{self.solution_text[:1200]}\n```"
            ),
            color=discord.Color.orange(),
        )
        ticket_view = AdminTicketView(bot=self.bot, ticket_id=tid, duel_id=self.duel_id, winner_id=self.winner.id, opponent_id=self.opponent.id, duel_channel_id=interaction.channel.id, vc=self.vc)
        if admin_ch:
            await admin_ch.send(embed=ticket_embed, view=ticket_view)
        else:
            await interaction.channel.send(
                f"Ticket **#{tid}** saved. No `#admin`/`#mod` channel found — an admin can review it with `/tickets`."
            )


class AdminTicketView(View):
    def __init__(self, bot: commands.Bot, ticket_id: int | None = None, duel_id: int | None = None,
                 winner_id: int | None = None, opponent_id: int | None = None,
                 duel_channel_id: int | None = None, vc: discord.VoiceChannel | None = None):
        super().__init__(timeout=None)
        self.bot = bot
        self.ticket_id = ticket_id
        self.duel_id = duel_id
        self.winner_id = winner_id
        self.opponent_id = opponent_id
        self.duel_channel_id = duel_channel_id
        self.vc = vc

    def _is_admin(self, itx: discord.Interaction) -> bool:
        if getattr(itx.user, "guild_permissions", None) and itx.user.guild_permissions.administrator:
            return True
        if ADMIN_ROLE_IDS and any(r.id in ADMIN_ROLE_IDS for r in getattr(itx.user, "roles", [])):
            return True
        return False

    async def _resolve_context(self, interaction: discord.Interaction):
        tid = self.ticket_id
        if tid is None and interaction.message and interaction.message.embeds:
            title = interaction.message.embeds[0].title or ""
            m = re.search(r"#(\d+)", title)
            if m:
                tid = int(m.group(1))
        if tid is None:
            return None
        ticket = await db.get_duel_ticket(tid)
        if not ticket:
            return None
        duel = await _get_duel_by_id(ticket["duel_id"])
        if not duel:
            return None
        disputed_by = int(ticket["disputed_by"])
        ch_id = int(duel["challenger_id"])
        op_id = int(duel["opponent_id"])
        winner_id = int(duel["winner_id"]) if duel.get("winner_id") else (op_id if disputed_by == ch_id else ch_id)
        opponent_id = disputed_by
        duel_ch_id = self.duel_channel_id or int(duel["channel_id"])
        vc = self.vc or (self.bot.get_channel(int(duel["voice_channel_id"])) if duel.get("voice_channel_id") else None)
        return tid, ticket, duel, winner_id, opponent_id, duel_ch_id, vc

    async def _handle_resolution(self, interaction: discord.Interaction, status: str, note: str, mode: str):
        if not self._is_admin(interaction):
            return await safe_respond(interaction, "Admin only.", ephemeral=True)
        ctx = await self._resolve_context(interaction)
        if not ctx:
            return await safe_respond(interaction, "Ticket or duel record not found.", ephemeral=True)
        tid, _ticket, _duel, winner_id, opponent_id, duel_ch_id, vc = ctx

        async with _get_duel_lock(_duel["id"]):
            resolved = await db.resolve_duel_ticket(tid, str(interaction.user.id), status, note)
            if not resolved:
                return await safe_respond(interaction, f"Ticket #{tid} has already been resolved.", ephemeral=True)
            duel = await _get_duel_by_id(_duel["id"])
            duel_ch = self.bot.get_channel(duel_ch_id) or (interaction.guild.get_channel(duel_ch_id) if interaction.guild else None) or interaction.channel
            if interaction.message:
                try:
                    await interaction.message.edit(view=None)
                except Exception:
                    pass

            if mode == "winner":
                await safe_respond(interaction, f"Ticket #{tid} resolved: Winner upheld.", ephemeral=True)
                if duel_ch and duel:
                    await _finalize_win(self.bot, duel_ch, duel, winner_id, opponent_id, vc,
                                        f"Moderator <@{interaction.user.id}> verified and validated the solution.")
            elif mode == "opponent":
                await safe_respond(interaction, f"Ticket #{tid} resolved: Win awarded to opponent.", ephemeral=True)
                if duel_ch and duel:
                    await _finalize_win(self.bot, duel_ch, duel, opponent_id, winner_id, vc,
                                        f"Moderator <@{interaction.user.id}> determined the winner's solution was invalid. Win awarded to opponent.")
            else:
                await safe_respond(interaction, f"Ticket #{tid} resolved as a Draw.", ephemeral=True)
                if duel_ch:
                    await _resolve_draw(self.bot, _duel["id"], duel_ch,
                                        f"Moderator <@{interaction.user.id}> resolved dispute ticket #{tid} as a Draw.", vc)

    @discord.ui.button(label="Validate (Winner Wins)", style=discord.ButtonStyle.green, custom_id="admin_ticket_valid")
    async def validate_win(self, interaction: discord.Interaction, _):
        await self._handle_resolution(interaction, "resolved_winner", "Admin validated solution.", "winner")

    @discord.ui.button(label="Invalidate (Opponent Wins)", style=discord.ButtonStyle.danger, custom_id="admin_ticket_overturn")
    async def overturn_win(self, interaction: discord.Interaction, _):
        await self._handle_resolution(interaction, "resolved_opponent", "Admin invalidated solution.", "opponent")

    @discord.ui.button(label="Declare Draw", style=discord.ButtonStyle.secondary, custom_id="admin_ticket_draw")
    async def draw_ticket(self, interaction: discord.Interaction, _):
        await self._handle_resolution(interaction, "resolved_draw", "Admin declared draw.", "draw")


BEST_OF_CHOICES = [
    app_commands.Choice(name="Best of 1 (Standard)", value=1),
    app_commands.Choice(name="Best of 3", value=3),
    app_commands.Choice(name="Best of 5", value=5),
]


class QueueWaitView(View):
    def __init__(self, user_id: int):
        super().__init__(timeout=900)
        self.user_id = user_id

    @discord.ui.button(label="Leave Queue", style=discord.ButtonStyle.danger)
    async def leave_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            return await safe_respond(interaction, "Only the queued player can click Leave Queue here.", ephemeral=True)
        removed = await db.leave_duel_queue(str(self.user_id))
        self.stop()
        if removed:
            await interaction.response.edit_message(content="Removed from the duel matchmaking queue.", embed=None, view=None)
        else:
            await interaction.response.edit_message(content="You are no longer in the matchmaking queue.", embed=None, view=None)


# ── Duel Cog ─────────────────────────────────────────────────────────────────

class DuelCog(commands.Cog, name="Duel"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_view(AdminTicketView(bot=self.bot))
        self.duel_cleanup_loop.start()

    async def cog_unload(self):
        self.duel_cleanup_loop.cancel()

    @tasks.loop(minutes=1)
    async def duel_cleanup_loop(self):
        """Periodically cleans up stale duels in DB and deletes orphan channels in O(1) time."""
        try:
            expired = await db.cleanup_stale_duels()
            buffered = db.pop_expired_duels_for_cleanup()
            seen_ids = set()
            all_expired = []
            for d in [*expired, *buffered]:
                if d["id"] not in seen_ids:
                    seen_ids.add(d["id"])
                    all_expired.append(d)
            for d in all_expired:
                _cleanup_duel_resources(d["id"])
                vc_id = d.get("voice_channel_id")
                if vc_id:
                    ch = self.bot.get_channel(int(vc_id))
                    if not ch:
                        try:
                            ch = await self.bot.fetch_channel(int(vc_id))
                        except Exception:
                            ch = None
                    if ch:
                        try:
                            await ch.delete(reason="Duel expired")
                        except Exception:
                            pass
                arena_id = d.get("arena_channel_id") or _active_arena_channels.pop(d["id"], None)
                if arena_id:
                    ch = self.bot.get_channel(int(arena_id))
                    if not ch:
                        try:
                            ch = await self.bot.fetch_channel(int(arena_id))
                        except Exception:
                            ch = None
                    if ch:
                        try:
                            await ch.delete(reason="Duel expired")
                        except Exception:
                            pass
        except Exception as e:
            log_event("DUEL", f"Cleanup task warning: {e}", level="WARNING")

    async def _cleanup_orphaned_ended_channels(self):
        """One-time startup sweep to remove leftover arena/VC channels from duels that ended before a crash/restart."""
        try:
            async with db._lock:
                async with db._connect() as con:
                    active_rows = await (await con.execute(
                        "SELECT voice_channel_id, arena_channel_id FROM duels "
                        "WHERE status IN ('pending', 'active', 'solution_pending')"
                    )).fetchall()
                    active_ids = {str(cid) for r in active_rows for cid in r if cid}
                    stale_rows = await (await con.execute(
                        "SELECT id, voice_channel_id, arena_channel_id FROM duels "
                        "WHERE status IN ('ended', 'cancelled', 'expired') "
                        "AND (voice_channel_id IS NOT NULL OR arena_channel_id IS NOT NULL)"
                    )).fetchall()

            cleaned = 0
            for did, vc_id, arena_id in stale_rows:
                updates = []
                if vc_id and str(vc_id) not in active_ids:
                    ch = self.bot.get_channel(int(vc_id))
                    if not ch:
                        try:
                            ch = await self.bot.fetch_channel(int(vc_id))
                        except discord.NotFound:
                            ch = None
                        except Exception:
                            ch = False
                    if ch:
                        try:
                            await ch.delete(reason=f"Orphan cleanup for ended duel #{did}")
                            cleaned += 1
                        except Exception:
                            pass
                    if ch is not False:
                        updates.append("voice_channel_id = NULL")
                if arena_id and str(arena_id) not in active_ids:
                    ch = self.bot.get_channel(int(arena_id))
                    if not ch:
                        try:
                            ch = await self.bot.fetch_channel(int(arena_id))
                        except discord.NotFound:
                            ch = None
                        except Exception:
                            ch = False
                    if ch:
                        try:
                            await ch.delete(reason=f"Orphan cleanup for ended duel #{did}")
                            cleaned += 1
                        except Exception:
                            pass
                    if ch is not False:
                        updates.append("arena_channel_id = NULL")
                if updates:
                    async with db._lock:
                        async with db._connect() as con:
                            await con.execute(f"UPDATE duels SET {', '.join(updates)} WHERE id = ?", (did,))
                            await con.commit()
            if cleaned:
                log_event("DUEL", f"Startup orphan sweep removed {cleaned} leftover duel channel(s)")
        except Exception as e:
            log_event("DUEL", f"Startup orphan channel sweep warning: {e}", level="WARNING")

    @duel_cleanup_loop.before_loop
    async def before_cleanup(self):
        try:
            await self.bot.wait_until_ready()
            await self._cleanup_orphaned_ended_channels()
        except Exception:
            pass

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        """Voice state listener for duel voice channels (channel permission overwrites enforce speak=False)."""
        pass

    # ── Internal Core Challenge Initiation ───────────────────────────────────

    async def _handle_challenge(self, channel: discord.abc.Messageable, challenger: discord.Member,
                                opponent: discord.Member, criteria: str | None = None,
                                best_of: int = 1,
                                interaction: discord.Interaction | None = None):
        """Shared challenge creator for both slash commands and prefix commands."""
        ch_id = challenger.id
        op_id = opponent.id

        if ch_id == op_id:
            msg = "You cannot duel yourself."
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)

        if opponent.bot:
            msg = "You cannot duel a bot."
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)

        await db.get_or_create_user(str(ch_id), challenger.display_name)
        await db.get_or_create_user(str(op_id), opponent.display_name)

        # Check existing active duels (stale duels are auto-cleared first)
        existing1 = await db.get_active_duel_for_user(str(ch_id))
        if existing1:
            if existing1["status"] in ("active", "solution_pending"):
                msg = "You already have an active duel in progress. Use `/surrender` or `!resign` to forfeit."
                if interaction:
                    return await safe_respond(interaction, msg, ephemeral=True)
                return await channel.send(msg)
            elif existing1["status"] == "pending":
                if str(existing1["challenger_id"]) == str(ch_id):
                    # Auto-cancel challenger's previous unaccepted challenge so they don't get locked out
                    await db.cancel_duel(existing1["id"])
                else:
                    msg = "You have an incoming duel challenge pending! Use `!accept` or `!reject` first."
                    if interaction:
                        return await safe_respond(interaction, msg, ephemeral=True)
                    return await channel.send(msg)

        existing2 = await db.get_active_duel_for_user(str(op_id))
        if existing2:
            if existing2["status"] in ("active", "solution_pending"):
                msg = f"{opponent.display_name} already has an active duel match in progress."
            else:
                msg = f"{opponent.display_name} already has a pending duel challenge."
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)

        # Parse problem criteria and optional Best-of-N token
        try:
            min_diff, max_diff, topic, parsed_bo = parse_duel_criteria_with_format(criteria, default_best_of=best_of)
        except ValueError as exc:
            msg = str(exc)
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)
        topic_fallback_note = None
        problem = await db.pick_duel_problem(subject=topic, min_difficulty=min_diff, max_difficulty=max_diff)
        if not problem and topic:
            problem = await db.pick_duel_problem(subject=None, min_difficulty=min_diff, max_difficulty=max_diff)
            if problem:
                topic_fallback_note = f"No `{topic}` problems found for difficulty {min_diff}-{max_diff}; picked from all topics."

        if not problem:
            msg = "No problems found matching the criteria. Add problems with `/addproblem` first!"
            if interaction:
                return await safe_respond(interaction, msg, ephemeral=True)
            return await channel.send(msg)

        await db.leave_duel_queue(str(ch_id))
        duel_id = await db.create_duel(
            channel_id=str(channel.id),
            challenger_id=str(ch_id),
            opponent_id=str(op_id),
            subject_filter=topic,
            difficulty_filter=f"{min_diff}-{max_diff}",
            problem_id=problem["id"],
            best_of=parsed_bo,
        )
        log_event("DUEL", f"Duel #{duel_id} challenged: {challenger} vs {opponent} (Bo{parsed_bo}, D{min_diff}-D{max_diff}, topic={topic or 'any'})")

        embed = discord.Embed(
            title="Duel Challenge",
            description=(
                f"{challenger.mention} has challenged {opponent.mention} to a duel.\n\n"
                f"**Opponent:** Type `!accept` / `/accept` to accept or `!reject` / `/reject` to decline, or use the buttons below."
            ),
            color=discord.Color.red(),
        )
        embed.add_field(name="Challenger", value=challenger.display_name, inline=True)
        embed.add_field(name="Opponent",   value=opponent.display_name,   inline=True)
        embed.add_field(name="Format", value=f"Best of {parsed_bo}", inline=True)
        if topic:
            embed.add_field(name="Topic", value=topic.replace("_", " ").title(), inline=True)
        embed.add_field(name="Difficulty Range", value=f"D{min_diff} - D{max_diff}", inline=True)
        if topic_fallback_note:
            embed.add_field(name="Note", value=topic_fallback_note, inline=False)
        embed.set_footer(text="Challenge expires in 2 minutes.")

        view = ChallengeView(duel_id, challenger, opponent, self)
        if interaction:
            msg = await safe_respond(interaction, content=f"{opponent.mention}, you have been challenged.", embed=embed, view=view)
            view.message = msg
        else:
            msg = await channel.send(content=f"{opponent.mention}, you have been challenged.", embed=embed, view=view)
            view.message = msg

    # ── Core Acceptance & Arena Launch ───────────────────────────────────────

    async def _launch_duel_arena(self, origin_channel: discord.abc.Messageable, duel: dict,
                                 challenger: discord.User | discord.Member,
                                 opponent: discord.User | discord.Member):
        """Create arena/VC, activate duel in DB, and start voice gating or problem presentation."""
        guild = getattr(origin_channel, "guild", None)
        if not guild and duel.get("channel_id"):
            ch = self.bot.get_channel(int(duel["channel_id"]))
            if ch:
                guild = getattr(ch, "guild", None)
        if not guild and self.bot.guilds:
            guild = self.bot.guilds[0]

        await db.leave_duel_queue(str(challenger.id))
        await db.leave_duel_queue(str(opponent.id))

        arena_ch = None
        vc = None
        vc_error = ""
        if guild:
            ch_member = guild.get_member(challenger.id)
            if not ch_member:
                try:
                    ch_member = await guild.fetch_member(challenger.id)
                except Exception:
                    ch_member = challenger

            op_member = guild.get_member(opponent.id)
            if not op_member:
                try:
                    op_member = await guild.fetch_member(opponent.id)
                except Exception:
                    op_member = opponent

            if isinstance(ch_member, discord.Member) and isinstance(op_member, discord.Member):
                arena_ch, vc, vc_error = await create_duel_arena(guild, ch_member, op_member)

        target_channel = arena_ch or origin_channel
        if arena_ch:
            _active_arena_channels[duel["id"]] = arena_ch.id

        await db.activate_duel(
            duel_id=duel["id"],
            channel_id=str(target_channel.id),
            voice_channel_id=str(vc.id) if vc else None,
            arena_channel_id=str(arena_ch.id) if arena_ch else None,
        )

        if arena_ch:
            vc_info = f"\nVoice Channel: {vc.mention} (Muted during match)" if vc else vc_error
            await origin_channel.send(
                f"**Arena Ready:** {challenger.mention} and {opponent.mention}, please move to {arena_ch.mention} to compete!{vc_info}"
            )

        if vc:
            asyncio.create_task(
                self._wait_for_voice_join(guild, vc, challenger.id, opponent.id, target_channel, duel, origin_channel)
            )
        else:
            await self._present_duel_problem_with_gating(target_channel, duel, origin_channel, vc)

    async def execute_duel_accept(self, origin_channel: discord.abc.Messageable, duel: dict,
                                  accepted_by: discord.User | discord.Member,
                                  interaction: discord.Interaction | None = None):
        """Executes duel acceptance with concurrency locking, creates arena & voice channels, and presents problem."""
        async with _get_duel_lock(duel["id"]):
            current_duel = await _get_duel_by_id(duel["id"])
            if not current_duel or current_duel["status"] != "pending":
                msg = "This duel is no longer pending or has already been accepted."
                if interaction:
                    return await safe_respond(interaction, msg, ephemeral=True)
                return await origin_channel.send(msg)
            duel = current_duel

            challenger = await self.bot.fetch_user(int(duel["challenger_id"]))
            opponent = await self.bot.fetch_user(int(duel["opponent_id"]))
            await db.set_duel_status(duel["id"], "active")

            accept_msg = (
                f"**Duel accepted.**\n"
                f"{challenger.mention} vs {opponent.mention}\n"
                f"Preparing the arena and channels..."
            )
            if interaction:
                if not interaction.response.is_done():
                    await interaction.response.edit_message(content=accept_msg, view=None)
                else:
                    await interaction.followup.send(accept_msg)
            else:
                await origin_channel.send(accept_msg)

        await self._launch_duel_arena(origin_channel, duel, challenger, opponent)

    async def _wait_for_voice_join(self, guild: discord.Guild, vc: discord.VoiceChannel,
                                    challenger_id: int, opponent_id: int,
                                    target_channel: discord.abc.Messageable, duel: dict,
                                    origin_channel: discord.abc.Messageable):
        """Wait for both contestants to join the voice channel before presenting the problem."""
        timeout_seconds = 120  # 2 minutes timeout
        check_interval = 3
        start_time = discord.utils.utcnow()
        arena_ch = target_channel if target_channel != origin_channel else None

        class WaitView(discord.ui.View):
            def __init__(self):
                super().__init__(timeout=timeout_seconds)

            @discord.ui.button(label="Cancel Duel", style=discord.ButtonStyle.danger)
            async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
                if interaction.user.id == challenger_id or interaction.user.id == opponent_id:
                    async with _get_duel_lock(duel["id"]):
                        await db.cancel_duel(duel["id"])
                        _cleanup_duel_resources(duel["id"])
                    _schedule_channel_cleanup(vc, arena_ch, delay=5.0)
                    await safe_respond(interaction, "Duel cancelled. Cleaning up arena...", ephemeral=True)
                    self.stop()
                else:
                    await safe_respond(interaction, "Only contestants can cancel.", ephemeral=True)

        view = WaitView()
        status_msg = await target_channel.send(
            f"**Waiting for both contestants to join voice channel {vc.mention}...**\n"
            f"Challenger: Not joined\n"
            f"Opponent: Not joined",
            view=view
        )

        last_state = (False, False)
        last_edit_time = 0.0

        while True:
            await asyncio.sleep(check_interval)

            current_duel = await db.get_duel(duel["id"])
            if not current_duel or current_duel["status"] in ("cancelled", "ended", "expired"):
                try:
                    await status_msg.edit(content="Duel was cancelled.", view=None)
                except Exception:
                    pass
                _schedule_channel_cleanup(vc, arena_ch, delay=5.0)
                return

            now_dt = discord.utils.utcnow()
            elapsed = (now_dt - start_time).total_seconds()
            if elapsed > timeout_seconds:
                try:
                    await status_msg.edit(
                        content="Timeout. Contestants did not join the voice channel in time. Duel cancelled.",
                        view=None
                    )
                except Exception:
                    pass
                async with _get_duel_lock(duel["id"]):
                    await db.cancel_duel(duel["id"])
                    _cleanup_duel_resources(duel["id"])
                _schedule_channel_cleanup(vc, arena_ch, delay=10.0)
                return

            vc_members = [m.id for m in vc.members]
            challenger_joined = challenger_id in vc_members
            opponent_joined = opponent_id in vc_members
            curr_state = (challenger_joined, opponent_joined)

            if challenger_joined and opponent_joined:
                try:
                    await status_msg.edit(
                        content="Both contestants joined. Starting duel...",
                        view=None
                    )
                except Exception:
                    pass
                break

            if curr_state != last_state or (elapsed - last_edit_time) >= 15.0:
                last_state = curr_state
                last_edit_time = elapsed
                try:
                    await status_msg.edit(
                        content=f"**Waiting for both contestants to join voice channel {vc.mention}...**\n"
                        f"Challenger: {'Joined' if challenger_joined else 'Not joined'}\n"
                        f"Opponent: {'Joined' if opponent_joined else 'Not joined'}\n"
                        f"Time remaining: {int(timeout_seconds - elapsed)}s"
                    )
                except Exception:
                    pass

        await self._present_duel_problem_with_gating(target_channel, duel, origin_channel, vc)

    async def _present_duel_problem_with_gating(self, target_channel: discord.abc.Messageable, duel: dict,
                                                 origin_channel: discord.abc.Messageable,
                                                 vc: discord.VoiceChannel | None):
        """Present the duel problem after voice gating is satisfied."""
        latest = await db.get_duel(duel["id"]) or duel
        problem = await db.get_problem(latest["problem_id"]) if latest.get("problem_id") else None
        if not problem:
            problem = await db.pick_duel_problem()
            if problem:
                async with db._lock:
                    async with db._connect() as con:
                        await con.execute("UPDATE duels SET problem_id = ? WHERE id = ?", (problem["id"], latest["id"]))
                        await con.commit()
        if not problem:
            async with _get_duel_lock(latest["id"]):
                await db.cancel_duel(latest["id"])
                _cleanup_duel_resources(latest["id"])
            arena_ch = target_channel if target_channel != origin_channel else None
            _schedule_channel_cleanup(vc, arena_ch, delay=5.0)
            await target_channel.send("No duel-eligible problems are available. Duel cancelled.")
            return
        best_of = int(latest.get("best_of") or 1)
        cur_r = int(latest.get("current_round") or 1)
        cs = int(latest.get("challenger_score") or 0)
        os_ = int(latest.get("opponent_score") or 0)
        await present_duel_problem(
            target_channel,
            problem,
            latest["id"],
            self.bot,
            vc,
            round_num=cur_r,
            best_of=best_of,
            score_text=f"{cs} - {os_}",
        )

    # ── Shared Action Helpers ────────────────────────────────────────────────

    async def _resolve_user_active_duel(self, user_id: int, channel_id: int, required_status: str = "active") -> dict | None:
        duel = await db.get_active_duel_for_user(str(user_id))
        if duel and duel["status"] == required_status:
            return duel
        ch_duel = await db.get_duel_by_channel(channel_id)
        if ch_duel and ch_duel["status"] == required_status:
            if str(user_id) in (str(ch_duel["challenger_id"]), str(ch_duel["opponent_id"])):
                return ch_duel
        return None

    async def _do_draw(self, user: discord.User | discord.Member, channel: discord.abc.Messageable,
                       interaction: discord.Interaction | None = None):
        duel = await self._resolve_user_active_duel(user.id, channel.id, "active")
        if not duel:
            msg = "You are not in an active duel."
            return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

        async with _get_duel_lock(duel["id"]):
            latest = await _get_duel_by_id(duel["id"])
            if not latest or latest["status"] != "active":
                msg = "This duel is no longer active."
                return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

            uid = user.id
            _draw_agreements.setdefault(duel["id"], set()).add(uid)
            other_uid = int(latest["opponent_id"]) if uid == int(latest["challenger_id"]) else int(latest["challenger_id"])
            vc = self.bot.get_channel(int(latest["voice_channel_id"])) if latest.get("voice_channel_id") else None

            if len(_draw_agreements[duel["id"]]) >= 2:
                if interaction:
                    await safe_respond(interaction, "Draw accepted!", ephemeral=True)
                await _resolve_draw(self.bot, duel["id"], channel, "Both players agreed to a draw.", vc)
            else:
                if interaction:
                    await safe_respond(interaction, "Draw offer noted — waiting for opponent.", ephemeral=True)
                await channel.send(
                    f"{user.mention} has offered a draw! <@{other_uid}>, type `!draw` / `/draw` or click **Agree to Draw** to accept."
                )

    async def _do_resign(self, user: discord.User | discord.Member, channel: discord.abc.Messageable,
                         interaction: discord.Interaction | None = None):
        duel = await self._resolve_user_active_duel(user.id, channel.id, "active")
        if not duel:
            msg = "You are not in an active duel to resign."
            return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

        async with _get_duel_lock(duel["id"]):
            latest = await _get_duel_by_id(duel["id"])
            if not latest or latest["status"] != "active":
                msg = "This duel is no longer active."
                return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

            winner_id = int(latest["opponent_id"]) if user.id == int(latest["challenger_id"]) else int(latest["challenger_id"])
            vc = self.bot.get_channel(int(latest["voice_channel_id"])) if latest.get("voice_channel_id") else None
            if interaction:
                await safe_respond(interaction, "You surrendered the duel.", ephemeral=True)
            await _finalize_win(
                bot=self.bot,
                channel=channel,
                duel=latest,
                winner_id=winner_id,
                loser_id=user.id,
                voice_channel=vc,
                reason_msg=f"{user.mention} resigned from the duel.",
                force_series_end=True,
            )

    async def _do_submit_solution(self, user: discord.User | discord.Member, steps: str,
                                  channel: discord.abc.Messageable, interaction: discord.Interaction | None = None):
        duel = await self._resolve_user_active_duel(user.id, channel.id, "solution_pending")
        if not duel:
            msg = "No duel is currently awaiting your solution."
            return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

        async with _get_duel_lock(duel["id"]):
            latest = await _get_duel_by_id(duel["id"])
            if not latest or latest["status"] != "solution_pending":
                msg = "No duel is currently awaiting your solution."
                return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))
            if str(user.id) != str(latest.get("winner_id")):
                msg = "Only the declared winner can submit the solution."
                return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))
            if latest.get("solution_status") in ("submitted", "disputed"):
                msg = "Solution has already been submitted for this duel."
                return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

            await db.save_duel_solution(latest["id"], steps)
            pending_view = _pending_solution_views.pop(latest["id"], None)
            if pending_view:
                pending_view.solution_submitted = True
                pending_view.stop()

        confirm_msg = "Solution submitted! Waiting for opponent review."
        if interaction:
            await safe_respond(interaction, confirm_msg, ephemeral=True)
        else:
            await channel.send(confirm_msg)

        try:
            winner_id = int(latest["winner_id"])
            opponent_id = int(latest["opponent_id"]) if winner_id == int(latest["challenger_id"]) else int(latest["challenger_id"])
            winner = await self.bot.fetch_user(winner_id)
            opponent = await self.bot.fetch_user(opponent_id)
            problem = await db.get_problem(latest["problem_id"]) if latest.get("problem_id") else None
            vc = self.bot.get_channel(int(latest["voice_channel_id"])) if latest.get("voice_channel_id") else None
            prob_hdr = (
                f"**Problem #{problem['id']}** ({problem['subject'].replace('_', ' ').title()} - D{problem['difficulty']})\n\n"
                if problem else "**Problem:** (Deleted / Unavailable)\n\n"
            )

            embed = discord.Embed(
                title="Winner Solution Submitted",
                description=(
                    f"**Submitted by:** {winner.mention}\n"
                    f"{prob_hdr}"
                    f"**Solution / Steps:**\n```\n{steps[:1800]}\n```"
                ),
                color=discord.Color.teal(),
            )
            embed.set_footer(text=f"{opponent.display_name} has 3 minutes to review. Accept or Object by opening a ticket.")

            review_view = SolutionReviewView(
                duel_id=latest["id"],
                winner=winner,
                opponent=opponent,
                duel=latest,
                problem=problem,
                vc=vc,
                solution_text=steps,
                bot=self.bot,
            )
            msg = await channel.send(
                content=f"{opponent.mention}, please review {winner.mention}'s solution below:",
                embed=embed,
                view=review_view,
            )
            review_view.message = msg
        except Exception as e:
            print(f"Error presenting solution review: {e}")

    async def _build_status_embed(self, target: discord.User | discord.Member) -> discord.Embed | None:
        duel = await db.get_active_duel_for_user(str(target.id))
        if not duel:
            return None
        ch_id = duel["challenger_id"]
        op_id = duel["opponent_id"]
        round_num = int(duel.get("current_round") or 1)
        best_of = int(duel.get("best_of") or 1)
        c_att = await db.get_duel_incorrect_attempt_count(duel["id"], ch_id, round_number=round_num)
        o_att = await db.get_duel_incorrect_attempt_count(duel["id"], op_id, round_number=round_num)

        ts_str = duel.get("started_at") or duel.get("created_at") or ""
        elapsed_str = "N/A"
        if ts_str:
            try:
                clean_ts = str(ts_str).replace("Z", "+00:00").strip()
                dt = datetime.fromisoformat(clean_ts) if "T" in clean_ts else datetime.strptime(clean_ts, "%Y-%m-%d %H:%M:%S")
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                elapsed_str = human_duration((datetime.now(timezone.utc) - dt).total_seconds())
            except Exception:
                pass

        embed = discord.Embed(title=f"Duel #{duel['id']} Status", color=discord.Color.gold())
        embed.add_field(name="Status", value=duel["status"].replace("_", " ").title(), inline=True)
        embed.add_field(name="Problem", value=f"#{duel['problem_id']}", inline=True)
        embed.add_field(name="Elapsed", value=elapsed_str, inline=True)
        if best_of > 1:
            c_sc = int(duel.get("challenger_score") or 0)
            o_sc = int(duel.get("opponent_score") or 0)
            embed.add_field(name="Series", value=f"Best of {best_of} (Round {round_num})", inline=True)
            embed.add_field(name="Score", value=f"<@{ch_id}> {c_sc} - {o_sc} <@{op_id}>", inline=True)
        embed.add_field(name="Challenger", value=f"<@{ch_id}> ({c_att} wrong)", inline=True)
        embed.add_field(name="Opponent", value=f"<@{op_id}> ({o_att} wrong)", inline=True)
        if duel.get("arena_channel_id"):
            embed.add_field(name="Arena", value=f"<#{duel['arena_channel_id']}>", inline=True)
        return embed

    async def _build_history_embed(self, target: discord.User | discord.Member) -> discord.Embed:
        rows = await db.get_duel_history(str(target.id), limit=10)
        embed = discord.Embed(title=f"Duel History — {target.display_name}", color=discord.Color.blurple())
        if not rows:
            embed.description = "No completed duels yet."
            return embed
        lines = []
        uid = str(target.id)
        for d in rows:
            other_id = d["opponent_id"] if str(d["challenger_id"]) == uid else d["challenger_id"]
            st = d["status"]
            wid = d.get("winner_id")
            if st == "ended":
                if wid is None:
                    outcome = "[DRAW]"
                elif str(wid) == uid:
                    outcome = "[WON]"
                else:
                    outcome = "[LOST]"
            else:
                outcome = f"[{st.upper()}]"
            bo = int(d.get("best_of") or 1)
            bo_tag = f" [Bo{bo}: {d.get('challenger_score', 0)}-{d.get('opponent_score', 0)}]" if bo > 1 else ""
            lines.append(f"`#{d['id']}` {outcome}{bo_tag} vs <@{other_id}> (Problem #{d.get('problem_id', '?')})")
        embed.description = "\n".join(lines)
        return embed

    async def _handle_queue(self, channel: discord.abc.Messageable, user: discord.User | discord.Member,
                            criteria: str | None = None, best_of: int = 1,
                            interaction: discord.Interaction | None = None):
        guild = getattr(channel, "guild", None)
        if not guild:
            msg = "Matchmaking queue can only be used inside a server channel."
            return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

        u_row = await db.get_or_create_user(str(user.id), user.display_name)
        existing = await db.get_active_duel_for_user(str(user.id))
        if existing:
            if existing["status"] in ("active", "solution_pending"):
                msg = "You already have an active duel in progress. Finish or `/surrender` first."
                return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))
            elif existing["status"] == "pending":
                if str(existing["challenger_id"]) == str(user.id):
                    await db.cancel_duel(existing["id"])
                else:
                    msg = "You have an incoming duel challenge pending. Use `!accept` or `!reject` first."
                    return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

        try:
            min_diff, max_diff, topic, parsed_bo = parse_duel_criteria_with_format(criteria, default_best_of=best_of)
        except ValueError as exc:
            msg = str(exc)
            return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

        has_prob = await db.has_duel_problem(subject=topic, min_difficulty=min_diff, max_difficulty=max_diff)
        if not has_prob and topic:
            has_prob = await db.has_duel_problem(subject=None, min_difficulty=min_diff, max_difficulty=max_diff)
        if not has_prob:
            msg = f"No duel-eligible problems exist for D{min_diff}-D{max_diff}."
            return await (safe_respond(interaction, msg, ephemeral=True) if interaction else channel.send(msg))

        res = await db.join_or_match_duel_queue(
            user_id=str(user.id),
            channel_id=str(channel.id),
            guild_id=str(guild.id),
            subject_filter=topic,
            min_difficulty=min_diff,
            max_difficulty=max_diff,
            best_of=parsed_bo,
            elo_snapshot=int(u_row["elo_rating"]),
        )

        if not res["matched"]:
            topic_disp = topic.replace("_", " ").title() if topic else "Any"
            embed = discord.Embed(
                title="Joined Duel Matchmaking Queue",
                description="Searching for a compatible opponent with overlapping difficulty, topic, and format.",
                color=discord.Color.blurple(),
            )
            embed.add_field(name="Player", value=f"{user.mention} (Elo {u_row['elo_rating']})", inline=True)
            embed.add_field(name="Format", value=f"Best of {parsed_bo}", inline=True)
            embed.add_field(name="Difficulty", value=f"D{min_diff} - D{max_diff}", inline=True)
            embed.add_field(name="Topic", value=topic_disp, inline=True)
            embed.set_footer(text="Queue entry expires automatically in 15 minutes.")
            view = QueueWaitView(user.id)
            if interaction:
                return await safe_respond(interaction, embed=embed, view=view)
            return await channel.send(embed=embed, view=view)

        opp_info = res["opponent"]
        matched_topic = res["subject_filter"]
        m_min = res["min_difficulty"]
        m_max = res["max_difficulty"]
        m_bo = res["best_of"]

        problem = await db.pick_duel_problem(subject=matched_topic, min_difficulty=m_min, max_difficulty=m_max)
        if not problem and matched_topic:
            problem = await db.pick_duel_problem(subject=None, min_difficulty=m_min, max_difficulty=m_max)
        if not problem:
            opp_uid = int(opp_info["user_id"])
            msg = f"Matched with <@{opp_uid}>, but no auto-gradable problems exist in the overlapped difficulty range (`D{m_min}-D{m_max}`). Both players were removed from queue."
            return await (safe_respond(interaction, msg) if interaction else channel.send(msg))

        opp_user = await self.bot.fetch_user(int(opp_info["user_id"]))
        duel_id = await db.create_duel(
            channel_id=str(channel.id),
            challenger_id=str(opp_user.id),
            opponent_id=str(user.id),
            subject_filter=matched_topic,
            difficulty_filter=f"{m_min}-{m_max}",
            problem_id=problem["id"],
            best_of=m_bo,
        )
        await db.set_duel_status(duel_id, "active")
        log_event("DUEL", f"Queue match Duel #{duel_id}: {opp_user} vs {user} (Bo{m_bo}, D{m_min}-D{m_max}, topic={matched_topic or 'any'})")
        duel = await db.get_duel(duel_id)

        topic_disp = matched_topic.replace("_", " ").title() if matched_topic else "Any"
        match_msg = (
            f"**Match Found** (`Best of {m_bo}` | `D{m_min}-D{m_max}` | Topic `{topic_disp}`)\n"
            f"{opp_user.mention} vs {user.mention} — Preparing duel arena..."
        )
        if interaction:
            await safe_respond(interaction, match_msg)
        else:
            await channel.send(match_msg)

        await self._launch_duel_arena(channel, duel, opp_user, user)

    async def _build_queue_status_embed(self, guild: discord.Guild | None, user: discord.User | discord.Member) -> discord.Embed:
        if not guild:
            return discord.Embed(title="Matchmaking Queue", description="Queue status is only available in a server channel.", color=discord.Color.blurple())
        entries = await db.get_guild_queue_snapshot(str(guild.id))
        embed = discord.Embed(title=f"Duel Matchmaking Queue ({len(entries)} waiting)", color=discord.Color.blurple())
        if not entries:
            embed.description = "No players are currently waiting in the queue. Use `/queue` or `!queue` to join."
            return embed
        lines = []
        for idx, e in enumerate(entries[:15], start=1):
            topic_disp = e["subject_filter"].replace("_", " ").title() if e.get("subject_filter") else "Any"
            marker = " (You)" if str(e["user_id"]) == str(user.id) else ""
            lines.append(
                f"`{idx}.` <@{e['user_id']}>{marker} — Elo `{e['elo_snapshot']}` | Best of {e['best_of']} | `D{e['min_difficulty']}-D{e['max_difficulty']}` | Topic `{topic_disp}`"
            )
        embed.description = "\n".join(lines)
        return embed

    # ── Slash Commands ───────────────────────────────────────────────────────

    @app_commands.command(name="duel", description="Challenge someone to a duel")
    @app_commands.describe(
        opponent="The member to challenge",
        criteria="Problem criteria (e.g. 1 10, mechanics 5 8, d3 d7, modern physics)",
        best_of="Series length (default Best of 1)",
    )
    @app_commands.choices(best_of=BEST_OF_CHOICES)
    async def duel_slash(self, interaction: discord.Interaction, opponent: discord.Member,
                         criteria: str = None, best_of: int = 1):
        await self._handle_challenge(interaction.channel, interaction.user, opponent, criteria, best_of=best_of, interaction=interaction)

    @app_commands.command(name="queue", description="Join the duel matchmaking queue")
    @app_commands.describe(
        criteria="Problem criteria (e.g. 1 10, mechanics 5 8, bo3 d3 d7)",
        best_of="Series length (default Best of 1)",
    )
    @app_commands.choices(best_of=BEST_OF_CHOICES)
    async def queue_slash(self, interaction: discord.Interaction, criteria: str = None, best_of: int = 1):
        await self._handle_queue(interaction.channel, interaction.user, criteria, best_of=best_of, interaction=interaction)

    @app_commands.command(name="leavequeue", description="Leave the duel matchmaking queue")
    async def leavequeue_slash(self, interaction: discord.Interaction):
        removed = await db.leave_duel_queue(str(interaction.user.id))
        if removed:
            await safe_respond(interaction, "Removed from the duel matchmaking queue.", ephemeral=True)
        else:
            await safe_respond(interaction, "You are not currently in the matchmaking queue.", ephemeral=True)

    @app_commands.command(name="queuestatus", description="View players waiting in the duel matchmaking queue")
    async def queuestatus_slash(self, interaction: discord.Interaction):
        embed = await self._build_queue_status_embed(interaction.guild, interaction.user)
        await safe_respond(interaction, embed=embed, ephemeral=True)

    @app_commands.command(name="accept", description="Accept your pending duel challenge")
    async def accept_slash(self, interaction: discord.Interaction):
        pending = await db.get_pending_duel_for_opponent(str(interaction.user.id))
        if not pending:
            return await safe_respond(interaction, "You don't have any pending duel challenges to accept.", ephemeral=True)
        await self.execute_duel_accept(interaction.channel, pending, interaction.user, interaction=interaction)

    @app_commands.command(name="reject", description="Decline your pending duel challenge")
    async def reject_slash(self, interaction: discord.Interaction):
        pending = await db.get_pending_duel_for_opponent(str(interaction.user.id))
        if not pending:
            return await safe_respond(interaction, "You don't have any pending duel challenges to decline.", ephemeral=True)
        async with _get_duel_lock(pending["id"]):
            cancelled = await db.cancel_duel(pending["id"], expected_statuses=("pending",))
            if not cancelled:
                return await safe_respond(interaction, "This duel is no longer pending.", ephemeral=True)
            _cleanup_duel_resources(pending["id"])
        await safe_respond(interaction, f"{interaction.user.display_name} declined the duel challenge.")

    @app_commands.command(name="submit", description="Submit an answer for your active duel")
    @app_commands.describe(answer="Your answer")
    async def submit_slash(self, interaction: discord.Interaction, answer: str):
        duel = await self._resolve_user_active_duel(interaction.user.id, interaction.channel.id, "active")
        if not duel:
            return await safe_respond(interaction, "You are not in an active duel.", ephemeral=True)
        await process_answer_submission(self.bot, duel["id"], interaction.user, answer.strip(), interaction.channel, interaction=interaction)

    @app_commands.command(name="draw", description="Offer or accept a draw in your active duel")
    async def draw_slash(self, interaction: discord.Interaction):
        await self._do_draw(interaction.user, interaction.channel, interaction=interaction)

    @app_commands.command(name="solution", description="Submit step-by-step solution after winning a duel")
    @app_commands.describe(steps="Your derivation / solution steps")
    async def solution_slash(self, interaction: discord.Interaction, steps: str):
        await self._do_submit_solution(interaction.user, steps, interaction.channel, interaction=interaction)

    @app_commands.command(name="cancel", description="Cancel your pending duel challenge")
    async def cancel_slash(self, interaction: discord.Interaction):
        existing = await db.get_active_duel_for_user(str(interaction.user.id))
        if not existing:
            return await safe_respond(interaction, "No active duel found.", ephemeral=True)
        if existing["status"] != "pending":
            return await safe_respond(interaction, "Duel is already in progress. Use `/surrender` or `!resign`.", ephemeral=True)
        if str(existing["challenger_id"]) != str(interaction.user.id):
            return await safe_respond(interaction, "Only the challenger can cancel. Use `/reject` to decline an incoming challenge.", ephemeral=True)
        async with _get_duel_lock(existing["id"]):
            cancelled = await db.cancel_duel(existing["id"], expected_statuses=("pending",))
            if not cancelled:
                return await safe_respond(interaction, "Duel is no longer pending.", ephemeral=True)
            _cleanup_duel_resources(existing["id"])
        await safe_respond(interaction, "Pending duel cancelled.")

    @app_commands.command(name="surrender", description="Surrender your active duel")
    async def surrender_slash(self, interaction: discord.Interaction):
        await self._do_resign(interaction.user, interaction.channel, interaction=interaction)

    @app_commands.command(name="duel_status", description="Check your active or pending duel status")
    @app_commands.describe(user="Player to check (defaults to yourself)")
    async def duel_status_slash(self, interaction: discord.Interaction, user: discord.Member = None):
        target = user or interaction.user
        embed = await self._build_status_embed(target)
        if not embed:
            return await safe_respond(interaction, f"{target.display_name} has no active or pending duel.", ephemeral=True)
        await safe_respond(interaction, embed=embed)

    @app_commands.command(name="duel_history", description="View recent completed duels")
    @app_commands.describe(user="Player to inspect (defaults to yourself)")
    async def duel_history_slash(self, interaction: discord.Interaction, user: discord.Member = None):
        target = user or interaction.user
        embed = await self._build_history_embed(target)
        await safe_respond(interaction, embed=embed)

    # ── Prefix Commands ──────────────────────────────────────────────────────

    @commands.command(name="duel", aliases=["challenge"])
    async def cmd_duel(self, ctx, opponent: discord.Member, *, criteria: str = ""):
        """Challenge someone to a duel via text command. Usage: !duel @user [criteria]"""
        await self._handle_challenge(ctx.channel, ctx.author, opponent, criteria)

    @commands.command(name="accept")
    async def cmd_accept(self, ctx):
        """Accept a pending duel challenge. Usage: !accept"""
        pending = await db.get_pending_duel_for_opponent(str(ctx.author.id))
        if not pending:
            return await ctx.send("You don't have any pending duel challenges to accept.")
        await self.execute_duel_accept(ctx.channel, pending, ctx.author)

    @commands.command(name="reject", aliases=["decline"])
    async def cmd_reject(self, ctx):
        """Decline a pending duel challenge. Usage: !reject"""
        pending = await db.get_pending_duel_for_opponent(str(ctx.author.id))
        if not pending:
            return await ctx.send("You don't have any pending duel challenges to decline.")
        async with _get_duel_lock(pending["id"]):
            cancelled = await db.cancel_duel(pending["id"], expected_statuses=("pending",))
            if not cancelled:
                return await ctx.send("This duel is no longer pending.")
            _cleanup_duel_resources(pending["id"])
        await ctx.send(f"{ctx.author.display_name} declined the duel challenge.")

    @commands.command(name="submit")
    async def cmd_submit(self, ctx, *, answer: str):
        """Submit an answer to an active duel. Usage: !submit <answer>"""
        duel = await self._resolve_user_active_duel(ctx.author.id, ctx.channel.id, "active")
        if not duel:
            return await ctx.send("You are not in an active duel.")
        await process_answer_submission(self.bot, duel["id"], ctx.author, answer.strip(), ctx.channel)

    @commands.command(name="draw")
    async def cmd_draw(self, ctx):
        """Offer or accept a draw in an active duel. Usage: !draw"""
        await self._do_draw(ctx.author, ctx.channel)

    @commands.command(name="resign", aliases=["surrender"])
    async def cmd_resign(self, ctx):
        """Resign from an active duel. Usage: !resign"""
        await self._do_resign(ctx.author, ctx.channel)

    @commands.command(name="cancel")
    async def cmd_cancel(self, ctx):
        """Cancel your pending duel challenge. Usage: !cancel"""
        existing = await db.get_active_duel_for_user(str(ctx.author.id))
        if not existing:
            return await ctx.send("No active duel found.")
        if existing["status"] != "pending":
            return await ctx.send("Duel is already in progress. Use `!resign` to forfeit.")
        if str(existing["challenger_id"]) != str(ctx.author.id):
            return await ctx.send("Only the challenger can cancel. Use `!reject` to decline an incoming challenge.")
        async with _get_duel_lock(existing["id"]):
            cancelled = await db.cancel_duel(existing["id"], expected_statuses=("pending",))
            if not cancelled:
                return await ctx.send("Duel is no longer pending.")
            _cleanup_duel_resources(existing["id"])
        await ctx.send("Pending duel cancelled.")

    @commands.command(name="solution")
    async def cmd_solution(self, ctx, *, steps: str):
        """Winner submits step-by-step solution derivation. Usage: !solution <steps>"""
        await self._do_submit_solution(ctx.author, steps, ctx.channel)

    @commands.command(name="duelstatus", aliases=["dstatus"])
    async def cmd_duel_status(self, ctx, user: discord.Member = None):
        """Check active or pending duel status. Usage: !duelstatus [@user]"""
        target = user or ctx.author
        embed = await self._build_status_embed(target)
        if not embed:
            return await ctx.send(f"{target.display_name} has no active or pending duel.")
        await ctx.send(embed=embed)

    @commands.command(name="duelhistory", aliases=["dhistory"])
    async def cmd_duel_history(self, ctx, user: discord.Member = None):
        """View recent completed duels. Usage: !duelhistory [@user]"""
        target = user or ctx.author
        embed = await self._build_history_embed(target)
        await ctx.send(embed=embed)

    @commands.command(name="queue", aliases=["q"])
    async def cmd_queue(self, ctx, *, criteria: str = ""):
        """Join the duel matchmaking queue. Usage: !queue [bo3|bo5] [difficulty/topic criteria]"""
        await self._handle_queue(ctx.channel, ctx.author, criteria)

    @commands.command(name="leavequeue", aliases=["lq", "unqueue"])
    async def cmd_leave_queue(self, ctx):
        """Leave the duel matchmaking queue. Usage: !leavequeue"""
        removed = await db.leave_duel_queue(str(ctx.author.id))
        if removed:
            await ctx.send("Removed from the duel matchmaking queue.")
        else:
            await ctx.send("You are not currently in the matchmaking queue.")

    @commands.command(name="queuestatus", aliases=["qs"])
    async def cmd_queue_status(self, ctx):
        """View players currently in the matchmaking queue. Usage: !queuestatus"""
        embed = await self._build_queue_status_embed(ctx.guild, ctx.author)
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(DuelCog(bot))
