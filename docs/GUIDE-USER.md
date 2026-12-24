# NSEP Physics Bot: Player Guide

Everything you need to solve problems, track progress, and duel other players.

---

## Quick start

Type these in any channel where the bot can read messages:

```
!daily          open today's curated problem
!search         a random unsolved theory problem
!experiment     a random unsolved experimental problem
!problem 12     open Problem #12
!mark 12 todo   save it to your To-Do list
!help           the full command list
```

Every command works with `!` and most also exist as `/` slash commands with the same name (autocomplete included). `!help <command>` explains one command in detail, e.g. `!help search`.

The bank currently holds **2,851 problems** across **23 olympiad sources** (including NSEP, F=ma, Fyziklani, IPhO, NBPhO, USAPhO, APhO, CPhO, INPhO, BPhO, PanPhO, EuPhO, WoPhO, IZhO, and more): **2,691 theory** and **160 experimental** problems (`1,750` subjective, `992` MCQ, `109` multi-part with `586` subparts).

---

## Finding problems

| Command | What it does |
|---|---|
| `!problem <id>` | Open an exact problem by its number |
| `!search [d1] [d2] [topic]` | Random **unsolved theory** problem in a difficulty range (D1-D10) and optional topic |
| `!experiment [d1] [d2] [topic]` | Random **unsolved experimental** problem (`experimental` / `exp` aliases) |
| `!cproblem [d1 d2] [rating] [topic]` | Random **theory** problem filtered by the community's median rating (1-10) |
| `!problems [topic] [page]` | Browse the bank, 10 per page (`/problems` adds type, difficulty, source and keyword filters) |
| `!source <name> [num]` | Find problems from a source, e.g. `!source Irodov 1.19` |
| `!sources` | List all approved source names |
| `!daily` / `!weekly` / `!monthly` | The curated problem of the day / week / month (older ones: `!daily 42`) |
| `!mock [ipho\|inpho\|nsep]` or `!mock [count] [d1] [d2] [topic]` | A practice set of 1-8 problems, easiest to hardest |

**Topics** (used by `!search`, `!mock`, `!problems`, ...):

| Topic | Aliases |
|---|---|
| Mechanics | `m`, `mech`, `kinematics`, `rotational`, `nlm`, `wep` |
| Thermodynamics | `th`, `thermo`, `ktg`, `heat` |
| Electromagnetism | `em`, `electrostatics`, `magnetism`, `electrodynamics` |
| Waves & Optics | `wo`, `waves`, `optics` |
| Modern Physics | `mp`, `modern`, `quantum`, `nuclear`, `atomic` |
| SHM & Oscillations | `shm`, `oscillations` |
| Fluids | `fl`, `fluid`, `hydrodynamics` |
| Gravitation | `gr`, `gravity` |
| Experimental Physics | `exp`, `experimental`, `errors` |

Example: `!search 3 7 em` gives a random D3-D7 electromagnetism problem you haven't solved.

---

## The problem screen

Every problem arrives as an embed with buttons underneath:

| Button | What it does |
|---|---|
| **Hint** | Reveals hints one at a time (up to 3). Hints are public and counted on your profile |
| **Submit Answer** | Opens a box to type your answer (automatically hidden on proof/derivation problems and disabled on proof subparts) |
| **View Solution** | The official solution — sends **both** the written solution card and attached diagram image when available. Locked until you solve the problem or view every available hint, and **once viewed you can no longer submit an answer for that problem** |
| **Stats** | Attempts, solve rate, hints revealed, community rating |
| **Report** | Flag a typo, wrong answer or formatting issue to the problem fixers |
| **Bookmark** | Save or unsave the problem |
| **Mark Solved** | Mark as solved yourself (unlocks rating, hides it from `!search` and `!experiment`) |
| **To-Do** | Add to your to-do queue |
| **Rate** | Rate 1-10 (only after solving) |
| **Next Unsolved** | Jump to another unsolved problem around the same difficulty |

### Multi-part problems

Interactive multi-part problems (`109` in the bank, `586` subparts) add a **part selector dropdown** plus **Previous / Next / Overview** buttons. You can inspect hints, submit answers, run self-checks, and unlock solutions **per subpart**. Proof subparts automatically disable the submit button.

### How answers are checked

