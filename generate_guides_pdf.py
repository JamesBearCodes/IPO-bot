"""
Build styled PDF guides from the Markdown files in docs/.

Usage:
    python generate_guides_pdf.py            # build all three guides
    python generate_guides_pdf.py user       # build one (user | admin | curator)

Same visual language as generate_manual_pdf.py: letter pages, numbered
header/footer, colored section headings, zebra-striped tables and code blocks.
"""
import re
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
)

BASE_DIR = Path(__file__).resolve().parent
DOCS_DIR = BASE_DIR / "docs"

GUIDES = {
    "user": {
        "md": DOCS_DIR / "GUIDE-USER.md",
        "pdf": DOCS_DIR / "NSEP_Guide_User.pdf",
        "title": "NSEP Physics Bot",
        "subtitle": "Player Guide: solving problems, tracking progress and duels",
        "accent": "#2563EB",
        "header": "NSEP Physics Bot: Player Guide",
        "footer": "For everyone using the bot",
    },
    "admin": {
        "md": DOCS_DIR / "GUIDE-ADMIN.md",
        "pdf": DOCS_DIR / "NSEP_Guide_Admin.pdf",
        "title": "NSEP Physics Bot",
        "subtitle": "Admin Guide: deployment, verification and moderation",
        "accent": "#DC2626",
        "header": "NSEP Physics Bot: Admin Guide",
        "footer": "For server administrators and verifiers",
    },
    "curator": {
        "md": DOCS_DIR / "GUIDE-CURATOR.md",
        "pdf": DOCS_DIR / "NSEP_Guide_Curator.pdf",
        "title": "NSEP Physics Bot",
        "subtitle": "Curator Guide: daily, weekly and monthly problems",
        "accent": "#059669",
        "header": "NSEP Physics Bot: Curator Guide",
        "footer": "For problem curators and fixers",
    },
    "ai": {
        "md": DOCS_DIR / "GUIDE-AI.md",
        "pdf": DOCS_DIR / "NSEP_Guide_AI.pdf",
        "title": "NSEP Physics Bot",
        "subtitle": "AI Assistant Guide: the problem JSON format and how to feed it in",
        "accent": "#7C3AED",
        "header": "NSEP Physics Bot: AI Assistant Guide",
        "footer": "For AI agents and assistants working with the bot",
    },
}


class NumberedCanvas(canvas.Canvas):
    """Two-pass canvas so 'Page X of Y' shows the real total."""

    header_text = ""
    footer_text = ""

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
        if self._pageNumber > 1:
            self.drawString(54, letter[1] - 36, self.header_text)
            self.setStrokeColor(colors.HexColor("#CBD5E1"))
            self.setLineWidth(0.5)
            self.line(54, letter[1] - 42, letter[0] - 54, letter[1] - 42)
        self.drawRightString(letter[0] - 54, 32, f"Page {self._pageNumber} of {page_count}")
        self.drawString(54, 32, self.footer_text)
        self.setStrokeColor(colors.HexColor("#CBD5E1"))
        self.setLineWidth(0.5)
        self.line(54, 44, letter[0] - 54, 44)
        self.restoreState()


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _inline(text: str) -> str:
    """Convert a subset of inline Markdown to ReportLab mini-HTML."""
    s = _esc(text)
    s = re.sub(r"`([^`]+)`", r'<font face="Courier" color="#1D4ED8">\1</font>', s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<link href="\2">\1</link>', s)
    return s


def _styles(accent: str):
    styles = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "DocTitle", parent=styles["Heading1"], fontName="Helvetica-Bold",
            fontSize=24, leading=28, textColor=colors.HexColor("#0F172A"), spaceAfter=4,
        ),
        "subtitle": ParagraphStyle(
            "DocSubtitle", parent=styles["Normal"], fontName="Helvetica",
            fontSize=11, leading=15, textColor=colors.HexColor("#475569"), spaceAfter=12,
        ),
        "h1": ParagraphStyle(
            "SectionH1", parent=styles["Heading1"], fontName="Helvetica-Bold",
            fontSize=16, leading=20, textColor=colors.HexColor("#1E293B"),
            spaceBefore=14, spaceAfter=6, keepWithNext=True,
        ),
        "h2": ParagraphStyle(
            "SectionH2", parent=styles["Heading2"], fontName="Helvetica-Bold",
            fontSize=12, leading=16, textColor=colors.HexColor(accent),
            spaceBefore=10, spaceAfter=4, keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "BodyDark", parent=styles["BodyText"], fontName="Helvetica",
            fontSize=9, leading=13, textColor=colors.HexColor("#334155"), spaceAfter=5,
        ),
        "bullet": ParagraphStyle(
            "BulletDark", parent=styles["Normal"], fontName="Helvetica",
            fontSize=9, leading=13, textColor=colors.HexColor("#334155"),
            leftIndent=14, bulletIndent=2, spaceAfter=3,
        ),
        "code": ParagraphStyle(
            "CodeBlock", parent=styles["Normal"], fontName="Courier",
            fontSize=8, leading=11, textColor=colors.HexColor("#0F172A"),
            backColor=colors.HexColor("#F8FAFC"), borderColor=colors.HexColor("#E2E8F0"),
            borderWidth=0.5, borderPadding=6, spaceBefore=4, spaceAfter=6,
        ),
        "th": ParagraphStyle(
            "TH", parent=styles["Normal"], fontName="Helvetica-Bold",
            fontSize=8.5, leading=11, textColor=colors.white,
        ),
        "td": ParagraphStyle(
            "TD", parent=styles["Normal"], fontName="Helvetica",
            fontSize=8, leading=11, textColor=colors.HexColor("#1E293B"),
        ),
        "rule": HRFlowable,
    }


