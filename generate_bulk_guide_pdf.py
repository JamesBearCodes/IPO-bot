import os
import sys
from reportlab.lib.pagesizes import letter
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
            self.drawString(54, letter[1] - 36, "NSEP Physics Bot — Bulk Problem Import & JSON Specification Guide")
            self.setStrokeColor(colors.HexColor("#CBD5E1"))
            self.setLineWidth(0.5)
            self.line(54, letter[1] - 42, letter[0] - 54, letter[1] - 42)

        # Footer
        page_text = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(letter[0] - 54, 32, page_text)
        self.drawString(54, 32, "Production Dataset Operations — NSEP Bot v2.4+")
        self.setStrokeColor(colors.HexColor("#CBD5E1"))
        self.setLineWidth(0.5)
        self.line(54, 44, letter[0] - 54, 44)

        self.restoreState()


def create_bulk_guide(output_filename="NSEP_Bulk_Import_Guide.pdf"):
    doc = SimpleDocTemplate(
        output_filename,
        pagesize=letter,
        leftMargin=54,
        rightMargin=54,
        topMargin=54,
        bottomMargin=54
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=22,
        leading=26,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4
    )
    subtitle_style = ParagraphStyle(
        'DocSubtitle',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=10.5,
        leading=14,
        textColor=colors.HexColor("#475569"),
        spaceAfter=12
    )
    h1_style = ParagraphStyle(
        'SectionH1',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=14,
        leading=18,
        textColor=colors.HexColor("#1E293B"),
        spaceBefore=12,
        spaceAfter=5,
        keepWithNext=True
    )
    h2_style = ParagraphStyle(
        'SectionH2',
        parent=styles['Heading2'],
        fontName='Helvetica-Bold',
        fontSize=11,
        leading=15,
        textColor=colors.HexColor("#2563EB"),
        spaceBefore=9,
        spaceAfter=4,
        keepWithNext=True
    )
    body_style = ParagraphStyle(
        'BodyDark',
        parent=styles['BodyText'],
        fontName='Helvetica',
        fontSize=8.5,
        leading=12.5,
        textColor=colors.HexColor("#334155"),
        spaceAfter=4
    )
    bullet_style = ParagraphStyle(
        'BulletDark',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8.5,
        leading=12.5,
        textColor=colors.HexColor("#334155"),
        leftIndent=12,
        spaceAfter=2.5
    )
    code_block = ParagraphStyle(
        'CodeBlock',
        parent=styles['Normal'],
        fontName='Courier',
        fontSize=7.5,
        leading=10,
        textColor=colors.HexColor("#0F172A"),
        backColor=colors.HexColor("#F8FAFC"),
        borderColor=colors.HexColor("#E2E8F0"),
        borderWidth=0.5,
        borderPadding=5,
        spaceBefore=3,
        spaceAfter=5
    )
    th_style = ParagraphStyle(
        'TH',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=8,
        leading=10,
        textColor=colors.white
    )
    td_style = ParagraphStyle(
        'TD',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=7.5,
        leading=10,
        textColor=colors.HexColor("#1E293B")
    )
    td_code = ParagraphStyle(
        'TDCode',
        parent=styles['Normal'],
        fontName='Courier-Bold',
        fontSize=7.5,
        leading=9.5,
        textColor=colors.HexColor("#1D4ED8")
    )

    story = []

    # Title Block
    story.append(Paragraph("NSEP Physics Olympiad Discord Bot", title_style))
    story.append(Paragraph("Bulk Problem Import Specification & JSON Formatting Master Guide", subtitle_style))
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2563EB"), spaceAfter=10))

    # Section 1: Overview & Import Methods
    story.append(Paragraph("1. Bulk Import Workflows & Operational Execution", h1_style))
    story.append(Paragraph(
        "The NSEP Bot provides three seamless ways to ingest large datasets of Physics Olympiad problems: live in-Discord admin upload, "
        "pre-deployment database bootstrapping, and automated script execution. All methods ensure atomic database transactions, "
        "resequenced contiguous IDs, and automatic two-way file synchronization between SQLite, <code>problems.json</code>, and <code>problems.sql</code>.",
        body_style
    ))

    method_data = [
        [Paragraph("Workflow Method", th_style), Paragraph("Access & Role", th_style), Paragraph("Execution Steps & Lifecycle", th_style)],
        [
            Paragraph("1. Live Discord Slash<br/><code>/import_bulk</code>", td_code),
            Paragraph("Server Admin", td_style),
            Paragraph(
                "1. Type <code>/import_bulk</code> in any channel.<br/>"
                "2. Drag and drop your validated <code>problems.json</code> file as the attachment.<br/>"
                "3. The bot validates the JSON structure in a temporary buffer, upserts all problems into SQLite, "
                "rebuilds options and hints, syncs <code>problems.sql</code>, and reports the exact count imported.",
                td_style
            )
        ],
        [
            Paragraph("2. Initial Bootstrapping<br/><code>problems.json</code>", td_code),
            Paragraph("Host / Shell", td_style),
            Paragraph(
                "1. Place your <code>problems.json</code> file in the bot root (or <code>deploy/</code>) directory.<br/>"
                "2. When the bot boots for the first time, <code>init_db()</code> detects an empty problems table and automatically "
                "executes <code>import_problems_from_json()</code>.<br/>"
                "3. Zero manual commands are needed — the bot starts with a populated question bank.",
                td_style
            )
        ],
        [
            Paragraph("3. Programmatic CLI<br/><code>database.py</code>", td_code),
            Paragraph("Developer / Script", td_style),
            Paragraph(
                "Run asynchronously in Python:<br/>"
                "<code>import database as db; await db.import_problems_from_json('path/to/file.json')</code>.<br/>"
                "Ideal for CI/CD pipelines, bulk web-scraping scripts, or automated dataset updates.",
                td_style
            )
        ],
    ]
    t_method = Table(method_data, colWidths=[110, 75, 319])
    t_method.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(t_method)

    story.append(Spacer(1, 8))

    # Section 2: Complete JSON Schema Reference
    story.append(Paragraph("2. Complete JSON Schema Specification", h1_style))
    story.append(Paragraph(
        "A bulk problem dataset must be structured as a <b>JSON Array of Objects</b> (<code>[ { ... }, { ... } ]</code>). "
        "The table below details every supported attribute, data type, default value, and validation constraint:",
        body_style
    ))

    schema_data = [
        [Paragraph("Field Name", th_style), Paragraph("Type", th_style), Paragraph("Req?", th_style), Paragraph("Description & Constraints", th_style)],
        [
            Paragraph("id", td_code),
            Paragraph("integer", td_style),
            Paragraph("Opt", td_style),
            Paragraph("Unique problem ID. If specified, the bot performs an <code>UPSERT</code> (updates existing or inserts with that ID). If omitted, assigns the next contiguous integer ID.", td_style)
        ],
        [
            Paragraph("statement", td_code),
            Paragraph("string", td_style),
            Paragraph("Yes", td_style),
            Paragraph("Problem text. Supports LaTeX (<code>$...$</code>, <code>$$...$$</code>, <code>\\[...\\]</code>, <code>\\SI{}{}</code>), markdown, and multi-part questions (<code>(a)... (b)...</code>). Alias: <code>latex_text</code>.", td_style)
        ],
        [
            Paragraph("subject", td_code),
            Paragraph("string", td_style),
            Paragraph("Yes", td_style),
            Paragraph("Category topic. Standard: <code>mechanics</code>, <code>electromagnetism</code>, <code>thermodynamics</code>, <code>optics</code>, <code>modern_physics</code>, <code>gravitation</code>, <code>fluids</code>, <code>waves</code>.", td_style)
        ],
        [
            Paragraph("difficulty", td_code),
            Paragraph("int (1-10)", td_style),
            Paragraph("Yes", td_style),
            Paragraph("Problem difficulty integer from 1 (introductory) to 10 (advanced IPhO level). Default: 5.", td_style)
        ],
        [
            Paragraph("problem_type", td_code),
            Paragraph("string", td_style),
            Paragraph("Yes", td_style),
            Paragraph("One of: <code>subjective</code> (default), <code>mcq</code> (multiple choice), or <code>numerical</code>.", td_style)
        ],
        [
            Paragraph("final_answer", td_code),
            Paragraph("string", td_style),
            Paragraph("Yes", td_style),
            Paragraph("Canonical answer. Subjective: e.g. <code>\\SI{4.22e7}{\\meter}</code>; Multi-part: <code>(a) 5 s, (b) 62.5 m</code>; MCQ: <code>A, B, C</code>. Alias: <code>answer_latex</code>.", td_style)
        ],
        [
            Paragraph("official_solution", td_code),
            Paragraph("string", td_style),
            Paragraph("Opt", td_style),
            Paragraph("Full step-by-step mathematical derivation shown when users press the 'Official Solution' button.", td_style)
        ],
        [
            Paragraph("options", td_code),
            Paragraph("dict / list", td_style),
            Paragraph("MCQ", td_style),
            Paragraph("Four choices. Either a dictionary: <code>{\"A\": \"text\", \"B\": \"text\", ...}</code> or a list: <code>[\"opt A\", \"opt B\", \"opt C\", \"opt D\"]</code>.", td_style)
        ],
        [
            Paragraph("correct_option", td_code),
            Paragraph("string", td_style),
            Paragraph("MCQ", td_style),
            Paragraph("<b>Single or Multiple correct choices:</b> e.g. <code>\"A\"</code>, <code>\"A, B, C\"</code>, <code>\"(a),(b) and (c)\"</code>, or <code>\"ABC\"</code>.", td_style)
        ],
        [
            Paragraph("numeric_answer", td_code),
            Paragraph("float", td_style),
            Paragraph("Num", td_style),
            Paragraph("Exact floating-point answer for numerical questions (e.g. <code>9.81</code>).", td_style)
        ],
        [
            Paragraph("numeric_tolerance", td_code),
            Paragraph("float", td_style),
            Paragraph("Num", td_style),
            Paragraph("Allowable relative or absolute numerical error (e.g. <code>0.02</code> for 2%).", td_style)
        ],
        [
            Paragraph("numeric_unit", td_code),
            Paragraph("string", td_style),
            Paragraph("Num", td_style),
            Paragraph("Physical SI unit expected (e.g. <code>\"m/s^2\"</code>, <code>\"J\"</code>, <code>\"C\"</code>, <code>\"kg\"</code>).", td_style)
        ],
        [
            Paragraph("hints", td_code),
            Paragraph("list of str", td_style),
            Paragraph("Opt", td_style),
            Paragraph("Up to 3 progressive hints: <code>[\"Hint 1 text\", \"Hint 2 text\", \"Hint 3 text\"]</code>.", td_style)
        ],
        [
            Paragraph("optical_image_enabled", td_code),
            Paragraph("boolean", td_style),
            Paragraph("Opt", td_style),
            Paragraph("Set to <code>true</code> if the problem contains an accompanying diagram. Default: <code>false</code>.", td_style)
        ],
        [
            Paragraph("image_url", td_code),
            Paragraph("string / null", td_style),
            Paragraph("Opt", td_style),
            Paragraph("Direct HTTP/HTTPS link to diagram image file (e.g. PNG/JPG on CDN or Discord).", td_style)
        ],
        [
            Paragraph("source", td_code),
            Paragraph("string", td_style),
            Paragraph("Opt", td_style),
            Paragraph("Approved source label: <code>\"Irodov\"</code>, <code>\"Krotov\"</code>, <code>\"NSEP\"</code>, <code>\"INPhO\"</code>, <code>\"Pathfinder\"</code>, <code>\"HC Verma\"</code>.", td_style)
        ],
        [
            Paragraph("source_problem", td_code),
            Paragraph("string", td_style),
            Paragraph("Opt", td_style),
            Paragraph("Problem identifier within that source (e.g. <code>\"1.27\"</code>, <code>\"Q14\"</code>, <code>\"2023-P2\"</code>).", td_style)
        ],
    ]
    t_schema = Table(schema_data, colWidths=[90, 55, 30, 329])
    t_schema.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
    ]))
    story.append(t_schema)

    story.append(PageBreak())

    # Section 3: Concrete Worked JSON Examples
    story.append(Paragraph("3. Concrete JSON Templates by Problem Type", h1_style))
    story.append(Paragraph(
        "The following production-ready JSON snippets demonstrate the exact syntax for each problem modality:",
        body_style
    ))

    # Example 1: Subjective
    story.append(Paragraph("3.1 Subjective Problem with LaTeX & siunitx Macros", h2_style))
    ex1_code = (
        '[\n'
        '  {\n'
        '    "id": 1,\n'
        '    "statement": "A satellite of mass $m = \\\\SI{1.2e3}{\\\\kilogram}$ orbits Earth in a circular geostationary orbit with period $T = \\\\SI{8.64e4}{\\\\second}$. Determine the orbital radius $r$ from the center of Earth.\\n\\nConstants: $M_E = \\\\SI{5.97e24}{\\\\kilogram}$, $G = \\\\SI{6.67e-11}{\\\\newton\\\\cdot\\\\meter^2/\\\\kilogram^2}$.",\n'
        '    "subject": "gravitation",\n'
        '    "difficulty": 5,\n'
        '    "problem_type": "subjective",\n'
        '    "final_answer": "\\\\SI{4.22e7}{\\\\meter}",\n'
        '    "official_solution": "Setting centripetal force equal to gravity:\\n\\\\[ \\\\frac{G M_E m}{r^2} = \\\\frac{m v^2}{r} = \\\\frac{4\\\\pi^2 m r}{T^2} \\\\]\\nSolving for $r$ yields $r = \\\\left(\\\\frac{G M_E T^2}{4\\\\pi^2}\\\\right)^{1/3} \\\\approx \\\\SI{4.22e7}{\\\\meter}$.",\n'
        '    "hints": [\n'
        '      "Equate gravitational force to centripetal force: F_G = F_c.",\n'
        '      "Express orbital velocity in terms of period: v = 2*pi*r / T."\n'
        '    ],\n'
        '    "source": "NSEP",\n'
        '    "source_problem": "2023-P1"\n'
        '  }\n'
        ']'
    )
    story.append(Paragraph(ex1_code.replace('\n', '<br/>').replace(' ', '&nbsp;'), code_block))

    # Example 2: Multi-Part Problem
    story.append(Paragraph("3.2 Multi-Part Problem (Sub-Questions (a) and (b))", h2_style))
    ex2_code = (
        '  {\n'
        '    "id": 2,\n'
        '    "statement": "A vehicle traveling along a straight road at $v_0 = 25 \\\\text{ m/s}$ decelerates at $a = -5.0 \\\\text{ m/s}^2$ to a full stop.\\n\\n(a) Calculate the total stopping time $t$.\\n(b) Determine the braking distance $d$.",\n'
        '    "subject": "mechanics",\n'
        '    "difficulty": 4,\n'
        '    "problem_type": "subjective",\n'
        '    "final_answer": "(a) 5 s, (b) 62.5 m",\n'
        '    "official_solution": "(a) $t = \\\\frac{0 - v_0}{a} = \\\\frac{-25}{-5} = 5\\\\text{ s}$.\\n(b) $d = \\\\frac{v_0^2}{2|a|} = \\\\frac{625}{10} = 62.5\\\\text{ m}$.",\n'
        '    "hints": ["Use 1D kinematics relations: v = u + at and v^2 = u^2 + 2as."],\n'
        '    "source": "Irodov",\n'
        '    "source_problem": "1.2"\n'
        '  }'
    )
    story.append(Paragraph(ex2_code.replace('\n', '<br/>').replace(' ', '&nbsp;'), code_block))

    # Example 3: Multiple Correct MCQ
    story.append(Paragraph("3.3 Multiple-Choice Question (Multiple Correct Options)", h2_style))
    ex3_code = (
        '  {\n'
        '    "id": 3,\n'
        '    "statement": "Which of the following statements regarding conservative electrostatic fields are CORRECT?\\nSelect all that apply.",\n'
        '    "subject": "electromagnetism",\n'
        '    "difficulty": 6,\n'
        '    "problem_type": "mcq",\n'
        '    "options": {\n'
        '      "A": "The line integral of the electric field around any closed loop is zero.",\n'
        '      "B": "The work done moving a test charge is path-independent.",\n'
        '      "C": "Electric field lines never form closed loops in electrostatic equilibrium.",\n'
        '      "D": "The electrostatic potential must be zero at all points where field is zero."\n'
        '    },\n'
        '    "correct_option": "(a),(b) and (c)",\n'
        '    "final_answer": "A, B, C",\n'
        '    "official_solution": "Statements A, B, and C are direct properties of conservative electrostatic fields (curl E = 0). Statement D is false (e.g. inside a charged conducting shell).",\n'
        '    "source": "INPhO",\n'
        '    "source_problem": "2021-Q3"\n'
        '  }'
    )
    story.append(Paragraph(ex3_code.replace('\n', '<br/>').replace(' ', '&nbsp;'), code_block))

    # Example 4: Numerical
    story.append(Paragraph("3.4 Numerical Problem with Tolerance and Unit", h2_style))
    ex4_code = (
        '  {\n'
        '    "id": 4,\n'
        '    "statement": "A cylindrical container filled with mercury of density $\\\\rho = \\\\SI{13600}{\\\\kilogram/\\\\meter^3}$ has height $h = \\\\SI{0.76}{\\\\meter}$. What is the gauge pressure at the bottom? ($g = 9.81 \\\\text{ m/s}^2$)",\n'
        '    "subject": "fluids",\n'
        '    "difficulty": 3,\n'
        '    "problem_type": "numerical",\n'
        '    "numeric_answer": 101396.16,\n'
        '    "numeric_tolerance": 0.02,\n'
        '    "numeric_unit": "Pa",\n'
        '    "final_answer": "101.4 kPa",\n'
        '    "source": "HC Verma",\n'
        '    "source_problem": "Vol 1, Ch 13, Q8"\n'
        '  }'
    )
    story.append(Paragraph(ex4_code.replace('\n', '<br/>').replace(' ', '&nbsp;'), code_block))

    story.append(PageBreak())

    # Section 4: Critical Formatting & Escaping Rules
    story.append(Paragraph("4. LaTeX Formatting & JSON Escaping Rules", h1_style))
    story.append(Paragraph(
        "Because JSON uses backslashes (<code>\\</code>) as string escape characters, mathematical LaTeX expressions require strict adherence to escaping standards:",
        body_style
    ))

    story.append(Paragraph("4.1 Double-Backslash Escaping (CRITICAL)", h2_style))
    story.append(Paragraph(
        "Every LaTeX backslash <b>MUST be escaped as <code>\\\\</code> in the JSON string</b>. Failing to do so causes JSON parse errors or corrupted macros:",
        body_style
    ))
    story.append(Paragraph("• <b>Wrong:</b> <code>\"statement\": \"\\frac{G M}{r^2} with \\SI{1.2}{\\kilogram}\"</code> (Invalid JSON escapes <code>\\f</code>, <code>\\k</code>).", bullet_style))
    story.append(Paragraph("• <b>Correct:</b> <code>\"statement\": \"\\\\frac{G M}{r^2} with \\\\SI{1.2}{\\\\kilogram}\"</code>.", bullet_style))

    story.append(Spacer(1, 4))
    story.append(Paragraph("4.2 Preserving LaTeX Line Breaks vs JSON Newlines", h2_style))
    story.append(Paragraph("• To insert a paragraph break in the problem text, use a standard JSON newline: <code>\\n</code>.", bullet_style))
    story.append(Paragraph("• To insert a LaTeX multiline table or equation break (<code>\\\\</code>), escape both slashes: <code>\\\\\\\\</code>.", bullet_style))

    story.append(Spacer(1, 4))
    story.append(Paragraph("4.3 Quotes Inside LaTeX", h2_style))
    story.append(Paragraph("• Avoid raw unescaped double quotes inside values. Use escaped quotes <code>\\\"text\\\"</code> or LaTeX formatting <code>\\\\text{word}</code>.", bullet_style))

    story.append(Spacer(1, 8))

    # Section 5: Troubleshooting & Pre-Import Checklist
    story.append(Paragraph("5. Pre-Import Validation Checklist & Error Handling", h1_style))

    checklist_data = [
        [Paragraph("Check Item", th_style), Paragraph("Requirement & Expected Condition", th_style), Paragraph("Failure Consequence", th_style)],
        [
            Paragraph("JSON Validity", td_code),
            Paragraph("Passes <code>python -m json.tool file.json</code> or JSONLint without syntax errors.", td_style),
            Paragraph("<code>[Problem Import] Error parsing JSON</code> logged; entire batch rejected.", td_style)
        ],
        [
            Paragraph("Top-Level Array", td_code),
            Paragraph("The JSON document must start with <code>[</code> and end with <code>]</code>.", td_style),
            Paragraph("Import parser expects a list of problem objects.", td_style)
        ],
        [
            Paragraph("Approved Source", td_code),
            Paragraph("If <code>source</code> is specified, ensure it is in <code>/sources</code> (or add via <code>/addsource</code>).", td_style),
            Paragraph("Unapproved source warning in logs; source ignored or rejected.", td_style)
        ],
        [
            Paragraph("MCQ Options Count", td_code),
            Paragraph("MCQs must provide exactly 4 options labeled A, B, C, D.", td_style),
            Paragraph("MCQ will fail rendering or option lookup in match arenas.", td_style)
        ],
        [
            Paragraph("MCQ Correct Key", td_code),
            Paragraph("Options in <code>correct_option</code> must be subsets of A, B, C, D.", td_style),
            Paragraph("Validator cannot canonicalize answers; rejects submissions.", td_style)
        ],
        [
            Paragraph("Duplicate Source ID", td_code),
            Paragraph("Pairing of <code>(source, source_problem)</code> should be unique per problem.", td_style),
            Paragraph("Duplicate problem warning or overwritten problem entry.", td_style)
        ],
    ]
    t_check = Table(checklist_data, colWidths=[100, 214, 190])
    t_check.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(t_check)

    story.append(Spacer(1, 8))

    # Section 6: Python Automated Validation Script
    story.append(Paragraph("6. Quick Python CLI Pre-Flight Verification Script", h1_style))
    story.append(Paragraph(
        "Before uploading to Discord, you can verify your JSON file locally using this one-line terminal command:",
        body_style
    ))
    cli_code = (
        'python -c "import json, sys; data = json.load(open(\'problems.json\', encoding=\'utf-8\')); '
        'assert isinstance(data, list), \'Must be a list\'; '
        'print(f\'Valid JSON! Found {len(data)} problems ready to import.\')"'
    )
    story.append(Paragraph(cli_code.replace(' ', '&nbsp;'), code_block))

    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"Bulk guide successfully built: {output_filename}")

if __name__ == "__main__":
    create_bulk_guide()