- **MCQ**: letters `A-D` (or `A-E` on MCQ subparts), single or multiple, e.g. `A`, `ABC` or `A, C`.
- **Numerical**: any equivalent number, with or without units. `120` matches `120 m`; `1.2 km` matches `1200 m`; `0.5`, `1/2` and `\frac{1}{2}` are all equal.
- **Subjective**: the bot tries exact match, unit-aware comparison (`pint`) and symbolic equivalence (`sympy`). If nothing matches, you get a **self-check** prompt with the official answer spoilered and "I Got It Right / I Missed It" buttons; only you can press them.
- **Proof / derivation**: `Submit Answer` (or `Submit Part`) is hidden/disabled automatically; use **Mark Solved** when done and **View Solution** to check your work.
- **Multi-part**: submit subpart-by-subpart using the dropdown selector, or formatted as `(a) 5 s, (b) 62.5 m` for non-split text problems.
- **Image-only problems**: when a problem's statement is just an attached exam image, the bot skips generating a redundant dark text card so the original image is shown directly.

A correct answer is recorded immediately. Solved problems are skipped by `!search`, `!experiment`, and `!mock`.

---

## Tracking your progress

| Command | What it does |
|---|---|
| `!mark <id> <solved\|todo\|skipped\|clear>` | Set your personal status (`!solved <id>`, `!todo <id>` are shortcuts) |
| `!mylist [todo\|solved\|skipped] [page]` | Your lists |
| `!rate <id> <1-10>` | Rate a problem you solved |
| `!unrated` | Solved problems you haven't rated yet |
| `!bookmark <id>` | Toggle a bookmark (`!save <id>` works too) |
| `!bookmarks [page]` | Your bookmarks |
| `!myproblems` | Your 10 most recent attempts |
| `!problem_stats <id>` | Public stats for a problem |
| `!profile [@user]` | Elo, matches, solved, attempted, to-do, hints |
| `!elo [@user]` / `!lb` | Duel rating / top-10 leaderboard |

---

## Duels (1v1 arena)

Challenge anyone to a timed, auto-graded duel.

```
!duel @friend                 standard single problem
!duel @friend bo3            best of 3
!duel @friend bo3 d3 d7 mech best of 3, D3-D7 mechanics
```

| Step | Command |
|---|---|
| Challenge | `!duel @user [bo3\|bo5] [criteria]` |
| Respond | `!accept` / `!reject` |
| Submit answers | `!submit <answer>` or the **Submit Answer** button |
| Winner writes the solution | `!solution <steps>` within 5 minutes |
| Opponent reviews it | **Accept Solution** or **Object / Open Ticket** |
| End early | `!draw` (needs both), `!resign`, `!cancel` (pending challenge only) |
| Check status | `!duelstatus`, `!duelhistory` |

**Rules:**
- Each problem has attempt limits: **subjective 7**, **numerical 3**, **MCQ 1** wrong attempts; run out and you lose the duel.
- First correct answer wins the round.
- Elo: starts at 1000, K-factor 40 for your first 15 matches, then 20. Draws change no Elo. Unaccepted challenges expire after 2 minutes; active duels after 1 hour.
- Prefer matchmaking? `!queue [bo3\|bo5] [criteria]`, then `!leavequeue` to leave, `!queuestatus` to see who's waiting.
- Winning solution disputes go to moderators via the ticket button, and they decide the outcome.

---

## Contributing problems

You can submit problems for the verifiers to review. Two ways:

```
!addproblem <statement> | <answer> | <solution> | <topic> | <D1-D10> [| <sources>] [| <hints>]
/addproblem        opens a form instead
/addmcq            adds a multiple-choice problem
/addimageproblem   adds an image-based problem
```

Example:

```
!addproblem A ball falls from height h. Find its speed on landing. | sqrt(2gh) | Energy conservation: mgh = mv^2/2. | mech | D2 | Irodov #1.1 | Use energy conservation
```

- Multiple sources: separate with `;`, e.g. `Irodov #1.19; Krotov #2.4`
- Multiple hints: separate with `;;` (up to 3)
- Leave the answer blank for proof / derivation problems
- You can have at most **5 submissions pending review** at a time; you'll be pinged when yours is verified or declined.

To fix your own problems:

```
!edit <id> <statement|answer|solution|difficulty|topic|sources> <new value>
```

(Problems you didn't propose need the Problem Fixers role.)

---

## Tips

- `!help topics` lists every topic alias, `!help <command>` documents one command.
- Viewing the solution locks submissions for that problem forever; hold off if you still want to solve it.
- Add a `todo` mark before a long session, then work through `!mylist todo`.
- Ratings feed `!cproblem`, so rate problems honestly.
