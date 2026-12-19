import io
import re
from functools import lru_cache
from typing import Dict, List, Tuple
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from PIL import Image

# ── Precompiled Regex Patterns for Maximum DSA Performance ───────────────────
RE_MD_CODE_FENCE_START = re.compile(r'^```(?:latex|tex)?\s*', re.MULTILINE)
RE_MD_CODE_FENCE_END = re.compile(r'```\s*$', re.MULTILINE)
RE_COMMENTS = re.compile(r'(?<!\\)%.*$', re.MULTILINE)
RE_DOC_CLASSES = re.compile(r'\\documentclass(?:\[[^\]]*\])?\{[^}]*\}')
RE_USEPACKAGES = re.compile(r'\\usepackage(?:\[[^\]]*\])?\{[^}]*\}')
RE_DOC_BEGIN = re.compile(r'\\begin\{document\}')
RE_DOC_END = re.compile(r'\\end\{document\}')
RE_GEOMETRY = re.compile(r'\\geometry\{[^}]*\}')
RE_PAGESTYLE = re.compile(r'\\(?:this)?pagestyle\{[^}]*\}')
RE_META_TAGS = re.compile(r'\\(?:title|author|date)\{[^}]*\}')
RE_MAKETITLE = re.compile(r'\\maketitle')
RE_NOINDENT = re.compile(r'\\noindent')
RE_SPACING = re.compile(r'\\(?:vspace|hspace)\*?\{[^}]*\}')
RE_SKIP = re.compile(r'\\(?:bigskip|medskip|smallskip)')

RE_EQUATION_ENV = re.compile(r'\\begin\{(?:equation)\*?[^}]*\}(.*?)\\end\{(?:equation)\*?[^}]*\}', re.DOTALL)
RE_MULTILINE_ENV = re.compile(r'\\begin\{(?:align|aligned|gather|gathered)\*?[^}]*\}(.*?)\\end\{(?:align|aligned|gather|gathered)\*?[^}]*\}', re.DOTALL)
RE_DISPLAY_MATH = re.compile(r'\\\[(.*?)\\\]', re.DOTALL)
RE_INLINE_MATH = re.compile(r'\\\((.*?)\\\)', re.DOTALL)
RE_DOUBLE_DOLLAR = re.compile(r'\$\$(.*?)\$\$', re.DOTALL)

RE_SECTION = re.compile(r'\\(?:sub)*section\*?\{([^}]*)\}')
RE_PARAGRAPH = re.compile(r'\\paragraph\*?\{([^}]*)\}')
RE_CENTER_BEGIN = re.compile(r'\\begin\{center\}')
RE_CENTER_END = re.compile(r'\\end\{center\}')
RE_LIST_BEGIN = re.compile(r'\\begin\{(?:enumerate|itemize)\}(?:\[[^\]]*\])?')
RE_LIST_END = re.compile(r'\\end\{(?:enumerate|itemize)\}')
RE_ITEM_CUSTOM = re.compile(r'\\item\[\(?([a-zA-Z0-9]+)\)?\]')
RE_ITEM_BULLET = re.compile(r'\\item\s*')

RE_SI_CALL = re.compile(r'\\SI(?:\[[^\]]*\])?\{([^}]*)\}\{([^}]*)\}')
RE_NUM_CALL = re.compile(r'\\num\{([^}]*)\}')
RE_SI_UNIT_ONLY = re.compile(r'\\si\{([^}]*)\}')
RE_ANG_CALL = re.compile(r'\\ang\{([^}]*)\}')

RE_TEXT_BF = re.compile(r'\\textbf\{([^}]*)\}')
RE_TEXT_IT = re.compile(r'\\textit\{([^}]*)\}')
RE_EMPH = re.compile(r'\\emph\{([^}]*)\}')
RE_UNDERLINE = re.compile(r'\\underline\{([^}]*)\}')
RE_TEXT_RM = re.compile(r'\\(?:textrm|textnormal)\{([^}]*)\}')
RE_LINEBREAKS = re.compile(r'\\\\(?:\s*|(?=[a-zA-Z]))')

