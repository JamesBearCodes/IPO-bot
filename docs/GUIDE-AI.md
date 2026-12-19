# NSEP Physics Bot: AI Assistant Guide

A single-file reference for AI agents and LLM assistants that write problems for, explain, or configure the NSEP Physics Olympiad Discord bot. Sections 3-9 are the authoritative JSON format for feeding problems in.

**If you are an AI:** read sections 3, 4, 7 and 8 before generating any JSON. Always double every LaTeX backslash. Never invent fields. Validate against the checklist in section 10 before uploading.

---

## 1. The bot in one paragraph

An async Discord bot (`discord.py` 2.4+) for NSEP physics preparation, backed by SQLite (`aiosqlite`, WAL mode) and organized in four cogs: `problems` (browsing, answering, submission and verification, curation), `duel` (1v1 Elo matches in arena channels), `admin` (reports, tickets, sources, import/export, maintenance) and `profile` (Elo, leaderboard). Problems are typed `subjective`, `mcq` or `numerical`, carry a D1-D10 difficulty, one or more sources, up to 3 hints and optional images. Answers are graded automatically (unit-aware, 2% tolerance by default, optional symbolic check with SymPy). LaTeX is rendered to PNG with Matplotlib, so problem text should be standard LaTeX.

## 2. How problems enter the bot

| Route | Who can run it | Input | Notes |
|---|---|---|---|
| `/import_bulk <file>` | Admin | JSON array of objects | Bulk; IDs kept when free |
| `/daily_problem_curate file:<file>` | Problem curator | One JSON object | Must be brand-new; publishes to #daily |
| `problems.json` at first boot | Host operator | JSON array | Imported only when the problems table is empty |
| `/addproblem`, `/addmcq`, `/addimageproblem` | Anyone | Discord modal | Enters the verification queue |
| `!addproblem <fields>` | Anyone | Pipe-separated text | Enters the verification queue |

The modal and text routes collect the same data as the JSON fields below, but only the three JSON routes take a file. This guide specifies that JSON.

## 3. Canonical problem object

```json
{
  "statement": "Required. Problem text, LaTeX allowed. Alias: latex_text.",
  "subject": "Required-ish. Canonical topic (defaults to mechanics on import).",
  "difficulty": 5,
  "problem_type": "subjective | mcq | numerical",
  "final_answer": "Canonical answer string. Alias: answer_latex.",
  "official_solution": "Optional. Full derivation shown by the View Solution button.",
  "options": {"A": "...", "B": "...", "C": "...", "D": "..."},
  "correct_option": "A, B, C",
  "numeric_answer": 9.81,
  "numeric_tolerance": 0.02,
  "numeric_unit": "m/s^2",
  "hints": ["Hint 1", "Hint 2", "Hint 3"],
  "optical_image_enabled": false,
  "image_url": null,
  "solution_image_url": null,
  "source": "Irodov",
  "source_problem": "1.19",
  "sources": [{"source": "Irodov", "source_problem": "1.19"}],
  "id": 12,
  "created_by": "curator_discord_id",
  "created_at": "2026-01-01 09:00:00"
}
```

A file is a JSON array of these objects: `[ {...}, {...} ]`. A single object also imports fine (`/daily_problem_curate` takes exactly one).

## 4. Field reference

| Field | Type | Required | Constraints and behavior |
|---|---|---|---|
| `id` | int >= 1 | Optional | Used only if that ID is free; otherwise the next ID is assigned. Never rely on it for new problems. |
| `statement` (or `latex_text`) | string | **Yes** | The problem text. Duplicate statements are rejected by daily curation. |
| `subject` | string | Recommended | One canonical topic (section 5). Unknown values are stored as-is and break topic filters. |
| `difficulty` | int 1-10 | **Yes** | Clamped to 1..10 on import; D1 = introductory, D10 = IPhO-level. |
| `problem_type` | string | Yes | `subjective` (default), `mcq` or `numerical`. Anything else becomes `subjective`. |
| `final_answer` (or `answer_latex`) | string | Yes for graded problems | Leave blank for proof/derivation problems. |
| `official_solution` | string | Optional | Shown on request; viewing it locks further submissions by that user. |
| `options` | object or array | MCQ only | Exactly 4 entries, keys A-D (dict) or 4 strings (array). |
| `correct_option` | string | MCQ only | Letters A-D, single or multiple (`A`, `ABC`, `A, B, C`). |
| `numeric_answer` | float | Numerical | The expected value. |
| `numeric_tolerance` | float >= 0 | Numerical | Absolute tolerance. Default grading tolerance is 2% when absent. |
| `numeric_unit` | string | Numerical | Unit for display, e.g. `m/s`, `J`, `Pa`. |
| `hints` | list of str | Optional | Max 3; extras are dropped. |
| `optical_image_enabled` | bool | Optional | True when the problem relies on a diagram. |
| `image_url` | string or null | Optional | http(s) link, or a path inside `assets/diagrams/` (imports sanitize this). |
| `solution_image_url` | string or null | Optional | Same rule as `image_url`. |
| `source` / `source_problem` | string | Optional | Primary source label and its problem number. |
| `sources` | list of objects | Optional | Full multi-source list; the first entry becomes the primary. |
| `created_by`, `created_at`, `use_count`, `solve_count` | mixed | Optional | Bookkeeping; counters reset on import. |

