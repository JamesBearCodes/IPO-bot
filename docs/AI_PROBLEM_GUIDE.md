# AI Guide — Creating Problem JSON for IPO Physics Bot

Use this guide whenever an AI assistant generates problem JSON files for **IPO Physics Bot** (`/daily_problem_curate` or `/import_bulk`).

---

## 1. Two Upload Modes

| Command | JSON Structure | `id` Field | Notes |
| --- | --- | --- | --- |
| `/daily_problem_curate file:<file.json>` | **Single JSON object** `{ ... }` (or a 1-item array `[ { ... } ]`) | **MUST be omitted** (or `null`) | Creates a brand-new problem and auto-assigns `Day = previous day + 1`. Rejects existing `id`s, duplicate statements, and duplicate `(source, source_problem)` pairs. |
| `/import_bulk file:<file.json>` | **JSON array** `[ { ... }, { ... } ]` | Optional (omit to auto-assign) | Bulk-imports multiple problems into the bank. |

> **Important:** Return **raw, valid UTF-8 JSON only** (no trailing commas, no comments, escape backslashes in LaTeX as `\\`).

---

## 2. Field Reference

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `statement` | `string` | **Yes** | Full problem statement (supports LaTeX with `$...$`). Alias accepted: `latex_text`. |
| `subject` | `string` | **Yes** | Canonical topic key or valid alias (see Section 3). Alias accepted: `topic`. |
| `difficulty` | `int` | **Yes** | Integer from `1` to `10` (representing `D1`–`D10`). |
| `problem_type` | `string` | No (default `"subjective"`) | One of: `"subjective"`, `"numerical"`, `"mcq"`. |
| `final_answer` | `string` | No (recommended) | Expected final answer. Leave `""` for proof/derivation problems. Alias accepted: `answer_latex`. |
| `official_solution` | `string` | **Yes** (strongly recommended) | Complete step-by-step derivation/solution. |
| `hints` | `string[]` | No | Up to **3** concise progressive hints (shown behind spoilers). |
| `sources` | `object[]` | No | Array of `{ "source": "...", "source_problem": "..." }`. Defaults to `[{ "source": "Original", "source_problem": null }]`. |
| `source` | `string` | No | Single-source shorthand (used only if `sources` is omitted). |
| `source_problem` | `string \| null` | No | Problem number for single-source shorthand. |
| `options` | `object` or `string[]` | **Required for `mcq`** | Exactly 4 non-empty options: `{"A": "...", "B": "...", "C": "...", "D": "..."}`. Omit or use `{}` for non-MCQ. |
| `correct_option` | `string` | **Required for `mcq`** | Letter(s) from `A`, `B`, `C`, `D` (e.g. `"B"` or `"A, C"` for multi-correct). |
| `numeric_answer` | `number` | **Required for `numerical`** | Numeric value (float/int) used for strict auto-grading. |
| `numeric_tolerance` | `number` | **Required for `numerical`** | Non-negative allowed absolute error (e.g. `0.05`). |
| `numeric_unit` | `string \| null` | No | Expected unit string (e.g. `"m/s"`, `"J"`, `"km/h"`). |
| `image_url` | `string \| null` | No | Optional local path under `assets/diagrams/` or `https://` URL. |
| `solution_image_url` | `string \| null` | No | Optional local path under `assets/diagrams/` or `https://` URL. |
| `optical_image_enabled` | `bool` | No | Set `true` only if an image is attached. |

---

## 3. Valid Topics (`subject`)

Use the canonical key (preferred) or any accepted alias:

| Canonical Key | Accepted Aliases |
| --- | --- |
| `mechanics` | `m`, `mech`, `kinematics`, `rotational`, `nlm`, `wep` |
| `thermodynamics` | `th`, `thermo`, `ktg`, `heat` |
| `electromagnetism` | `em`, `electrodynamics`, `electrostatics`, `magnetism` |
| `waves_optics` | `wo`, `waves`, `optics`, `wave` |
| `modern_physics` | `mp`, `modern`, `quantum`, `nuclear`, `atomic` |
| `shm` | `oscillations`, `oscillation` |
| `fluids` | `fl`, `fluid`, `hydrodynamics` |
| `gravitation` | `gr`, `gravity` |
| `experimental_physics` | `exp`, `experimental`, `errors` |

---

## 4. Difficulty Scale (`difficulty`)

- `1`–`2` (`D1`–`D2`): Warmup / foundational
- `3`–`4` (`D3`–`D4`): NSEP standard
- `5`–`6` (`D5`–`D6`): Tough NSEP / early INPhO
- `7`–`8` (`D7`–`D8`): INPhO / Olympiad shortlist
- `9`–`10` (`D9`–`D10`): IPhO / hard Olympiad

---

## 5. Copy-Paste JSON Examples

### A. Subjective (Formula / Algebraic Answer) — `/daily_problem_curate`

```json
{
  "statement": "A block of mass $m$ slides down a frictionless incline of height $h$. Find its speed at the bottom.",
  "subject": "mechanics",
  "difficulty": 2,
  "problem_type": "subjective",
  "final_answer": "\\sqrt{2gh}",
  "official_solution": "By conservation of mechanical energy, $mgh = \\frac{1}{2}mv^2$. Solving for $v$ gives $v = \\sqrt{2gh}$.",
  "hints": [
    "No non-conservative forces do work.",
    "Equate initial gravitational potential energy to final kinetic energy."
  ],
  "sources": [
    { "source": "Original", "source_problem": null }
  ]
}
```