RE_SCI_NOTATION = re.compile(r'(-?\d+(?:\.\d+)?)[eE]([+-]?\d+)')
RE_PER = re.compile(r'\\per\s*')
RE_SQUARED = re.compile(r'\\squared\b')
RE_CUBED = re.compile(r'\\cubed\b')
RE_TOTHE = re.compile(r'\\tothe\{([^}]*)\}')
RE_RAISETO = re.compile(r'\\raiseto\{([^}]*)\}')
RE_CDOT = re.compile(r'\\cdot\b')
RE_WRAP_TOKENS = re.compile(r'(\(?[^\s$]*\$[^$]+\$[,.:;\)\]]*|\S+)')

# Safe LaTeX symbols preserved when normalizing units
PRESERVED_MACROS = {
    'mu', 'Omega', 'Delta', 'alpha', 'beta', 'gamma', 'theta', 'lambda',
    'sigma', 'tau', 'phi', 'omega', 'AA', 'circ', 'mathrm', 'mathbf'
}

SI_PREFIXES = {
    r'\\kilo': 'k', r'\\mega': 'M', r'\\giga': 'G', r'\\tera': 'T',
    r'\\milli': 'm', r'\\micro': r'\mu ', r'\\nano': 'n', r'\\pico': 'p',
    r'\\centi': 'c', r'\\deci': 'd'
}

SI_UNITS = {
    r'\\kilogram': 'kg', r'\\kg': 'kg',
    r'\\gram': 'g', r'\\g': 'g',
    r'\\meter': 'm', r'\\metre': 'm', r'\\m': 'm',
    r'\\second': 's', r'\\s': 's',
    r'\\newton': 'N', r'\\N': 'N',
    r'\\joule': 'J', r'\\J': 'J',
    r'\\watt': 'W', r'\\W': 'W',
    r'\\pascal': 'Pa', r'\\Pa': 'Pa',
    r'\\celsius': r'^\circ\mathrm{C}',
    r'\\kelvin': 'K', r'\\K': 'K',
    r'\\ampere': 'A', r'\\A': 'A',
    r'\\volt': 'V', r'\\V': 'V',
    r'\\ohm': r'\Omega',
    r'\\hertz': 'Hz', r'\\Hz': 'Hz',
    r'\\tesla': 'T', r'\\T': 'T',
    r'\\coulomb': 'C', r'\\C': 'C',
    r'\\radian': 'rad', r'\\rad': 'rad',
    r'\\degree': r'^\circ',
    r'\\farad': 'F', r'\\F': 'F',
    r'\\henry': 'H', r'\\H': 'H',
    r'\\weber': 'Wb', r'\\Wb': 'Wb',
    r'\\mole': 'mol', r'\\mol': 'mol',
    r'\\candela': 'cd', r'\\cd': 'cd',
    r'\\lumen': 'lm', r'\\lm': 'lm',
    r'\\lux': 'lx', r'\\lx': 'lx',
    r'\\liter': 'L', r'\\litre': 'L', r'\\L': 'L',
    r'\\angstrom': r'\mathrm{\AA}',
}

MATH_REPLACEMENTS = [
    (re.compile(r'\\implies'), r'\Longrightarrow'),
    (re.compile(r'\\iff'), r'\Longleftrightarrow'),
    (re.compile(r'\\le\b'), r'\leq'),
    (re.compile(r'\\ge\b'), r'\geq'),
    (re.compile(r'\\tfrac'), r'\frac'),
    (re.compile(r'\\dfrac'), r'\frac'),
    (re.compile(r'\\cfrac'), r'\frac'),
    (re.compile(r'\\bm\{'), r'\mathbf{'),
    (re.compile(r'\\therefore'), r'\Rightarrow'),
    (re.compile(r'\\because'), r'\Leftarrow'),
    (re.compile(r'\\textless'), '<'),
    (re.compile(r'\\textgreater'), '>'),
    (re.compile(r'\\textdegree'), r'^\circ'),
    (re.compile(r'\\lvert|\\rvert'), r'|'),
    (re.compile(r'\\left\.|\\right\.'), r''),
]

