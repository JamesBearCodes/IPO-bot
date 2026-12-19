---
name: project-overview
description: High-level overview of NSEP Discord bot architecture and components
metadata:
  type: project
---

NSEP Physics Olympiad Discord Bot is a Discord study bot for physics problem solving with duels, profiles, and admin features.

**Core Components:**
- `bot.py` - Main entry point, cog loading, command sync
- `database.py` - Async SQLite with aiosqlite, PRAGMAs for performance
- `utils.py` - Answer validation with numeric extraction, Elo calculations, normalization
- `latex_renderer.py` - Matplotlib-based LaTeX to image conversion
- `config.py` - Environment config, paths, constants

**Cogs:**
- `cogs/problems.py` - Problem browsing, answering, adding via modals, hints, solutions
- `cogs/profile.py` - User profiles, Elo ratings, leaderboards
- `cogs/admin.py` - Admin reports, sources, bulk import, season reset
- `cogs/duel.py` - Duel/challenge system with arena channels, voice mute, Elo updates

**Critical Constraints:**
- TEXit bot compatibility requires `~, ` prefix for LaTeX, not `$`/`$$`
- Ephemeral messages cannot render LaTeX, must use `ephemeral=False` for hints/solutions
- No focus system commands allowed
- Modal-based input for problem addition to avoid CommandSignatureMismatch

**Database Schema:** users, problems, duels, duel_attempts, duel_tickets, problem_options, problem_hints, problem_attempts, problem_hint_views, problem_solution_views, problem_reports, approved_sources, problem_ratings

**Why:** Understanding full architecture for building new features
**How to apply:** Reference when designing new cogs or modifying existing ones, ensure TEXit compatibility maintained
