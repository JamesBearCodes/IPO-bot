# NSEP Physics Olympiad Discord Bot

## Project Overview
Discord bot for NSEP (National Standard Examination in Physics) preparation with problem solving, duels, profiles, and admin features.

## Architecture
- **Framework**: discord.py v2.4+ with App Commands and Modals/Views
- **Database**: SQLite via `aiosqlite` with optimized PRAGMAs (WAL mode, bounded cache)
- **Cogs**: 
  - `cogs/problems.py` - Problem viewing, answering, adding
  - `cogs/profile.py` - User profiles, Elo ratings, leaderboards
  - `cogs/admin.py` - Admin commands for reports, sources, bulk import
  - `cogs/duel.py` - Duel/challenge system with voice arena channels

## Critical TEXit Bot Compatibility
- Math rendering trigger: MUST use `~, ` prefix (e.g., `~, {latex_text}`) - NOT `$` or `$$`
- Ephemeral messages: TEXit cannot read them, so Hints/Solutions must use `ephemeral=False`
- For `/problem`, LaTeX render sent as independent `.send()` alongside interaction response

## Key Constraints
- **DO NOT implement**: `/focus`, `/focus_done`, `/focus_status` commands (strictly excluded)
- **Answer validation**: `is_correct_problem_answer()` in utils.py uses regex to extract numbers, matches numeric values even with units (e.g., `120` matches `120 m`)
- **Command signatures**: Zero arguments where Modal input needed to avoid `CommandSignatureMismatch`

## Database Schema
Core tables: users, problems, duels, duel_attempts, duel_tickets, problem_options, problem_hints, problem_attempts, problem_hint_views, problem_solution_views, problem_reports, approved_sources

## File Structure
- `bot.py` - Main bot setup, cog loading, sync
- `database.py` - Async SQLite helpers with connection pooling
- `utils.py` - Answer validation, normalization, Elo calculations
- `latex_renderer.py` - LaTeX to image conversion with Matplotlib
- `config.py` - Environment config, constants, paths
- `problems.json` / `problems.sql` - Problem data
- `deploy/` - Deployment-ready files