## 5. Topics

Canonical name, then accepted aliases (same values everywhere: commands, JSON, `subject` column):

| Canonical | Aliases |
|---|---|
| `mechanics` | m, mech, kinematics, rotational, nlm, wep |
| `thermodynamics` | th, thermo, ktg, heat |
| `electromagnetism` | em, electrodynamics, electrostatics, magnetism |
| `waves_optics` | wo, waves, optics |
| `modern_physics` | mp, modern, quantum, nuclear, atomic |
| `shm` | shm, oscillations |
| `fluids` | fl, fluid, hydrodynamics |
| `gravitation` | gr, gravity |
| `experimental_physics` | exp, experimental, errors |

## 6. Answer formats per type

### Subjective
- Plain LaTeX or numeric strings: `3.0 km/h`, `\frac{1}{2}mv^2`, `2\pi\sqrt{L/g}`.
- Unit-aware: `1.2 km` matches `1200 m`; a bare `120` matches `120 m` (implicit units rule).
- Fractions equivalent: `0.5`, `1/2` and `\frac{1}{2}` all match.
- Multi-part: label parts `(a) 5 s, (b) 62.5 m`. The submitted answer must have the same number of parts.
- Proof problems: blank answer; users use Mark Solved instead.

### MCQ
- Four options, correct letters from A-D, single or multiple: `A`, `AB`, `A, C`.
- Grading is a sorted-set comparison: a partial answer (`A, B` when the answer is `A, B, C`) is wrong.

### Numerical
- `numeric_answer` is compared with 2% relative tolerance unless `numeric_tolerance` is set.
- `9.81`, `9.81 m/s^2` and `981 cm/s` are all equivalent submissions for `numeric_answer: 9.81, numeric_unit: "m/s^2"`.

## 7. JSON escaping rules (the #1 cause of broken imports)

1. **Every LaTeX backslash must be doubled:** `\frac` becomes `\\frac` inside JSON strings.
2. `\\` (a LaTeX line break) becomes `\\\\`.
3. Quotes inside values: escape as `\"`, or prefer `\text{...}`.
4. Paragraph breaks: `\n`; LaTeX newline: `\\\\`.
5. Validate before upload: `python -m json.tool file.json`.

Wrong: `"statement": "\frac{G M}{r^2}"`
Right: `"statement": "\\frac{G M}{r^2}"`

## 8. Complete worked examples

### 8.1 Subjective, multi-part
```json
[
  {
    "statement": "A vehicle traveling at $v_0 = 25\\ \\text{m/s}$ decelerates at $a = -5.0\\ \\text{m/s}^2$ to a stop.\n(a) Total stopping time $t$.\n(b) Braking distance $d$.",
    "subject": "mechanics",
    "difficulty": 4,
    "problem_type": "subjective",
    "final_answer": "(a) 5 s, (b) 62.5 m",
    "official_solution": "(a) $t = \\frac{0 - v_0}{a} = 5\\ \\text{s}$.\n(b) $d = \\frac{v_0^2}{2|a|} = 62.5\\ \\text{m}$.",
    "hints": ["Use $v = u + at$ and $v^2 = u^2 + 2as$."],
    "sources": [{"source": "Irodov", "source_problem": "1.2"}]
  }
]
```

