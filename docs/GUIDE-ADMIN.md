# NSEP Physics Bot: Admin Guide

For server administrators and verifiers: deploying the bot, configuring channels and roles, and running the verification and moderation workflows.

---

## 1. Deploying the bot

### Discord application setup

1. Go to https://discord.com/developers/applications, create an Application, add a Bot.
2. Under **Bot → Privileged Gateway Intents** enable **Server Members** and **Message Content**.
3. Invite with scopes `bot` + `applications.commands` and permissions: View Channels, Send Messages (and in threads), Embed Links, Attach Files, Read Message History, Mention @everyone/@here/All Roles (or make `@verifiers` and `@daily` mentionable), Create Public Threads, and Manage Channels, Move Members, Mute Members for duels.

### Configure `.env`

```env
DISCORD_BOT_TOKEN=<your bot token>   # DISCORD_TOKEN also works
GUILD_ID=<your server id>
```

Optional explicit IDs (0 or blank = the bot finds them by name):

```env
VERIFIERS_CHANNEL_ID=0      # #verifiers
VERIFIERS_ROLE_ID=0        # @verifiers
BOT_PINGS_CHANNEL_ID=0     # #bot-pings
DAILY_CHANNEL_ID=0        # #daily
DAILY_ROLE_ID=0           # @daily
REPORTS_CHANNEL_ID=0       # #problem-reports
FIXERS_ROLE_ID=0          # @problem fixers
BOT_LOG_CHANNEL_ID=0       # #botlog_bot
MOD_CHANNEL_ID=0          # fallback admin channel
ADMIN_ROLE_IDS=           # comma-separated admin role IDs
LOG_COMMANDS=true
SYNC_COMMANDS_ON_STARTUP=true
ALLOW_BOT_COMMANDS=false  # only for automated testing
ALLOWED_BOT_IDS=
```

### Run it

```powershell
pip install -r requirements.txt
python bot.py
```

`requirements.txt` includes `sympy>=1.12` for symbolic grading. On startup, slash commands sync non-destructively to `GUILD_ID` and all connected guilds (without clearing global commands) whenever command signatures or connected guild IDs change; a hash is cached in `temp/.command_tree_hash`. Admins can also run **`!sync`** in Discord anytime to force-sync slash commands to the current server.

---

## 2. Server channels and roles

**Channels**

| Channel | Purpose |
|---|---|
| `#verifiers` | Incoming problem submissions awaiting review |
| `#bot-pings` | Verified/declined notifications back to proposers |
| `#daily` | Daily curated problems (header + problem + discussion thread) |
| `#problem-reports` | Reports on broken problems |
| `#botlog_bot` | Startup, command, audit, warning and error logs |
| `#admin` | Optional, duel dispute tickets |

**Roles**

| Role | Can do |
|---|---|
| `@verifiers` | `!verify`, `!unverify`, `!unverified` (cannot verify their own submission unless admin) |
| `@daily` | Pinged when a daily problem is published |
| `@problem fixers` | Pinged on reports; can `!edit` any problem |
| `@problem curators` | Curate daily / weekly / monthly problems |

If a role name matches, the role ID is unnecessary. Otherwise set the ID in `.env`.

---

## 3. The verification workflow

1. A member submits a problem (`!addproblem`, `/addproblem`, `/addmcq`, `/addimageproblem`). It is stored in `pending_problems` and posted to `#verifiers` with a rendered preview, source, topic, difficulty and a proposer ping.
2. A verifier reviews it and runs one of:

```
!verify <submission_id>            approve and publish into the bank
!unverify <submission_id> <why>    decline (the reason is DMed/pinged to the proposer)
!unverified [page]                 list the 10 oldest pending submissions
```

Slash equivalents: `/verify`, `/unverify`, `/unverified`.

Notes:
- Once approved, the proposer is pinged in `#bot-pings` with the new problem number.
- Duplicate sources are blocked at submission time, and problems with a source that already exists get rejected with the existing problem number.
- Pending submissions cap at 5 per member (verifiers and admins are exempt).

---

## 4. Admin and moderation commands

Run `/adminhelp` for the in-bot reference. Full list:

| Command | What it does |
|---|---|
| `/reports` | List open problem reports |
| `/resolvereport <id> <delete_problem\|dismiss>` | Resolve a report (deleting also removes the problem and its images) |
| `/tickets` | List open duel dispute tickets |
| `/resolveticket <id> <winner\|opponent\|draw>` | Resolve a dispute; applies the duel outcome and Elo |
| `/deleteproblem <id>` | Permanently delete a problem (all references are cleaned up; IDs are never reused) |
| `/addsource <name>` | Register an approved source |
| `/deletesource <name> [delete_problems]` | Remove a source; optionally unlink/delete its problems |
| `/sources` (`!sources`) | List approved sources |
| `/import_bulk <json>` | Bulk import problems from a JSON file |
| `/export_problems` | Write `problems.json` and `problems.sql` and send them to you |
| `/vacuum` | Optimize the SQLite file and re-sync the export files |
| `/db_backup_status` | Size, tables, problem count, diagrams, backup snapshots |
| `/season_reset <name>` | Soft Elo reset: `round((elo + 1000)/2)`, matches reset to 0 |
| `!sync` | Force-sync slash commands to the current server immediately |

Permission rules: a member qualifies as admin with Discord's **Administrator** permission or a role ID listed in `ADMIN_ROLE_IDS`. Duel dispute resolution also accepts the same two paths.

---

## 5. Storage, backups and logs

- SQLite database: `temp/nsep.db` (WAL mode). Diagram images: `assets/diagrams/`. Exports: `problems.json` and `problems.sql`, rewritten after every change.
- Every day one JSON snapshot is written to `backups/problems_<date>.json`; the last 14 days are kept. To restore, stop the bot, copy a snapshot over `problems.json`, delete `temp/nsep.db` and start the bot: it re-imports on first boot.
- All bot activity is logged to stdout and `#botlog_bot` (bot tokens are redacted automatically).

---

## 6. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Slash commands missing / `command not found` | Run **`!sync`** as an admin, then press **`Ctrl+R`** in Discord to refresh client cache. Also ensure the bot was invited with `applications.commands` scope |
| `403 Forbidden syncing to guild` | Missing `applications.commands` scope in the invite |
| Submissions can't be posted | Missing Embed Links / Attach Files / mention permission in `#verifiers`, or the `@verifiers` role isn't mentionable |
| Cannot ping @daily | Enable "Allow anyone to @mention this role" on the role, or grant the bot Mention All Roles |
| Duel channels not created | Bot needs Manage Channels (and Move/Mute Members for voice) |
| Hints or solutions don't render | TEXit can't read ephemeral messages; the bot already sends these non-ephemerally, so check TEXit is watching the channel |

---

## 7. Daily operations checklist

- Morning: check `#botlog_bot` for ERROR lines.
- After a deploy: run `/db_backup_status`, then `/vacuum` once traffic is low.
- After a season: `/season_reset <season name>`.
- Before editing or deleting problems: export first (`/export_problems`).
