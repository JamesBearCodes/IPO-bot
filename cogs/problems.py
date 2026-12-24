import asyncio
import difflib
import io
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
import discord
from discord.ext import commands
from discord import app_commands
from PIL import Image
from config import (
    DIAGRAMS_DIR, ADMIN_ROLE_IDS, MOD_CHANNEL_ID,
    VERIFIERS_CHANNEL_ID, VERIFIERS_ROLE_ID,
    BOT_PINGS_CHANNEL_ID, DAILY_CHANNEL_ID, DAILY_ROLE_ID,
    REPORTS_CHANNEL_ID, FIXERS_ROLE_ID,
)
import database as db
from bot_logger import log_event
from latex_renderer import render_latex_to_bytesio
from utils import (
    problem_embed, human_duration, is_correct_problem_answer,
    parse_mcq_answers, resolve_local_image, extract_numeric_value,
    parse_sources_input, format_sources, sanitize_image_ref,
    is_correct_part_answer, is_proof_part, part_embed,
)

# ── Topic Mappings and Aliases ───────────────────────────────────────────────

TOPIC_MAP = {
    "m": "mechanics",
    "mech": "mechanics",
    "mechanics": "mechanics",
    "kinematics": "mechanics",
    "rotational": "mechanics",
    "nlm": "mechanics",
    "wep": "mechanics",

    "th": "thermodynamics",
    "thermo": "thermodynamics",
    "thermodynamics": "thermodynamics",
    "ktg": "thermodynamics",
    "heat": "thermodynamics",

    "em": "electromagnetism",
    "electrodynamics": "electromagnetism",
    "electromagnetism": "electromagnetism",
    "electricity": "electromagnetism",
    "magnetism": "electromagnetism",
    "electrostatics": "electromagnetism",
    "magnetostatics": "electromagnetism",

    "wo": "waves_optics",
    "waves": "waves_optics",
    "optics": "waves_optics",
    "waves_optics": "waves_optics",
    "wave": "waves_optics",

    "mp": "modern_physics",
    "modern": "modern_physics",
    "modern_physics": "modern_physics",
    "quantum": "modern_physics",
    "nuclear": "modern_physics",
    "atomic": "modern_physics",

    "shm": "shm",
    "oscillations": "shm",
    "oscillation": "shm",

    "fl": "fluids",
    "fluid": "fluids",
    "fluids": "fluids",
    "hydrodynamics": "fluids",

    "gr": "gravitation",
    "gravity": "gravitation",
    "gravitation": "gravitation",

    "exp": "experimental_physics",
    "experimental": "experimental_physics",
    "experimental_physics": "experimental_physics",
    "errors": "experimental_physics",
}

CANONICAL_TOPICS = {
    "mechanics": "Mechanics [m, mech, kinematics, rotational, nlm, wep]",
    "thermodynamics": "Thermodynamics [th, thermo, ktg, heat]",
    "electromagnetism": "Electromagnetism [em, electrodynamics, electrostatics, magnetism]",
    "waves_optics": "Waves & Optics [wo, waves, optics]",
    "modern_physics": "Modern Physics [mp, modern, quantum, nuclear, atomic]",
    "shm": "SHM & Oscillations [shm, oscillations]",
    "fluids": "Fluids [fl, fluid, hydrodynamics]",
    "gravitation": "Gravitation [gr, gravity]",
    "experimental_physics": "Experimental [exp, experimental, errors]",
}

CANONICAL_TOPIC_NAMES = {
    "mechanics": "Mechanics",
    "thermodynamics": "Thermodynamics",
    "electromagnetism": "Electromagnetism",
    "waves_optics": "Waves & Optics",
    "modern_physics": "Modern Physics",
    "shm": "SHM & Oscillations",
    "fluids": "Fluids",
    "gravitation": "Gravitation",
    "experimental_physics": "Experimental",
}


def valid_topics_help_text() -> str:
    lines = [f"- `{key}`: {label}" for key, label in CANONICAL_TOPICS.items()]
    return "Valid topics and aliases:\n" + "\n".join(lines)


def resolve_topic(raw_topic: str | None) -> str | None:
    if not raw_topic:
        return None
    cleaned = raw_topic.strip().lower().replace("[", "").replace("]", "").replace(" ", "_")
    return TOPIC_MAP.get(cleaned)


TOPIC_CHOICES = [
    app_commands.Choice(name=CANONICAL_TOPIC_NAMES[key], value=key)
    for key in CANONICAL_TOPICS
]


def parse_problem_args(*args: str) -> tuple[int, int, str | None]:
    """
    Parses and validates arguments for !search and duel criteria.
    Supports difficulty numbers (1-10, or D1-D10) and valid topic codes/names in any order.
    Raises ValueError for unrecognized topics or invalid numbers.
    """
    numbers: list[int] = []
    topic_tokens: list[str] = []

    for arg in args:
        stripped = arg.strip()
        if not stripped:
            continue
        norm_num = stripped[1:] if len(stripped) >= 2 and stripped[0].lower() == "d" and stripped[1:].isdigit() else stripped
        if norm_num.lstrip("+-").isdigit():
            val = int(norm_num)
            if not 1 <= val <= 10:
                raise ValueError(f"Difficulty '{stripped}' must be between D1 and D10 (1 to 10).")
            numbers.append(val)
        else:
            topic_tokens.append(stripped)

    if len(numbers) > 2:
        raise ValueError("Provide at most two difficulty values (min and max, D1-D10).")

    if not numbers:
        lower_limit, upper_limit = 1, 10
    elif len(numbers) == 1:
        lower_limit = numbers[0]
        upper_limit = 10
    else:
        n1, n2 = numbers[0], numbers[1]
        lower_limit = min(n1, n2)
        upper_limit = max(n1, n2)

    topic = None
    if topic_tokens:
        raw_topic = "_".join(topic_tokens)
        topic = resolve_topic(raw_topic)
        if topic is None:
            raise ValueError(f"Unknown topic `{' '.join(topic_tokens)}`.\n{valid_topics_help_text()}")

    return lower_limit, upper_limit, topic


def parse_cproblem_args(*args: str) -> tuple[int, int, str | None, float, int]:
    """
    Parses and validates arguments for !cproblem.
    Supports difficulty numbers (1-10 / D1-D10), community rating (0-10), and topic.
    Raises ValueError for unrecognized topics or invalid numbers.
    """
    numbers: list[float] = []
    topic_tokens: list[str] = []

    for arg in args:
        stripped = arg.strip()
        if not stripped:
            continue
        norm_num = stripped[1:] if len(stripped) >= 2 and stripped[0].lower() == "d" and stripped[1:].isdigit() else stripped
        try:
            val = float(norm_num)
            if not 0 <= val <= 10:
                raise ValueError(f"Value '{stripped}' must be between 0 and 10.")
            numbers.append(val)
        except ValueError as exc:
            if "must be between" in str(exc):
                raise
            topic_tokens.append(stripped)

    if len(numbers) > 3:
        raise ValueError("Too many numeric arguments. Expected: [min_diff max_diff] [min_rating].")

    lower_limit, upper_limit = 1, 10
    min_rating = 1.0
    min_ratings_count = 0

    if len(numbers) == 1:
        min_rating = float(numbers[0])
        min_ratings_count = 1
    elif len(numbers) == 2:
        n1, n2 = int(round(numbers[0])), int(round(numbers[1]))
        if not (1 <= n1 <= 10 and 1 <= n2 <= 10):
            raise ValueError("Difficulty bounds must be between D1 and D10 (1 to 10).")
        lower_limit = min(n1, n2)
        upper_limit = max(n1, n2)
    elif len(numbers) == 3:
        n1, n2 = int(round(numbers[0])), int(round(numbers[1]))
        if not (1 <= n1 <= 10 and 1 <= n2 <= 10):
            raise ValueError("Difficulty bounds must be between D1 and D10 (1 to 10).")
        lower_limit = min(n1, n2)
        upper_limit = max(n1, n2)
        min_rating = float(numbers[2])
        min_ratings_count = 1

    topic = None
    if topic_tokens:
        raw_topic = "_".join(topic_tokens)
        topic = resolve_topic(raw_topic)
        if topic is None:
            raise ValueError(f"Unknown topic `{' '.join(topic_tokens)}`.\n{valid_topics_help_text()}")

    return lower_limit, upper_limit, topic, min_rating, min_ratings_count


def _norm_discord_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


async def _resolve_channel(
    guild: discord.Guild | None,
    configured_id: int,
    names: tuple[str, ...],
) -> discord.TextChannel | None:
    if not guild:
        return None
    if configured_id:
        ch = guild.get_channel(configured_id)
        if isinstance(ch, discord.TextChannel):
            return ch
        try:
            fetched = await guild.fetch_channel(configured_id)
            if isinstance(fetched, discord.TextChannel):
                return fetched
        except Exception:
            pass
        return None

    targets = [_norm_discord_name(n) for n in names]
    target_set = set(targets)

    def _match(channels) -> discord.TextChannel | None:
        for ch in channels:
            if isinstance(ch, discord.TextChannel) and _norm_discord_name(ch.name) in target_set:
                return ch
        for ch in channels:
            if not isinstance(ch, discord.TextChannel):
                continue
            norm = _norm_discord_name(ch.name)
            words = set(norm.split())
            for t in targets:
                if f" {t} " in f" {norm} " or all(w in words for w in t.split()):
                    return ch
        return None

    hit = _match(guild.text_channels)
    if hit:
        return hit
    try:
        all_chs = await guild.fetch_channels()
        return _match(all_chs)
    except Exception:
        return None


async def _resolve_role(
    guild: discord.Guild | None,
    configured_id: int,
    names: tuple[str, ...],
) -> discord.Role | None:
    if not guild:
        return None
    if configured_id:
        r = guild.get_role(configured_id)
        if r:
            return r
        try:
            roles = await guild.fetch_roles()
            for fr in roles:
                if fr.id == configured_id:
                    return fr
        except Exception:
            pass
        return None

    targets = [_norm_discord_name(n) for n in names]
    target_set = set(targets)

    def _match(roles) -> discord.Role | None:
        for r in roles:
            if _norm_discord_name(r.name) in target_set:
                return r
        for r in roles:
            norm = _norm_discord_name(r.name)
            words = set(norm.split())
            for t in targets:
                if f" {t} " in f" {norm} " or all(w in words for w in t.split()):
                    return r
        return None

    hit = _match(guild.roles)
    if hit:
        return hit
    try:
        all_roles = await guild.fetch_roles()
        return _match(all_roles)
    except Exception:
        return None


def _check_channel_send_perms(
    channel: discord.TextChannel,
    guild: discord.Guild,
    *,
    need_embed: bool = True,
    need_files: bool = False,
    ping_role: discord.Role | None = None,
) -> str | None:
    me = guild.me
    if not me:
        return None
    perms = channel.permissions_for(me)
    missing = []
    if not perms.view_channel:
        missing.append("View Channel")
    if not perms.send_messages:
        missing.append("Send Messages")
    if need_embed and not perms.embed_links:
        missing.append("Embed Links")
    if need_files and not perms.attach_files:
        missing.append("Attach Files")
    if missing:
        return f"Bot is missing permissions in {channel.mention}: {', '.join(missing)}."
    if ping_role is not None and not ping_role.mentionable and not perms.mention_everyone:
        return (
            f"Cannot ping role `{ping_role.name}` in {channel.mention}: enable 'Allow anyone to @mention this role' "
            f"on `{ping_role.name}` or grant the bot 'Mention @everyone, @here, and All Roles' permission."
        )
    return None


def _member_can_verify(member: discord.abc.User | discord.Member) -> bool:
    if getattr(member, "guild_permissions", None) and member.guild_permissions.administrator:
        return True
    roles = getattr(member, "roles", [])
    if ADMIN_ROLE_IDS and any(r.id in ADMIN_ROLE_IDS for r in roles):
        return True
    if VERIFIERS_ROLE_ID and any(r.id == VERIFIERS_ROLE_ID for r in roles):
        return True
    return any(
        _norm_discord_name(r.name) in ("verifiers", "verifier", "problem verifiers", "problem verifier")
        for r in roles
    )


async def _submit_problem_for_verification(
    interaction: discord.Interaction | None = None,
    *,
    guild: discord.Guild | None = None,
    author: discord.abc.User | discord.Member | None = None,
    statement: str,
    subject: str,
    difficulty: int,
    problem_type: str,
    final_answer: str,
    official_solution: str,
    hints: list[str] | None = None,
    options: list[str] | None = None,
    correct_option: str | None = None,
    numeric_answer: float | None = None,
    numeric_tolerance: float | None = None,
    numeric_unit: str | None = None,
    optical_image_enabled: bool = False,
    image_url: str | None = None,
    source: str | None = None,
    source_problem: str | None = None,
    sources: list[tuple[str, str | None]] | None = None,
    custom_problem_id: int | None = None,
) -> tuple[int, discord.TextChannel, bool]:
    """Queue submission in pending_problems and notify #verifiers with a verifiers role ping."""
    if interaction is not None:
        guild = guild or interaction.guild
        author = author or interaction.user
    if not guild or not author:
        raise RuntimeError("Problem submissions must be made inside a server.")

    verifiers_ch = await _resolve_channel(guild, VERIFIERS_CHANNEL_ID, ("verifiers", "verifier", "verification"))
    if not verifiers_ch:
        raise RuntimeError(
            "Verification channel not found. Create a text channel named `verifiers` or set `VERIFIERS_CHANNEL_ID` in `.env`."
        )

    verifiers_role = await _resolve_role(
        guild, VERIFIERS_ROLE_ID, ("verifiers", "verifier", "problem verifiers", "problem verifier")
    )
    if not verifiers_role:
        raise RuntimeError(
            "Verifiers role not found. Create a role named `verifiers` or set `VERIFIERS_ROLE_ID` in `.env`."
        )

    perm_err = _check_channel_send_perms(
        verifiers_ch, guild, need_embed=True, need_files=True, ping_role=verifiers_role
    )
    if perm_err:
        raise RuntimeError(perm_err)

    if not _member_can_verify(author):
        pending_count = await db.count_user_pending_problems(str(author.id))
        if pending_count >= 5:
            raise RuntimeError(
                "You already have 5 pending submissions waiting for review. "
                "Please wait for verifiers to process them before submitting more."
            )

    resolved_sources = sources if sources else parse_sources_input(source, source_problem)
    primary_source, primary_num = resolved_sources[0]

    pend_id = await db.create_pending_problem(
        statement=statement,
        subject=subject,
        difficulty=difficulty,
        problem_type=problem_type,
        final_answer=final_answer,
        official_solution=official_solution,
        created_by=str(author.id),
        options=options,
        correct_option=correct_option,
        numeric_answer=numeric_answer,
        numeric_tolerance=numeric_tolerance,
        numeric_unit=numeric_unit,
        hints=hints,
        optical_image_enabled=optical_image_enabled,
        image_url=image_url,
        source=primary_source,
        source_problem=primary_num,
        sources=resolved_sources,
        custom_problem_id=custom_problem_id,
    )

    topic_lbl = CANONICAL_TOPIC_NAMES.get(subject, subject.replace("_", " ").title())
    src_disp = format_sources(resolved_sources)[:1000]
    src_label = "Sources" if len(resolved_sources) > 1 else "Source"
    ans_disp = final_answer.strip() if final_answer and final_answer.strip() else "None (Proof / Derivation)"
    if problem_type == "numerical" and numeric_answer is not None:
        ans_disp = f"{numeric_answer} (+/- {numeric_tolerance or 0.01}) {numeric_unit or ''}".strip()

    embed = discord.Embed(
        title=f"Pending Verification — Test Problem #{pend_id}",
        color=discord.Color.orange(),
    )
    embed.add_field(name="Topic", value=topic_lbl, inline=True)
    embed.add_field(name="Difficulty", value=f"D{difficulty}", inline=True)
    embed.add_field(name="Type", value=problem_type.title(), inline=True)
    embed.add_field(name=src_label, value=src_disp, inline=True)
    embed.add_field(name="Proposed By", value=f"{author.mention} (`{author.id}`)", inline=True)
    if custom_problem_id is not None:
        embed.add_field(name="Requested ID", value=f"#{custom_problem_id}", inline=True)

    if statement and not statement.startswith("[Image-based problem"):
        embed.add_field(name="Statement", value=statement[:900], inline=False)
    if options:
        opt_lines = "\n".join(f"**{chr(65 + i)})** {o}" for i, o in enumerate(options))
        embed.add_field(name="Options", value=opt_lines[:900], inline=False)
    embed.add_field(name="Final Answer", value=f"||{ans_disp[:300]}||", inline=False)
    if official_solution:
        embed.add_field(name="Official Solution", value=f"||{official_solution[:900]}||", inline=False)
    if hints:
        embed.add_field(name="Hints", value=f"||{' | '.join(hints)[:800]}||", inline=False)
    embed.set_footer(text=f"Approve: !verify {pend_id} | Decline: !unverify {pend_id} <reason>")

    files_to_send: list[discord.File] = []
    if statement and not statement.startswith("[Image-based problem"):
        render_text = statement
        if options:
            render_text = f"{statement}\n\n" + "\n".join(f"({chr(65 + i)}) {o}" for i, o in enumerate(options))
        try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, render_text, heading=f"Test Problem #{pend_id}")
            files_to_send.append(discord.File(fp=buf, filename=f"pending_{pend_id}.png"))
        except Exception:
            pass

    local_img = resolve_local_image(image_url)
    if local_img:
        files_to_send.append(discord.File(str(local_img), filename=local_img.name))
        embed.set_image(url=f"attachment://{local_img.name}")

    try:
        send_kwargs: dict = {
            "content": f"{verifiers_role.mention} New problem submission **#{pend_id}** awaiting verification.",
            "embed": embed,
            "allowed_mentions": discord.AllowedMentions(roles=[verifiers_role], users=True, everyone=False),
        }
        if files_to_send:
            send_kwargs["files"] = files_to_send
        await verifiers_ch.send(**send_kwargs)
    except Exception as exc:
        await db.delete_pending_problem(pend_id)
        log_event("SUBMIT", f"Failed delivering pending #{pend_id} to #{verifiers_ch.name}: {exc}", level="ERROR")
        raise RuntimeError(f"Failed to send submission #{pend_id} to {verifiers_ch.mention}: {exc}") from exc

    log_event(
        "SUBMIT",
        f"Pending #{pend_id} queued by {author} ({author.id}) | topic={subject} D{difficulty} type={problem_type} sources={format_sources(resolved_sources)}",
    )
    return pend_id, verifiers_ch, True


MAX_UPLOAD_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
_problem_submit_locks: dict[tuple[str, int], asyncio.Lock] = {}


async def _read_and_validate_image_attachment(attachment: discord.Attachment) -> bytes:
    """Validate attachment size and image integrity before saving to disk."""
    if attachment.size and attachment.size > MAX_UPLOAD_IMAGE_BYTES:
        raise ValueError("Image exceeds the 10 MB upload limit.")
    raw_bytes = await attachment.read()
    if len(raw_bytes) > MAX_UPLOAD_IMAGE_BYTES:
        raise ValueError("Image exceeds the 10 MB upload limit.")

    def _verify():
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()

    try:
        await asyncio.to_thread(_verify)
    except Exception as exc:
        raise ValueError("Uploaded file is not a valid image.") from exc
    return raw_bytes


