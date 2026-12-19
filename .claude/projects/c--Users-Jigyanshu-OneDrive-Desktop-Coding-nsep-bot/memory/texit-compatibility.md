---
name: texit-compatibility
description: TEXit bot MathJax compatibility rules for LaTeX rendering
metadata:
  type: project
---

**TEXIT BOT COMPATIBILITY RULES (CRITICAL)**

1. **Rendering Trigger**: MUST use explicit prefix `~, ` (comma + tilde + space)
   - Correct: `~, {latex_text}`
   - Wrong: `$...$` or `$$...$$`
   - Example: `~, \frac{1}{2}mv^2`

2. **Visibility**: TEXit cannot read ephemeral messages
   - Hints, Solutions, and anything requiring rendering via UI buttons MUST use `ephemeral=False`
   - Always send to channel, not ephemeral

3. **Standalone Outputs**: For `/problem`, LaTeX render sent as independent `.send()` immediately alongside interaction response embed
   - Send image/file separately, not bundled in embed

**Why:** TEXit bot is external renderer that monitors Discord messages for `~, ` prefix
**How to apply:** Always check message sending code for LaTeX, ensure prefix and non-ephemeral