def _table_block(rows: list[list[str]], styles) -> Table:
    header = [Paragraph(_inline(c), styles["th"]) for c in rows[0]]
    body = [[Paragraph(_inline(c), styles["td"]) for c in r] for r in rows[2:]]
    data = [header, *body]
    ncols = max(len(r) for r in data)
    for r in data:
        while len(r) < ncols:
            r.append(Paragraph("", styles["td"]))
    width = 504 / ncols
    t = Table(data, colWidths=[width] * ncols, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return t


def _md_to_story(md_text: str, styles, accent: str) -> list:
    story: list = []
    lines = md_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Horizontal rule
        if re.fullmatch(r"-{3,}", stripped):
            story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#E2E8F0"), spaceBefore=2, spaceAfter=8))
            i += 1
            continue

        # Headings
        m = re.match(r"(#{1,3})\s+(.*)", stripped)
        if m:
            level, text = len(m.group(1)), m.group(2)
            if level == 1:
                story.append(Paragraph(_inline(text), styles["h1"]))
                story.append(HRFlowable(width="100%", thickness=1.2, color=colors.HexColor(accent), spaceAfter=8))
            else:
                story.append(Paragraph(_inline(text), styles["h2" if level == 2 else "body"]))
            i += 1
            continue

        # Code fence
        if stripped.startswith("```"):
            i += 1
            code_lines = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1  # closing fence
            if code_lines:
                code_html = "<br/>".join(_esc(c).replace(" ", "&nbsp;") for c in code_lines)
                story.append(Paragraph(code_html, styles["code"]))
            continue

        # Table block
        if stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                rows.append(cells)
                i += 1
            if len(rows) >= 2:
                story.append(KeepTogether(_table_block(rows, styles)))
                story.append(Spacer(1, 6))
            continue

        # Bullets (including checkbox items)
        if re.match(r"[-*]\s+", stripped):
            item = re.sub(r"^[-*]\s+", "", stripped)
            item = re.sub(r"^\[( |x|X)\]\s+", lambda mm: "\u2611 " if mm.group(1).lower() == "x" else "\u2610 ", item)
            story.append(Paragraph(_inline(item), styles["bullet"], bulletText="\u2022"))
            i += 1
            continue

        # Numbered list
        m = re.match(r"(\d+)\.\s+(.*)", stripped)
        if m:
            story.append(Paragraph(_inline(m.group(2)), styles["bullet"], bulletText=f"{m.group(1)}."))
            i += 1
            continue

        # Paragraph: gather until blank line or a block starter
        para = [stripped]
        i += 1
        while i < len(lines):
            nxt = lines[i].strip()
            if (not nxt or nxt.startswith(("#", "```", "|")) or re.match(r"[-*]\s+", nxt)
                    or re.fullmatch(r"-{3,}", nxt)):
                break
            para.append(nxt)
            i += 1
        story.append(Paragraph(_inline(" ".join(para)), styles["body"]))
    return story


def build_guide(key: str) -> Path | None:
    cfg = GUIDES[key]
    md_path: Path = cfg["md"]
    if not md_path.exists():
        print(f"[Guides] Missing {md_path}")
        return None

    md_text = md_path.read_text(encoding="utf-8")
    # Drop the leading H1 + everything before the first rule: the title page carries it.
    md_text = re.sub(r"\A#\s+[^\n]*\n", "", md_text)

    styles = _styles(cfg["accent"])
    story = [
        Paragraph(_esc(cfg["title"]), styles["title"]),
        Paragraph(_esc(cfg["subtitle"]), styles["subtitle"]),
        HRFlowable(width="100%", thickness=1.5, color=colors.HexColor(cfg["accent"]), spaceAfter=14),
    ]
    story.extend(_md_to_story(md_text, styles, cfg["accent"]))

    class _GuideCanvas(NumberedCanvas):
        header_text = cfg["header"]
        footer_text = cfg["footer"]

    doc = SimpleDocTemplate(
        str(cfg["pdf"]), pagesize=letter,
        leftMargin=54, rightMargin=54, topMargin=54, bottomMargin=54,
    )
    doc.build(story, canvasmaker=_GuideCanvas)
    print(f"[Guides] Built {cfg['pdf'].name}")
    return cfg["pdf"]


def main(argv: list[str]) -> int:
    targets = [argv[0]] if argv else list(GUIDES)
    for key in targets:
        if key not in GUIDES:
            print(f"Unknown guide '{key}'. Choose from: {', '.join(GUIDES)}")
            return 1
        build_guide(key)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
