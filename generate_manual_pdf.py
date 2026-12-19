import os
import sys
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether, HRFlowable
)
from reportlab.pdfgen import canvas

class NumberedCanvas(canvas.Canvas):
    """Two-pass canvas to dynamically compute and display total page count."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_header_footer(num_pages)
            super().showPage()
        super().save()

    def draw_header_footer(self, page_count):
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748B"))

        # Header (Pages > 1)
        if self._pageNumber > 1:
            self.drawString(54, letter[1] - 36, "NSEP Physics Olympiad Discord Bot — Official Documentation & Manual")
            self.setStrokeColor(colors.HexColor("#CBD5E1"))
            self.setLineWidth(0.5)
            self.line(54, letter[1] - 42, letter[0] - 54, letter[1] - 42)

        # Footer
        page_text = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(letter[0] - 54, 32, page_text)
        self.drawString(54, 32, "Confidential & Production Deployment Reference — NSEP Bot v2.4+")
        self.setStrokeColor(colors.HexColor("#CBD5E1"))
        self.setLineWidth(0.5)
        self.line(54, 44, letter[0] - 54, 44)

        self.restoreState()


def create_manual(output_filename="NSEP_Bot_Manual.pdf"):
    doc = SimpleDocTemplate(
        output_filename,
        pagesize=letter,
        leftMargin=54,
        rightMargin=54,
        topMargin=54,
        bottomMargin=54
    )

    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=24,
        leading=28,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=6
    )
    subtitle_style = ParagraphStyle(
        'DocSubtitle',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=11,
        leading=15,
        textColor=colors.HexColor("#475569"),
        spaceAfter=15
    )
    h1_style = ParagraphStyle(
        'SectionH1',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=15,
        leading=19,
        textColor=colors.HexColor("#1E293B"),
        spaceBefore=14,
        spaceAfter=6,
        keepWithNext=True
    )
    h2_style = ParagraphStyle(
        'SectionH2',
        parent=styles['Heading2'],
        fontName='Helvetica-Bold',
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#2563EB"),
        spaceBefore=10,
        spaceAfter=4,
        keepWithNext=True
    )
    body_style = ParagraphStyle(
        'BodyDark',
        parent=styles['BodyText'],
        fontName='Helvetica',
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#334155"),
        spaceAfter=5
    )
    bullet_style = ParagraphStyle(
        'BulletDark',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#334155"),
        leftIndent=15,
        spaceAfter=3
    )
    code_block = ParagraphStyle(
        'CodeBlock',
        parent=styles['Normal'],
        fontName='Courier',
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#0F172A"),
        backColor=colors.HexColor("#F8FAFC"),
        borderColor=colors.HexColor("#E2E8F0"),
        borderWidth=0.5,
        borderPadding=6,
        spaceBefore=4,
        spaceAfter=6
    )
    th_style = ParagraphStyle(
        'TH',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=8.5,
        leading=11,
        textColor=colors.white
    )
    td_style = ParagraphStyle(
        'TD',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#1E293B")
    )
    td_code = ParagraphStyle(
        'TDCode',
        parent=styles['Normal'],
        fontName='Courier-Bold',
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#1D4ED8")
    )

    story = []

    # Title Block
    story.append(Paragraph("NSEP Physics Olympiad Discord Bot", title_style))
    story.append(Paragraph("Comprehensive Command Reference, LaTeX Rendering Engine & Use-Case Guide", subtitle_style))
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2563EB"), spaceAfter=14))

    # Section 1: Overview
    story.append(Paragraph("1. System Architecture & Core Capabilities", h1_style))
    story.append(Paragraph(
        "The NSEP Physics Olympiad Discord Bot is an asynchronous, high-performance competitive physics platform built on <b>discord.py v2.4+</b>. "
        "It features real-time 1v1 Elo duels, automated problem generation, dark-mode LaTeX card rendering, multi-part answer parsing, and physical scale unit validation.",
        body_style
    ))
    story.append(Paragraph("<b>Key Architectural Tenets:</b>", body_style))
    story.append(Paragraph("• <b>High-Throughput SQLite WAL Engine:</b> Full ACID compliance utilizing Write-Ahead Logging (WAL), memory-mapped I/O (64MB), and composite B-tree indexes.", bullet_style))
    story.append(Paragraph("• <b>Object-Oriented Matplotlib LaTeX Engine:</b> Completely decoupled from global figure managers (preventing memory leaks) with 128-color adaptive palette quantization yielding crisp &lt;5 KB PNG problem cards.", bullet_style))
    story.append(Paragraph("• <b>TEXit Bot Compatibility:</b> Native support for the explicit <code>~, {latex}</code> trigger prefix alongside standalone `.send()` image embeds.", bullet_style))
    story.append(Paragraph("• <b>Robust Unit Registry & Validation:</b> Integration with Pint supporting scale-proportional tolerance ($2\%$), negative numbers, fractions, and microscopic physical scales ($1.6 \\times 10^{-19}\\text{ C}$).", bullet_style))

    story.append(Spacer(1, 10))

    # Section 2: Complete Command Catalog
    story.append(Paragraph("2. Complete Command Catalog & Interactive Features", h1_style))

    # Table of Problem Commands
    story.append(Paragraph("2.1 Problem Solving & Repository Commands", h2_style))
    prob_data = [
        [Paragraph("Command / Interaction", th_style), Paragraph("Type & Syntax", th_style), Paragraph("Description & Parameters", th_style)],
        [
            Paragraph("/problem", td_code),
            Paragraph("Slash Command", td_style),
            Paragraph("Fetch an unsolved or random problem matching criteria. Filters: <code>subject</code> (mechanics, electrodynamics, etc.), <code>min_difficulty</code> (1-10), <code>max_difficulty</code> (1-10), <code>problem_type</code> (subjective, mcq). Renders dark-mode LaTeX card with inline statistics.", td_style)
        ],
        [
            Paragraph("!source &lt;name&gt;", td_code),
            Paragraph("Text Prefix", td_style),
            Paragraph("Instantly draw a random problem from an approved Olympiad source (e.g. <code>!source irodov</code>, <code>!source krotov</code>, <code>!source nsep</code>).", td_style)
        ],
        [
            Paragraph("/addproblem", td_code),
            Paragraph("Modal Slash", td_style),
            Paragraph("Interactive modal to submit a subjective problem. Inputs: Statement, Final Answer, Topic alias (e.g. <code>m</code> for mechanics), Difficulty (1-10), and optional Source/Problem number.", td_style)
        ],
        [
            Paragraph("/addmcq", td_code),
            Paragraph("Modal Slash", td_style),
            Paragraph("Add an MCQ with 4 pipe-separated options (<code>opt1 | opt2 | opt3 | opt4</code>). <b>Supports single or multiple correct options</b>: e.g. <code>A</code>, <code>A, B, C</code>, or <code>(a),(b) and (c)</code>.", td_style)
        ],
        [
            Paragraph("/quickaddproblem", td_code),
            Paragraph("Modal Slash", td_style),
            Paragraph("1-step pipe-delimited quick addition: <code>Statement | Answer | Difficulty | Topic</code>.", td_style)
        ],
        [
            Paragraph("Hint Button", td_code),
            Paragraph("Interactive UI", td_style),
            Paragraph("Progressively displays up to 3 hints for the problem in non-ephemeral chat. Tracks user hint views for profile statistics.", td_style)
        ],
        [
            Paragraph("Official Solution", td_code),
            Paragraph("Interactive UI", td_style),
            Paragraph("Displays full step-by-step official derivation. Once viewed, answer submission for that problem is permanently locked for the user.", td_style)
        ],
        [
            Paragraph("Submit Answer", td_code),
            Paragraph("Interactive UI", td_style),
            Paragraph("Opens modal dialog to submit final answer. Validates numerical tolerance, units, fractions, or multiple MCQ choices.", td_style)
        ],
    ]
    t_prob = Table(prob_data, colWidths=[110, 80, 314])
    t_prob.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(t_prob)

    story.append(Spacer(1, 10))

    # Table of Duel Commands
    story.append(Paragraph("2.2 Live Competitive Duels & Arena Management", h2_style))
    duel_data = [
        [Paragraph("Command", th_style), Paragraph("Syntax", th_style), Paragraph("Lifecycle & Rules", th_style)],
        [
            Paragraph("/duel challenge", td_code),
            Paragraph("opponent, [subject], [min_diff], [max_diff]", td_style),
            Paragraph("Issues a challenge. When accepted, generates dedicated text and voice match arenas. <b>Voice Gating:</b> The problem statement will NOT be uploaded until both players enter the arena voice channel.", td_style)
        ],
        [
            Paragraph("!submit &lt;ans&gt;", td_code),
            Paragraph("text in arena", td_style),
            Paragraph("Submit answer in duel channel (or click Submit Answer button). Max 3 incorrect attempts. Correct submission moves duel to <code>solution_pending</code>.", td_style)
        ],
        [
            Paragraph("!solution &lt;steps&gt;", td_code),
            Paragraph("text in arena", td_style),
            Paragraph("The winning player must submit their derivation steps within <b>5 minutes</b>. Triggers interactive Solution Review View for the opponent.", td_style)
        ],
        [
            Paragraph("Accept / Objection", td_code),
            Paragraph("Review Buttons", td_style),
            Paragraph("Opponent reviews winner's derivation. <b>Accept Solution:</b> Awards Elo rating changes. <b>Raise Objection:</b> Freezes match and creates a moderator dispute ticket.", td_style)
        ],
        [
            Paragraph("!draw / !forfeit", td_code),
            Paragraph("arena commands", td_style),
            Paragraph("Propose mutual draw (requires agreement from both competitors) or immediately forfeit the duel.", td_style)
        ],
        [
            Paragraph("/duel status", td_code),
            Paragraph("slash command", td_style),
            Paragraph("Check your active duel, elapsed time, current attempt count, and match status.", td_style)
        ],
        [
            Paragraph("/duel history", td_code),
            Paragraph("[user]", td_style),
            Paragraph("View the last 5 completed duels, opponent matchups, ratings, and outcomes.", td_style)
        ],
    ]
    t_duel = Table(duel_data, colWidths=[100, 110, 294])
    t_duel.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(t_duel)

    story.append(Spacer(1, 10))

    # Table of Admin Commands
    story.append(Paragraph("2.3 Administration, Sources & Season Governance", h2_style))
    admin_data = [
        [Paragraph("Command", th_style), Paragraph("Permission", th_style), Paragraph("Description & Usage", th_style)],
        [
            Paragraph("/addsource", td_code),
            Paragraph("Admin Only", td_style),
            Paragraph("Register an approved problem source (e.g. <code>/addsource Irodov</code>). Prevents unverified sources when adding problems.", td_style)
        ],
        [
            Paragraph("/deletesource<br/>/removesource<br/>!deletesource", td_code),
            Paragraph("Admin Only", td_style),
            Paragraph("Delete a source from approved sources. <b>Optional parameter:</b> <code>delete_problems=True</code> (also deletes all problems linked to that source and resequences IDs).", td_style)
        ],
        [
            Paragraph("/sources", td_code),
            Paragraph("Everyone", td_style),
            Paragraph("List all registered approved problem sources in the database.", td_style)
        ],
        [
            Paragraph("/deleteproblem", td_code),
            Paragraph("Admin Only", td_style),
            Paragraph("Permanently delete a problem by its numeric ID. Automatically resequences database IDs to eliminate gaps and syncs JSON/SQL.", td_style)
        ],
        [
            Paragraph("/reports", td_code),
            Paragraph("Admin Only", td_style),
            Paragraph("View open problem defect reports submitted by players.", td_style)
        ],
        [
            Paragraph("/resolvereport", td_code),
            Paragraph("Admin Only", td_style),
            Paragraph("Resolve an open report (actions: <code>delete_problem</code> or <code>dismiss</code>).", td_style)
        ],
        [
            Paragraph("/season_reset", td_code),
            Paragraph("Admin Only", td_style),
            Paragraph("Soft-reset all player Elo ratings to <code>round((elo + 1000) / 2)</code>.", td_style)
        ],
        [
            Paragraph("/import_bulk", td_code),
            Paragraph("Admin Only", td_style),
            Paragraph("Upload and import a bulk problems JSON file directly into SQLite.", td_style)
        ],
    ]
    t_admin = Table(admin_data, colWidths=[110, 70, 324])
    t_admin.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(t_admin)

    story.append(PageBreak())

    # Section 3: LaTeX Engine & TEXit Compatibility
    story.append(Paragraph("3. LaTeX Rendering Engine & Supported Math Formats", h1_style))
    story.append(Paragraph(
        "The bot features an advanced LaTeX preprocessing and dark-mode rendering pipeline capable of parsing complex Olympiad formulas, "
        "raw papers pasted from ChatGPT/Claude, and official standard LaTeX documents.",
        body_style
    ))

    story.append(Paragraph("3.1 TEXit Bot Compatibility (Critical Guidelines)", h2_style))
    story.append(Paragraph("• <b>Prefix Trigger:</b> When sending raw LaTeX to channels monitored by TEXit, you must use the explicit trigger <code>~, {latex_text}</code> (never raw <code>$</code> or <code>$$</code>).", bullet_style))
    story.append(Paragraph("• <b>Visibility Rule:</b> TEXit <i>cannot</i> read ephemeral messages. All hints, solutions, and problem outputs use <code>ephemeral=False</code>.", bullet_style))
    story.append(Paragraph("• <b>Dual Render:</b> For problems, the bot generates and sends a dedicated dark-mode image (<code>problem.png</code>) alongside the interaction embed.", bullet_style))

    story.append(Spacer(1, 6))
    story.append(Paragraph("3.2 Supported LaTeX Environments & AI-Pasted Text", h2_style))
    story.append(Paragraph(
        "Users frequently copy-paste problem statements directly from AI outputs. The renderer features automated AST regex sanitization that seamlessly processes:",
        body_style
    ))

    latex_features = [
        [Paragraph("Category", th_style), Paragraph("Input Example", th_style), Paragraph("Engine Handling & Output", th_style)],
        [
            Paragraph("Document Wrappers", td_style),
            Paragraph("<code>\\documentclass{article}<br/>\\usepackage{amsmath}<br/>\\begin{document}...\\end{document}</code>", td_code),
            Paragraph("Automatically stripped and unpacked. Preamble geometry, author, and date headers are cleanly bypassed.", td_style)
        ],
        [
            Paragraph("Display Math", td_style),
            Paragraph("<code>\\[ F = G\\frac{m_1 m_2}{r^2} \\]<br/>$$ E = mc^2 $$</code>", td_code),
            Paragraph("Normalized into Matplotlib-compatible centered display blocks with automatic mathematical font sizing.", td_style)
        ],
        [
            Paragraph("Multiline Align", td_style),
            Paragraph("<code>\\begin{align*}<br/>v &= u + at \\\\<br/>s &= ut + \\frac{1}{2}at^2<br/>\\end{align*}</code>", td_code),
            Paragraph("Multiline environments (<code>align*</code>, <code>gather*</code>, <code>equation*</code>) are unpacked line-by-line while preserving mathematical alignment.", td_style)
        ],
        [
            Paragraph("siunitx Macros", td_style),
            Paragraph("<code>\\SI{1.2e3}{\\kilogram}<br/>\\SI{9.8}{\\meter\\per\\second\\squared}<br/>\\ang{45}</code>", td_code),
            Paragraph("Parsed into clean scientific notation and unit strings: <code>1.2 \\times 10^{3} kg</code>, <code>9.8 m/s^2</code>, <code>45°</code>.", td_style)
        ],
        [
            Paragraph("Greek & Macros", td_style),
            Paragraph("<code>\\mu, \\Omega, \\Delta, \\alpha, \\beta, \\theta, \\lambda</code>", td_code),
            Paragraph("Preserved strictly as mathematical glyphs without erroneous backslash escaping or replacement bugs.", td_style)
        ],
        [
            Paragraph("Aesthetic Styling", td_style),
            Paragraph("Problem Headers: <i>Problem #24: Mechanics</i>", td_code),
            Paragraph("Rendered in elegant italic <code>#E0E0E0</code> above white body text on Discord Dark theme (<code>#23272A</code>).", td_style)
        ],
    ]
    t_latex = Table(latex_features, colWidths=[90, 180, 234])
    t_latex.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(t_latex)

    story.append(Spacer(1, 10))

    # Section 4: Answer Validation Rules & Use Cases
    story.append(Paragraph("4. Answer Validation Rules & Supported Formats", h1_style))
    story.append(Paragraph(
        "The validation engine evaluates physics answers across unit conversions, multi-part questions, tolerances, and multiple-choice options.",
        body_style
    ))

    story.append(Paragraph("4.1 Multiple Correct MCQs", h2_style))
    story.append(Paragraph(
        "MCQ questions support single or multiple correct choices. The parser canonicalizes all submissions into sorted letter sets:",
        body_style
    ))
    story.append(Paragraph("• <b>Natural Language Inputs:</b> <code>(a),(b) and (c)</code>, <code>(a), (b) and (c)</code>, or <code>A, B, C</code> all normalize to <code>['A', 'B', 'C']</code>.", bullet_style))
    story.append(Paragraph("• <b>Compact Strings:</b> <code>ABC</code>, <code>abc</code>, or <code>a b c</code> normalize to <code>['A', 'B', 'C']</code>.", bullet_style))
    story.append(Paragraph("• <b>Partial Submission Rejection:</b> Submitting <code>(a), (b)</code> when the answer is <code>A, B, C</code> will be correctly marked incorrect.", bullet_style))

    story.append(Spacer(1, 6))
    story.append(Paragraph("4.2 Physical Units & Scale Tolerance", h2_style))
    story.append(Paragraph("• <b>Pint Unit Conversions:</b> Submitting <code>1.2 km</code> will match an expected answer of <code>1200 m</code>.", bullet_style))
    story.append(Paragraph("• <b>Implicit Units:</b> If a user enters a pure number (e.g. <code>120</code>), it matches official answers specifying units (e.g. <code>120 m</code>).", bullet_style))
    story.append(Paragraph("• <b>Subatomic Physical Scale Protection:</b> Tolerances scale proportionally ($2\\%$ relative tolerance). Subatomic values like $1.602 \\times 10^{-19}\\text{ C}$ are validated accurately without collapsing to zero.", bullet_style))
    story.append(Paragraph("• <b>Fractions:</b> Both LaTeX fractions (<code>\\frac{1}{2}</code>) and ASCII slashes (<code>1/2</code>) evaluate to numerical decimal equivalence (<code>0.5</code>).", bullet_style))
    story.append(Paragraph("• <b>Thousands Separators:</b> Expressions like <code>1,000 m</code> are protected from premature delimiter splitting and evaluate to <code>1000</code>.", bullet_style))

    story.append(Spacer(1, 6))
    story.append(Paragraph("4.3 Multi-Part Problems", h2_style))
    story.append(Paragraph(
        "For multi-part statements labeled with <code>(a)... (b)...</code>, submissions matching the format (e.g. <code>(a) 5 s, (b) 62.5 m</code>) "
        "are parsed in sequential order, requiring all individual sub-answers to evaluate true.",
        body_style
    ))

    story.append(Spacer(1, 10))

    # Section 5: Production Deployment & Directory Structure
    story.append(Paragraph("5. Production Hosting & Configuration Guide", h1_style))
    story.append(Paragraph(
        "The standalone <b>deploy/</b> directory contains the complete production-ready application bundle in plain <code>.py</code> and <code>.env</code> files:",
        body_style
    ))

    code_tree = (
        "deploy/\n"
        "├── bot.py             # Bot initialization, cog loader & slash command sync\n"
        "├── config.py          # Environment settings, constants & dynamic folders\n"
        "├── database.py        # Asynchronous SQLite engine (WAL mode, PRAGMAs & indexes)\n"
        "├── latex_renderer.py  # Thread-safe OO Matplotlib & 128-color palette quantized PNG generator\n"
        "├── utils.py           # Physics units, multi-part answers, tolerances & MCQ parser\n"
        "├── requirements.txt   # Production dependencies (discord.py, aiosqlite, matplotlib, Pillow, Pint)\n"
        "├── problems.json      # Seed question bank (auto-imported on first boot)\n"
        "├── .env               # Active token, Guild ID, and server configuration\n"
        "└── cogs/\n"
        "    ├── admin.py       # Administration, sources (/deletesource), and report handling\n"
        "    ├── duel.py        # Competitive arena, matchmaking, voice gating, Elo & review view\n"
        "    ├── problems.py    # Problem presentation, inline statistics & !source command\n"
        "    └── profile.py     # Player ratings, win/loss records & global leaderboards"
    )
    story.append(Paragraph(code_tree.replace('\n', '<br/>').replace(' ', '&nbsp;'), code_block))

    story.append(Paragraph("<b>Quick-Start Deployment Instructions:</b>", body_style))
    story.append(Paragraph("1. Install requirements: <code>pip install -r requirements.txt</code>", bullet_style))
    story.append(Paragraph("2. Verify <code>DISCORD_BOT_TOKEN</code> and <code>GUILD_ID</code> in <code>.env</code>.", bullet_style))
    story.append(Paragraph("3. Launch the bot: <code>python bot.py</code>", bullet_style))

    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"Manual successfully built: {output_filename}")

if __name__ == "__main__":
    create_manual()