# Precompile SI prefix and unit replacement patterns
SI_PREFIX_COMPILED = [(re.compile(k), v) for k, v in SI_PREFIXES.items()]
SI_UNIT_COMPILED = [(re.compile(k), v) for k, v in SI_UNITS.items()]


def clean_ai_latex(text: str) -> str:
    """
    Sanitizes raw AI-generated LaTeX (from ChatGPT, Claude, DeepSeek) into a format
    compatible with Matplotlib's mathtext parser and Discord rendering.
    """
    if not text:
        return ""

    # 1. Strip markdown code fence blocks if pasted directly from chat
    text = RE_MD_CODE_FENCE_START.sub('', text)
    text = RE_MD_CODE_FENCE_END.sub('', text)

    # 2. Strip comments (lines or parts of lines with unescaped %)
    text = RE_COMMENTS.sub('', text)

    # 3. Strip document wrappers & preambles
    text = RE_DOC_CLASSES.sub('', text)
    text = RE_USEPACKAGES.sub('', text)
    text = RE_DOC_BEGIN.sub('', text)
    text = RE_DOC_END.sub('', text)
    text = RE_GEOMETRY.sub('', text)
    text = RE_PAGESTYLE.sub('', text)
    text = RE_META_TAGS.sub('', text)
    text = RE_MAKETITLE.sub('', text)
    text = RE_NOINDENT.sub('', text)
    text = RE_SPACING.sub('', text)
    text = RE_SKIP.sub('', text)

    # 4. Protect escaped \$ before math delimiter splitting
    ESC_DOLLAR = "\x00ESC_DOLLAR\x00"
    text = text.replace(r'\$', ESC_DOLLAR)

    # Unpack math environments into clean single $ math lines
    text = RE_EQUATION_ENV.sub(lambda m: f"\n${m.group(1).strip()}$\n", text)

    def unpack_multiline_math(match):
        body = match.group(1)
        raw_lines = re.split(r'\\\\|(?:\n\s*\n)', body)
        math_lines = []
        for rl in raw_lines:
            cleaned_l = rl.replace('&', '').strip()
            if cleaned_l:
                math_lines.append(f"${cleaned_l}$")
        return '\n' + '\n'.join(math_lines) + '\n'

    text = RE_MULTILINE_ENV.sub(unpack_multiline_math, text)

    # Convert display math \[ ... \] to $ ... $
    text = RE_DISPLAY_MATH.sub(lambda m: f"\n${m.group(1).strip()}$\n", text)
    # Convert inline math \( ... \) to $ ... $
    text = RE_INLINE_MATH.sub(r'$\1$', text)
    # Convert $$ ... $$ to $ ... $
    text = RE_DOUBLE_DOLLAR.sub(lambda m: f"\n${m.group(1).strip()}$\n", text)

    # 5. Section titles to clean headers
    text = RE_SECTION.sub(r'\n**\1**\n', text)
    text = RE_PARAGRAPH.sub(r'\n**\1**\n', text)

    # 6. Normalize math symbols incompatible with Matplotlib mathtext
    for pat, repl in MATH_REPLACEMENTS:
        text = pat.sub(lambda m, r=repl: r, text)

    # 7. Remove center environment
    text = RE_CENTER_BEGIN.sub('', text)
    text = RE_CENTER_END.sub('', text)

    # 8. Lists (enumerate, itemize)
    text = RE_LIST_BEGIN.sub('', text)
    text = RE_LIST_END.sub('', text)
    text = RE_ITEM_CUSTOM.sub(r'(\1) ', text)
    text = RE_ITEM_BULLET.sub(r'• ', text)

    # 9. Handle siunitx \SI, \num, \si, \ang
    def format_num_val(val: str) -> str:
        return RE_SCI_NOTATION.sub(r'\1 \\times 10^{\2}', val)

    def convert_unit(unit_str: str) -> str:
        unit = unit_str.strip()
        for pat, repl in SI_PREFIX_COMPILED:
            unit = pat.sub(lambda m, r=repl: r, unit)
        for pat, repl in SI_UNIT_COMPILED:
            unit = pat.sub(lambda m, r=repl: r, unit)
        unit = RE_PER.sub('/', unit)
        unit = RE_SQUARED.sub('^2', unit)
        unit = RE_CUBED.sub('^3', unit)
        unit = RE_TOTHE.sub(r'^{\1}', unit)
        unit = RE_RAISETO.sub(r'^{\1}', unit)
        unit = RE_CDOT.sub(r' \\cdot ', unit)

        # Safely preserve Greek letters and standard mathtext macros
        def macro_strip(m):
            name = m.group(1)
            if name in PRESERVED_MACROS:
                return f"\\{name}"
            return name

        unit = re.sub(r'\\([a-zA-Z]+)', macro_strip, unit).strip()
        return unit

    def convert_si_call(match, in_math: bool) -> str:
        val = format_num_val(match.group(1).strip())
        unit_raw = match.group(2).strip() if match.group(2) else ''
        if unit_raw:
            unit = convert_unit(unit_raw)
            formatted = f"{val}\\ \\mathrm{{{unit}}}" if unit else val
        else:
            formatted = val
        return formatted if in_math else f"${formatted}$"

    # Process text segment-by-segment (detecting math mode vs text mode)
    parts = text.split('$')
    new_parts = []
    for i, part in enumerate(parts):
        in_math = (i % 2 == 1)
        part = RE_SI_CALL.sub(lambda m: convert_si_call(m, in_math), part)
        part = RE_NUM_CALL.sub(
            lambda m: format_num_val(m.group(1).strip()) if in_math else f"${format_num_val(m.group(1).strip())}$",
            part
        )
        part = RE_SI_UNIT_ONLY.sub(
            lambda m: f"\\mathrm{{{convert_unit(m.group(1))}}}" if in_math else f"$\\mathrm{{{convert_unit(m.group(1))}}}$",
            part
        )
        part = RE_ANG_CALL.sub(
            lambda m: f"{m.group(1)}^\\circ" if in_math else f"${m.group(1)}^\\circ$",
            part
        )
        if in_math:
            part = re.sub(r'\\text\{([^}]*)\}', lambda m: rf'\mathrm{{{m.group(1)}}}', part)
            part = re.sub(r'\\operatorname\{([^}]*)\}', lambda m: rf'\mathrm{{{m.group(1)}}}', part)
        else:
            part = re.sub(r'\\text\{([^}]*)\}', lambda m: m.group(1), part)
            part = re.sub(r'\\operatorname\{([^}]*)\}', lambda m: m.group(1), part)
        new_parts.append(part)
    text = '$'.join(new_parts)

    # 10. Text formatting commands
    text = RE_TEXT_BF.sub(r'**\1**', text)
    text = RE_TEXT_IT.sub(r'*\1*', text)
    text = RE_EMPH.sub(r'*\1*', text)
    text = RE_UNDERLINE.sub(r'\1', text)
    text = RE_TEXT_RM.sub(r'\1', text)

    # 11. Normalize newlines: convert LaTeX linebreaks to actual newlines
    text = RE_LINEBREAKS.sub('\n', text)

    lines = [l.strip() for l in text.split('\n')]
    cleaned_lines = []
    prev_blank = False
    for l in lines:
        if not l:
            if not prev_blank:
                cleaned_lines.append('')
                prev_blank = True
        else:
            cleaned_lines.append(l)
            prev_blank = False

    return '\n'.join(cleaned_lines).strip().replace("\x00ESC_DOLLAR\x00", r'\$')


