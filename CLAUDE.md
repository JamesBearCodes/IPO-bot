# NSEP Physics Olympiad Discord Bot - Project Guidelines

## Core Architecture
- **Framework:** `discord.py` (v2.4+) utilizing App Commands (`discord.app_commands`) and Modals/Views (`discord.ui`).
- **Database:** SQLite running asynchronously via `aiosqlite`.
- **Cog Structure:** `cogs/problems.py`, `cogs/profile.py`, `cogs/admin.py`, `cogs/duel.py`. All functional changes must strictly preserve this modular cog architecture.

## TEXit Bot Compatibility (CRITICAL)
- **Rendering Trigger:** Do NOT use standard `$` or `$$` for MathJax/LaTeX wrapping. You MUST send math/latex blocks using the explicit trigger prefix: `~, ` (e.g., `~, {latex_text}`).
- **Visibility:** TEXit cannot read ephemeral messages. When sending Hints, Solutions, or anything needing rendering via discord UI Buttons, you must always use `ephemeral=False`.
- **Standalone Outputs:** For `/problem`, the LaTeX render is sent as an independent `.send()` to the channel immediately alongside (but separate from) the interaction response embed. 

## Answer Validation Rules
- `is_correct_problem_answer()` in `utils.py` uses Regex (`r"^-?\d*\.?\d+(?:[eE][-+]?\d+)?"`) to extract numbers.
- If a user inputs a numeric value without units (e.g., `120`), the bot MUST correctly match it against official DB answers that happen to contain units (e.g. `120 m`).

## Exclusions & Constraints
- **Focus System:** Do NOT implement or add `/focus`, `/focus_done`, or `/focus_status` voice-channel/study tracking commands. These are strictly excluded.
- **Slash Commands sync:** Command signatures should take zero arguments where interactive string collection is needed (like `/addproblem`) to prevent `CommandSignatureMismatch` errors; instead, collect the arguments safely via Discord `Modal` text inputs.