async def _save_diagram_bytes(raw_bytes: bytes, orig_filename: str, prefix: str) -> str:
    """Save image bytes locally under assets/diagrams/ and return relative path."""
    ext = Path(orig_filename or "image.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        ext = ".png"
    filename = f"{prefix}_{uuid.uuid4().hex[:10]}{ext}"
    dest = DIAGRAMS_DIR / filename
    await asyncio.to_thread(dest.write_bytes, raw_bytes)
    return f"assets/diagrams/{filename}"


def _delete_local_diagram(image_ref: str | None) -> None:
    """Delete a locally stored diagram file if present."""
    path = resolve_local_image(image_ref)
    if path and path.exists():
        try:
            path.unlink()
        except Exception:
            pass


# ── Problem Proposal Flow (/addproblem) ──────────────────────────────────────

class ProposalSourceModal(discord.ui.Modal, title="Optional Source(s) & Custom ID"):
    source = discord.ui.TextInput(
        label="Source(s) (separate multiple with ;)",
        style=discord.TextStyle.short,
        placeholder="Irodov; Krotov or Irodov | 1.19; Krotov | 2.4 (blank = Original)",
        required=False,
    )
    source_problem = discord.ui.TextInput(
        label="Source Problem Number(s) (Optional)",
        style=discord.TextStyle.short,
        placeholder="e.g. 1.19; 2.4 (matches order above)",
        required=False,
    )
    custom_id = discord.ui.TextInput(
        label="Custom Problem ID",
        style=discord.TextStyle.short,
        placeholder="Optional positive integer ID (leave blank to auto-assign)",
        required=False,
    )

    def __init__(self, setup_view: "ProblemProposalSetupView"):
        super().__init__()
        self.setup_view = setup_view

    async def on_submit(self, interaction: discord.Interaction):
        raw_id = self.custom_id.value.strip()
        parsed_id = None
        if raw_id:
            if not raw_id.isdigit() or int(raw_id) <= 0:
                return await interaction.response.send_message(
                    "Custom Problem ID must be a positive integer.",
                    ephemeral=True,
                )
            parsed_id = int(raw_id)
        parsed_sources = parse_sources_input(self.source.value, self.source_problem.value)
        self.setup_view.sources = parsed_sources
        self.setup_view.source, self.setup_view.source_problem = parsed_sources[0]
        self.setup_view.problem_id = parsed_id
        await self.setup_view.refresh_message(interaction)


class ProblemProposalSetupView(discord.ui.View):
    """In-chat step after submitting /addproblem or /addimageproblem modal to pick Topic, Difficulty (D1-D10), and optional Source/ID."""

    def __init__(
        self,
        proposer_id: int,
        statement: str,
        final_answer: str,
        official_solution: str,
        hints: list[str],
        source: str | None = None,
        source_problem: str | None = None,
        sources: list[tuple[str, str | None]] | None = None,
        image_url: str | None = None,
        optical_image_enabled: bool = False,
    ):
        super().__init__(timeout=300)
        self.proposer_id = proposer_id
        self.statement = statement
        self.final_answer = final_answer
        self.official_solution = official_solution
        self.hints = hints
        self.topic: str | None = None
        self.difficulty: int | None = None
        self.sources: list[tuple[str, str | None]] = (
            sources if sources else parse_sources_input(source, source_problem)
        )
        self.source, self.source_problem = self.sources[0]
        self.problem_id: int | None = None
        self.image_url: str | None = image_url
        self.optical_image_enabled: bool = optical_image_enabled
        self.submitted: bool = False

    def build_embed(self) -> discord.Embed:
        topic_str = CANONICAL_TOPIC_NAMES.get(self.topic, "Not selected") if self.topic else "Not selected"
        diff_str = f"D{self.difficulty}" if self.difficulty is not None else "Not selected"
        src_str = format_sources(self.sources)[:1000]
        src_lbl = "Sources" if len(self.sources) > 1 else "Source"
        ans_str = self.final_answer if self.final_answer else "None (Proof / Derivation)"
        id_str = f"#{self.problem_id}" if self.problem_id is not None else "Auto-assign"

        embed = discord.Embed(
            title="Finalize Problem Submission",
            description="Select Topic and Difficulty (D1-D10) below, then click Submit for Verification.",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Topic", value=topic_str, inline=True)
        embed.add_field(name="Difficulty", value=diff_str, inline=True)
        embed.add_field(name=src_lbl, value=src_str, inline=True)
        embed.add_field(name="Custom ID", value=id_str, inline=True)
        embed.add_field(name="Final Answer", value=ans_str[:120], inline=True)
        embed.add_field(name="Hints", value=f"{len(self.hints)} provided", inline=True)
        if self.image_url:
            embed.add_field(name="Attached Image", value="Uploaded (ready)", inline=True)
        return embed

    async def refresh_message(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.select(
        placeholder="Select Topic",
        min_values=1,
        max_values=1,
        options=[
            discord.SelectOption(label=CANONICAL_TOPIC_NAMES[k], value=k)
            for k in CANONICAL_TOPICS
        ],
        row=0,
    )
    async def select_topic(self, interaction: discord.Interaction, select: discord.ui.Select):
        if interaction.user.id != self.proposer_id:
            return await interaction.response.send_message("Only the proposer can configure this submission.", ephemeral=True)
        self.topic = select.values[0]
        await self.refresh_message(interaction)

    @discord.ui.select(
        placeholder="Select Difficulty (D1-D10)",
        min_values=1,
        max_values=1,
        options=[
            discord.SelectOption(label=f"D{i} (Difficulty {i})", value=str(i))
            for i in range(1, 11)
        ],
        row=1,
    )
    async def select_difficulty(self, interaction: discord.Interaction, select: discord.ui.Select):
        if interaction.user.id != self.proposer_id:
            return await interaction.response.send_message("Only the proposer can configure this submission.", ephemeral=True)
        self.difficulty = int(select.values[0])
        await self.refresh_message(interaction)

    @discord.ui.button(label="Submit for Verification", style=discord.ButtonStyle.success, row=2)
    async def publish_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.proposer_id:
            return await interaction.response.send_message("Only the proposer can submit this proposal.", ephemeral=True)
        if not self.topic or self.difficulty is None:
            return await interaction.response.send_message(
                "Please select both a Topic and a Difficulty (D1-D10) before submitting.",
                ephemeral=True,
            )
        await interaction.response.defer(ephemeral=True)
        try:
            pend_id, ver_ch, _sent = await _submit_problem_for_verification(
                interaction,
                statement=self.statement,
                subject=self.topic,
                difficulty=self.difficulty,
                problem_type="subjective",
                final_answer=self.final_answer,
                official_solution=self.official_solution,
                hints=self.hints,
                optical_image_enabled=self.optical_image_enabled,
                image_url=self.image_url,
                source=self.source,
                source_problem=self.source_problem,
                sources=self.sources,
                custom_problem_id=self.problem_id,
            )
            self.submitted = True
            self.stop()
            formatted_src = format_sources(self.sources)
            src_str = f" ({formatted_src})" if formatted_src != "Original" else ""
            ch_txt = ver_ch.mention if ver_ch else "the verifiers channel"
            await interaction.edit_original_response(
                content=(
                    f"Submission **#{pend_id}**{src_str} (`{CANONICAL_TOPIC_NAMES[self.topic]}`, `D{self.difficulty}`) "
                    f"sent to {ch_txt} for verification. You will be pinged once reviewed."
                ),
                embed=None,
                view=None,
            )
        except Exception as exc:
            await interaction.followup.send(f"Error submitting problem: {exc}", ephemeral=True)

    @discord.ui.button(label="Set Source / ID (Optional)", style=discord.ButtonStyle.secondary, row=2)
    async def source_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.proposer_id:
            return await interaction.response.send_message("Only the proposer can configure this submission.", ephemeral=True)
        await interaction.response.send_modal(ProposalSourceModal(self))

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, row=2)
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.proposer_id:
            return await interaction.response.send_message("Only the proposer can cancel this submission.", ephemeral=True)
        if not self.submitted and self.image_url:
            _delete_local_diagram(self.image_url)
            self.image_url = None
        self.stop()
        await interaction.response.edit_message(content="Problem proposal cancelled.", embed=None, view=None)

    async def on_timeout(self):
        if not self.submitted and self.image_url:
            _delete_local_diagram(self.image_url)
            self.image_url = None


# ── Modals ───────────────────────────────────────────────────────────────────

class AddProblemModal(discord.ui.Modal, title="Propose Problem"):
    statement = discord.ui.TextInput(
        label="Problem Statement",
        style=discord.TextStyle.paragraph,
        placeholder="Enter the full problem statement...",
        required=True,
    )
    answer = discord.ui.TextInput(
        label="Final Answer (Optional for proof problems)",
        style=discord.TextStyle.short,
        placeholder="e.g. 5 m, or leave blank for proof problems",
        required=False,
    )
    solution = discord.ui.TextInput(
        label="Official Solution",
        style=discord.TextStyle.paragraph,
        placeholder="Provide the complete derivation or solution...",
        required=True,
    )
    hints = discord.ui.TextInput(
        label="Hints (Optional, separated by |)",
        style=discord.TextStyle.paragraph,
        placeholder="Hint 1 | Hint 2 | Hint 3",
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        hints_list = [h.strip() for h in self.hints.value.split("|") if h.strip()][:3]
        setup_view = ProblemProposalSetupView(
            proposer_id=interaction.user.id,
            statement=self.statement.value.strip(),
            final_answer=self.answer.value.strip(),
            official_solution=self.solution.value.strip(),
            hints=hints_list,
        )
        await interaction.response.send_message(
            embed=setup_view.build_embed(),
            view=setup_view,
            ephemeral=True,
        )


class ImageProposalModal(discord.ui.Modal, title="Propose Image Problem"):
    caption = discord.ui.TextInput(
        label="Text / Caption (Optional)",
        style=discord.TextStyle.short,
        placeholder="Leave blank if the full statement is in the image",
        required=False,
    )
    answer = discord.ui.TextInput(
        label="Final Answer (Optional for proof problems)",
        style=discord.TextStyle.short,
        placeholder="e.g. 5 m, or leave blank for proof problems",
        required=False,
    )
    solution = discord.ui.TextInput(
        label="Official Solution",
        style=discord.TextStyle.paragraph,
        placeholder="Provide the complete derivation or solution...",
        required=True,
    )
    hints = discord.ui.TextInput(
        label="Hints (Optional, separated by |)",
        style=discord.TextStyle.paragraph,
        placeholder="Hint 1 | Hint 2 | Hint 3",
        required=False,
    )
    source_info = discord.ui.TextInput(
        label="Source | Number (multiple: separate with ;)",
        style=discord.TextStyle.short,
        placeholder="Irodov | 1.27; Krotov | 2.4 (blank = Original)",
        required=False,
    )

    def __init__(self, attachment: discord.Attachment):
        super().__init__()
        self.attachment = attachment

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            raw_bytes = await _read_and_validate_image_attachment(self.attachment)
            local_path = await _save_diagram_bytes(
                raw_bytes, self.attachment.filename or "problem.png", "pending_problem"
            )
        except Exception as exc:
            return await interaction.followup.send(f"Failed to process uploaded image: {exc}", ephemeral=True)

        parsed_sources = parse_sources_input(self.source_info.value)
        source, source_problem = parsed_sources[0]

        stmt = self.caption.value.strip() or "[Image-based problem - see attached image]"
        hints_list = [h.strip() for h in self.hints.value.split("|") if h.strip()][:3]
        setup_view = ProblemProposalSetupView(
            proposer_id=interaction.user.id,
            statement=stmt,
            final_answer=self.answer.value.strip(),
            official_solution=self.solution.value.strip(),
            hints=hints_list,
            source=source,
            source_problem=source_problem,
            sources=parsed_sources,
            image_url=local_path,
            optical_image_enabled=True,
        )
        await interaction.followup.send(
            embed=setup_view.build_embed(),
            view=setup_view,
            ephemeral=True,
        )


class AddMCQModal(discord.ui.Modal, title="Add MCQ Problem"):
    statement = discord.ui.TextInput(
        label="Problem Statement",
        style=discord.TextStyle.paragraph,
        required=True,
    )
    options_text = discord.ui.TextInput(
        label="Options (separated by |)",
        style=discord.TextStyle.short,
        placeholder="1.2 m | 2.4 m | 3 m | 4 m",
        required=True,
    )
    correct_option = discord.ui.TextInput(
        label="Correct Option(s) (e.g. A or A, B, C)",
        style=discord.TextStyle.short,
        placeholder="A or A, B, C",
        required=True,
    )
    metadata = discord.ui.TextInput(
        label="Topic | Difficulty (D1-D10)",
        style=discord.TextStyle.short,
        placeholder="m | 5",
        required=True,
    )
    source_info = discord.ui.TextInput(
        label="Source | Number (multiple: separate with ;)",
        style=discord.TextStyle.short,
        placeholder="Irodov | 1.27; Krotov | 2.4 (blank = Original)",
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        opts = [o.strip() for o in self.options_text.value.split("|")]
        if len(opts) not in (4, 5) or any(not o for o in opts):
            return await interaction.response.send_message("Please provide 4 or 5 non-empty options separated by |.", ephemeral=True)

        parsed_opts = parse_mcq_answers(self.correct_option.value)
        if not parsed_opts or any(opt not in ["A", "B", "C", "D", "E"] for opt in parsed_opts):
            return await interaction.response.send_message("Correct option(s) must be letters from A, B, C, D, E.", ephemeral=True)
        correct = ", ".join(parsed_opts)

        meta = [m.strip() for m in self.metadata.value.split("|")]
        sub_raw = meta[0] if len(meta) > 0 else ""
        sub = resolve_topic(sub_raw)
        if not sub:
            return await interaction.response.send_message(f"Unknown topic `{sub_raw}`.\n{valid_topics_help_text()}", ephemeral=True)
        diff_raw = meta[1].lstrip("dD") if len(meta) >= 2 else ""
        if not diff_raw.isdigit() or not (1 <= int(diff_raw) <= 10):
            return await interaction.response.send_message("Difficulty must be between D1 and D10 (1 to 10).", ephemeral=True)
        diff = int(diff_raw)

        parsed_sources = parse_sources_input(self.source_info.value)
        source, source_problem = parsed_sources[0]

        await interaction.response.defer(ephemeral=True)
        try:
            pend_id, ver_ch, _sent = await _submit_problem_for_verification(
                interaction,
                statement=self.statement.value,
                subject=sub,
                difficulty=diff,
                problem_type="mcq",
                final_answer=correct,
                official_solution="",
                options=opts,
                correct_option=correct,
                source=source,
                source_problem=source_problem,
                sources=parsed_sources,
            )
            formatted_src = format_sources(parsed_sources)
            src_str = f" from {formatted_src}" if formatted_src != "Original" else ""
            ch_txt = ver_ch.mention if ver_ch else "the verifiers channel"
            await interaction.followup.send(
                f"MCQ Submission **#{pend_id}**{src_str} sent to {ch_txt} for verification.",
                ephemeral=True,
            )
        except Exception as e:
            await interaction.followup.send(f"Error: {e}", ephemeral=True)


async def _resolve_daily_targets(guild: discord.Guild | None) -> tuple[discord.Role, discord.TextChannel]:
    """Resolve @daily role, #daily channel, and verify send permissions."""
    if not guild:
        raise ValueError("Daily curation must be run inside a server.")
    daily_role = await _resolve_role(guild, DAILY_ROLE_ID, ("daily", "daily problem", "daily problems", "daily ping"))
    if not daily_role:
        raise ValueError(
            "Daily curation failed: could not find the `@daily` role. "
            "Create a role named `daily` or set `DAILY_ROLE_ID` in `.env`."
        )
    daily_ch = await _resolve_channel(
        guild, DAILY_CHANNEL_ID, ("daily", "daily problem", "daily problems", "daily challenge", "potd")
    )
    if not daily_ch:
        raise ValueError(
            "Daily curation failed: could not find a `#daily` channel. "
            "Create a text channel named `daily` or set `DAILY_CHANNEL_ID` in `.env`."
        )
    perm_err = _check_channel_send_perms(daily_ch, guild, need_embed=True, need_files=True, ping_role=daily_role)
    if perm_err:
        raise ValueError(perm_err)
    return daily_role, daily_ch


async def _post_daily_announcement(
    daily_ch: discord.TextChannel,
    daily_role: discord.Role,
    problem: dict,
    day_num: int,
    actor: discord.abc.User,
) -> None:
    """Post the curated daily problem announcement, ping @daily, render the problem, and start a discussion thread."""
    pid = problem["id"]
    log_event("CURATE", f"Daily #{day_num} -> NEW Problem #{pid} by {actor} in #{daily_ch.name}")
    header_msg = f"{daily_role.mention} **Daily Problem #{day_num}** — Problem #{pid}"
    mentions = discord.AllowedMentions(roles=[daily_role], users=False, everyone=False)
    header_sent = await daily_ch.send(header_msg, allowed_mentions=mentions)
    await send_problem_presentation(daily_ch, problem)
    if hasattr(header_sent, "create_thread"):
        try:
            await header_sent.create_thread(name=f"Daily Problem #{day_num} Discussion", auto_archive_duration=1440)
        except Exception:
            pass


class DailySourceModal(discord.ui.Modal, title="Daily Problem Source(s) (Optional)"):
    source = discord.ui.TextInput(
        label="Source(s) (separate multiple with ;)",
        style=discord.TextStyle.short,
        placeholder="Irodov; Krotov or Irodov | 1.19; Krotov | 2.4 (blank = Original)",
        required=False,
    )
    source_problem = discord.ui.TextInput(
        label="Source Problem Number(s) (Optional)",
        style=discord.TextStyle.short,
        placeholder="e.g. 1.19; 2.4 (matches order above)",
        required=False,
    )

    def __init__(self, setup_view: "DailyProblemSetupView"):
        super().__init__()
        self.setup_view = setup_view

    async def on_submit(self, interaction: discord.Interaction):
        parsed_sources = parse_sources_input(self.source.value, self.source_problem.value)
        self.setup_view.sources = parsed_sources
        self.setup_view.source, self.setup_view.source_problem = parsed_sources[0]
        await self.setup_view.refresh_message(interaction)


class DailyProblemSetupView(discord.ui.View):
    """In-chat step after submitting /daily_problem_curate modal to pick Topic, Difficulty (D1-D10), and optional Source(s)."""

    def __init__(
        self,
        curator_id: int,
        statement: str,
        final_answer: str,
        official_solution: str,
        hints: list[str],
        preview_day: int,
    ):
        super().__init__(timeout=300)
        self.curator_id = curator_id
        self.statement = statement
        self.final_answer = final_answer
        self.official_solution = official_solution
        self.hints = hints
        self.preview_day = preview_day
        self.topic: str | None = None
        self.difficulty: int | None = None
        self.sources: list[tuple[str, str | None]] = [("Original", None)]
        self.source: str = "Original"
        self.source_problem: str | None = None

    def build_embed(self) -> discord.Embed:
        topic_str = CANONICAL_TOPIC_NAMES.get(self.topic, "Not selected") if self.topic else "Not selected"
        diff_str = f"D{self.difficulty}" if self.difficulty is not None else "Not selected"
        src_str = format_sources(self.sources)[:1000]
        src_lbl = "Sources" if len(self.sources) > 1 else "Source"
        ans_str = self.final_answer if self.final_answer else "None (Proof / Derivation)"

        embed = discord.Embed(
            title=f"Finalize Daily Problem (Next: Day #{self.preview_day})",
            description=(
                "Select Topic and Difficulty (D1-D10) below, then click **Publish Daily Problem**.\n"
                "The day number is assigned automatically as previous day + 1."
            ),
            color=discord.Color.gold(),
        )
        embed.add_field(name="Topic", value=topic_str, inline=True)
        embed.add_field(name="Difficulty", value=diff_str, inline=True)
        embed.add_field(name=src_lbl, value=src_str, inline=True)
        embed.add_field(name="Final Answer", value=ans_str[:120], inline=True)
        embed.add_field(name="Hints", value=f"{len(self.hints)} provided", inline=True)
        return embed

    async def refresh_message(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.select(
        placeholder="Select Topic",
        min_values=1,
        max_values=1,
        options=[
            discord.SelectOption(label=CANONICAL_TOPIC_NAMES[k], value=k)
            for k in CANONICAL_TOPICS
        ],
        row=0,
    )
    async def select_topic(self, interaction: discord.Interaction, select: discord.ui.Select):
        if interaction.user.id != self.curator_id:
            return await interaction.response.send_message("Only the curator who opened this form can configure it.", ephemeral=True)
        self.topic = select.values[0]
        await self.refresh_message(interaction)

    @discord.ui.select(
        placeholder="Select Difficulty (D1-D10)",
        min_values=1,
        max_values=1,
        options=[
            discord.SelectOption(label=f"D{i} (Difficulty {i})", value=str(i))
            for i in range(1, 11)
        ],
        row=1,
    )
    async def select_difficulty(self, interaction: discord.Interaction, select: discord.ui.Select):
        if interaction.user.id != self.curator_id:
            return await interaction.response.send_message("Only the curator who opened this form can configure it.", ephemeral=True)
        self.difficulty = int(select.values[0])
        await self.refresh_message(interaction)

    @discord.ui.button(label="Publish Daily Problem", style=discord.ButtonStyle.success, row=2)
    async def publish_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.curator_id:
            return await interaction.response.send_message("Only the curator who opened this form can publish it.", ephemeral=True)
        if not self.topic or self.difficulty is None:
            return await interaction.response.send_message(
                "Please select both a Topic and a Difficulty (D1-D10) before publishing.",
                ephemeral=True,
            )
        try:
            daily_role, daily_ch = await _resolve_daily_targets(interaction.guild)
        except ValueError as exc:
            return await interaction.response.send_message(str(exc), ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        try:
            pid, day_num = await db.publish_new_daily_problem(
                statement=self.statement,
                subject=self.topic,
                difficulty=self.difficulty,
                problem_type="subjective",
                final_answer=self.final_answer,
                official_solution=self.official_solution,
                created_by=str(interaction.user.id),
                hints=self.hints,
                source=self.source,
                source_problem=self.source_problem,
                sources=self.sources,
            )
            problem = await db.get_problem(pid)
            await _post_daily_announcement(daily_ch, daily_role, problem, day_num, interaction.user)
            self.stop()
            await interaction.edit_original_response(
                content=(
                    f"Published new **Problem #{pid}** as **Daily Problem #{day_num}** "
                    f"(`{CANONICAL_TOPIC_NAMES[self.topic]}`, `D{self.difficulty}`) "
                    f"and pinged {daily_role.mention} in {daily_ch.mention}."
                ),
                embed=None,
                view=None,
            )
        except Exception as exc:
            await interaction.followup.send(f"Error publishing daily problem: {exc}", ephemeral=True)

    @discord.ui.button(label="Set Source (Optional)", style=discord.ButtonStyle.secondary, row=2)
    async def source_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.curator_id:
            return await interaction.response.send_message("Only the curator who opened this form can configure it.", ephemeral=True)
        await interaction.response.send_modal(DailySourceModal(self))

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, row=2)
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.curator_id:
            return await interaction.response.send_message("Only the curator who opened this form can cancel it.", ephemeral=True)
        self.stop()
        await interaction.response.edit_message(content="Daily problem curation cancelled.", embed=None, view=None)


class DailyProblemModal(discord.ui.Modal, title="Curate New Daily Problem"):
    statement = discord.ui.TextInput(
        label="Problem Statement",
        style=discord.TextStyle.paragraph,
        placeholder="Enter the full problem statement...",
        required=True,
    )
    answer = discord.ui.TextInput(
        label="Final Answer (Optional for proof problems)",
        style=discord.TextStyle.short,
        placeholder="e.g. 5 m, or leave blank for proof problems",
        required=False,
    )
    solution = discord.ui.TextInput(
        label="Official Solution",
        style=discord.TextStyle.paragraph,
        placeholder="Provide the complete derivation or solution...",
        required=True,
    )
    hints = discord.ui.TextInput(
        label="Hints (Optional, separated by |)",
        style=discord.TextStyle.paragraph,
        placeholder="Hint 1 | Hint 2 | Hint 3",
        required=False,
    )

    def __init__(self, preview_day: int):
        super().__init__()
        self.preview_day = preview_day

    async def on_submit(self, interaction: discord.Interaction):
        hints_list = [h.strip() for h in self.hints.value.split("|") if h.strip()][:3]
        setup_view = DailyProblemSetupView(
            curator_id=interaction.user.id,
            statement=self.statement.value.strip(),
            final_answer=self.answer.value.strip(),
            official_solution=self.solution.value.strip(),
            hints=hints_list,
            preview_day=self.preview_day,
        )
        await interaction.response.send_message(
            embed=setup_view.build_embed(),
            view=setup_view,
            ephemeral=True,
        )


class SelfCheckView(discord.ui.View):
    """Ephemeral self-check prompt for subjective answers that did not auto-match."""

    def __init__(self, problem_id: int, user_id: str, submitted_answer: str, official_answer: str):
        super().__init__(timeout=180)
        self.problem_id = problem_id
        self.user_id = user_id
        self.submitted_answer = submitted_answer
        self.official_answer = official_answer
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("Only the person who submitted this answer can use these buttons.", ephemeral=True)
            return False
        return True

    def _disable_all(self):
        for child in self.children:
            child.disabled = True

    async def on_timeout(self):
        self._disable_all()
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    async def _finalize(self, interaction: discord.Interaction, is_correct: bool):
        key = (self.user_id, self.problem_id)
        lock = _problem_submit_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if await db.has_user_viewed_solution(self.user_id, self.problem_id):
                self._disable_all()
                await interaction.response.edit_message(
                    content="You have already viewed the solution for this problem. Submissions are locked.",
                    view=self,
                )
                return
            if await db.has_user_solved_problem(self.user_id, self.problem_id):
                self._disable_all()
                await interaction.response.edit_message(
                    content="You have already solved this problem.",
                    view=self,
                )
                return
            hints_used = await db.get_problem_hint_view_count(self.user_id, self.problem_id)
            await db.record_problem_attempt(self.user_id, self.problem_id, self.submitted_answer, is_correct, 0, hints_used)
        if not lock.locked():
            _problem_submit_locks.pop(key, None)

        self._disable_all()
        if is_correct:
            await interaction.response.edit_message(
                content=(
                    f"Recorded **Problem #{self.problem_id}** as **solved** (self-checked).\n"
                    f"You can rate its difficulty using the **Rate** button or `!rate {self.problem_id} <1-10>`."
                ),
                view=self,
            )
        else:
            await interaction.response.edit_message(
                content=f"Recorded an attempt for **Problem #{self.problem_id}**. Try again whenever you are ready.",
                view=self,
            )

    @discord.ui.button(label="I Got It Right", style=discord.ButtonStyle.success)
    async def btn_right(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._finalize(interaction, True)

    @discord.ui.button(label="I Missed It", style=discord.ButtonStyle.danger)
    async def btn_missed(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._finalize(interaction, False)


class ProblemAnswerModal(discord.ui.Modal, title="Submit Answer"):
    answer_text = discord.ui.TextInput(
        label="Your Answer",
        style=discord.TextStyle.short,
        required=True,
    )

    def __init__(self, problem: dict, view: "ProblemView"):
        super().__init__()
        self.problem = problem
        self.parent_view = view

    async def on_submit(self, interaction: discord.Interaction):
        pid = self.problem["id"]
        uid = str(interaction.user.id)
        submitted = self.answer_text.value
        ptype = (self.problem.get("problem_type") or "").lower()
        expected_raw = (self.problem.get("answer_latex") or self.problem.get("final_answer") or "").strip()
        is_strict_auto = (
            ptype == "mcq"
            or bool(self.problem.get("correct_option"))
            or (ptype == "numerical" and self.problem.get("numeric_answer") is not None)
        )
        is_subjective_self_check = (not is_strict_auto) and bool(expected_raw)

        key = (uid, pid)
        lock = _problem_submit_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if await db.has_user_viewed_solution(uid, pid):
                return await interaction.response.send_message(
                    "You have already viewed the solution for this problem. Submissions are locked.",
                    ephemeral=True,
                )
            if await db.has_user_solved_problem(uid, pid):
                return await interaction.response.send_message("You have already solved this problem.", ephemeral=True)

            hints_used = await db.get_problem_hint_view_count(uid, pid)
            correct = is_correct_problem_answer(self.problem, submitted)
            # For strict auto-graded problems or exact/symbolic matches, record immediately.
            # For non-matching subjective problems, let the user self-check before recording a miss.
            if correct or not is_subjective_self_check:
                await db.record_problem_attempt(uid, pid, submitted, correct, 0, hints_used)
        if not lock.locked():
            _problem_submit_locks.pop(key, None)

        if correct:
            await interaction.response.send_message(f"Correct. Well done, {interaction.user.mention}.", ephemeral=False)
        elif is_subjective_self_check:
            view = SelfCheckView(pid, uid, submitted, expected_raw)
            safe_sub = submitted.replace("||", "")
            safe_exp = expected_raw.replace("||", "")
            await interaction.response.send_message(
                f"Your answer did not match automatically.\n"
                f"**Your answer:** `{safe_sub}`\n"
                f"**Official answer (click to reveal):** ||{safe_exp}||\n\n"
                f"Is your expression/answer mathematically equivalent?",
                view=view,
                ephemeral=True,
            )
            try:
                view.message = await interaction.original_response()
            except Exception:
                pass
        else:
            await interaction.response.send_message("Incorrect answer. Try again.", ephemeral=True)


class ReportProblemModal(discord.ui.Modal, title="Report Problem"):
    reason = discord.ui.TextInput(
        label="Reason for reporting this problem",
        style=discord.TextStyle.paragraph,
        placeholder="Describe typo, wrong answer, formatting issue, etc.",
        max_length=500,
        required=True,
    )

    def __init__(self, problem_id: int):
        super().__init__()
        self.problem_id = problem_id

    async def on_submit(self, interaction: discord.Interaction):
        rid = await db.create_problem_report(self.problem_id, str(interaction.user.id), self.reason.value.strip())
        log_event("REPORT", f"Report #{rid} on Problem #{self.problem_id} by {interaction.user} ({interaction.user.id}): {self.reason.value.strip()[:120]}")
        embed = discord.Embed(
            title="Problem Reported",
            description=f"**Report #{rid}** for Problem `#{self.problem_id}` by {interaction.user.mention}\n**Reason:** {self.reason.value.strip()}",
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(f"Problem #{self.problem_id} reported (Report #{rid}).", ephemeral=True)
        if interaction.guild:
            target_ch = await _resolve_channel(
                interaction.guild, REPORTS_CHANNEL_ID or MOD_CHANNEL_ID, ("problem reports", "problem_reports", "reports")
            )
            if target_ch and _check_channel_send_perms(target_ch, interaction.guild, need_embed=True) is None:
                fixers_role = await _resolve_role(
                    interaction.guild, FIXERS_ROLE_ID, ("problem fixers", "problem_fixers", "fixers", "fixer")
                )
                if fixers_role:
                    content_msg = f"{fixers_role.mention} New problem report submitted."
                    mentions = discord.AllowedMentions(roles=[fixers_role], users=False, everyone=False)
                else:
                    content_msg = "New problem report submitted."
                    mentions = discord.AllowedMentions.none()
                await target_ch.send(content=content_msg, embed=embed, allowed_mentions=mentions)


# ── Problem Interactive View ─────────────────────────────────────────────────

class ProblemView(discord.ui.View):
    def __init__(self, problem: dict | None = None):
        super().__init__(timeout=None)
        self.problem = problem
        if problem is not None and self._is_proof_problem(problem):
            self.remove_item(self.btn_submit)

    async def _resolve_problem(self, interaction: discord.Interaction) -> dict | None:
        if self.problem and self.problem.get("id") is not None:
            return await db.get_problem(int(self.problem["id"]))
        if interaction.message and interaction.message.embeds:
            title = interaction.message.embeds[0].title or ""
            m = re.search(r"#(\d+)", title)
            if m:
                return await db.get_problem(int(m.group(1)))
        return None

    def _is_proof_problem(self, problem: dict) -> bool:
        return (
            problem.get("problem_type") != "mcq"
            and not (problem.get("answer_latex") or "").strip()
            and problem.get("numeric_answer") is None
        )

    @discord.ui.button(label="Hint", style=discord.ButtonStyle.secondary, custom_id="prob_btn_hint")
    async def btn_hint(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        hints = await db.get_problem_hints(problem["id"])
        if not hints:
            return await interaction.response.send_message("No hints available for this problem.", ephemeral=True)
        used = await db.get_problem_hint_view_count(str(interaction.user.id), problem["id"])
        if used >= len(hints):
            return await interaction.response.send_message("No further hints available.", ephemeral=True)
        next_hint = used + 1
        await db.record_problem_hint_view(str(interaction.user.id), problem["id"], next_hint)
        await interaction.response.defer(ephemeral=False)
        hint_text = hints[next_hint - 1]
        try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, hint_text, heading=f"Hint #{next_hint}")
            await interaction.followup.send(
                f"Hint {next_hint} for Problem #{problem['id']} (click to reveal):",
                file=discord.File(fp=buf, filename="hint.png", spoiler=True),
            )
        except Exception:
            await interaction.followup.send(f"Hint {next_hint} for Problem #{problem['id']}:\n||{hint_text}||")

    @discord.ui.button(label="Submit Answer", style=discord.ButtonStyle.primary, custom_id="prob_btn_submit")
    async def btn_submit(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        if self._is_proof_problem(problem):
            return await interaction.response.send_message(
                "This is a proof problem with no auto-graded final answer. Click **Mark Solved** below when done, or use **View Solution** to compare your derivation.",
                ephemeral=True,
            )
        await interaction.response.send_modal(ProblemAnswerModal(problem, self))

    @discord.ui.button(label="View Solution", style=discord.ButtonStyle.success, custom_id="prob_btn_solution")
    async def btn_solution(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        hints = await db.get_problem_hints(problem["id"])
        used = await db.get_problem_hint_view_count(str(interaction.user.id), problem["id"])
        solved = await db.has_user_solved_problem(str(interaction.user.id), problem["id"])
        if not self._is_proof_problem(problem) and not solved and len(hints) > 0 and used < len(hints):
            return await interaction.response.send_message(
                f"The official solution unlocks after solving the problem or viewing all available hints ({used}/{len(hints)} viewed). Click **Hint** or **Mark Solved** first.",
                ephemeral=True,
            )
        sol_img = problem.get("solution_image_url")
        sol = problem.get("official_solution") or problem.get("answer_latex") or "No official solution added."

        await db.record_problem_solution_view(str(interaction.user.id), problem["id"])
        await interaction.response.defer(ephemeral=False)
        files: list[discord.File] = []
        sol_clean = sol.strip()
        is_stub_sol = (
            sol_clean == "No official solution added."
            or (bool(sol_img) and "See attached solution" in sol_clean and len(sol_clean) < 260)
        )
        if sol_clean and not is_stub_sol:
            try:
                buf = await asyncio.to_thread(render_latex_to_bytesio, sol_clean, heading="Official Solution")
                files.append(discord.File(fp=buf, filename="solution.png", spoiler=True))
            except Exception:
                pass
        if sol_img:
            local_sol = resolve_local_image(sol_img)
            if local_sol:
                files.append(discord.File(str(local_sol), filename=local_sol.name, spoiler=True))
            elif str(sol_img).startswith(("http://", "https://")) and not files:
                return await interaction.followup.send(
                    f"Official Solution — Problem #{problem['id']} (click to reveal): ||{sol_img}||"
                )
        if files:
            await interaction.followup.send(
                f"Official Solution — Problem #{problem['id']} (click to reveal):",
                files=files,
            )
        else:
            await interaction.followup.send(f"Official Solution — Problem #{problem['id']}:\n||{sol_clean}||")

    @discord.ui.button(label="Stats", style=discord.ButtonStyle.secondary, custom_id="prob_btn_stats")
    async def btn_stats(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        stats = await db.get_problem_attempt_stats(problem["id"])
        rstats = await db.get_problem_rating_stats(problem["id"])
        embed = discord.Embed(title=f"Statistics — Problem #{problem['id']}", color=discord.Color.blue())
        embed.add_field(name="Attempted", value=str(stats["times_attempted"]), inline=True)
        embed.add_field(name="Solved", value=str(stats["times_solved"]), inline=True)
        embed.add_field(name="Solve Rate", value=f"{stats['solve_rate']}%", inline=True)
        embed.add_field(name="Hints Revealed", value=str(stats["hints_revealed"]), inline=True)
        rc = rstats["rating_count"]
        rating_val = (
            f"{rstats['median_rating']}/10 ({rc} {'vote' if rc == 1 else 'votes'})"
            if rc > 0
            else "Unrated"
        )
        embed.add_field(name="Community Rating (Median)", value=rating_val, inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Report", style=discord.ButtonStyle.danger, custom_id="prob_btn_report")
    async def btn_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        await interaction.response.send_modal(ReportProblemModal(problem["id"]))

    @discord.ui.button(label="Bookmark", style=discord.ButtonStyle.secondary, custom_id="prob_btn_bookmark", row=1)
    async def btn_bookmark(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        added = await db.toggle_problem_bookmark(str(interaction.user.id), problem["id"])
        if added:
            await interaction.response.send_message(f"Saved Problem #{problem['id']} to your bookmarks. Use `/bookmarks` or `!bookmarks` to view.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Removed Problem #{problem['id']} from your bookmarks.", ephemeral=True)

    @discord.ui.button(label="Mark Solved", style=discord.ButtonStyle.success, custom_id="prob_btn_mark_solved", row=1)
    async def btn_mark_solved(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        await db.set_problem_mark(str(interaction.user.id), problem["id"], "solved")
        await interaction.response.send_message(
            f"Marked Problem #{problem['id']} as **Solved**. It will be excluded from `!search` and unlocked for `!rate {problem['id']} <1-10>`.",
            ephemeral=True,
        )

    @discord.ui.button(label="To-Do", style=discord.ButtonStyle.secondary, custom_id="prob_btn_todo", row=1)
    async def btn_mark_todo(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        await db.set_problem_mark(str(interaction.user.id), problem["id"], "todo")
        await interaction.response.send_message(
            f"Added Problem #{problem['id']} to your To-Do list. View with `/mylist` or `!mylist todo`.",
            ephemeral=True,
        )

    @discord.ui.button(label="Rate", style=discord.ButtonStyle.secondary, custom_id="prob_btn_rate", row=1)
    async def btn_rate(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        if not await db.has_user_solved_problem(str(interaction.user.id), problem["id"]):
            return await interaction.response.send_message(
                "Solve this problem (or click **Mark Solved**) before rating it.",
                ephemeral=True,
            )
        await interaction.response.send_modal(RateProblemModal(problem["id"]))

    @discord.ui.button(label="Next Unsolved", style=discord.ButtonStyle.primary, custom_id="prob_btn_next", row=1)
    async def btn_next(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = await self._resolve_problem(interaction)
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        try:
            diff = int(problem.get("difficulty") or 5)
        except (ValueError, TypeError):
            diff = 5
        subj = problem.get("subject")
        uid = str(interaction.user.id)
        cur_id = int(problem["id"])
        cat = (problem.get("category") or "theory").lower()
        nxt = await db.pick_unsolved_or_random_problem(
            user_id=uid, subject=subj, min_difficulty=max(1, diff - 1), max_difficulty=min(10, diff + 1), exclude_id=cur_id, category=cat
        )
        if not nxt and subj:
            nxt = await db.pick_unsolved_or_random_problem(
                user_id=uid, subject=subj, min_difficulty=1, max_difficulty=10, exclude_id=cur_id, category=cat
            )
        if not nxt:
            nxt = await db.pick_unsolved_or_random_problem(
                user_id=uid, subject=None, min_difficulty=1, max_difficulty=10, exclude_id=cur_id, category=cat
            )
        if not nxt:
            return await interaction.response.send_message("No other problems are available right now.", ephemeral=True)
        await interaction.response.defer()
        await send_problem_presentation(interaction.channel, nxt, followup_target=interaction.followup)


class RateProblemModal(discord.ui.Modal, title="Rate Problem (1-10)"):
    rating = discord.ui.TextInput(
        label="Quality rating (1 to 10)",
        style=discord.TextStyle.short,
        placeholder="e.g. 8",
        max_length=2,
        required=True,
    )

    def __init__(self, problem_id: int):
        super().__init__()
        self.problem_id = problem_id

    async def on_submit(self, interaction: discord.Interaction):
        raw = self.rating.value.strip()
        if not raw.isdigit() or not (1 <= int(raw) <= 10):
            return await interaction.response.send_message("Rating must be an integer between 1 and 10.", ephemeral=True)
        val = int(raw)
        try:
            await db.rate_problem(str(interaction.user.id), self.problem_id, val)
            stats = await db.get_problem_rating_stats(self.problem_id)
            rc = stats["rating_count"]
            await interaction.response.send_message(
                f"Rated Problem #{self.problem_id} **{val}/10**. Community Median: **{stats['median_rating']}/10** ({rc} {'rating' if rc == 1 else 'ratings'}).",
                ephemeral=True,
            )
        except Exception as exc:
            await interaction.response.send_message(f"Error rating problem: {exc}", ephemeral=True)


class SimplePaginatorView(discord.ui.View):
    """Lightweight Prev/Next button paginator shown only when total_pages > 1."""

    def __init__(self, page: int, total_pages: int, fetch_page, owner_id: int | None = None, verify_only: bool = False):
        super().__init__(timeout=300)
        self.page = page
        self.total_pages = max(1, total_pages)
        self.fetch_page = fetch_page
        self.owner_id = owner_id
        self.verify_only = verify_only
        self._sync_buttons()

    def _sync_buttons(self):
        self.prev_btn.disabled = self.page <= 1
        self.page_btn.label = f"Page {self.page}/{self.total_pages}"
        self.next_btn.disabled = self.page >= self.total_pages

    async def _check_access(self, interaction: discord.Interaction) -> bool:
        if self.verify_only and not _member_can_verify(interaction.user):
            await interaction.response.send_message("Only Verifiers or Admins can browse this list.", ephemeral=True)
            return False
        if self.owner_id is not None and interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the person who opened this list can turn pages.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Prev", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_access(interaction):
            return
        self.page = max(1, self.page - 1)
        embed, total_pages = await self.fetch_page(self.page)
        self.total_pages = max(1, total_pages)
        self.page = min(self.page, self.total_pages)
        self._sync_buttons()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Page 1/1", style=discord.ButtonStyle.secondary, disabled=True)
    async def page_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_access(interaction):
            return
        self.page = min(self.total_pages, self.page + 1)
        embed, total_pages = await self.fetch_page(self.page)
        self.total_pages = max(1, total_pages)
        self.page = min(self.page, self.total_pages)
        self._sync_buttons()
        await interaction.response.edit_message(embed=embed, view=self)


# ── Multi-Part Problem Interactive Views ─────────────────────────────────────

class PartSelfCheckView(discord.ui.View):
    """Ephemeral self-check prompt for subjective subparts that did not auto-match."""

    def __init__(self, problem_id: int, part: dict, user_id: str, submitted_answer: str):
        super().__init__(timeout=180)
        self.problem_id = int(problem_id)
        self.part = part
        self.part_id = int(part["id"])
        self.user_id = str(user_id)
        self.submitted_answer = submitted_answer
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("Only the person who submitted this answer can use these buttons.", ephemeral=True)
            return False
        return True

    def _disable_all(self):
        for child in self.children:
            child.disabled = True

    async def on_timeout(self):
        self._disable_all()
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    async def _finalize(self, interaction: discord.Interaction, is_correct: bool):
        lbl = self.part.get("label") or self.part.get("part_label") or f"#{self.part.get('part_order', 1)}"
        key = (self.user_id, self.problem_id)
        lock = _problem_submit_locks.setdefault(key, asyncio.Lock())
        all_solved = False
        async with lock:
            if await db.has_user_viewed_part_solution(self.user_id, self.part_id):
                self._disable_all()
                return await interaction.response.edit_message(
                    content=f"You have already viewed the solution for Part {lbl}. Submissions are locked.",
                    view=self,
                )
            if await db.has_user_solved_part(self.user_id, self.part_id):
                self._disable_all()
                return await interaction.response.edit_message(
                    content=f"You have already solved Part {lbl}.",
                    view=self,
                )
            hints_used = await db.get_part_hint_view_count(self.user_id, self.part_id)
            _att_id, all_solved = await db.record_part_attempt(
                self.user_id, self.problem_id, self.part_id, self.submitted_answer, is_correct, hints_used
            )
        if not lock.locked():
            _problem_submit_locks.pop(key, None)

        self._disable_all()
        if is_correct:
            extra = (
                f"\nAll graded subparts of **Problem #{self.problem_id}** are now solved! You can rate it with `!rate {self.problem_id} <1-10>`."
                if all_solved
                else ""
            )
            await interaction.response.edit_message(
                content=f"Recorded **Problem #{self.problem_id} — Part {lbl}** as **solved** (self-checked).{extra}",
                view=self,
            )
        else:
            await interaction.response.edit_message(
                content=f"Recorded an attempt for **Problem #{self.problem_id} — Part {lbl}**. Try again whenever ready.",
                view=self,
            )

    @discord.ui.button(label="I Got It Right", style=discord.ButtonStyle.success)
    async def btn_right(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._finalize(interaction, True)

    @discord.ui.button(label="I Missed It", style=discord.ButtonStyle.danger)
    async def btn_missed(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._finalize(interaction, False)


class PartAnswerModal(discord.ui.Modal, title="Submit Subpart Answer"):
    answer_text = discord.ui.TextInput(
        label="Your Answer for this Part",
        style=discord.TextStyle.short,
        required=True,
    )

    def __init__(self, problem: dict, part: dict):
        lbl = str(part.get("label") or part.get("part_label") or f"#{part.get('part_order', 1)}")
        short_title = f"Submit Answer — Part {lbl}"[:45]
        super().__init__(title=short_title)
        self.problem = problem
        self.part = part

    async def on_submit(self, interaction: discord.Interaction):
        pid = int(self.problem["id"])
        part_id = int(self.part["id"])
        lbl = self.part.get("label") or self.part.get("part_label") or f"#{self.part.get('part_order', 1)}"
        uid = str(interaction.user.id)
        submitted = self.answer_text.value
        ptype = (self.part.get("problem_type") or "subjective").lower()
        expected_raw = (self.part.get("final_answer") or self.part.get("answer_latex") or "").strip()
        is_strict_auto = (
            ptype == "mcq"
            or bool(self.part.get("correct_option"))
            or (ptype == "numerical" and self.part.get("numeric_answer") is not None)
        )
        is_subjective_self_check = (not is_strict_auto) and bool(expected_raw)

        key = (uid, pid)
        lock = _problem_submit_locks.setdefault(key, asyncio.Lock())
        all_solved = False
        async with lock:
            if await db.has_user_viewed_part_solution(uid, part_id):
                return await interaction.response.send_message(
                    f"You have already viewed the solution for Part {lbl}. Submissions are locked.",
                    ephemeral=True,
                )
            if await db.has_user_solved_part(uid, part_id):
                return await interaction.response.send_message(
                    f"You have already solved Part {lbl}.",
                    ephemeral=True,
                )
            hints_used = await db.get_part_hint_view_count(uid, part_id)
            correct = is_correct_part_answer(self.part, submitted)
            if correct or not is_subjective_self_check:
                _att_id, all_solved = await db.record_part_attempt(uid, pid, part_id, submitted, correct, hints_used)
        if not lock.locked():
            _problem_submit_locks.pop(key, None)

        if correct:
            bonus = f" **All graded parts of Problem #{pid} solved!**" if all_solved else ""
            await interaction.response.send_message(
                f"Correct on **Problem #{pid} — Part {lbl}**. Well done, {interaction.user.mention}.{bonus}",
                ephemeral=False,
            )
        elif is_subjective_self_check:
            view = PartSelfCheckView(pid, self.part, uid, submitted)
            safe_sub = submitted.replace("||", "")
            safe_exp = expected_raw.replace("||", "")
            await interaction.response.send_message(
                f"Your answer for **Part {lbl}** did not match automatically.\n"
                f"**Your answer:** `{safe_sub}`\n"
                f"**Official answer (click to reveal):** ||{safe_exp}||\n\n"
                f"Is your expression/answer mathematically equivalent?",
                view=view,
                ephemeral=True,
            )
            try:
                view.message = await interaction.original_response()
            except Exception:
                pass
        else:
            await interaction.response.send_message(f"Incorrect answer for **Part {lbl}**. Try again.", ephemeral=True)


async def _send_part_card(interaction: discord.Interaction, problem: dict, part_index: int, user_id: str | None = None):
    """Send or reply with a subpart's rendered LaTeX PNG, optional diagram, and metadata embed."""
    parts = problem.get("parts") or []
    if not parts:
        return
    part_index = max(0, min(len(parts) - 1, part_index))
    part = parts[part_index]
    lbl = part.get("label") or part.get("part_label") or f"({part_index + 1})"
    statuses = await db.get_user_part_statuses(user_id, int(problem["id"])) if user_id else {}
    status_info = statuses.get(int(part["id"]), {})

    embed = part_embed(problem, part, part_index, len(parts), status_info=status_info)
    view = MultiPartProblemView(problem, part_index=part_index, user_statuses=statuses)

    render_text = part.get("statement") or ""
    if (part.get("problem_type") or "").lower() == "mcq" and part.get("options"):
        opts = part["options"]
        if isinstance(opts, dict):
            render_text += "\n\n" + "\n".join(f"({k}) {v}" for k, v in opts.items())

    files: list[discord.File] = []
    if render_text:
        try:
            buf = await asyncio.to_thread(
                render_latex_to_bytesio,
                render_text,
                heading=f"Problem #{problem['id']} — Part {lbl}",
            )
            files.append(discord.File(fp=buf, filename=f"part_{problem['id']}_{part_index + 1}.png"))
        except Exception:
            pass

    local_img = resolve_local_image(part.get("image_url"))
    if local_img:
        files.append(discord.File(str(local_img), filename=local_img.name))

    if files:
        await interaction.followup.send(embed=embed, files=files, view=view)
    else:
        await interaction.followup.send(embed=embed, view=view)


class MultiPartProblemView(discord.ui.View):
    """Interactive view for structured multi-part problems with subpart navigation and per-part Hint/Submit/Solution."""

    def __init__(self, problem: dict, part_index: int | None = None, user_statuses: dict[int, dict] | None = None):
        super().__init__(timeout=600)
        self.problem = problem
        self.problem_id = int(problem["id"])
        self.parts: list[dict] = list(problem.get("parts") or [])
        self.part_index: int | None = part_index  # None = overview
        self.user_statuses = user_statuses or {}
        self._build_controls()

    def _build_controls(self):
        self.clear_items()
        # Row 0: subpart dropdown (up to 25 options supported by Discord)
        if self.parts:
            start = 0
            if self.part_index is not None and len(self.parts) > 25:
                start = max(0, min(len(self.parts) - 25, self.part_index - 12))
            window = self.parts[start:start + 25]
            options = []
            for offset, pt in enumerate(window):
                idx = start + offset
                lbl = str(pt.get("label") or pt.get("part_label") or f"({idx + 1})")
                pt_type = (pt.get("problem_type") or "subjective").title()
                if is_proof_part(pt):
                    pt_type = "Proof"
                pts = pt.get("points")
                pts_txt = f" ({pts:g} pts)" if pts is not None else ""
                st = self.user_statuses.get(int(pt["id"]), {})
                mark = "[✓] " if st.get("solved") else ("[•] " if st.get("attempted") else "")
                options.append(
                    discord.SelectOption(
                        label=f"{mark}Part {lbl}"[:100],
                        value=str(idx),
                        description=f"{pt_type}{pts_txt}"[:100],
                        default=(self.part_index == idx),
                    )
                )
            select = discord.ui.Select(
                placeholder="Choose a subpart to solve...",
                min_values=1,
                max_values=1,
                options=options,
                row=0,
            )
            select.callback = self._on_select_part
            self.add_item(select)

        # Row 1: Navigation + Per-part actions
        prev_btn = discord.ui.Button(
            label="Prev Part",
            style=discord.ButtonStyle.secondary,
            disabled=(not self.parts or self.part_index is None or self.part_index <= 0),
            row=1,
        )
        prev_btn.callback = self._on_prev
        self.add_item(prev_btn)

        next_btn = discord.ui.Button(
            label="Next Part",
            style=discord.ButtonStyle.secondary,
            disabled=(not self.parts or (self.part_index is not None and self.part_index >= len(self.parts) - 1)),
            row=1,
        )
        next_btn.callback = self._on_next
        self.add_item(next_btn)

        hint_btn = discord.ui.Button(
            label="Part Hint" if self.part_index is not None else "Hint",
            style=discord.ButtonStyle.secondary,
            disabled=(self.part_index is None and not (self.problem.get("hints"))),
            row=1,
        )
        hint_btn.callback = self._on_hint
        self.add_item(hint_btn)

        active_part = self.parts[self.part_index] if (self.part_index is not None and self.part_index < len(self.parts)) else None
        submit_btn = discord.ui.Button(
            label="Submit Part",
            style=discord.ButtonStyle.primary,
            disabled=(active_part is None or is_proof_part(active_part)),
            row=1,
        )
        submit_btn.callback = self._on_submit
        self.add_item(submit_btn)

        sol_btn = discord.ui.Button(
            label="Part Solution" if self.part_index is not None else "Full Solution",
            style=discord.ButtonStyle.success,
            row=1,
        )
        sol_btn.callback = self._on_solution
        self.add_item(sol_btn)

        # Row 2: Overview + standard tracking actions
        overview_btn = discord.ui.Button(
            label="Overview",
            style=discord.ButtonStyle.secondary,
            disabled=(self.part_index is None),
            row=2,
        )
        overview_btn.callback = self._on_overview
        self.add_item(overview_btn)

        bm_btn = discord.ui.Button(label="Bookmark", style=discord.ButtonStyle.secondary, row=2)
        bm_btn.callback = self._on_bookmark
        self.add_item(bm_btn)

        solved_btn = discord.ui.Button(label="Mark Solved", style=discord.ButtonStyle.success, row=2)
        solved_btn.callback = self._on_mark_solved
        self.add_item(solved_btn)

        todo_btn = discord.ui.Button(label="To-Do", style=discord.ButtonStyle.secondary, row=2)
        todo_btn.callback = self._on_todo
        self.add_item(todo_btn)

        rate_btn = discord.ui.Button(label="Rate", style=discord.ButtonStyle.secondary, row=2)
        rate_btn.callback = self._on_rate
        self.add_item(rate_btn)

    async def _refresh_problem(self) -> dict | None:
        fresh = await db.get_problem(self.problem_id)
        if fresh:
            self.problem = fresh
            self.parts = list(fresh.get("parts") or [])
        return fresh

    async def _on_select_part(self, interaction: discord.Interaction):
        idx = int(interaction.data["values"][0])
        await interaction.response.defer(ephemeral=False)
        problem = await self._refresh_problem()
        if not problem:
            return await interaction.followup.send("Problem not found.", ephemeral=True)
        await _send_part_card(interaction, problem, idx, user_id=str(interaction.user.id))

    async def _on_prev(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=False)
        problem = await self._refresh_problem()
        if not problem or not self.parts:
            return await interaction.followup.send("No subparts found.", ephemeral=True)
        new_idx = 0 if self.part_index is None else max(0, self.part_index - 1)
        await _send_part_card(interaction, problem, new_idx, user_id=str(interaction.user.id))

    async def _on_next(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=False)
        problem = await self._refresh_problem()
        if not problem or not self.parts:
            return await interaction.followup.send("No subparts found.", ephemeral=True)
        new_idx = 0 if self.part_index is None else min(len(self.parts) - 1, self.part_index + 1)
        await _send_part_card(interaction, problem, new_idx, user_id=str(interaction.user.id))

    async def _on_overview(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=False)
        problem = await self._refresh_problem()
        if not problem:
            return await interaction.followup.send("Problem not found.", ephemeral=True)
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    async def _on_hint(self, interaction: discord.Interaction):
        problem = await self._refresh_problem()
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        if self.part_index is None or self.part_index >= len(self.parts):
            return await interaction.response.send_message("Select a subpart first to view its hints.", ephemeral=True)
        part = self.parts[self.part_index]
        hints = part.get("hints") or []
        if not hints:
            return await interaction.response.send_message("No hints available for this subpart.", ephemeral=True)
        part_id = int(part["id"])
        uid = str(interaction.user.id)
        used = await db.get_part_hint_view_count(uid, part_id)
        if used >= len(hints):
            return await interaction.response.send_message("No further hints available for this subpart.", ephemeral=True)
        next_hint = used + 1
        await db.record_part_hint_view(uid, self.problem_id, part_id, next_hint)
        await interaction.response.defer(ephemeral=False)
        hint_text = hints[next_hint - 1]
        lbl = part.get("label") or part.get("part_label") or f"({self.part_index + 1})"
        try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, hint_text, heading=f"Hint #{next_hint} — Part {lbl}")
            await interaction.followup.send(
                f"Hint {next_hint} for Problem #{self.problem_id} Part {lbl} (click to reveal):",
                file=discord.File(fp=buf, filename="hint.png", spoiler=True),
            )
        except Exception:
            await interaction.followup.send(f"Hint {next_hint} for Problem #{self.problem_id} Part {lbl}:\n||{hint_text}||")

    async def _on_submit(self, interaction: discord.Interaction):
        problem = await self._refresh_problem()
        if not problem or self.part_index is None or self.part_index >= len(self.parts):
            return await interaction.response.send_message("Select a subpart first before submitting an answer.", ephemeral=True)
        part = self.parts[self.part_index]
        if is_proof_part(part):
            lbl = part.get("label") or part.get("part_label") or f"({self.part_index + 1})"
            return await interaction.response.send_message(
                f"Part {lbl} is a proof/derivation subpart with no auto-graded final answer. Click **Part Solution** to compare your derivation.",
                ephemeral=True,
            )
        await interaction.response.send_modal(PartAnswerModal(problem, part))

    async def _on_solution(self, interaction: discord.Interaction):
        problem = await self._refresh_problem()
        if not problem:
            return await interaction.response.send_message("Problem not found.", ephemeral=True)
        uid = str(interaction.user.id)

        if self.part_index is not None and self.part_index < len(self.parts):
            part = self.parts[self.part_index]
            part_id = int(part["id"])
            lbl = part.get("label") or part.get("part_label") or f"({self.part_index + 1})"
            hints = part.get("hints") or []
            used = await db.get_part_hint_view_count(uid, part_id)
            solved = await db.has_user_solved_part(uid, part_id)
            if not is_proof_part(part) and not solved and hints and used < len(hints):
                return await interaction.response.send_message(
                    f"Solution for Part {lbl} unlocks after solving it or viewing all hints ({used}/{len(hints)} viewed).",
                    ephemeral=True,
                )
            await db.record_part_solution_view(uid, self.problem_id, part_id)
            await interaction.response.defer(ephemeral=False)
            sol_img = part.get("solution_image_url")
            sol = part.get("official_solution") or part.get("final_answer") or "No official solution added for this subpart."
            files: list[discord.File] = []
            if sol and sol != "No official solution added for this subpart.":
                try:
                    buf = await asyncio.to_thread(render_latex_to_bytesio, sol, heading=f"Solution — Part {lbl}")
                    files.append(discord.File(fp=buf, filename="part_solution.png", spoiler=True))
                except Exception:
                    pass
            if sol_img:
                local_sol = resolve_local_image(sol_img)
                if local_sol:
                    files.append(discord.File(str(local_sol), filename=local_sol.name, spoiler=True))
            if files:
                await interaction.followup.send(
                    f"Official Solution — Problem #{self.problem_id} Part {lbl} (click to reveal):",
                    files=files,
                )
            else:
                await interaction.followup.send(f"Official Solution — Problem #{self.problem_id} Part {lbl}:\n||{sol}||")
            return

        # Overview full solution
        solved = await db.has_user_solved_problem(uid, self.problem_id)
        if not solved and self.parts:
            return await interaction.response.send_message(
                "Select an individual subpart to view its solution after hints, or click **Mark Solved** to unlock the full problem solution.",
                ephemeral=True,
            )
        await db.record_problem_solution_view(uid, self.problem_id)
        await interaction.response.defer(ephemeral=False)
        sol_img = problem.get("solution_image_url")
        sol = problem.get("official_solution") or ""
        if not sol and self.parts:
            sol = "\n\n".join(
                f"Part {pt.get('label', idx)}: {pt.get('official_solution') or pt.get('final_answer') or ''}"
                for idx, pt in enumerate(self.parts, 1)
            )
        if not sol:
            sol = "No official solution added."
        files = []
        try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, sol, heading=f"Official Solution — Problem #{self.problem_id}")
            files.append(discord.File(fp=buf, filename="solution.png", spoiler=True))
        except Exception:
            pass
        if sol_img:
            local_sol = resolve_local_image(sol_img)
            if local_sol:
                files.append(discord.File(str(local_sol), filename=local_sol.name, spoiler=True))
        if files:
            await interaction.followup.send(
                f"Official Solution — Problem #{self.problem_id} (click to reveal):",
                files=files,
            )
        else:
            await interaction.followup.send(f"Official Solution — Problem #{self.problem_id}:\n||{sol}||")

    async def _on_bookmark(self, interaction: discord.Interaction):
        added = await db.toggle_problem_bookmark(str(interaction.user.id), self.problem_id)
        msg = (
            f"Saved Problem #{self.problem_id} to your bookmarks. Use `/bookmarks` or `!bookmarks` to view."
            if added else f"Removed Problem #{self.problem_id} from your bookmarks."
        )
        await interaction.response.send_message(msg, ephemeral=True)

    async def _on_mark_solved(self, interaction: discord.Interaction):
        await db.set_problem_mark(str(interaction.user.id), self.problem_id, "solved")
        await interaction.response.send_message(
            f"Marked Problem #{self.problem_id} as **Solved**. It will be excluded from `!search` and unlocked for `!rate {self.problem_id} <1-10>`.",
            ephemeral=True,
        )

    async def _on_todo(self, interaction: discord.Interaction):
        await db.set_problem_mark(str(interaction.user.id), self.problem_id, "todo")
        await interaction.response.send_message(
            f"Added Problem #{self.problem_id} to your To-Do list. View with `/mylist` or `!mylist todo`.",
            ephemeral=True,
        )

    async def _on_rate(self, interaction: discord.Interaction):
        if not await db.has_user_solved_problem(str(interaction.user.id), self.problem_id):
            return await interaction.response.send_message(
                "Solve this problem (or click **Mark Solved**) before rating it.",
                ephemeral=True,
            )
        await interaction.response.send_modal(RateProblemModal(self.problem_id))


# ── Presentation Helpers ─────────────────────────────────────────────────────

async def inject_mcq_options(problem: dict, embed: discord.Embed) -> None:
    if problem.get("problem_type") == "mcq":
        options = await db.get_problem_options(problem["id"])
        if options:
            opts_text = "\n".join([f"**{o['option_key']})** {o['option_text']}" for o in options])
            embed.description = f"**Options:**\n{opts_text}"


async def build_rendered_problem_text(problem: dict) -> str:
    text = problem.get("latex_text", "")
    if problem.get("problem_type") == "mcq":
        options = await db.get_problem_options(problem["id"])
        if options:
            opt_lines = "\n".join([f"({o['option_key']}) {o['option_text']}" for o in options])
            text = f"{text}\n\n{opt_lines}"
    return text


async def send_problem_presentation(send_target, problem: dict, followup_target=None):
    attempt_stats = await db.get_problem_attempt_stats(problem["id"])
    rating_stats = await db.get_problem_rating_stats(problem["id"])
    stats = {**attempt_stats, **rating_stats}
    parts = problem.get("parts")
    if parts is None and problem.get("is_multipart"):
        parts = await db.get_problem_parts(int(problem["id"]))
        problem = {**problem, "parts": parts}
    is_mp = bool(problem.get("is_multipart") or parts)

    embed = problem_embed(problem, stats=stats)
    view: discord.ui.View = MultiPartProblemView(problem) if is_mp else ProblemView(problem)
    if not is_mp:
        await inject_mcq_options(problem, embed)

    prob_text = await build_rendered_problem_text(problem)
    local_img = resolve_local_image(problem.get("image_url"))
    target = followup_target or send_target
    body_only = "\n".join(prob_text.splitlines()[1:]).strip() if prob_text else ""
    is_stub_card = bool(local_img) and (
        not body_only
        or body_only.startswith("[See attached problem")
        or body_only.startswith("[Image-based problem")
    )
    if prob_text and not prob_text.startswith("[Image-based problem") and not is_stub_card:
        heading_prefix = "Experimental Problem" if (problem.get("category") or "theory").lower() == "experimental" else "Problem"
        try:
            buf = await asyncio.to_thread(render_latex_to_bytesio, prob_text, heading=f"{heading_prefix} #{problem['id']}")
            await target.send(file=discord.File(fp=buf, filename="problem.png"))
        except Exception:
            await target.send(prob_text)

    if local_img:
        await target.send(embed=embed, file=discord.File(str(local_img), filename=local_img.name), view=view)
    else:
        await target.send(embed=embed, view=view)


# ── Problem Cog ──────────────────────────────────────────────────────────────

class ProblemCog(commands.Cog, name="Problems"):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_view(ProblemView())

    def _is_fixer(self, member: discord.Member) -> bool:
        if getattr(member, "guild_permissions", None) and member.guild_permissions.administrator:
            return True
        if ADMIN_ROLE_IDS and any(r.id in ADMIN_ROLE_IDS for r in getattr(member, "roles", [])):
            return True
        return any(
            _norm_discord_name(r.name) in ("problem fixer", "problem fixers", "fixer", "fixers")
            for r in getattr(member, "roles", [])
        )

    def _is_curator(self, member: discord.Member) -> bool:
        if self._is_fixer(member):
            return True
        return any(
            _norm_discord_name(r.name) in ("problem curator", "problem curators", "curator", "curators")
            for r in getattr(member, "roles", [])
        )

    @app_commands.command(name="addmcq", description="Add an MCQ problem to the bank")
    async def addmcq(self, interaction: discord.Interaction):
        await interaction.response.send_modal(AddMCQModal())

    @app_commands.command(name="addproblem", description="Propose a new problem")
    async def addproblem(self, interaction: discord.Interaction):
        await interaction.response.send_modal(AddProblemModal())

    @commands.command(name="addproblem", aliases=["propose", "submitproblem"])
    async def cmd_addproblem(self, ctx, *, payload: str = None):
        """Propose a problem in plain text without a modal form.
        Usage: !addproblem <statement> | <answer or blank> | <solution> | <topic> | <diff> [| <sources>] [| <hints>]
        """
        if not payload or not payload.strip():
            return await ctx.send(
                f"Usage: `{ctx.prefix}addproblem <statement> | <answer or blank> | <solution> | <topic> | <D1-D10> [| <sources>] [| <hints>]`\n"
                "Multiple sources: separate with `;` (e.g. `Irodov #1.19; Krotov #2.4`).\n"
                "Multiple hints: separate with `;;` (up to 3).\n"
                f"Example: `{ctx.prefix}addproblem A ball falls from height h. Find v. | sqrt(2gh) | Energy gives mgh=mv^2/2. | mech | D2 | Irodov #1.1; Krotov #1.2 | Use energy conservation`\n"
                "Prefer a popup form? Use `/addproblem` (or `/addimageproblem` for images)."
            )

        parts = [p.strip() for p in payload.split("|")]
        if len(parts) < 5:
            return await ctx.send(
                "Expected at least 5 pipe-separated fields: `statement | answer (or blank) | solution | topic | difficulty` "
                "(optional: `| sources | hints`)."
            )

        statement, final_answer, solution, topic_raw, diff_raw = parts[:5]
        sources_raw = parts[5] if len(parts) >= 6 else ""
        hints_raw = parts[6] if len(parts) >= 7 else ""

        if not statement:
            return await ctx.send("Problem statement cannot be empty.")
        if not solution:
            return await ctx.send("Official solution cannot be empty.")

        topic = resolve_topic(topic_raw)
        if not topic:
            return await ctx.send(f"Unknown topic `{topic_raw}`.\n{valid_topics_help_text()}")

        diff_clean = diff_raw.strip().lstrip("dD")
        if not diff_clean.isdigit() or not (1 <= int(diff_clean) <= 10):
            return await ctx.send("Difficulty must be between D1 and D10 (1 to 10).")
        difficulty = int(diff_clean)

        parsed_sources = parse_sources_input(sources_raw)
        hints_list = [h.strip() for h in re.split(r";;|(?<!\\);", hints_raw) if h.strip()][:3] if hints_raw else []

        image_url = None
        optical_image_enabled = False
        if ctx.message.attachments:
            att = ctx.message.attachments[0]
            if not att.content_type or not att.content_type.startswith("image/"):
                return await ctx.send("Attached file must be a valid image (PNG, JPG, WebP, or GIF).")
            try:
                raw_bytes = await _read_and_validate_image_attachment(att)
                image_url = await _save_diagram_bytes(raw_bytes, att.filename or "problem.png", "pending_problem")
                optical_image_enabled = True
            except Exception as exc:
                return await ctx.send(f"Failed to process attached image: {exc}")

        try:
            pend_id, ver_ch, _sent = await _submit_problem_for_verification(
                guild=ctx.guild,
                author=ctx.author,
                statement=statement,
                subject=topic,
                difficulty=difficulty,
                problem_type="subjective",
                final_answer=final_answer,
                official_solution=solution,
                hints=hints_list,
                optical_image_enabled=optical_image_enabled,
                image_url=image_url,
                source=parsed_sources[0][0],
                source_problem=parsed_sources[0][1],
                sources=parsed_sources,
            )
        except Exception as exc:
            if image_url:
                _delete_local_diagram(image_url)
            return await ctx.send(f"Error submitting problem: {exc}")

        formatted_src = format_sources(parsed_sources)
        src_txt = f" ({formatted_src})" if formatted_src != "Original" else ""
        await ctx.send(
            f"Submission **#{pend_id}**{src_txt} (`{CANONICAL_TOPIC_NAMES[topic]}`, `D{difficulty}`) "
            f"sent to {ver_ch.mention} for verification."
        )

    @app_commands.command(name="addimageproblem", description="Propose an image-based problem (opens modal immediately)")
    @app_commands.describe(image="The problem image (PNG/JPG)")
    async def addimageproblem(self, interaction: discord.Interaction, image: discord.Attachment):
        if not image.content_type or not image.content_type.startswith("image/"):
            return await interaction.response.send_message("Please upload a valid image file (PNG, JPG, etc.).", ephemeral=True)
        await interaction.response.send_modal(ImageProposalModal(image))

    @app_commands.command(name="problem", description="Open a problem by its exact numeric ID")
    @app_commands.describe(problem_id="Numeric ID of the problem")
    async def request_problem(self, interaction: discord.Interaction, problem_id: int):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        await interaction.response.defer()
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    @app_commands.command(name="cproblem", description="Request a problem filtered by community rating and difficulty")
    @app_commands.describe(
        topic="Topic",
        min_difficulty="Minimum difficulty (D1-D10 / 1-10)",
        max_difficulty="Maximum difficulty (D1-D10 / 1-10)",
        min_rating="Minimum median community rating (0-10, default 1.0)",
        min_ratings="Minimum number of ratings required (default 0)",
    )
    @app_commands.choices(topic=TOPIC_CHOICES)
    async def request_cproblem(self, interaction: discord.Interaction, topic: str = None, min_difficulty: int = 1, max_difficulty: int = 10, min_rating: float = 1.0, min_ratings: int = 0):
        if topic:
            resolved = resolve_topic(topic)
            if not resolved:
                return await interaction.response.send_message(f"Unknown topic `{topic}`.\n{valid_topics_help_text()}", ephemeral=True)
            topic = resolved
        if not (1 <= min_difficulty <= 10 and 1 <= max_difficulty <= 10):
            return await interaction.response.send_message("Difficulty bounds must be between D1 and D10 (1 to 10).", ephemeral=True)
        if min_difficulty > max_difficulty:
            min_difficulty, max_difficulty = max_difficulty, min_difficulty
        if not (0 <= min_rating <= 10):
            return await interaction.response.send_message("Minimum rating must be between 0 and 10.", ephemeral=True)
        if min_ratings < 0:
            return await interaction.response.send_message("Minimum ratings must be non-negative.", ephemeral=True)

        problem = await db.pick_problem_by_rating(
            subject=topic,
            min_difficulty=min_difficulty,
            max_difficulty=max_difficulty,
            min_rating=min_rating,
            min_ratings_count=min_ratings,
            user_id=str(interaction.user.id),
            category="theory",
        )

        if not problem:
            return await interaction.response.send_message(
                f"No problems found matching criteria (topic={topic or 'any'}, D{min_difficulty}-D{max_difficulty}, rating >= {min_rating}).",
                ephemeral=True,
            )
        await interaction.response.defer()
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    async def _build_myproblems_embed(self, user_id: int) -> discord.Embed:
        rows, total = await db.get_my_problem_history(user_id, limit=10)
        lines = [
            f"[{'PASS' if r['is_correct'] else 'FAIL'}] `#{r['problem_id']}` — {r['subject'].replace('_', ' ').title()} — {human_duration(r['time_taken_seconds'])}"
            for r in rows
        ]
        embed = discord.Embed(title="Problem History", description="\n".join(lines) or "No attempts yet.", color=discord.Color.blurple())
        embed.set_footer(text=f"{total} attempt(s), newest first")
        return embed

    @app_commands.command(name="myproblems", description="View your recent problem attempts")
    async def myproblems(self, interaction: discord.Interaction):
        embed = await self._build_myproblems_embed(interaction.user.id)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.command(name="myproblems")
    async def cmd_myproblems(self, ctx):
        """View your recent problem attempts. Usage: !myproblems"""
        embed = await self._build_myproblems_embed(ctx.author.id)
        await ctx.send(embed=embed)

    @commands.command(name="report")
    async def cmd_report(self, ctx, problem_id: int = None, *, reason: str = None):
        """Report a problem. Usage: !report <problem_id> <reason>"""
        if problem_id is None or not reason or not reason.strip():
            return await ctx.send(f"Usage: `{ctx.prefix}report <problem_id> <reason>` (reason is required)")
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")

        rid = await db.create_problem_report(problem_id, str(ctx.author.id), reason.strip())
        log_event("REPORT", f"Report #{rid} on Problem #{problem_id} by {ctx.author} ({ctx.author.id}): {reason.strip()[:120]}")

        target_ch = await _resolve_channel(
            ctx.guild, REPORTS_CHANNEL_ID or MOD_CHANNEL_ID, ("problem reports", "problem_reports", "reports")
        )
        if not target_ch or (ctx.guild and _check_channel_send_perms(target_ch, ctx.guild, need_embed=True) is not None):
            return await ctx.send(
                f"Problem #{problem_id} reported (Report #{rid}) and queued for `/reports`, "
                "though no writable `#problem-reports` channel was found."
            )

        embed = discord.Embed(
            title="Problem Reported",
            description=f"**Report #{rid}** for Problem `#{problem_id}` by {ctx.author.mention}\n**Reason:** {reason.strip()}",
            color=discord.Color.orange(),
        )

        fixers_role = await _resolve_role(
            ctx.guild, FIXERS_ROLE_ID, ("problem fixers", "problem_fixers", "fixers", "fixer")
        )
        if fixers_role:
            content_msg = f"{fixers_role.mention} New problem report submitted."
            mentions = discord.AllowedMentions(roles=[fixers_role], users=False, everyone=False)
        else:
            content_msg = "New problem report submitted."
            mentions = discord.AllowedMentions.none()

        await target_ch.send(content=content_msg, embed=embed, allowed_mentions=mentions)
        await ctx.send(f"Problem #{problem_id} reported (Report #{rid}).")

    async def _build_stats_embed(self, problem_id: int) -> discord.Embed | None:
        problem = await db.get_problem(problem_id)
        if not problem:
            return None
        stats = await db.get_problem_attempt_stats(problem_id)
        rstats = await db.get_problem_rating_stats(problem_id)
        embed = discord.Embed(title=f"Statistics — Problem #{problem_id}", color=discord.Color.blue())
        embed.add_field(name="Times Attempted", value=stats["times_attempted"], inline=True)
        embed.add_field(name="Times Solved", value=stats["times_solved"], inline=True)
        embed.add_field(name="Solve Rate", value=f"{stats['solve_rate']}%", inline=True)
        embed.add_field(name="Avg Time (s)", value=str(stats.get("average_seconds", 0)), inline=True)
        embed.add_field(name="Hints Revealed", value=stats.get("hints_revealed", 0), inline=True)
        rc = rstats["rating_count"]
        rating_val = (
            f"{rstats['median_rating']}/10 ({rc} {'vote' if rc == 1 else 'votes'})"
            if rc > 0
            else "Unrated"
        )
        embed.add_field(name="Community Rating (Median)", value=rating_val, inline=True)
        return embed

    @app_commands.command(name="problem_stats", description="View statistics for a specific problem")
    async def problem_stats(self, interaction: discord.Interaction, problem_id: int):
        embed = await self._build_stats_embed(problem_id)
        if not embed:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        await interaction.response.send_message(embed=embed)

    @commands.command(name="problem_stats", aliases=["pstats"])
    async def cmd_problem_stats(self, ctx, problem_id: int = None):
        """View statistics for a problem. Usage: !problem_stats <problem_id>"""
        if problem_id is None:
            return await ctx.send(f"Usage: `{ctx.prefix}problem_stats <problem_id>`")
        embed = await self._build_stats_embed(problem_id)
        if not embed:
            return await ctx.send(f"Problem #{problem_id} not found.")
        await ctx.send(embed=embed)

    @app_commands.command(name="addimage", description="Add an image to a problem you proposed (stored locally)")
    @app_commands.describe(problem_id="ID of the problem", image="The image file (PNG/JPG)")
    async def addimage(self, interaction: discord.Interaction, problem_id: int, image: discord.Attachment):
        if not image.content_type or not image.content_type.startswith("image/"):
            return await interaction.response.send_message("Please upload a valid image file.", ephemeral=True)

        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        if str(problem.get("created_by")) != str(interaction.user.id):
            return await interaction.response.send_message("Permission denied. Only the proposer of this problem can add or modify its image.", ephemeral=True)

        await interaction.response.defer(ephemeral=False)
        try:
            raw_bytes = await _read_and_validate_image_attachment(image)
        except Exception as exc:
            return await interaction.followup.send(f"Invalid image upload: {exc}", ephemeral=True)
        local_path = await _save_diagram_bytes(raw_bytes, image.filename or "problem.png", f"problem_{problem_id}")
        old_ref = problem.get("image_url")
        success = await db.update_problem_image(problem_id, local_path)
        if success:
            if old_ref and old_ref != local_path:
                _delete_local_diagram(old_ref)
            log_event("IMAGE", f"Attached image to Problem #{problem_id} by {interaction.user}")
            await interaction.followup.send(f"Image saved locally and attached to Problem #{problem_id}.", ephemeral=False)
        else:
            _delete_local_diagram(local_path)
            await interaction.followup.send(f"Problem #{problem_id} not found.", ephemeral=True)

    @app_commands.command(name="deleteimage", description="Remove image from a problem you proposed")
    @app_commands.describe(problem_id="ID of the problem")
    async def deleteimage(self, interaction: discord.Interaction, problem_id: int):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        if str(problem.get("created_by")) != str(interaction.user.id):
            return await interaction.response.send_message("Permission denied. Only the proposer of this problem can remove its image.", ephemeral=True)

        old_ref = problem.get("image_url")
        success = await db.remove_problem_image(problem_id)
        if success:
            _delete_local_diagram(old_ref)
            log_event("IMAGE", f"Removed image from Problem #{problem_id} by {interaction.user}")
            await interaction.response.send_message(f"Image removed from Problem #{problem_id}.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Problem #{problem_id} not found or had no image.", ephemeral=True)

    @app_commands.command(name="addsolutionimage", description="Add a solution image to a problem you proposed (stored locally)")
    @app_commands.describe(problem_id="ID of the problem", image="The solution image file (PNG/JPG)")
    async def addsolutionimage(self, interaction: discord.Interaction, problem_id: int, image: discord.Attachment):
        if not image.content_type or not image.content_type.startswith("image/"):
            return await interaction.response.send_message("Please upload a valid image file.", ephemeral=True)

        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        if str(problem.get("created_by")) != str(interaction.user.id):
            return await interaction.response.send_message("Permission denied. Only the proposer of this problem can add or modify its solution image.", ephemeral=True)

        await interaction.response.defer(ephemeral=False)
        try:
            raw_bytes = await _read_and_validate_image_attachment(image)
        except Exception as exc:
            return await interaction.followup.send(f"Invalid image upload: {exc}", ephemeral=True)
        local_path = await _save_diagram_bytes(raw_bytes, image.filename or "solution.png", f"solution_{problem_id}")
        old_ref = problem.get("solution_image_url")
        success = await db.update_problem_solution_image(problem_id, local_path)
        if success:
            if old_ref and old_ref != local_path:
                _delete_local_diagram(old_ref)
            log_event("IMAGE", f"Attached solution image to Problem #{problem_id} by {interaction.user}")
            await interaction.followup.send(f"Solution image saved locally and attached to Problem #{problem_id}.", ephemeral=False)
        else:
            _delete_local_diagram(local_path)
            await interaction.followup.send(f"Problem #{problem_id} not found.", ephemeral=True)

    @app_commands.command(name="rate", description="Rate a problem from 1 to 10")
    @app_commands.describe(problem_id="ID of the problem", rating="Your rating (1-10)")
    async def slash_rate(self, interaction: discord.Interaction, problem_id: int, rating: int):
        if not 1 <= rating <= 10:
            return await interaction.response.send_message("Rating must be between 1 and 10.", ephemeral=True)
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        if not await db.has_user_solved_problem(str(interaction.user.id), problem_id):
            return await interaction.response.send_message("You must solve the problem before rating it.", ephemeral=True)
        try:
            await db.rate_problem(str(interaction.user.id), problem_id, rating)
            stats = await db.get_problem_rating_stats(problem_id)
            rc = stats["rating_count"]
            await interaction.response.send_message(
                f"Rated Problem #{problem_id} **{rating}/10**. Community Median: **{stats['median_rating']}/10** ({rc} {'rating' if rc == 1 else 'ratings'}).",
                ephemeral=True,
            )
        except Exception as e:
            await interaction.response.send_message(f"Error rating problem: {e}", ephemeral=True)

    @commands.command(name="curator")
    async def cmd_curator(self, ctx, problem_id: int = None):
        """Show who created a problem without pinging them. Usage: !curator <problem_id>"""
        if problem_id is None:
            return await ctx.send(f"Usage: `{ctx.prefix}curator <problem_id>`")
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")

        creator_id = problem.get("created_by")
        if not creator_id or creator_id in ("bulk_import", "system"):
            creator_name = creator_id or "System / Bulk Import"
        else:
            try:
                user = await self.bot.fetch_user(int(creator_id))
                creator_name = user.display_name if user else f"User ID: {creator_id}"
            except Exception:
                creator_name = f"User ID: {creator_id}"

        await ctx.send(
            f"Problem `#{problem_id}` was proposed by: **{creator_name}** (ID: `{creator_id}`)",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="curator", description="Show who proposed a problem without pinging them")
    @app_commands.describe(problem_id="ID of the problem")
    async def slash_curator(self, interaction: discord.Interaction, problem_id: int):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)

        creator_id = problem.get("created_by")
        if not creator_id or creator_id in ("bulk_import", "system"):
            creator_name = creator_id or "System / Bulk Import"
        else:
            try:
                user = await self.bot.fetch_user(int(creator_id))
                creator_name = user.display_name if user else f"User ID: {creator_id}"
            except Exception:
                creator_name = f"User ID: {creator_id}"

        await interaction.response.send_message(
            f"Problem `#{problem_id}` was proposed by: **{creator_name}** (ID: `{creator_id}`)",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @commands.command(name="rate")
    async def cmd_rate(self, ctx, problem_id: int = None, rating: int = None):
        """Rate a problem from 1 to 10 (after solving). Usage: !rate <problem_id> <rating>"""
        if problem_id is None or rating is None:
            return await ctx.send(f"Usage: `{ctx.prefix}rate <problem_id> <rating 1-10>`")
        if not 1 <= rating <= 10:
            return await ctx.send("Rating must be between 1 and 10.")
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")
        if not await db.has_user_solved_problem(str(ctx.author.id), problem_id):
            return await ctx.send("You must solve the problem before rating it.")
        try:
            await db.rate_problem(str(ctx.author.id), problem_id, rating)
            stats = await db.get_problem_rating_stats(problem_id)
            rc = stats["rating_count"]
            await ctx.send(f"Rated Problem #{problem_id} **{rating}/10**. Community Median: **{stats['median_rating']}/10** ({rc} {'rating' if rc == 1 else 'ratings'}).")
        except Exception as e:
            await ctx.send(f"Error rating problem: {e}")

    @commands.command(name="problem")
    async def cmd_problem(self, ctx, *args: str):
        """Fetch an exact problem by numeric ID. Usage: !problem <problem_id>"""
        raw_id = args[0].lstrip("#") if len(args) == 1 else ""
        if len(args) != 1 or not raw_id.isdigit():
            return await ctx.send(f"Invalid syntax. Usage: `{ctx.prefix}problem <problem_id>` (e.g. `{ctx.prefix}problem 18`)")
        problem_id = int(raw_id)
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")
        await send_problem_presentation(ctx, problem)

    @commands.command(name="cproblem")
    async def cmd_cproblem(self, ctx, *args: str):
        try:
            lower_limit, upper_limit, topic, min_rating, min_ratings_count = parse_cproblem_args(*args)
        except ValueError as exc:
            return await ctx.send(str(exc))

        problem = await db.pick_problem_by_rating(
            subject=topic,
            min_difficulty=lower_limit,
            max_difficulty=upper_limit,
            min_rating=min_rating,
            min_ratings_count=min_ratings_count,
            user_id=str(ctx.author.id),
            category="theory",
        )

        if not problem:
            topic_str = f" in topic `{topic}`" if topic else ""
            return await ctx.send(
                f"No theory problems found{topic_str} with difficulty D{lower_limit}-D{upper_limit} "
                f"and rating >= {min_rating}/10 (min {min_ratings_count} ratings). "
                "Try lowering the rating filter or running `!problems` to browse."
            )

        await send_problem_presentation(ctx, problem)

    @commands.command(name="source")
    async def cmd_source(self, ctx, source: str = None, source_problem: str = None):
        if not source:
            return await ctx.send(f"Usage: `{ctx.prefix}source <source_name> [problem_number]` (e.g. `{ctx.prefix}source Irodov` or `{ctx.prefix}source Irodov 1.27`)")

        if not source_problem:
            problem = await db.pick_random_problem_by_source(source)
            if not problem:
                approved = await db.get_approved_sources()
                close = difflib.get_close_matches(source, approved, n=2, cutoff=0.55)
                hint = f" Did you mean: {', '.join(f'`{s}`' for s in close)}?" if close else " Run `!sources` to see approved names."
                return await ctx.send(f"No problems found for source `{source}`.{hint}")
            return await send_problem_presentation(ctx, problem)

        problem = await db.get_problem_by_source(source, source_problem)
        if not problem:
            approved = await db.get_approved_sources()
            close = difflib.get_close_matches(source, approved, n=2, cutoff=0.55)
            hint = f" Did you mean source: {', '.join(f'`{s}`' for s in close)}?" if close else ""
            return await ctx.send(f"Problem not found for `{source}` #{source_problem}.{hint}")
        await send_problem_presentation(ctx, problem)

    @commands.command(name="search")
    async def cmd_search(self, ctx, *args: str):
        """Find a random unsolved theory problem by difficulty range and topic. Usage: !search [lower] [upper] [topic]"""
        if len(args) == 1 and args[0].lower() in ("help", "?", "topics"):
            return await ctx.send(f"Usage: `{ctx.prefix}search [min_diff] [max_diff] [topic]` (theory problems only; use `!experiment` for experimental)\n{valid_topics_help_text()}")
        try:
            lower_limit, upper_limit, topic = parse_problem_args(*args)
        except ValueError as exc:
            return await ctx.send(str(exc))

        problem = await db.pick_unsolved_or_random_problem(
            user_id=str(ctx.author.id),
            subject=topic,
            min_difficulty=lower_limit,
            max_difficulty=upper_limit,
            category="theory",
        )

        if not problem:
            topic_str = f" in topic `{topic}`" if topic else ""
            return await ctx.send(
                f"No theory problems found{topic_str} with difficulty D{lower_limit}-D{upper_limit}. "
                "Try widening the range, run `!problems` to browse, or use `!experiment` for experimental problems."
            )

        await send_problem_presentation(ctx, problem)

    @commands.command(name="experiment", aliases=["experimental", "exp"])
    async def cmd_experiment(self, ctx, *args: str):
        """Find a random unsolved experimental problem by difficulty range and topic. Usage: !experiment [lower] [upper] [topic]"""
        if len(args) == 1 and args[0].lower() in ("help", "?", "topics"):
            return await ctx.send(f"Usage: `{ctx.prefix}experiment [min_diff] [max_diff] [topic]` (experimental problems only)\n{valid_topics_help_text()}")
        try:
            lower_limit, upper_limit, topic = parse_problem_args(*args)
        except ValueError as exc:
            return await ctx.send(str(exc))

        problem = await db.pick_unsolved_or_random_problem(
            user_id=str(ctx.author.id),
            subject=topic,
            min_difficulty=lower_limit,
            max_difficulty=upper_limit,
            category="experimental",
        )

        if not problem:
            topic_str = f" in topic `{topic}`" if topic else ""
            return await ctx.send(
                f"No experimental problems found{topic_str} with difficulty D{lower_limit}-D{upper_limit}. "
                "Try widening the range or run `/problems category:experimental` to browse."
            )

        await send_problem_presentation(ctx, problem)

    @app_commands.command(name="source", description="Find a problem by source name and optional problem number")
    @app_commands.describe(source="Source (e.g. Irodov)", source_problem="Optional problem number (e.g. 1.56)")
    async def slash_source(self, interaction: discord.Interaction, source: str, source_problem: str = None):
        if not source_problem:
            problem = await db.pick_random_problem_by_source(source)
            if not problem:
                return await interaction.response.send_message(f"No problems found for source `{source}`.", ephemeral=True)
        else:
            problem = await db.get_problem_by_source(source, source_problem)
            if not problem:
                return await interaction.response.send_message("Problem not found.", ephemeral=True)
        await interaction.response.defer()
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    @app_commands.command(name="search", description="Find a random unsolved theory problem by difficulty range and topic")
    @app_commands.describe(
        lower_limit="Minimum difficulty (D1-D10 / 1-10)",
        upper_limit="Maximum difficulty (D1-D10 / 1-10)",
        topic="Topic",
        problem_type="Optional problem type (subjective, mcq, numerical, multipart)",
    )
    @app_commands.choices(topic=TOPIC_CHOICES)
    async def slash_search(self, interaction: discord.Interaction, topic: str = None, lower_limit: int = 1, upper_limit: int = 10, problem_type: str = None):
        if topic:
            resolved = resolve_topic(topic)
            if not resolved:
                return await interaction.response.send_message(f"Unknown topic `{topic}`.\n{valid_topics_help_text()}", ephemeral=True)
            topic = resolved
        if not (1 <= lower_limit <= 10 and 1 <= upper_limit <= 10):
            return await interaction.response.send_message("Difficulty bounds must be between D1 and D10 (1 to 10).", ephemeral=True)
        if lower_limit > upper_limit:
            lower_limit, upper_limit = upper_limit, lower_limit
        if problem_type:
            problem_type = problem_type.lower().strip()
            if problem_type not in ("subjective", "mcq", "numerical", "multipart"):
                return await interaction.response.send_message("Problem type must be `subjective`, `mcq`, `numerical`, or `multipart`.", ephemeral=True)

        problem = await db.pick_unsolved_or_random_problem(
            user_id=str(interaction.user.id),
            subject=topic,
            min_difficulty=lower_limit,
            max_difficulty=upper_limit,
            problem_type=problem_type,
            category="theory",
        )

        if not problem:
            return await interaction.response.send_message("No theory problems found matching your criteria. Try expanding the difficulty range or use `/experiment`.", ephemeral=True)
        await interaction.response.defer()
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    @app_commands.command(name="experiment", description="Find a random unsolved experimental problem by difficulty range and topic")
    @app_commands.describe(
        lower_limit="Minimum difficulty (D1-D10 / 1-10)",
        upper_limit="Maximum difficulty (D1-D10 / 1-10)",
        topic="Topic",
        problem_type="Optional problem type (subjective, mcq, numerical, multipart)",
    )
    @app_commands.choices(topic=TOPIC_CHOICES)
    async def slash_experiment(self, interaction: discord.Interaction, topic: str = None, lower_limit: int = 1, upper_limit: int = 10, problem_type: str = None):
        if topic:
            resolved = resolve_topic(topic)
            if not resolved:
                return await interaction.response.send_message(f"Unknown topic `{topic}`.\n{valid_topics_help_text()}", ephemeral=True)
            topic = resolved
        if not (1 <= lower_limit <= 10 and 1 <= upper_limit <= 10):
            return await interaction.response.send_message("Difficulty bounds must be between D1 and D10 (1 to 10).", ephemeral=True)
        if lower_limit > upper_limit:
            lower_limit, upper_limit = upper_limit, lower_limit
        if problem_type:
            problem_type = problem_type.lower().strip()
            if problem_type not in ("subjective", "mcq", "numerical", "multipart"):
                return await interaction.response.send_message("Problem type must be `subjective`, `mcq`, `numerical`, or `multipart`.", ephemeral=True)

        problem = await db.pick_unsolved_or_random_problem(
            user_id=str(interaction.user.id),
            subject=topic,
            min_difficulty=lower_limit,
            max_difficulty=upper_limit,
            problem_type=problem_type,
            category="experimental",
        )

        if not problem:
            return await interaction.response.send_message("No experimental problems found matching your criteria. Try expanding the difficulty range.", ephemeral=True)
        await interaction.response.defer()
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    async def _build_problems_list_page(self, subject: str | None = None, difficulty: int | None = None,
                                        problem_type: str | None = None, source: str | None = None,
                                        search: str | None = None, page: int = 1,
                                        category: str | None = None) -> tuple[discord.Embed, int]:
        per_page = 10
        page = max(1, page)
        offset = (page - 1) * per_page
        topic = None
        if subject:
            topic = resolve_topic(subject)
            if topic is None:
                raise ValueError(f"Unknown topic `{subject}`.\n{valid_topics_help_text()}")
        if difficulty is not None and not (1 <= difficulty <= 10):
            raise ValueError("Difficulty must be between D1 and D10 (1 to 10).")
        if problem_type:
            problem_type = problem_type.lower().strip()
            if problem_type not in ("subjective", "mcq", "numerical", "multipart"):
                raise ValueError("Problem type must be `subjective`, `mcq`, `numerical`, or `multipart`.")
        if category:
            cat_l = category.lower().strip()
            if cat_l not in ("theory", "experimental", "exp"):
                raise ValueError("Category must be `theory` or `experimental`.")
            category = "experimental" if cat_l in ("experimental", "exp") else "theory"
        rows, total = await db.list_problem_v2(
            subject=topic, difficulty=difficulty, problem_type=problem_type,
            source=source, search=search, category=category, limit=per_page, offset=offset,
        )
        total_pages = max(1, (total + per_page - 1) // per_page)
        title_lbl = f"{category.title()} Problem Bank" if category else "Problem Bank"
        embed = discord.Embed(title=f"{title_lbl} ({total} total)", color=discord.Color.blurple())
        if not rows:
            embed.description = "No problems matched your filters."
        else:
            lines = []
            for p in rows:
                src = format_sources(p.get("sources"), p.get("source"), p.get("source_problem"))
                cat_tag = "Exp, " if (p.get("category") or "theory").lower() == "experimental" else ""
                p_type_disp = (
                    f"multipart/{p.get('part_count', len(p.get('parts') or []))}"
                    if (p.get("is_multipart") or p.get("parts"))
                    else p.get("problem_type", "subjective")
                )
                lines.append(
                    f"`#{p['id']}` ||{p['subject'].replace('_', ' ').title()}|| "
                    f"(||D{p['difficulty']}||, {cat_tag}{p_type_disp}) — ||{src}||"
                )
            embed.description = "\n".join(lines)
        embed.set_footer(text=f"Page {page}/{total_pages} | Use /problem <id> or !problem <id> to open a problem")
        return embed, total_pages

    @app_commands.command(name="problems", description="Browse and filter problems in the bank")
    @app_commands.describe(
        topic="Optional topic filter",
        difficulty="Optional difficulty (D1-D10 / 1-10)",
        problem_type="Optional type (subjective, mcq, numerical, multipart)",
        source="Optional source name (e.g. IPhO)",
        search="Optional keyword search",
        category="Optional category (theory or experimental)",
        page="Page number (default 1)",
    )
    @app_commands.choices(
        topic=TOPIC_CHOICES,
        category=[
            app_commands.Choice(name="Theory", value="theory"),
            app_commands.Choice(name="Experimental", value="experimental"),
        ],
    )
    async def slash_problems(self, interaction: discord.Interaction, topic: str = None, difficulty: int = None,
                             problem_type: str = None, source: str = None, search: str = None,
                             category: str = None, page: int = 1):
        try:
            embed, total_pages = await self._build_problems_list_page(
                topic, difficulty, problem_type, source, search, page, category=category
            )
        except ValueError as exc:
            return await interaction.response.send_message(str(exc), ephemeral=True)
        view = (
            SimplePaginatorView(
                page, total_pages,
                lambda p: self._build_problems_list_page(topic, difficulty, problem_type, source, search, p, category=category),
                owner_id=interaction.user.id,
            )
            if total_pages > 1 else None
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @commands.command(name="problems")
    async def cmd_problems(self, ctx, page_or_topic: str = None, page: int = 1):
        """Browse problems in the bank. Usage: !problems [topic] [page]"""
        topic = None
        if page_or_topic:
            if page_or_topic.isdigit():
                page = int(page_or_topic)
            else:
                topic = page_or_topic
        try:
            embed, total_pages = await self._build_problems_list_page(subject=topic, page=page)
        except ValueError as exc:
            return await ctx.send(str(exc))
        view = (
            SimplePaginatorView(
                page, total_pages,
                lambda p: self._build_problems_list_page(subject=topic, page=p),
            )
            if total_pages > 1 else None
        )
        await ctx.send(embed=embed, view=view)

    async def _apply_problem_edit(self, problem_id: int, field: str, new_value: str) -> tuple[bool, str]:
        field = field.lower().strip()
        if field in ("source", "sources"):
            parsed_sources = parse_sources_input(new_value)
            try:
                updated = await db.set_problem_sources(problem_id, parsed_sources)
            except ValueError as exc:
                return False, str(exc)
            return True, f"Problem #{problem_id} sources updated to: `{format_sources(updated)}`."

        column_map = {
            "statement": "latex_text",
            "latex": "latex_text",
            "text": "latex_text",
            "answer": "answer_latex",
            "solution": "official_solution",
            "difficulty": "difficulty",
            "subject": "subject",
            "topic": "subject",
        }
        db_col = column_map.get(field)
        if not db_col:
            return False, f"Invalid field `{field}`. Choose from: statement, answer, solution, difficulty, topic, sources"

        clean_val = new_value.strip()
        if db_col in ("latex_text", "official_solution") and not clean_val:
            return False, f"Field `{field}` cannot be empty."

        extra_updates: dict[str, object] = {}
        if db_col == "subject":
            resolved = resolve_topic(clean_val)
            if not resolved:
                return False, f"Unknown topic `{new_value}`.\n{valid_topics_help_text()}"
            clean_val = resolved
        elif db_col == "difficulty":
            try:
                raw_d = clean_val.lstrip("dD")
                diff_int = int(raw_d)
                if not 1 <= diff_int <= 10:
                    raise ValueError()
                clean_val = str(diff_int)
            except ValueError:
                return False, "Difficulty must be between D1 and D10 (1 to 10)."
        elif db_col == "answer_latex":
            problem = await db.get_problem(problem_id)
            if not problem:
                return False, f"Problem #{problem_id} not found."
            ptype = (problem.get("problem_type") or "subjective").lower()
            if ptype == "mcq":
                parsed_opts = parse_mcq_answers(clean_val)
                if not parsed_opts or any(opt not in "ABCDE" for opt in parsed_opts):
                    return False, "MCQ answer must be chosen from A, B, C, D, E."
                clean_val = ", ".join(parsed_opts)
                extra_updates["correct_option"] = clean_val
            elif ptype == "numerical":
                num_val = extract_numeric_value(clean_val)
                if num_val is None:
                    return False, "Numerical problem answer must be a valid number (e.g. `5` or `5 m/s`)."
                extra_updates["numeric_answer"] = num_val

        assignments = [f"{db_col} = ?"]
        params: list[object] = [clean_val]
        for col, val in extra_updates.items():
            assignments.append(f"{col} = ?")
            params.append(val)
        params.append(problem_id)

        async with db._lock:
            async with db._connect() as con:
                await con.execute(f"UPDATE problems SET {', '.join(assignments)} WHERE id = ?", params)
                await con.commit()
        await db.sync_problems_to_files()
        return True, f"Problem #{problem_id} field `{field}` updated."

    @commands.command(name="edit")
    async def cmd_edit(self, ctx, problem_id: int = None, field: str = None, *, new_value: str = None):
        """Edit a problem. Usage: !edit <problem_id> <field> <new_value>"""
        if problem_id is None or not field or new_value is None:
            return await ctx.send(
                f"Usage: `{ctx.prefix}edit <problem_id> <field> <new_value>`\n"
                "Fields: `statement`, `answer`, `solution`, `difficulty`, `topic`, `sources`\n"
                f"Multiple sources example: `{ctx.prefix}edit 1 sources Irodov | 1.19; Krotov | 2.4`"
            )

        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")

        is_creator = str(problem.get("created_by")) == str(ctx.author.id)
        if not is_creator and not self._is_fixer(ctx.author):
            return await ctx.send("Permission denied. You can only edit problems you proposed or have the Problem Fixers role.")

        _ok, msg = await self._apply_problem_edit(problem_id, field, new_value)
        if _ok:
            log_event("EDIT", f"Problem #{problem_id} field='{field}' updated by {ctx.author} ({ctx.author.id})")
        await ctx.send(msg)

    async def _curate_from_attachment(self, file: discord.Attachment) -> int | None:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as tmp:
            temp_path = tmp.name
        await file.save(temp_path)
        try:
            inserted_ids = await db.import_problems_from_json_with_ids(temp_path)
            return inserted_ids[-1] if inserted_ids else None
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    async def _handle_curate(self, interaction: discord.Interaction, curate_type: str,
                             problem_id: int | None, seq_id: int, file: discord.Attachment | None):
        target_pid = problem_id
        if file and file.filename.endswith(".json"):
            target_pid = await self._curate_from_attachment(file)

        if not target_pid:
            return await interaction.response.send_message("Provide a valid `problem_id` or upload a problem `.json` file.", ephemeral=True)

        problem = await db.get_problem(target_pid)
        if not problem:
            return await interaction.response.send_message(f"Problem #{target_pid} not found.", ephemeral=True)

        if curate_type == "daily":
            guild = interaction.guild
            if not guild:
                return await interaction.response.send_message("Daily curation must be run inside a server.", ephemeral=True)
            daily_role = await _resolve_role(guild, DAILY_ROLE_ID, ("daily", "daily problem", "daily problems", "daily ping"))
            if not daily_role:
                return await interaction.response.send_message(
                    "Daily curation failed: could not find the `@daily` role. Create a role named `daily` or set `DAILY_ROLE_ID` in `.env`.",
                    ephemeral=True,
                )
            daily_ch = await _resolve_channel(
                guild, DAILY_CHANNEL_ID, ("daily", "daily problem", "daily problems", "daily challenge", "potd")
            )
            if not daily_ch:
                return await interaction.response.send_message(
                    "Daily curation failed: could not find a `#daily` channel. Create a text channel named `daily` or set `DAILY_CHANNEL_ID` in `.env`.",
                    ephemeral=True,
                )
            perm_err = _check_channel_send_perms(
                daily_ch, guild, need_embed=True, need_files=True, ping_role=daily_role
            )
            if perm_err:
                return await interaction.response.send_message(perm_err, ephemeral=True)

            await db.curate_problem(target_pid, curate_type, seq_id, str(interaction.user.id))
            log_event("CURATE", f"Daily #{seq_id} -> Problem #{target_pid} by {interaction.user} in #{daily_ch.name}")
            header_msg = f"{daily_role.mention} **Daily Problem #{seq_id}** — Problem #{target_pid}"
            mentions = discord.AllowedMentions(roles=[daily_role], users=False, everyone=False)

            if interaction.channel and daily_ch.id == interaction.channel.id:
                await interaction.response.defer(ephemeral=False)
                header_sent = await interaction.followup.send(header_msg, allowed_mentions=mentions, wait=True)
                await send_problem_presentation(daily_ch, problem)
                if hasattr(header_sent, "create_thread"):
                    try:
                        await header_sent.create_thread(name=f"Daily Problem #{seq_id} Discussion", auto_archive_duration=1440)
                    except Exception:
                        pass
            else:
                await interaction.response.defer(ephemeral=True)
                header_sent = await daily_ch.send(header_msg, allowed_mentions=mentions)
                await send_problem_presentation(daily_ch, problem)
                if hasattr(header_sent, "create_thread"):
                    try:
                        await header_sent.create_thread(name=f"Daily Problem #{seq_id} Discussion", auto_archive_duration=1440)
                    except Exception:
                        pass
                await interaction.followup.send(
                    f"Curated Problem #{target_pid} as **Daily Problem #{seq_id}** and pinged {daily_role.mention} in {daily_ch.mention}.",
                    ephemeral=True,
                )
            return

        await db.curate_problem(target_pid, curate_type, seq_id, str(interaction.user.id))
        log_event("CURATE", f"{curate_type.title()} #{seq_id} -> Problem #{target_pid} by {interaction.user}")
        await interaction.response.send_message(
            f"Curated Problem #{target_pid} as **{curate_type.title()} Problem #{seq_id}**.",
            ephemeral=False,
        )

    @app_commands.command(name="daily_problem_curate", description="Create and publish a brand-new daily problem (auto day = prev + 1)")
    @app_commands.describe(file="Optional single-problem .json file (leave blank to open the /addproblem-style form)")
    async def daily_problem_curate(self, interaction: discord.Interaction, file: discord.Attachment = None):
        if not self._is_curator(interaction.user):
            return await interaction.response.send_message("This command requires the Problem Curator role.", ephemeral=True)

        # Preflight target check before opening modal or importing JSON
        try:
            daily_role, daily_ch = await _resolve_daily_targets(interaction.guild)
        except ValueError as exc:
            return await interaction.response.send_message(str(exc), ephemeral=True)

        if file is None:
            preview_day = await db.get_next_curated_day("daily")
            return await interaction.response.send_modal(DailyProblemModal(preview_day=preview_day))

        if not file.filename.lower().endswith(".json"):
            return await interaction.response.send_message("Uploaded file must be a `.json` file.", ephemeral=True)
        if file.size and file.size > 5 * 1024 * 1024:
            return await interaction.response.send_message("JSON file exceeds the 5 MB limit.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        try:
            raw_bytes = await file.read()
            payload = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            return await interaction.followup.send(f"Failed to parse JSON file: {exc}", ephemeral=True)

        if isinstance(payload, list):
            if len(payload) != 1:
                return await interaction.followup.send(
                    "Daily curation JSON must contain exactly **one** new problem object (use `/import_bulk` for multiple problems).",
                    ephemeral=True,
                )
            item = payload[0]
        else:
            item = payload

        if not isinstance(item, dict):
            return await interaction.followup.send("Daily curation JSON must be a problem object.", ephemeral=True)

        if item.get("id") is not None:
            return await interaction.followup.send(
                "Pre-existing problem IDs are not allowed in `/daily_problem_curate`. Remove the `id` field and submit a brand-new problem.",
                ephemeral=True,
            )

        statement = str(item.get("statement") or item.get("latex_text") or "").strip()
        if not statement:
            return await interaction.followup.send("JSON is missing required field `statement`.", ephemeral=True)

        topic_raw = str(item.get("subject") or item.get("topic") or "").strip()
        topic = resolve_topic(topic_raw)
        if not topic:
            return await interaction.followup.send(f"Invalid or missing topic `{topic_raw}`.\n{valid_topics_help_text()}", ephemeral=True)

        diff_raw = str(item.get("difficulty", "")).strip().lstrip("dD")
        if not diff_raw.isdigit() or not (1 <= int(diff_raw) <= 10):
            return await interaction.followup.send("JSON `difficulty` must be an integer between 1 and 10 (D1-D10).", ephemeral=True)
        difficulty = int(diff_raw)

        parts_field = item.get("parts") if isinstance(item.get("parts"), list) else None
        category_field = str(item.get("category") or "theory").strip().lower()
        problem_type = str(item.get("problem_type") or ("multipart" if parts_field else "subjective")).strip().lower()
        if problem_type not in ("subjective", "mcq", "numerical", "multipart"):
            return await interaction.followup.send("JSON `problem_type` must be `subjective`, `mcq`, `numerical`, or `multipart`.", ephemeral=True)

        final_answer = str(item.get("final_answer") or item.get("answer_latex") or "").strip()
        official_solution = str(item.get("official_solution") or "").strip()

        raw_opts = item.get("options")
        options_list: list[str] | None = None
        if isinstance(raw_opts, dict) and raw_opts:
            keys = ("A", "B", "C", "D", "E") if "E" in raw_opts else ("A", "B", "C", "D")
            options_list = [str(raw_opts.get(k, "")).strip() for k in keys]
        elif isinstance(raw_opts, list) and raw_opts:
            options_list = [str(v.get("text") if isinstance(v, dict) else v).strip() for v in raw_opts]

        hints_raw = item.get("hints") or []
        hints_list = [str(h.get("text") if isinstance(h, dict) else h).strip() for h in hints_raw if h][:3]

        sources_field = item.get("sources") if isinstance(item.get("sources"), list) else None
        source_field = item.get("source")
        source_prob_field = item.get("source_problem")

        try:
            pid, day_num = await db.publish_new_daily_problem(
                statement=statement,
                subject=topic,
                difficulty=difficulty,
                problem_type=problem_type,
                final_answer=final_answer,
                official_solution=official_solution,
                created_by=str(interaction.user.id),
                options=options_list,
                correct_option=item.get("correct_option"),
                numeric_answer=item.get("numeric_answer"),
                numeric_tolerance=item.get("numeric_tolerance"),
                numeric_unit=item.get("numeric_unit"),
                hints=hints_list,
                optical_image_enabled=bool(item.get("optical_image_enabled", False)),
                image_url=sanitize_image_ref(item.get("image_url")),
                solution_image_url=sanitize_image_ref(item.get("solution_image_url")),
                source=source_field,
                source_problem=source_prob_field,
                sources=sources_field,
                category=category_field,
                parts=parts_field,
            )
            problem = await db.get_problem(pid)
            await _post_daily_announcement(daily_ch, daily_role, problem, day_num, interaction.user)
            await interaction.followup.send(
                f"Published new **Problem #{pid}** from `{file.filename}` as **Daily Problem #{day_num}** "
                f"(`{CANONICAL_TOPIC_NAMES[topic]}`, `D{difficulty}`) and pinged {daily_role.mention} in {daily_ch.mention}.",
                ephemeral=True,
            )
        except Exception as exc:
            await interaction.followup.send(f"Daily curation failed: {exc}", ephemeral=True)

    @app_commands.command(name="weekly_problem_curate", description="Curate a weekly problem (Sundays only, Problem Curator only)")
    @app_commands.describe(problem_id="Existing problem ID", week_number="Week ID", file="JSON file upload (optional)")
    async def weekly_problem_curate(self, interaction: discord.Interaction, problem_id: int = None, week_number: int = None, file: discord.Attachment = None):
        if not self._is_curator(interaction.user):
            return await interaction.response.send_message("This command requires the Problem Curator role.", ephemeral=True)
        if datetime.now(timezone.utc).weekday() != 6 and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("Weekly problems can only be curated on Sundays.", ephemeral=True)
        if week_number is not None and week_number < 1:
            return await interaction.response.send_message("Week number must be a positive integer.", ephemeral=True)
        seq_id = week_number if week_number is not None else datetime.now(timezone.utc).isocalendar()[1]
        await self._handle_curate(interaction, "weekly", problem_id, seq_id, file)

    @app_commands.command(name="monthly_problem_curate", description="Curate a monthly problem (1st day of month only, Problem Curator only)")
    @app_commands.describe(problem_id="Existing problem ID", month_number="Month ID (e.g. 202610)", file="JSON file upload (optional)")
    async def monthly_problem_curate(self, interaction: discord.Interaction, problem_id: int = None, month_number: int = None, file: discord.Attachment = None):
        if not self._is_curator(interaction.user):
            return await interaction.response.send_message("This command requires the Problem Curator role.", ephemeral=True)
        now_dt = datetime.now(timezone.utc)
        if now_dt.day != 1 and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("Monthly problems can only be curated on the 1st day of each month.", ephemeral=True)
        if month_number is not None and month_number < 1:
            return await interaction.response.send_message("Month number must be a positive integer.", ephemeral=True)
        seq_id = month_number if month_number is not None else int(now_dt.strftime("%Y%m"))
        await self._handle_curate(interaction, "monthly", problem_id, seq_id, file)

    @commands.command(name="daily", aliases=["potd"])
    async def cmd_daily(self, ctx, day_id: int = None):
        """Access the latest or a specific daily curated problem. Usage: !daily [day_id]"""
        if day_id is None:
            problem = await db.get_latest_curated_problem("daily")
            if not problem:
                return await ctx.send("No daily problem has been curated yet.")
            day_id = problem["day_id"]
        else:
            problem = await db.get_curated_problem("daily", day_id)
            if not problem:
                return await ctx.send(f"No daily problem found for Day #{day_id}.")
        await ctx.send(f"**Daily Problem #{day_id}**")
        await send_problem_presentation(ctx, problem)

    @commands.command(name="weekly")
    async def cmd_weekly(self, ctx, week_id: int = None):
        """Access a weekly curated problem. Usage: !weekly [week_id]"""
        if week_id is None:
            week_id = datetime.now(timezone.utc).isocalendar()[1]
        problem = await db.get_curated_problem("weekly", week_id)
        if not problem:
            return await ctx.send(f"No weekly problem found for Week #{week_id}.")
        await ctx.send(f"**Weekly Problem #{week_id}**")
        await send_problem_presentation(ctx, problem)

    @commands.command(name="monthly")
    async def cmd_monthly(self, ctx, month_id: int = None):
        """Access a monthly curated problem. Usage: !monthly [month_id]"""
        if month_id is None:
            month_id = int(datetime.now(timezone.utc).strftime("%Y%m"))
        problem = await db.get_curated_problem("monthly", month_id)
        if not problem:
            return await ctx.send(f"No monthly problem found for Month #{month_id}.")
        await ctx.send(f"**Monthly Problem #{month_id}**")
        await send_problem_presentation(ctx, problem)

    @app_commands.command(name="daily", description="Access the latest or a specific daily curated problem")
    @app_commands.describe(day_id="Optional Day number (leave blank for latest)")
    async def slash_daily(self, interaction: discord.Interaction, day_id: int = None):
        if day_id is None:
            problem = await db.get_latest_curated_problem("daily")
            if not problem:
                return await interaction.response.send_message("No daily problem has been curated yet.", ephemeral=True)
            day_id = problem["day_id"]
        else:
            problem = await db.get_curated_problem("daily", day_id)
            if not problem:
                return await interaction.response.send_message(f"No daily problem found for Day #{day_id}.", ephemeral=True)
        await interaction.response.defer()
        await interaction.followup.send(f"**Daily Problem #{day_id}**")
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    @app_commands.command(name="weekly", description="Access a weekly curated problem")
    @app_commands.describe(week_id="Week number (e.g. 42)")
    async def slash_weekly(self, interaction: discord.Interaction, week_id: int = None):
        if week_id is None:
            week_id = datetime.now(timezone.utc).isocalendar()[1]
        problem = await db.get_curated_problem("weekly", week_id)
        if not problem:
            return await interaction.response.send_message(f"No weekly problem found for Week #{week_id}.", ephemeral=True)
        await interaction.response.defer()
        await interaction.followup.send(f"**Weekly Problem #{week_id}**")
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    @app_commands.command(name="monthly", description="Access a monthly curated problem")
    @app_commands.describe(month_id="Month ID (e.g. 202610) or leave blank for current month")
    async def slash_monthly(self, interaction: discord.Interaction, month_id: int = None):
        if month_id is None:
            month_id = int(datetime.now(timezone.utc).strftime("%Y%m"))
        problem = await db.get_curated_problem("monthly", month_id)
        if not problem:
            return await interaction.response.send_message(f"No monthly problem found for Month #{month_id}.", ephemeral=True)
        await interaction.response.defer()
        await interaction.followup.send(f"**Monthly Problem #{month_id}**")
        await send_problem_presentation(interaction.channel, problem, followup_target=interaction.followup)

    @app_commands.command(name="report", description="Report a problem for admin review")
    @app_commands.describe(problem_id="ID of the problem to report", reason="Reason for reporting this problem")
    async def slash_report(self, interaction: discord.Interaction, problem_id: int, reason: str):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        rid = await db.create_problem_report(problem_id, str(interaction.user.id), reason.strip())
        log_event("REPORT", f"Report #{rid} on Problem #{problem_id} by {interaction.user} ({interaction.user.id}): {reason.strip()[:120]}")
        embed = discord.Embed(
            title="Problem Reported",
            description=f"**Report #{rid}** for Problem `#{problem_id}` by {interaction.user.mention}\n**Reason:** {reason.strip()}",
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(
            f"Problem #{problem_id} reported (Report #{rid}).",
            ephemeral=True,
        )
        if interaction.guild:
            target_ch = await _resolve_channel(
                interaction.guild, REPORTS_CHANNEL_ID or MOD_CHANNEL_ID, ("problem reports", "problem_reports", "reports")
            )
            if target_ch and _check_channel_send_perms(target_ch, interaction.guild, need_embed=True) is None:
                fixers_role = await _resolve_role(
                    interaction.guild, FIXERS_ROLE_ID, ("problem fixers", "problem_fixers", "fixers", "fixer")
                )
                if fixers_role:
                    content_msg = f"{fixers_role.mention} New problem report submitted."
                    mentions = discord.AllowedMentions(roles=[fixers_role], users=False, everyone=False)
                else:
                    content_msg = "New problem report submitted."
                    mentions = discord.AllowedMentions.none()
                await target_ch.send(content=content_msg, embed=embed, allowed_mentions=mentions)

    @app_commands.command(name="edit", description="Edit a problem's details")
    @app_commands.describe(problem_id="ID of the problem to edit", field="Field (statement, answer, solution, difficulty, topic, sources)", new_value="New value (for sources: Irodov | 1.19; Krotov | 2.4)")
    async def slash_edit(self, interaction: discord.Interaction, problem_id: int, field: str, new_value: str):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)

        is_creator = str(problem.get("created_by")) == str(interaction.user.id)
        if not is_creator and not self._is_fixer(interaction.user):
            return await interaction.response.send_message("Permission denied. You can only edit problems you proposed or have the Problem Fixers role.", ephemeral=True)

        ok, msg = await self._apply_problem_edit(problem_id, field, new_value)
        if ok:
            log_event("EDIT", f"Problem #{problem_id} field='{field}' updated by {interaction.user} ({interaction.user.id})")
        await interaction.response.send_message(msg, ephemeral=not ok)

    async def _build_bookmarks_page(self, user: discord.User | discord.Member, page: int = 1) -> tuple[discord.Embed, int]:
        per_page = 10
        page = max(1, page)
        offset = (page - 1) * per_page
        rows, total = await db.get_user_bookmarks(str(user.id), limit=per_page, offset=offset)
        total_pages = max(1, (total + per_page - 1) // per_page)
        embed = discord.Embed(title=f"Saved Bookmarks — {user.display_name} ({total} total)", color=discord.Color.blurple())
        if not rows:
            embed.description = "You have no bookmarked problems yet. Use `/bookmark <id>` or `!bookmark <id>` to save one."
        else:
            lines = []
            for p in rows:
                topic_lbl = CANONICAL_TOPIC_NAMES.get(p["subject"], p["subject"].replace("_", " ").title())
                src = format_sources(p.get("sources"), p.get("source"), p.get("source_problem"))
                status_tag = "[Solved]" if p.get("is_solved") else "[Unsolved]"
                lines.append(f"`#{p['id']}` {status_tag} — ||{topic_lbl}|| | ||D{p['difficulty']}|| | ||{src}||")
            embed.description = "\n".join(lines)
        embed.set_footer(text=f"Page {page}/{total_pages} | Open any problem with !problem <id>")
        return embed, total_pages

    @app_commands.command(name="bookmark", description="Save or remove a problem from your personal bookmarks")
    @app_commands.describe(problem_id="Numeric ID of the problem")
    async def slash_bookmark(self, interaction: discord.Interaction, problem_id: int):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        added = await db.toggle_problem_bookmark(str(interaction.user.id), problem_id)
        if added:
            await interaction.response.send_message(f"Bookmarked Problem #{problem_id}. Use `/bookmarks` to view your saved problems.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Removed Problem #{problem_id} from your bookmarks.", ephemeral=True)

    @commands.command(name="bookmark", aliases=["save", "unbookmark"])
    async def cmd_bookmark(self, ctx, *args: str):
        """Toggle a problem bookmark. Usage: !bookmark <problem_id>"""
        raw_id = args[0].lstrip("#") if len(args) == 1 else ""
        if len(args) != 1 or not raw_id.isdigit():
            return await ctx.send(f"Usage: `{ctx.prefix}bookmark <problem_id>` (e.g. `{ctx.prefix}bookmark 18`)")
        problem_id = int(raw_id)
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")
        added = await db.toggle_problem_bookmark(str(ctx.author.id), problem_id)
        if added:
            await ctx.send(f"Bookmarked Problem #{problem_id}. Use `{ctx.prefix}bookmarks` to view your saved problems.")
        else:
            await ctx.send(f"Removed Problem #{problem_id} from your bookmarks.")

    @app_commands.command(name="bookmarks", description="View your bookmarked problems")
    @app_commands.describe(page="Page number (default 1)")
    async def slash_bookmarks(self, interaction: discord.Interaction, page: int = 1):
        embed, total_pages = await self._build_bookmarks_page(interaction.user, page=page)
        view = (
            SimplePaginatorView(page, total_pages, lambda p: self._build_bookmarks_page(interaction.user, page=p), owner_id=interaction.user.id)
            if total_pages > 1 else None
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @commands.command(name="bookmarks", aliases=["saved"])
    async def cmd_bookmarks(self, ctx, page: int = 1):
        """View your bookmarked problems. Usage: !bookmarks [page]"""
        embed, total_pages = await self._build_bookmarks_page(ctx.author, page=page)
        view = (
            SimplePaginatorView(page, total_pages, lambda p: self._build_bookmarks_page(ctx.author, page=p), owner_id=ctx.author.id)
            if total_pages > 1 else None
        )
        await ctx.send(embed=embed, view=view)

    async def _execute_verify(
        self,
        guild: discord.Guild | None,
        origin_channel: discord.abc.Messageable,
        actor: discord.abc.User | discord.Member,
        pending_id: int,
    ) -> tuple[bool, str]:
        if not _member_can_verify(actor):
            return False, "Permission denied. Only Verifiers or Admins can verify problems."
        pend = await db.get_pending_problem(pending_id)
        if not pend:
            return False, f"Pending submission #{pending_id} not found."
        is_admin = bool(getattr(actor, "guild_permissions", None) and actor.guild_permissions.administrator)
        if str(pend["created_by"]) == str(actor.id) and not is_admin:
            return False, "You cannot verify your own problem submission."

        bot_pings_ch = await _resolve_channel(
            guild, BOT_PINGS_CHANNEL_ID, ("bot pings", "bot-pings", "bot_pings", "botpings", "pings", "notifications")
        )
        if not bot_pings_ch:
            return False, "Error: Could not find a `#bot-pings` channel in this server. Create `#bot-pings` (or `#bot pings`) or set `BOT_PINGS_CHANNEL_ID` in `.env`."
        if guild:
            perm_err = _check_channel_send_perms(bot_pings_ch, guild, need_embed=False, need_files=False)
            if perm_err:
                return False, perm_err

        try:
            pend, live_pid = await db.approve_pending_problem(pending_id, str(actor.id))
        except ValueError as exc:
            return False, str(exc)

        topic_lbl = CANONICAL_TOPIC_NAMES.get(pend["subject"], pend["subject"].replace("_", " ").title())
        try:
            await bot_pings_ch.send(
                f"<@{pend['created_by']}> Your submitted problem (**Submission #{pending_id}**) has been verified and published as **Problem #{live_pid}** (`{topic_lbl}`, `D{pend['difficulty']}`).",
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except Exception as exc:
            log_event("VERIFY", f"Published Problem #{live_pid} (from #{pending_id}), failed pinging in #{bot_pings_ch.name}: {exc}", level="ERROR")
            return False, f"Published as **Problem #{live_pid}**, but failed to ping proposer in {bot_pings_ch.mention}: {exc}"

        log_event("VERIFY", f"Approved pending #{pending_id} -> Problem #{live_pid} by {actor} ({actor.id})")
        return True, f"Verified Submission #{pending_id} -> published as **Problem #{live_pid}**. Proposer notified in {bot_pings_ch.mention}."

    async def _execute_unverify(
        self,
        guild: discord.Guild | None,
        origin_channel: discord.abc.Messageable,
        actor: discord.abc.User | discord.Member,
        pending_id: int,
        reason: str,
    ) -> tuple[bool, str]:
        if not _member_can_verify(actor):
            return False, "Permission denied. Only Verifiers or Admins can decline problems."
        clean_reason = (reason or "").strip()
        if not clean_reason:
            return False, "Please provide a reason when unverifying a submission."
        pend = await db.get_pending_problem(pending_id)
        if not pend:
            return False, f"Pending submission #{pending_id} not found."

        bot_pings_ch = await _resolve_channel(
            guild, BOT_PINGS_CHANNEL_ID, ("bot pings", "bot-pings", "bot_pings", "botpings", "pings", "notifications")
        )
        if not bot_pings_ch:
            return False, "Error: Could not find a `#bot-pings` channel in this server. Create `#bot-pings` (or `#bot pings`) or set `BOT_PINGS_CHANNEL_ID` in `.env`."
        if guild:
            perm_err = _check_channel_send_perms(bot_pings_ch, guild, need_embed=False, need_files=False)
            if perm_err:
                return False, perm_err

        try:
            pend = await db.reject_pending_problem(pending_id, str(actor.id), clean_reason)
        except ValueError as exc:
            return False, str(exc)

        if pend.get("image_url"):
            _delete_local_diagram(pend.get("image_url"))

        try:
            await bot_pings_ch.send(
                f"<@{pend['created_by']}> Your submitted problem (**Submission #{pending_id}**) was declined.\n**Reason:** {clean_reason}",
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except Exception as exc:
            log_event("UNVERIFY", f"Declined pending #{pending_id}, failed pinging in #{bot_pings_ch.name}: {exc}", level="ERROR")
            return False, f"Declined Submission #{pending_id}, but failed to ping proposer in {bot_pings_ch.mention}: {exc}"

        log_event("UNVERIFY", f"Declined pending #{pending_id} by {actor} ({actor.id}) reason={clean_reason[:120]}")
        return True, f"Declined Submission #{pending_id}. Proposer notified in {bot_pings_ch.mention}."

    def _build_pending_embed(self, rows: list[dict], total: int, page: int = 1, per_page: int = 10) -> discord.Embed:
        total_pages = max(1, (total + per_page - 1) // per_page)
        embed = discord.Embed(
            title=f"Unverified Problems ({total} waiting)",
            color=discord.Color.orange(),
        )
        if not rows:
            embed.description = "No unverified problems are currently waiting."
            embed.set_footer(text=f"Page {page}/{total_pages} | Oldest to newest")
            return embed
        lines = []
        for r in rows:
            topic_lbl = CANONICAL_TOPIC_NAMES.get(r["subject"], r["subject"])
            s_list = None
            if r.get("sources_json"):
                try:
                    import json as _json
                    s_list = _json.loads(r["sources_json"])
                except Exception:
                    s_list = None
            src = format_sources(s_list, r.get("source"), r.get("source_problem"))
            snippet = (r.get("latex_text") or "").replace("\n", " ").strip()
            if len(snippet) > 55:
                snippet = snippet[:52] + "..."
            lines.append(
                f"`#{r['id']}` | `{topic_lbl}` | `D{r['difficulty']}` | {r['problem_type']} | {src} — \"{snippet}\" (by <@{r['created_by']}>)"
            )
        embed.description = "\n".join(lines)
        embed.set_footer(text=f"Page {page}/{total_pages} | Oldest to newest | !verify <id> or !unverify <id> <reason>")
        return embed

    @commands.command(name="verify")
    async def cmd_verify(self, ctx, submission_id: int = None):
        """Approve a pending problem submission. Usage: !verify <test_problem_id>"""
        if submission_id is None:
            return await ctx.send(f"Usage: `{ctx.prefix}verify <test_problem_id>`")
        _ok, msg = await self._execute_verify(ctx.guild, ctx.channel, ctx.author, submission_id)
        await ctx.send(msg)

    @app_commands.command(name="verify", description="Approve a pending problem submission (Verifiers/Admin)")
    @app_commands.describe(submission_id="Pending submission ID from #verifiers")
    async def slash_verify(self, interaction: discord.Interaction, submission_id: int):
        await interaction.response.defer(ephemeral=True)
        _ok, msg = await self._execute_verify(interaction.guild, interaction.channel, interaction.user, submission_id)
        await interaction.followup.send(msg, ephemeral=True)

    @commands.command(name="unverify")
    async def cmd_unverify(self, ctx, submission_id: int = None, *, reason: str = None):
        """Decline a pending problem submission. Usage: !unverify <test_problem_id> <reason>"""
        if submission_id is None or not reason or not reason.strip():
            return await ctx.send(f"Usage: `{ctx.prefix}unverify <test_problem_id> <reason>`")
        _ok, msg = await self._execute_unverify(ctx.guild, ctx.channel, ctx.author, submission_id, reason)
        await ctx.send(msg)

    @app_commands.command(name="unverify", description="Decline a pending problem submission (Verifiers/Admin)")
    @app_commands.describe(submission_id="Pending submission ID from #verifiers", reason="Reason for declining")
    async def slash_unverify(self, interaction: discord.Interaction, submission_id: int, reason: str):
        await interaction.response.defer(ephemeral=True)
        _ok, msg = await self._execute_unverify(interaction.guild, interaction.channel, interaction.user, submission_id, reason)
        await interaction.followup.send(msg, ephemeral=True)

    async def _fetch_pending_page(self, page: int) -> tuple[discord.Embed, int]:
        per_page = 10
        page = max(1, page)
        rows, total = await db.get_pending_problems_page("pending", limit=per_page, offset=(page - 1) * per_page)
        total_pages = max(1, (total + per_page - 1) // per_page)
        return self._build_pending_embed(rows, total, page=page, per_page=per_page), total_pages

    @commands.command(name="unverified", aliases=["pending"])
    async def cmd_unverified(self, ctx, page: int = 1):
        """List 10 oldest unverified problems and their IDs. Usage: !unverified [page]"""
        if not _member_can_verify(ctx.author):
            return await ctx.send("Permission denied. Only Verifiers or Admins can view unverified submissions.")
        embed, total_pages = await self._fetch_pending_page(page)
        view = SimplePaginatorView(page, total_pages, self._fetch_pending_page, verify_only=True) if total_pages > 1 else None
        await ctx.send(embed=embed, view=view)

    @app_commands.command(name="unverified", description="List 10 oldest unverified problems (Verifiers/Admin)")
    @app_commands.describe(page="Page number (default 1)")
    async def slash_unverified(self, interaction: discord.Interaction, page: int = 1):
        if not _member_can_verify(interaction.user):
            return await interaction.response.send_message("Permission denied. Only Verifiers or Admins can view unverified submissions.", ephemeral=True)
        embed, total_pages = await self._fetch_pending_page(page)
        view = SimplePaginatorView(page, total_pages, self._fetch_pending_page, verify_only=True) if total_pages > 1 else None
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    # ── MODS-Inspired Study Tracking & Mock Sets ─────────────────────────────

    def _build_marks_embed(self, user: discord.User | discord.Member, rows: list[dict], total: int,
                           status: str = "todo", page: int = 1, per_page: int = 10) -> discord.Embed:
        total_pages = max(1, (total + per_page - 1) // per_page)
        title_lbl = "To-Do" if status == "todo" else status.title()
        embed = discord.Embed(
            title=f"{title_lbl} List — {user.display_name} ({total} total)",
            color=discord.Color.blurple(),
        )
        if not rows:
            embed.description = f"No problems marked as `{status}` yet. Use `/mark <id> {status}` or `!mark <id> {status}`."
        else:
            lines = []
            for p in rows:
                topic_lbl = CANONICAL_TOPIC_NAMES.get(p["subject"], p["subject"].replace("_", " ").title())
                src = format_sources(p.get("sources"), p.get("source"), p.get("source_problem"))
                lines.append(f"`#{p['id']}` — ||{topic_lbl}|| | ||D{p['difficulty']}|| | ||{src}||")
            embed.description = "\n".join(lines)
        embed.set_footer(text=f"Page {page}/{total_pages} | Open any problem with !problem <id>")
        return embed

    @app_commands.command(name="mark", description="Mark a problem as solved, todo, skipped, or clear its status")
    @app_commands.describe(problem_id="Numeric ID of the problem", status="Status to apply")
    @app_commands.choices(status=[
        app_commands.Choice(name="Solved", value="solved"),
        app_commands.Choice(name="To-Do", value="todo"),
        app_commands.Choice(name="Skipped", value="skipped"),
        app_commands.Choice(name="Clear Mark", value="clear"),
    ])
    async def slash_mark(self, interaction: discord.Interaction, problem_id: int, status: str = "solved"):
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.response.send_message(f"Problem #{problem_id} not found.", ephemeral=True)
        final_status = await db.set_problem_mark(str(interaction.user.id), problem_id, status)
        if final_status == "cleared":
            await interaction.response.send_message(f"Cleared mark on Problem #{problem_id}.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Marked Problem #{problem_id} as **{final_status}**.", ephemeral=True)

    @commands.command(name="mark")
    async def cmd_mark(self, ctx, problem_id: int = None, status: str = "solved"):
        """Mark a problem as solved, todo, skipped, or clear. Usage: !mark <problem_id> [solved|todo|skipped|clear]"""
        if problem_id is None:
            return await ctx.send(f"Usage: `{ctx.prefix}mark <problem_id> [solved|todo|skipped|clear]`")
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")
        try:
            final_status = await db.set_problem_mark(str(ctx.author.id), problem_id, status)
        except ValueError as exc:
            return await ctx.send(str(exc))
        if final_status == "cleared":
            await ctx.send(f"Cleared mark on Problem #{problem_id}.")
        else:
            await ctx.send(f"Marked Problem #{problem_id} as **{final_status}**.")

    @commands.command(name="solved")
    async def cmd_solved(self, ctx, problem_id: int = None):
        """Shortcut to mark a problem as solved. Usage: !solved <problem_id>"""
        if problem_id is None:
            return await ctx.send(f"Usage: `{ctx.prefix}solved <problem_id>`")
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")
        await db.set_problem_mark(str(ctx.author.id), problem_id, "solved")
        await ctx.send(f"Marked Problem #{problem_id} as **solved**.")

    @commands.command(name="todo")
    async def cmd_todo(self, ctx, problem_id: int = None):
        """Shortcut to add a problem to your To-Do list. Usage: !todo <problem_id>"""
        if problem_id is None:
            return await ctx.send(f"Usage: `{ctx.prefix}todo <problem_id>`")
        problem = await db.get_problem(problem_id)
        if not problem:
            return await ctx.send(f"Problem #{problem_id} not found.")
        await db.set_problem_mark(str(ctx.author.id), problem_id, "todo")
        await ctx.send(f"Added Problem #{problem_id} to your **To-Do** list.")

    async def _fetch_marks_page(self, user: discord.User | discord.Member, status: str, page: int) -> tuple[discord.Embed, int]:
        per_page = 10
        page = max(1, page)
        rows, total = await db.get_problem_marks(str(user.id), status=status, limit=per_page, offset=(page - 1) * per_page)
        total_pages = max(1, (total + per_page - 1) // per_page)
        return self._build_marks_embed(user, rows, total, status=status.lower(), page=page, per_page=per_page), total_pages

    @app_commands.command(name="mylist", description="View your To-Do, Solved, or Skipped problem lists")
    @app_commands.describe(status="List to view", page="Page number (default 1)")
    @app_commands.choices(status=[
        app_commands.Choice(name="To-Do", value="todo"),
        app_commands.Choice(name="Solved", value="solved"),
        app_commands.Choice(name="Skipped", value="skipped"),
    ])
    async def slash_mylist(self, interaction: discord.Interaction, status: str = "todo", page: int = 1):
        embed, total_pages = await self._fetch_marks_page(interaction.user, status, page)
        view = (
            SimplePaginatorView(page, total_pages, lambda p: self._fetch_marks_page(interaction.user, status, p), owner_id=interaction.user.id)
            if total_pages > 1 else None
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @commands.command(name="mylist", aliases=["todolist", "marks"])
    async def cmd_mylist(self, ctx, status: str = "todo", page: int = 1):
        """View your To-Do, Solved, or Skipped problems. Usage: !mylist [todo|solved|skipped] [page]"""
        if status.isdigit():
            page = int(status)
            status = "todo"
        try:
            embed, total_pages = await self._fetch_marks_page(ctx.author, status, page)
        except ValueError as exc:
            return await ctx.send(str(exc))
        view = (
            SimplePaginatorView(page, total_pages, lambda p: self._fetch_marks_page(ctx.author, status, p), owner_id=ctx.author.id)
            if total_pages > 1 else None
        )
        await ctx.send(embed=embed, view=view)

    def _build_unrated_embed(self, user: discord.User | discord.Member, rows: list[dict], total: int) -> discord.Embed:
        embed = discord.Embed(
            title=f"Unrated Solved Problems — {user.display_name} ({total} pending)",
            color=discord.Color.gold(),
        )
        if not rows:
            embed.description = "All problems you solved have already been rated. Thank you for helping calibrate community ratings."
        else:
            lines = []
            for p in rows:
                topic_lbl = CANONICAL_TOPIC_NAMES.get(p["subject"], p["subject"].replace("_", " ").title())
                lines.append(f"`#{p['id']}` — ||{topic_lbl}|| | ||D{p['difficulty']}|| — Rate with `!rate {p['id']} <1-10>`")
            embed.description = "\n".join(lines)
        embed.set_footer(text="Showing up to 10 solved problems without your 1-10 quality rating")
        return embed

    @app_commands.command(name="unrated", description="List solved problems you haven't rated yet")
    async def slash_unrated(self, interaction: discord.Interaction):
        rows, total = await db.get_user_unrated_solved(str(interaction.user.id), limit=10)
        await interaction.response.send_message(embed=self._build_unrated_embed(interaction.user, rows, total), ephemeral=True)

    @commands.command(name="unrated")
    async def cmd_unrated(self, ctx):
        """List solved problems you haven't rated yet. Usage: !unrated"""
        rows, total = await db.get_user_unrated_solved(str(ctx.author.id), limit=10)
        await ctx.send(embed=self._build_unrated_embed(ctx.author, rows, total))

    def _build_mock_embed(self, title: str, problems: list[dict], note: str = "") -> discord.Embed:
        embed = discord.Embed(title=title, color=discord.Color.dark_blue())
        if note:
            embed.description = f"{note}\n\n"
        else:
            embed.description = ""
        lines = []
        for idx, p in enumerate(problems, 1):
            topic_lbl = CANONICAL_TOPIC_NAMES.get(p["subject"], p["subject"].replace("_", " ").title())
            src = format_sources(p.get("sources"), p.get("source"), p.get("source_problem"))
            lines.append(
                f"**Q{idx}.** `!problem {p['id']}` — ||{topic_lbl}|| | ||D{p['difficulty']}|| | ||{src}||"
            )
        embed.description += "\n".join(lines)
        embed.set_footer(text="Sorted easiest to hardest | Open each problem with !problem <id> or /problem <id>")
        return embed

    @app_commands.command(name="mock", description="Generate a practice mock set of unsolved problems")
    @app_commands.describe(
        template="Optional Olympiad format preset",
        count="Number of problems for custom mock (1-8, default 5)",
        topic="Optional topic filter",
        min_difficulty="Minimum difficulty (D1-D10)",
        max_difficulty="Maximum difficulty (D1-D10)",
    )
    @app_commands.choices(
        template=[
            app_commands.Choice(name="IPhO Theoretical (3 problems, D7-D10)", value="ipho"),
            app_commands.Choice(name="INPhO Mock (5 problems, D5-D8)", value="inpho"),
            app_commands.Choice(name="NSEP Warmup (6 problems, D2-D5)", value="nsep"),
        ],
        topic=TOPIC_CHOICES,
    )
    async def slash_mock(self, interaction: discord.Interaction, template: str = None,
                         count: int = 5, topic: str = None, min_difficulty: int = 1, max_difficulty: int = 10):
        presets = {
            "ipho": ("IPhO Theoretical Mock", 3, 7, 10, "Recommended time: 5 hours | Unsolved problems prioritized"),
            "inpho": ("INPhO Mock", 5, 5, 8, "Recommended time: 3 hours | Unsolved problems prioritized"),
            "nsep": ("NSEP Warmup Mock", 6, 2, 5, "Recommended time: 2 hours | Unsolved problems prioritized"),
        }
        note = "Unsolved problems prioritized across diverse topics"
        title = "Custom Physics Mock"
        if template and template.lower() in presets:
            title, count, min_difficulty, max_difficulty, note = presets[template.lower()]
        else:
            count = max(1, min(8, count))
            if not (1 <= min_difficulty <= 10 and 1 <= max_difficulty <= 10):
                return await interaction.response.send_message("Difficulty bounds must be between D1 and D10 (1 to 10).", ephemeral=True)
            if min_difficulty > max_difficulty:
                min_difficulty, max_difficulty = max_difficulty, min_difficulty

        resolved_topic = None
        if topic:
            resolved_topic = resolve_topic(topic)
            if not resolved_topic:
                return await interaction.response.send_message(f"Unknown topic `{topic}`.\n{valid_topics_help_text()}", ephemeral=True)

        picked = await db.pick_mock_problems(
            user_id=str(interaction.user.id),
            subject=resolved_topic,
            min_difficulty=min_difficulty,
            max_difficulty=max_difficulty,
            count=count,
        )
        if not picked:
            return await interaction.response.send_message(
                f"No problems found for difficulty D{min_difficulty}-D{max_difficulty}"
                + (f" in `{resolved_topic}`." if resolved_topic else "."),
                ephemeral=True,
            )
        await interaction.response.send_message(embed=self._build_mock_embed(title, picked, note=note), ephemeral=False)

    @commands.command(name="mock")
    async def cmd_mock(self, ctx, *args: str):
        """Generate a practice mock set. Usage: !mock [ipho|inpho|nsep] OR !mock [count] [min_diff] [max_diff] [topic]"""
        presets = {
            "ipho": ("IPhO Theoretical Mock", 3, 7, 10, "Recommended time: 5 hours | Unsolved problems prioritized"),
            "inpho": ("INPhO Mock", 5, 5, 8, "Recommended time: 3 hours | Unsolved problems prioritized"),
            "nsep": ("NSEP Warmup Mock", 6, 2, 5, "Recommended time: 2 hours | Unsolved problems prioritized"),
        }
        if len(args) == 1 and args[0].lower() in presets:
            title, count, min_d, max_d, note = presets[args[0].lower()]
            topic = None
        else:
            title = "Custom Physics Mock"
            note = "Unsolved problems prioritized across diverse topics"
            count = 5
            bare_int_indices = [
                idx for idx, tok in enumerate(args)
                if tok.strip().isdigit() and 1 <= int(tok.strip()) <= 8
            ]
            d_prefixed_count = sum(
                1 for tok in args
                if len(tok.strip()) >= 2 and tok.strip()[0].lower() == "d" and tok.strip()[1:].isdigit()
            )
            num_count = len([
                tok for tok in args
                if (tok.strip().lstrip("+-").isdigit() or (len(tok.strip()) >= 2 and tok.strip()[0].lower() == "d" and tok.strip()[1:].isdigit()))
            ])
            skip_idx: int | None = None
            if bare_int_indices and (num_count == 1 and d_prefixed_count == 0 or num_count >= 3):
                skip_idx = bare_int_indices[0]
                count = int(args[skip_idx].strip())
            rem_args = [tok for idx, tok in enumerate(args) if idx != skip_idx]
            try:
                min_d, max_d, topic = parse_problem_args(*rem_args)
            except ValueError as exc:
                return await ctx.send(str(exc))

        picked = await db.pick_mock_problems(
            user_id=str(ctx.author.id),
            subject=topic,
            min_difficulty=min_d,
            max_difficulty=max_d,
            count=count,
        )
        if not picked:
            topic_txt = f" in `{topic}`" if topic else ""
            return await ctx.send(
                f"No problems found for difficulty D{min_d}-D{max_d}{topic_txt}. "
                "Try widening the range or run `!problems` to browse."
            )
        await ctx.send(embed=self._build_mock_embed(title, picked, note=note))


async def setup(bot):
    await bot.add_cog(ProblemCog(bot))