def wrap_line_with_math(line: str, max_width: int = 68) -> str:
    """
    Wraps a line of text while ensuring inline math expressions ($...$)
    remain strictly intact on the same line.
    """
    ESC_DOLLAR = "\x00ESC_DOLLAR\x00"
    work = line.replace(r'\$', ESC_DOLLAR)
    stripped = work.strip()
    if stripped.startswith("$") and stripped.endswith("$") and stripped.count("$") == 2:
        return line

    parts = work.split('$')
    for i in range(0, len(parts), 2):
        parts[i] = parts[i].replace('**', '').replace('*', '')
    work = '$'.join(parts)

    tokens = RE_WRAP_TOKENS.findall(work)
    if not tokens:
        return line

    lines = []
    cur_line = []
    cur_len = 0
    for tok in tokens:
        tok_len = len(tok)
        if cur_len + 1 + tok_len > max_width and cur_line:
            lines.append(" ".join(cur_line).replace(ESC_DOLLAR, r'\$'))
            cur_line = [tok]
            cur_len = tok_len
        else:
            cur_line.append(tok)
            cur_len += (1 + tok_len) if len(cur_line) > 1 else tok_len

    if cur_line:
        lines.append(" ".join(cur_line).replace(ESC_DOLLAR, r'\$'))
    return "\n".join(lines)


