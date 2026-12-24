import os
import tempfile
import discord
from discord import app_commands
from discord.ext import commands

from config import DEFAULT_ELO, DB_PATH, BACKUPS_DIR, ADMIN_ROLE_IDS, DIAGRAMS_DIR, PROBLEMS_JSON_PATH, PROBLEMS_SQL_PATH
import database as db
from bot_logger import log_event
from utils import resolve_local_image


def _cleanup_problem_diagrams(problem: dict | None) -> None:
    if not problem:
        return
    targets = [problem] + list(problem.get("parts") or [])
    for obj in targets:
        for key in ("image_url", "solution_image_url"):
            path = resolve_local_image(obj.get(key))
            if path and path.exists():
                try:
                    path.unlink()
                except Exception:
                    pass


class AdminCog(commands.Cog, name="Admin"):
    def __init__(self, bot):
        self.bot = bot

    def _is_admin(self, member: discord.abc.User) -> bool:
        if getattr(member, "guild_permissions", None) and member.guild_permissions.administrator:
            return True
        if ADMIN_ROLE_IDS and any(r.id in ADMIN_ROLE_IDS for r in getattr(member, "roles", [])):
            return True
        return False

    @app_commands.command(name="reports", description="View open problem reports")
    @app_commands.default_permissions(administrator=True)
    async def view_reports(self, interaction: discord.Interaction):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        reports = await db.get_open_reports()
        if not reports:
            return await interaction.response.send_message("No open reports.", ephemeral=True)
        embed = discord.Embed(title="Open Problem Reports", color=discord.Color.orange())
        for r in reports[:10]:
            embed.add_field(
                name=f"Report #{r['id']} — Problem #{r.get('problem_id', '?')}",
                value=f"Reported by <@{r['reporter_id']}>: {r['reason'][:120]}",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="resolvereport", description="Resolve a problem report")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        report_id="Report ID",
        action="'delete_problem' or 'dismiss'",
        reason="Optional note",
    )
    @app_commands.choices(action=[
        app_commands.Choice(name="Delete Problem", value="delete_problem"),
        app_commands.Choice(name="Dismiss Report", value="dismiss"),
    ])
    async def resolve_report(self, interaction: discord.Interaction, report_id: int,
                              action: str, reason: str = ""):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        if action not in ("delete_problem", "dismiss"):
            return await interaction.response.send_message(
                "Action must be 'delete_problem' or 'dismiss'.", ephemeral=True
            )
        prob_to_clean = None
        if action == "delete_problem":
            reports = await db.get_open_reports()
            match = next((r for r in reports if r["id"] == report_id), None)
            if match:
                prob_to_clean = await db.get_problem(match["problem_id"])
        resolved_ok, deleted_pid = await db.resolve_report(report_id, str(interaction.user.id), action)
        if not resolved_ok:
            return await interaction.response.send_message(
                f"Report #{report_id} not found or already resolved.", ephemeral=True
            )
        if deleted_pid is not None:
            _cleanup_problem_diagrams(prob_to_clean)
        log_event("ADMIN", f"Report #{report_id} resolved ({action}) by {interaction.user} ({interaction.user.id})")
        await interaction.response.send_message(
            f"Report #{report_id} resolved ({action}).", ephemeral=True
        )

    @app_commands.command(name="tickets", description="View open duel dispute tickets (Admin only)")
    @app_commands.default_permissions(administrator=True)
    async def view_tickets(self, interaction: discord.Interaction):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        tickets = await db.get_open_duel_tickets()
        if not tickets:
            return await interaction.response.send_message("No open duel dispute tickets.", ephemeral=True)
        embed = discord.Embed(title="Open Duel Dispute Tickets", color=discord.Color.red())
        for t in tickets[:10]:
            embed.add_field(
                name=f"Ticket #{t['id']} — Duel #{t['duel_id']} (Problem #{t['problem_id']})",
                value=f"Disputed by <@{t['disputed_by']}>: {t['reason'][:140]}",
                inline=False,
            )
        embed.set_footer(text="Use /resolveticket <ticket_id> <winner|opponent|draw> to resolve.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="resolveticket", description="Resolve an open duel dispute ticket (Admin only)")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        ticket_id="Duel dispute ticket ID",
        resolution="Outcome: winner, opponent, or draw",
        note="Optional moderator note",
    )
    @app_commands.choices(resolution=[
        app_commands.Choice(name="Validate Winner", value="winner"),
        app_commands.Choice(name="Award Opponent", value="opponent"),
        app_commands.Choice(name="Declare Draw", value="draw"),
    ])
    async def resolve_ticket_cmd(self, interaction: discord.Interaction, ticket_id: int,
                                 resolution: str, note: str = ""):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)

        ticket = await db.get_duel_ticket(ticket_id)
        if not ticket:
            return await interaction.response.send_message(f"Ticket #{ticket_id} not found.", ephemeral=True)
        if ticket["status"] != "open":
            return await interaction.response.send_message(f"Ticket #{ticket_id} is already `{ticket['status']}`.", ephemeral=True)

        duel = await db.get_duel(ticket["duel_id"])
        if not duel:
            return await interaction.response.send_message(f"Associated Duel #{ticket['duel_id']} not found.", ephemeral=True)

        status_map = {
            "winner": "resolved_winner",
            "opponent": "resolved_opponent",
            "draw": "resolved_draw",
        }
        status_val = status_map[resolution]

        from cogs.duel import _get_duel_lock, _finalize_win, _resolve_draw
        async with _get_duel_lock(duel["id"]):
            resolved = await db.resolve_duel_ticket(
                ticket_id, str(interaction.user.id), status_val, note or f"Resolved via /resolveticket ({resolution})"
            )
            if not resolved:
                return await interaction.response.send_message(f"Ticket #{ticket_id} was already resolved.", ephemeral=True)

            latest_duel = await db.get_duel(duel["id"])
            disputed_by = int(ticket["disputed_by"])
            ch_id = int(duel["challenger_id"])
            op_id = int(duel["opponent_id"])
            winner_id = int(duel["winner_id"]) if duel.get("winner_id") else (op_id if disputed_by == ch_id else ch_id)
            opponent_id = disputed_by

            duel_ch = self.bot.get_channel(int(duel["channel_id"])) or interaction.channel
            vc = self.bot.get_channel(int(duel["voice_channel_id"])) if duel.get("voice_channel_id") else None

            await interaction.response.send_message(f"Ticket #{ticket_id} resolved (`{status_val}`).", ephemeral=True)
            if latest_duel and latest_duel["status"] in ("active", "solution_pending"):
                if resolution == "winner":
                    await _finalize_win(
                        self.bot, duel_ch, latest_duel, winner_id, opponent_id, vc,
                        f"Moderator <@{interaction.user.id}> validated the solution (Ticket #{ticket_id})."
                    )
                elif resolution == "opponent":
                    await _finalize_win(
                        self.bot, duel_ch, latest_duel, opponent_id, winner_id, vc,
                        f"Moderator <@{interaction.user.id}> overturned the win in favor of opponent (Ticket #{ticket_id})."
                    )
                else:
                    await _resolve_draw(
                        self.bot, duel["id"], duel_ch,
                        f"Moderator <@{interaction.user.id}> resolved Ticket #{ticket_id} as a Draw.", vc
                    )

    @app_commands.command(name="season_reset", description="Soft-reset all Elo ratings (new season)")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(season_name="Name for the new season")
    async def season_reset(self, interaction: discord.Interaction, season_name: str):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        async with db._lock:
            async with db._connect() as con:
                await con.execute(
                    "UPDATE users SET elo_rating = CAST(ROUND((elo_rating + ?) / 2.0) AS INTEGER), "
                    "matches_played = 0, updated_at = datetime('now')",
                    (DEFAULT_ELO,),
                )
                await con.commit()
        await interaction.response.send_message(
            f"Season '{season_name}' started. All ratings soft-reset (averaged with {DEFAULT_ELO})."
        )
        log_event("ADMIN", f"Season reset '{season_name}' by {interaction.user} ({interaction.user.id})")

    @app_commands.command(name="import_bulk", description="Bulk import problems from a JSON file")
    @app_commands.default_permissions(administrator=True)
    async def import_bulk(self, interaction: discord.Interaction, file: discord.Attachment):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)

        if not file.filename.lower().endswith(".json"):
            return await interaction.response.send_message("The attached file must be a JSON file.", ephemeral=True)
        if file.size and file.size > 10 * 1024 * 1024:
            return await interaction.response.send_message("JSON file exceeds the 10 MB limit.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as tmp:
            temp_path = tmp.name

        try:
            await file.save(temp_path)
            success_count = await db.import_problems_from_json(temp_path)
            log_event("ADMIN", f"Bulk imported {success_count} problems from {file.filename} by {interaction.user}")
            await interaction.followup.send(f"Imported {success_count} problems from JSON.", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"Import failed: {e}", ephemeral=True)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    @app_commands.command(name="export_problems", description="Export problems to local JSON and SQL files (Admin only)")
    @app_commands.default_permissions(administrator=True)
    async def export_problems_cmd(self, interaction: discord.Interaction):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        data = await db.export_problems_to_json()
        await db.export_problems_to_sql(problems_data=data)
        await interaction.followup.send(
            f"Exported {len(data)} problems to `{PROBLEMS_JSON_PATH.name}` and `{PROBLEMS_SQL_PATH.name}`.",
            file=discord.File(str(PROBLEMS_JSON_PATH), filename=PROBLEMS_JSON_PATH.name),
            ephemeral=True,
        )

    @app_commands.command(name="vacuum", description="Optimize local SQLite database and sync export files (Admin only)")
    @app_commands.default_permissions(administrator=True)
    async def vacuum_cmd(self, interaction: discord.Interaction):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await db.vacuum_db()
        await db.sync_problems_to_files()
        await interaction.followup.send(
            f"Optimized `{DB_PATH.name}` and synced problem export files.",
            ephemeral=True,
        )

    @app_commands.command(name="db_backup_status", description="Check local database and diagram storage status")
    @app_commands.default_permissions(administrator=True)
    async def db_backup_status_cmd(self, interaction: discord.Interaction):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        async with db._lock:
            async with db._connect() as con:
                cur = await con.execute("SELECT name FROM sqlite_master WHERE type='table';")
                tables = await cur.fetchall()
                p_count = (await (await con.execute("SELECT count(*) FROM problems")).fetchone())[0]
        db_size_kb = round(DB_PATH.stat().st_size / 1024, 1) if DB_PATH.exists() else 0.0
        diag_count = len([f for f in DIAGRAMS_DIR.iterdir() if f.is_file()]) if DIAGRAMS_DIR.exists() else 0
        backup_count = len(list(BACKUPS_DIR.glob("problems_*.json"))) if BACKUPS_DIR.exists() else 0
        embed = discord.Embed(title="Local Storage Status", color=discord.Color.green())
        embed.add_field(name="Database Path", value=str(DB_PATH), inline=False)
        embed.add_field(name="Database Size", value=f"{db_size_kb} KB ({len(tables)} tables)", inline=True)
        embed.add_field(name="Problems", value=str(p_count), inline=True)
        embed.add_field(name="Local Diagrams", value=str(diag_count), inline=True)
        embed.add_field(name="Daily Backups", value=f"{backup_count} snapshot(s) in `backups/`", inline=True)
        embed.add_field(name="Storage Mode", value="Local Only", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="deleteproblem", description="Permanently delete a problem by its ID")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(problem_id="ID of the problem to delete")
    async def deleteproblem(self, interaction: discord.Interaction, problem_id: int):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        problem = await db.get_problem(problem_id)
        if not problem:
            return await interaction.followup.send(f"Problem #{problem_id} not found.", ephemeral=True)

        success = await db.delete_problem_db(problem_id)
        if success:
            _cleanup_problem_diagrams(problem)
            log_event("ADMIN", f"Deleted Problem #{problem_id} by {interaction.user} ({interaction.user.id})")
            await interaction.followup.send(f"Problem #{problem_id} permanently deleted.", ephemeral=True)
        else:
            await interaction.followup.send(f"Failed to delete Problem #{problem_id}.", ephemeral=True)

    @app_commands.command(name="addsource", description="Add an approved problem source (Admin only)")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(source_name="Name of the source (e.g. Irodov)")
    async def add_source_cmd(self, interaction: discord.Interaction, source_name: str):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        success = await db.add_approved_source(source_name, str(interaction.user.id))
        if success:
            log_event("ADMIN", f"Added approved source '{source_name}' by {interaction.user}")
            await interaction.response.send_message(f"Source `{source_name}` added to approved sources.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Source `{source_name}` already exists or could not be added.", ephemeral=True)

    @app_commands.command(name="deletesource", description="Delete an approved problem source (Admin only)")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        source_name="Name of the source to delete",
        delete_problems="Also delete/unlink problems associated with this source (default: False)"
    )
    async def delete_source_cmd(self, interaction: discord.Interaction, source_name: str, delete_problems: bool = False):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        success, p_count = await db.remove_approved_source(source_name, delete_problems=delete_problems)
        if success:
            detail = f" and {p_count} associated problems deleted" if delete_problems else ""
            log_event("ADMIN", f"Deleted source '{source_name}' (delete_problems={delete_problems}, deleted={p_count}) by {interaction.user}")
            await interaction.response.send_message(f"Source `{source_name}` deleted{detail}.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Source `{source_name}` not found in approved sources.", ephemeral=True)

    @commands.command(name="deletesource", aliases=["removesource"])
    async def prefix_delete_source(self, ctx: commands.Context, source_name: str, delete_problems: str = "false"):
        if not self._is_admin(ctx.author):
            return await ctx.send("Admin only.")
        should_delete = delete_problems.lower() in ("true", "1", "yes")
        success, p_count = await db.remove_approved_source(source_name, delete_problems=should_delete)
        if success:
            detail = f" and {p_count} associated problems deleted" if should_delete else ""
            log_event("ADMIN", f"Deleted source '{source_name}' (delete_problems={should_delete}, deleted={p_count}) by {ctx.author}")
            await ctx.send(f"Source `{source_name}` deleted{detail}.")
        else:
            await ctx.send(f"Source `{source_name}` not found in approved sources.")

    @app_commands.command(name="sources", description="List all approved problem sources")
    async def list_sources_cmd(self, interaction: discord.Interaction):
        sources = await db.get_approved_sources()
        if not sources:
            return await interaction.response.send_message("No approved sources found.", ephemeral=True)
        embed = discord.Embed(title="Approved Problem Sources", description="\n".join([f"- {s}" for s in sources]), color=discord.Color.blue())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.command(name="sources")
    async def prefix_list_sources(self, ctx: commands.Context):
        """List all approved problem sources. Usage: !sources"""
        sources = await db.get_approved_sources()
        if not sources:
            return await ctx.send("No approved sources found.")
        embed = discord.Embed(title="Approved Problem Sources", description="\n".join([f"- {s}" for s in sources]), color=discord.Color.blue())
        await ctx.send(embed=embed)

    @app_commands.command(name="adminhelp", description="Show admin and curator commands (Admin only)")
    @app_commands.default_permissions(administrator=True)
    async def adminhelp_cmd(self, interaction: discord.Interaction):
        if not self._is_admin(interaction.user):
            return await interaction.response.send_message("Admin only.", ephemeral=True)
        embed = discord.Embed(
            title="Admin and Curator Command Reference",
            description="Restricted commands for server administrators and curators:",
            color=discord.Color.dark_red(),
        )
        embed.add_field(
            name="Moderation and Reports",
            value=(
                "`/reports` — List open problem reports\n"
                "`/resolvereport <id> <action>` — Resolve a report (`dismiss`, `delete_problem`)\n"
                "`/tickets` — List open duel dispute tickets\n"
                "`/resolveticket <id> <resolution>` — Resolve a duel dispute (`winner`, `opponent`, `draw`)\n"
                "`/deleteproblem <id>` — Permanently delete a problem"
            ),
            inline=False,
        )
        embed.add_field(
            name="Verification and Curation",
            value=(
                "`/verify <id>` `!verify <id>` — Approve pending problem submission\n"
                "`/unverify <id> <reason>` `!unverify <id> <reason>` — Decline pending submission\n"
                "`/unverified [page]` `!unverified [page]` (`!pending`) — List 10 oldest unverified problems\n"
                "`/daily_problem_curate [file]` — Create & publish a NEW daily problem (auto day = prev + 1; form or single-problem JSON, pings @daily)\n"
                "`/weekly_problem_curate <id>` — Set This Week's Problem\n"
                "`/monthly_problem_curate <id>` — Set This Month's Problem\n"
                "`/addsource <name>` `/deletesource <name>` `/sources` (`!sources`)"
            ),
            inline=False,
        )
        embed.add_field(
            name="Database and Season Maintenance",
            value=(
                "`/import_bulk <json_file>` — Bulk import problems from JSON\n"
                "`/export_problems` — Export problems to local JSON and SQL files\n"
                "`/vacuum` — Optimize local SQLite database\n"
                "`/db_backup_status` — Inspect local DB and diagram storage\n"
                "`/season_reset <name>` — Reset Elo leaderboard for a new season"
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(AdminCog(bot))
