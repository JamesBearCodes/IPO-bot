# NSEP Physics Bot: Curator Guide

For members with the `@problem curators` (or fixers/admin) role who schedule the daily, weekly and monthly problems and keep the bank healthy.

Who qualifies: Discord **Administrator**, an `ADMIN_ROLE_IDS` role, `@problem fixers`/`@problem curator` (matched by name), or the equivalent IDs from `.env`.

---

## 1. Daily problems

Two ways to publish a new daily problem. The day number is always assigned automatically as last day + 1.

### A. Interactive form (in Discord)

```
/daily_problem_curate
```

1. A modal opens: statement, answer (optional for proofs), official solution, hints (separated by `|`, up to 3).
2. The finalize card appears: pick **Topic** and **Difficulty (D1-D10)** from the dropdowns, optionally set sources/ID, then press **Publish Daily Problem**.
3. The bot creates the problem, pings `@daily` in `#daily`, posts the rendered problem and opens a "Daily Problem #N Discussion" thread.

### B. From a JSON file

```
/daily_problem_curate file:problem.json
```

Upload exactly **one** problem object (no `id` field: it must be brand new). Fields accepted: `statement`/`latex_text`, `subject`/`topic`, `category` (`theory` or `experimental`), `difficulty`, `problem_type` (`subjective`, `numerical`, `mcq`, or `multipart`), `is_multipart`, `parts` (ordered subpart objects for multi-part problems), optional `final_answer`, `official_solution`, `hints`, `options`, `correct_option`, `numeric_*`, `image_url`, `solution_image_url`, `sources`/`source`/`source_problem`.

```json
{
  "statement": "A uniform rod of length L rotates about one end. Find its period for small oscillations.",
  "subject": "shm",
  "category": "theory",
  "difficulty": 4,
  "problem_type": "subjective",
  "final_answer": "2\\pi\\sqrt{2L/3g}",
  "official_solution": "T = 2\\pi\\sqrt{I/mgd} with I = mL^2/3 and d = L/2.",
  "hints": ["Use the physical pendulum formula."],
  "source": "NSEP",
  "source_problem": "2023-P2"
}
```

Duplicate statements and duplicate sources are rejected: daily curation only accepts brand-new problems.

### Recap

| Task | Command |
|---|---|
| Publish today's new daily problem | `/daily_problem_curate` (form or JSON) |
| Open an existing day | `!daily`, `!daily <day>` |
| See the latest daily | `!daily` |

---

## 2. Weekly and monthly problems

```
/weekly_problem_curate <problem_id>     Sundays only (admins can override)
/monthly_problem_curate <problem_id>    1st day of the month only
```

Both accept an existing problem ID and optionally a JSON file. The week number defaults to the current ISO week, the month to `YYYYMM`. Re-curating the same week/month overwrites the entry.

Open them with `!weekly [week]` / `!monthly [YYYYMM]`.

---

## 3. Editing and fixing problems

```
!edit <id> statement|answer|solution|difficulty|topic|sources <new value>
```

- Curators/fixers can edit any problem; regular members can edit only their own.
- Sources use the multi-source syntax: `Irodov #1.19; Krotov #2.4`.
- Editing an answer re-validates it against the problem type (MCQ letters, numerical value extraction).

Image management:

```
/addimage <problem_id> <image>         attach or replace a diagram
/deleteimage <problem_id>              remove the diagram
/addsolutionimage <problem_id> <image> attach a solution image
```

Files are stored locally in `assets/diagrams/` (≤10 MB, PNG/JPG/WebP/GIF).

---

## 4. Sources

```
/addsource Irodov
/deletesource "Mock 2025"              keep the problems, just unlink
/deletesource "Mock 2025" true         also delete/unlink its problems
/sources
```

Multi-source problems survive deletion of one source: they simply lose that entry, and only problems left with no source are deleted.

---

## 5. Importing and exporting in bulk

```
/import_bulk <problems.json>          bulk import (admin only)
/export_problems                     write problems.json + problems.sql (admin only)
```

Bulk import format: a JSON array of problem objects; see the field table in `NSEP_Bulk_Import_Guide.pdf` and `test_problems_10.json` in the repo for working examples. Important: every LaTeX backslash must be doubled in JSON (`\\frac`, not `\frac`). Validate before uploading:

```powershell
python -m json.tool problems.json
```

Imported problems keep their file `id` when the ID is free, otherwise get the next number. `use_count` and `solve_count` reset on import.

---

## 6. Quality checklist before publishing

- [ ] Statement renders cleanly (check the preview in `#verifiers` or `#daily` — nested tables and LaTeX are rendered to PNG)
- [ ] `category` set accurately (`theory` for `!search`, `experimental` for `!experiment`)
- [ ] Difficulty honest on D1-D10 (D1 NSEP easy / F=ma Q1-8 → D10 killer IPhO / APhO / TST)
- [ ] Answer is in a form the grader accepts (leave blank for proof/derivation problems so submit buttons hide automatically)
- [ ] Multi-part problems use `problem_type: "multipart"` with an ordered `parts` array (or label parts `(a) 5 s, (b) 62.5 m`)
- [ ] Source is approved and the problem number is correct (no duplicates)
- [ ] Hints don't reveal the final answer
- [ ] Solution actually derives the answer (when both written solution and `solution_image_url` exist, **View Solution** sends both)
- [ ] No leftover broken tabular/layout macros or unmatched `$` delimiters

Current bank snapshot: **2,851 problems** across **23 olympiad sources** (`2,691` theory, `160` experimental; `109` multi-part problems with `586` subparts).