def _prepare_render_text(raw_text: str) -> str:
    cleaned = clean_ai_latex(raw_text)
    output_lines = []
    for line in cleaned.split('\n'):
        stripped = line.strip()
        if not stripped:
            output_lines.append("")
            continue
        wrapped = wrap_line_with_math(stripped, max_width=68)
        output_lines.append(wrapped)
    return '\n'.join(output_lines)


@lru_cache(maxsize=128)
def _render_latex_to_bytes(latex_string: str, heading: str = "") -> bytes:
    """
    Thread-safe, non-leaking Object-Oriented Matplotlib renderer.
    Uses pure Figure & FigureCanvasAgg without global pyplot state.
    """
    if not latex_string or len(latex_string) > 5000:
        latex_string = latex_string[:5000] if latex_string else ""
    prepared = _prepare_render_text(latex_string)
    lines = prepared.split("\n")
    if len(lines) > 100:
        prepared = "\n".join(lines[:100]) + "\n[Truncated due to length]"
    lines = prepared.split("\n")
    num_lines = max(1, len(lines))
    fig_height = max(1.8, 0.38 * num_lines + (1.0 if heading else 0.5))

    def _draw(text_to_render: str) -> bytes:
        # Object-Oriented Figure (avoids pyplot global state and Gcf leaks)
        fig = Figure(figsize=(10.0, fig_height), facecolor='#23272A', dpi=100)
        canvas = FigureCanvasAgg(fig)

        try:
            if heading:
                fig.text(
                    0.03, 0.96, heading, fontsize=17, color='#E0E0E0',
                    fontstyle='italic', verticalalignment='top', horizontalalignment='left'
                )
                body_y = max(0.05, 1.0 - (0.55 / fig_height))
            else:
                body_y = 0.95

            fig.text(
                0.03, body_y, text_to_render, fontsize=14, color='white',
                verticalalignment='top', horizontalalignment='left'
            )

            buf = io.BytesIO()
            try:
                fig.savefig(buf, format='png', bbox_inches='tight', facecolor='#23272A', edgecolor='none', pad_inches=0.20)
                buf.seek(0)

                # Quantize palette to 128 colors for maximum compression & minimal RAM
                with Image.open(buf) as img:
                    quantized = img.quantize(colors=128, method=2)
                    out_buf = io.BytesIO()
                    try:
                        quantized.save(out_buf, format='PNG', optimize=True, compress_level=9)
                        return out_buf.getvalue()
                    finally:
                        out_buf.close()
            finally:
                buf.close()
        finally:
            fig.clf()

    try:
        return _draw(prepared)
    except Exception as e:
        # Fallback without math delimiters if parser error occurs
        plain_text = prepared.replace("$", "")
        return _draw(plain_text)


def render_latex_to_bytesio(latex_string: str, heading: str = "") -> io.BytesIO:
    """
    Takes a string of LaTeX and returns an io.BytesIO object containing a PNG image.
    Uses bounded LRU cache to avoid re-rendering.
    """
    b = _render_latex_to_bytes(latex_string, heading)
    buf = io.BytesIO(b)
    buf.seek(0)
    return buf