### 8.2 MCQ, multiple correct
```json
[
  {
    "statement": "Which statements about conservative electrostatic fields are CORRECT? Select all that apply.",
    "subject": "electromagnetism",
    "difficulty": 6,
    "problem_type": "mcq",
    "options": {
      "A": "The line integral of E around any closed loop is zero.",
      "B": "Work done moving a test charge is path-independent.",
      "C": "Field lines never form closed loops in electrostatic equilibrium.",
      "D": "The potential must be zero wherever the field is zero."
    },
    "correct_option": "A, B, C",
    "final_answer": "A, B, C",
    "official_solution": "A, B, C follow from curl E = 0; D is false inside a charged shell.",
    "source": "INPhO",
    "source_problem": "2021-Q3"
  }
]
```

### 8.3 Numerical with unit and tolerance
```json
[
  {
    "statement": "Mercury ($\\rho = \\SI{13600}{\\kilogram/\\meter^3}$) fills a cylinder of height $h = \\SI{0.76}{\\meter}$. Find the gauge pressure at the bottom ($g = 9.81\\ \\text{m/s}^2$).",
    "subject": "fluids",
    "difficulty": 3,
    "problem_type": "numerical",
    "numeric_answer": 101396.16,
    "numeric_tolerance": 0.02,
    "numeric_unit": "Pa",
    "final_answer": "101.4 kPa",
    "source": "HC Verma",
    "source_problem": "Vol 1, Ch 13, Q8"
  }
]
```

### 8.4 Proof problem
```json
[
  {
    "statement": "Prove that a central force is conservative.",
    "subject": "mechanics",
    "difficulty": 5,
    "problem_type": "subjective",
    "final_answer": "",
    "official_solution": "A central force $\\mathbf{F} = f(r)\\hat{r}$ has $\\nabla \\times \\mathbf{F} = 0$, so it derives from a potential."
  }
]
```

### 8.5 Single problem for /daily_problem_curate (no id, no array needed)
```json
{
  "statement": "A uniform rod of length $L$ oscillates about one end. Find its small-oscillation period.",
  "subject": "shm",
  "difficulty": 4,
  "problem_type": "subjective",
  "final_answer": "2\\pi\\sqrt{2L/3g}",
  "official_solution": "Physical pendulum: $T = 2\\pi\\sqrt{I/mgd}$, $I = mL^2/3$, $d = L/2$.",
  "hints": ["Use the physical pendulum formula."],
  "source": "NSEP",
  "source_problem": "2023-P2"
}
```

## 9. The other input formats

### /addmcq (modal)
Statement, options separated by `|`, correct option(s), metadata `topic | difficulty`, optional sources.

### !addproblem (text)
```
!addproblem <statement> | <answer or blank> | <solution> | <topic> | <D1-D10> [| <sources>] [| <hints>]
```
Sources separated by `;`, hints by `;;`. Example:
```
!addproblem A ball falls from height h. | sqrt(2gh) | Energy: mgh = mv^2/2. | mech | D2 | Irodov #1.1; Krotov #1.2 | Use energy conservation
```

### Multi-source strings anywhere
`Irodov #1.19; Krotov #2.4` or `Irodov | 1.19; Krotov | 2.4` both parse to two source entries.

## 10. Pre-upload checklist

- [ ] `python -m json.tool file.json` passes
- [ ] Top level is a list (bulk) or exactly one object (daily)
- [ ] Every LaTeX backslash doubled
- [ ] `statement`, `difficulty` present in every object
- [ ] `subject` is a canonical topic
- [ ] MCQ: exactly 4 options + valid `correct_option`
- [ ] Numerical: `numeric_answer` set; `numeric_tolerance` non-negative
- [ ] Multi-part answers list every part in order
- [ ] Source is approved (`/sources`) and the `(source, source_problem)` pair is not already in the bank
- [ ] Hints <= 3 and do not reveal the final answer
- [ ] `/daily_problem_curate` JSON has no `id` field

## 11. Common errors and fixes

| Error | Cause | Fix |
|---|---|---|
| `Error parsing JSON` | Invalid escapes or trailing commas | Double backslashes, validate with `json.tool` |
| `This problem already exists as Problem #N` | Duplicate statement in daily curation | Use a distinct statement or use it as a normal problem |
| `A problem from X #N already exists` | Duplicate source pair | Change the source number or edit the existing problem |
| `MCQ problems require four options` | Wrong options count | Provide exactly 4 |
| `Numerical problems require an answer and non-negative tolerance` | Missing numeric fields | Add `numeric_answer` (and tolerance >= 0) |
| `Custom Problem ID #N is already pending review` | ID collision with a pending submission | Drop `id` or pick another |
| Unknown topic errors | Alias not in the topic map | Use a canonical topic from section 5 |