### B. Proof / Derivation (No Final Answer)

```json
{
  "statement": "Prove that for a particle moving under any central force $\\mathbf{F} = f(r)\\hat{\\mathbf{r}}$, the areal velocity is constant.",
  "subject": "gravitation",
  "difficulty": 4,
  "problem_type": "subjective",
  "final_answer": "",
  "official_solution": "The torque about the force center is $\\boldsymbol{\\tau} = \\mathbf{r} \\times \\mathbf{F} = \\mathbf{0}$, so angular momentum $\\mathbf{L} = m\\mathbf{r} \\times \\mathbf{v}$ is constant. Since areal velocity is $\\frac{dA}{dt} = \\frac{1}{2}|\\mathbf{r} \\times \\mathbf{v}| = \\frac{|\\mathbf{L}|}{2m}$, it is constant.",
  "hints": [
    "Compute the torque about the origin."
  ],
  "sources": [
    { "source": "Original", "source_problem": null }
  ]
}
```

### C. Numerical (Strict Auto-Graded with Tolerance & Unit)

```json
{
  "statement": "A motorboat going downstream passes a raft at point $A$. After $\\tau = 60\\ \\mathrm{min}$ it turns back and passes the raft again at a distance $l = 6.0\\ \\mathrm{km}$ from $A$. Find the flow velocity in $\\mathrm{km/h}$ assuming constant engine duty.",
  "subject": "mechanics",
  "difficulty": 3,
  "problem_type": "numerical",
  "final_answer": "3.0 km/h",
  "numeric_answer": 3.0,
  "numeric_tolerance": 0.1,
  "numeric_unit": "km/h",
  "official_solution": "In the river frame the raft is at rest, so the return trip also takes $\\tau$. Total time is $2\\tau = 2.0\\ \\mathrm{h}$. In the ground frame, $v_0 = \\frac{l}{2\\tau} = \\frac{6.0}{2.0} = 3.0\\ \\mathrm{km/h}$.",
  "hints": [
    "Switch to the reference frame moving with the water."
  ],
  "sources": [
    { "source": "Irodov", "source_problem": "1.1" }
  ]
}
```

### D. MCQ (Single or Multi-Correct)

```json
{
  "statement": "Which of the following quantities remain constant in uniform circular motion?",
  "subject": "mechanics",
  "difficulty": 2,
  "problem_type": "mcq",
  "options": {
    "A": "Speed",
    "B": "Velocity vector",
    "C": "Kinetic energy",
    "D": "Acceleration vector"
  },
  "correct_option": "A, C",
  "final_answer": "A, C",
  "official_solution": "Magnitude of velocity (speed) and kinetic energy $\\frac{1}{2}mv^2$ are constant, while the directions of both $\\mathbf{v}$ and $\\mathbf{a}$ continuously change.",
  "hints": [
    "Distinguish scalar magnitudes from vector directions."
  ],
  "sources": [
    { "source": "Original", "source_problem": null }
  ]
}
```

### E. Bulk Import Array (Multiple Sources Example) — `/import_bulk`

```json
[
  {
    "statement": "Find the equivalent resistance between opposite corners of a cube made of 12 identical resistors of resistance $R$.",
    "subject": "electromagnetism",
    "difficulty": 4,
    "problem_type": "subjective",
    "final_answer": "\\frac{5}{6}R",
    "official_solution": "By symmetry, the three nodes adjacent to the entry corner are equipotential, and the three adjacent to the exit corner are equipotential. The circuit reduces to $R/3 + R/6 + R/3 = \\frac{5}{6}R$.",
    "hints": [
      "Identify equipotential vertices using 3-fold symmetry."
    ],
    "sources": [
      { "source": "Irodov", "source_problem": "3.150" },
      { "source": "Pathfinder", "source_problem": "EM-12" }
    ]
  }
]
```

---

## 6. LaTeX Formatting Rules

- Escape every backslash in JSON strings: write `\\frac{1}{2}`, `\\sqrt{2gh}`, `\\alpha`.
- Wrap inline math in single dollar signs: `$...$`.
- Avoid raw document wrappers (`\\documentclass`, `\\begin{document}`).
- The renderer is pure-Python Matplotlib; it automatically simplifies `\\begin{cases}`, `\\begin{pmatrix}`, `\\begin{bmatrix}`, `\\begin{vmatrix}`, `\\begin{matrix}`, and `\\begin{tabular}` into readable multi-line text.
- Avoid double superscripts like `P_e'^2`; write `(P_e')^2` instead.
- Do **not** include emojis.

---

## 7. Quick Text Alternative (`!addproblem`)

For fast single submissions directly in Discord chat (goes to `#verifiers`):

```text
!addproblem <statement> | <answer or blank> | <solution> | <topic> | <D1-D10> [| <sources>] [| <hints>]
```

Example:

```text
!addproblem A ball falls from height h. Find speed. | sqrt(2gh) | By energy conservation mgh=mv^2/2. | mech | D2 | Irodov #1.1; Krotov #1.2 | Use energy conservation
```
