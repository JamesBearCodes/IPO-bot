import re
from pathlib import Path
from typing import Dict, Any, List, Tuple
import discord

from config import K_FACTOR_LOW, K_FACTOR_HIGH, ELO_MATCH_THRESHOLD, BASE_DIR, DIAGRAMS_DIR

try:
    from pint import UnitRegistry
    ureg = UnitRegistry()
except ImportError:
    ureg = None

# ── Precompiled Regex Patterns for High Performance ───────────────────────────
RE_WHITESPACE = re.compile(r'\s+')
RE_NORM_COMMANDS = re.compile(r'\\(?:left|right|big|Big|bigg|Bigg|displaystyle|cdot|times|text|mathrm)')
RE_NORM_BRACKETS = re.compile(r'[{}(),\[\]|]')

RE_SCI_NOTATION = re.compile(
    r'(-?\d+(?:\.\d+)?)\s*(?:\\times|\\cdot|\*|x)\s*10\^\{?\s*([+-]?\d+)\s*\}?',
    re.IGNORECASE
)
RE_FRAC_LATEX = re.compile(r'(-?)\s*\\(?:d|t|c)?frac\{(-?\d*\.?\d+)\}\{(-?\d*\.?\d+)\}')
RE_FRAC_SLASH = re.compile(r'^(-?\d*\.?\d+)\s*/\s*(-?\d*\.?\d+)(?:\s|$)')
RE_SI_CALL_FULL = re.compile(r'\\SI(?:\[[^\]]*\])?\{([^}]*)\}\{([^}]*)\}')
RE_SI_VAL = re.compile(r'\\SI(?:\[[^\]]*\])?\{([^}]*)\}')
RE_NUM_VAL = re.compile(r'\\num\{([^}]*)\}')
RE_FLOAT_VAL = re.compile(r'-?\d*\.?\d+(?:[eE][-+]?\d+)?')

RE_DURATION = re.compile(r"(\d+)\s*([hms])")
RE_PART_LABEL = re.compile(r'(?:^|\s)(?:\(([a-zA-Z0-9]+)\)|([a-zA-Z0-9]+)\))\s*')
RE_THOUSANDS_COMMA = re.compile(r'(?<=\d),(?=\d{3}(?:\D|$))')

RE_MCQ_TOKEN = re.compile(r'(?:(?<=[(\[\s,;&+])|^|\b)([A-Ea-e])(?=[)\]\s,;&+.]|$|\b)')
RE_MCQ_RUN = re.compile(r'^[A-Ea-e]{1,5}$')
RE_MCQ_NOISE = re.compile(r'\b(?:options?|and|or)\b', re.IGNORECASE)

RE_LATEX_TEXT_WRAP = re.compile(r'\\(?:text|mathrm|textrm)\{([^}]*)\}')
RE_LATEX_EXP_BRACES = re.compile(r'\^\{([^{}]+)\}')
RE_DANGEROUS_POW = re.compile(r'\*\*|\^\s*\(?\s*-?\d{4,}')

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def k_factor(matches: int) -> int:
    return K_FACTOR_LOW if matches < ELO_MATCH_THRESHOLD else K_FACTOR_HIGH


def compute_elo(winner_old: int, loser_old: int, k_w: int, k_l: int) -> Tuple[int, int]:
    e_w = 1.0 / (1.0 + 10 ** ((loser_old - winner_old) / 400.0))
    e_l = 1.0 - e_w
    new_w = round(winner_old + k_w * (1.0 - e_w))
    new_l = round(loser_old + k_l * (0.0 - e_l))
    return new_w, new_l


def compute_draw_elo(r_a: int, r_b: int, k_a: int, k_b: int) -> Tuple[int, int]:
    e_a = 1.0 / (1.0 + 10 ** ((r_b - r_a) / 400.0))
    e_b = 1.0 - e_a
    return round(r_a + k_a * (0.5 - e_a)), round(r_b + k_b * (0.5 - e_b))


def normalize_answer(raw: str) -> str:
    s = RE_WHITESPACE.sub('', raw)
    s = RE_NORM_COMMANDS.sub('', s)
    s = RE_NORM_BRACKETS.sub('', s)
    return s.lower().strip()


def parse_duration(raw: str) -> int:
    value = raw.strip().lower()
    if value.isdigit():
        return int(value)
    matches = RE_DURATION.findall(value)
    if not matches or "".join(f"{n}{u}" for n, u in matches).replace(" ", "") != RE_WHITESPACE.sub("", value):
        raise ValueError("Use seconds, or formats such as 8m 31s / 1h 12m")
    units = {"h": 3600, "m": 60, "s": 1}
    return sum(int(number) * units[unit] for number, unit in matches)


def human_duration(seconds: int | float) -> str:
    seconds = max(0, round(seconds))
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    pieces = (
        ([f"{hours}h"] if hours else []) +
        ([f"{minutes}m"] if minutes else []) +
        ([f"{seconds:02d}s" if hours else f"{seconds}s"] if seconds or not (hours or minutes) else [])
    )
    return " ".join(pieces)


def _is_safe_for_pint(expr: str) -> bool:
    """Reject overly long strings or huge exponent expressions that can DoS Pint's parser."""
    if not expr or len(expr) > 150:
        return False
    if RE_DANGEROUS_POW.search(expr):
        return False
    # Reject chained carets/exponents like 9^9^9
    if expr.count('^') > 4:
        return False
    return True


def _clean_for_pint(text: str) -> str:
    """Convert common LaTeX numeric/unit notation into a Pint-friendly string."""
    if not text:
        return ""
    s = text.replace('$', '').replace(r'\%', '%').strip()
    s = RE_THOUSANDS_COMMA.sub('', s)
    s = RE_SI_CALL_FULL.sub(lambda m: f"{m.group(1).strip()} {m.group(2).strip()}", s)
    s = RE_NUM_VAL.sub(r'\1', s)
    s = RE_LATEX_TEXT_WRAP.sub(r' \1 ', s)
    s = RE_SCI_NOTATION.sub(lambda m: f"{m.group(1)}e{m.group(2)}", s)
    s = RE_LATEX_EXP_BRACES.sub(r'^\1', s)
    s = s.replace('\\meter', 'meter').replace('\\metre', 'meter')
    s = s.replace('\\kilogram', 'kilogram').replace('\\second', 'second')
    s = s.replace('\\joule', 'joule').replace('\\newton', 'newton')
    s = s.replace('\\volt', 'volt').replace('\\watt', 'watt')
    s = s.replace('\\pascal', 'pascal').replace('\\hertz', 'hertz')
    s = s.replace('\\kelvin', 'kelvin').replace('\\ampere', 'ampere')
    s = s.replace('\\coulomb', 'coulomb').replace('\\tesla', 'tesla')
    s = s.replace('\\ohm', 'ohm').replace('\\radian', 'radian')
    s = s.replace('\\per', '/').replace('\\squared', '^2').replace('\\cubed', '^3')
    s = re.sub(r'\\([a-zA-Z]+)', r'\1', s)
    return RE_WHITESPACE.sub(' ', s).strip()


def _within_tolerance(actual: float, target: float, custom_tol: float | None = None) -> bool:
    if custom_tol is not None:
        tol = max(float(custom_tol), 1e-12)
        return abs(actual - target) <= tol
    target_abs = abs(target)
    if target_abs >= 0.05:
        tol = max(0.02 * target_abs, 0.001)
    elif target_abs > 0:
        tol = 0.02 * target_abs
    else:
        tol = 0.001
    return abs(actual - target) <= tol


def _is_valid_unit_suffix(remainder: str) -> bool:
    """Return True only if trailing text after a leading number is a recognized unit (not an algebraic formula)."""
    rem = remainder.strip()
    if not rem:
        return True
    # Reject algebraic operators/symbols that indicate a formula rather than a standalone unit
    if any(tok in rem for tok in ('=', '+', '_', '\\frac', '\\sqrt', '\\pi', '\\sin', '\\cos', '\\tan', '\\log', '\\ln')):
        return False
    if rem in ('%', r'\%', '°', 'deg', r'^\circ', r'\circ'):
        return True
    if ureg is not None:
        unit_clean = _clean_for_pint(rem)
        if not unit_clean or not _is_safe_for_pint(unit_clean):
            return False
        try:
            q = ureg(f"1 {unit_clean}")
            return hasattr(q, "magnitude")
        except Exception:
            return False
    # Fallback when Pint is unavailable: accept only short unit-like suffixes
    return bool(re.fullmatch(r'(?:\\(?:text|mathrm|textrm)\{[a-zA-Z0-9\s/\^\-\*\.]+\}|[a-zA-Z°%][a-zA-Z0-9\s/\^\-\*\.]*)', rem)) and len(rem) <= 24


def extract_numeric_value(text: str) -> float | None:
    """Extract numeric value from numeric/unit strings (\\SI, \\num, scientific notation, fractions), rejecting symbolic formulas."""
    if not text:
        return None
    cleaned = text.replace('$', '').strip()
    cleaned = RE_THOUSANDS_COMMA.sub('', cleaned)

    # Full-string \SI{val}{unit}
    si_full = RE_SI_CALL_FULL.fullmatch(cleaned)
    if si_full:
        inner = si_full.group(1).strip()
        inner_sci = RE_SCI_NOTATION.fullmatch(inner)
        if inner_sci:
            try:
                return float(inner_sci.group(1)) * (10 ** float(inner_sci.group(2)))
            except (ValueError, OverflowError):
                return None
        try:
            return float(inner)
        except ValueError:
            return None

    # Full-string \num{val}
    num_full = RE_NUM_VAL.fullmatch(cleaned)
    if num_full:
        inner = num_full.group(1).strip()
        inner_sci = RE_SCI_NOTATION.fullmatch(inner)
        if inner_sci:
            try:
                return float(inner_sci.group(1)) * (10 ** float(inner_sci.group(2)))
            except (ValueError, OverflowError):
                return None
        try:
            return float(inner)
        except ValueError:
            return None

    # Anchored scientific notation at start: A \times 10^{B}, A * 10^B, etc.
    sci_match = RE_SCI_NOTATION.match(cleaned)
    if sci_match and _is_valid_unit_suffix(cleaned[sci_match.end():]):
        try:
            return float(sci_match.group(1)) * (10 ** float(sci_match.group(2)))
        except (ValueError, OverflowError):
            pass

    # Anchored LaTeX fraction at start: \frac{a}{b} or -\frac{a}{b}
    frac_match = RE_FRAC_LATEX.match(cleaned)
    if frac_match and _is_valid_unit_suffix(cleaned[frac_match.end():]):
        try:
            sign = -1.0 if frac_match.group(1) == '-' else 1.0
            denom = float(frac_match.group(3))
            if denom != 0:
                return sign * float(frac_match.group(2)) / denom
        except (ValueError, ZeroDivisionError):
            pass

    # Anchored slash fraction at start: a/b (only if remainder is empty or valid unit)
    slash_match = re.match(r'^(-?\d*\.?\d+)\s*/\s*(-?\d*\.?\d+)', cleaned)
    if slash_match and _is_valid_unit_suffix(cleaned[slash_match.end():]):
        try:
            denom = float(slash_match.group(2))
            if denom != 0:
                return float(slash_match.group(1)) / denom
        except (ValueError, ZeroDivisionError):
            pass

    # Anchored standard float / scientific: -?1.23e4 or -?123.45 or .5
    float_match = RE_FLOAT_VAL.match(cleaned)
    if float_match and _is_valid_unit_suffix(cleaned[float_match.end():]):
        try:
            return float(float_match.group(0))
        except ValueError:
            pass
    return None


def _latex_to_sympy_str(raw: str) -> str | None:
    """Convert common LaTeX math expressions into a safe SymPy expression string."""
    if not raw:
        return None
    s = raw.strip().replace('$', '')
    if not s or len(s) > 100:
        return None
    lowered = s.lower()
    if any(tok in lowered for tok in ('__', 'import', 'exec', 'eval', 'open', 'os.', 'lambda', ';', '\n', '\r', '=')):
        return None
    if RE_DANGEROUS_POW.search(s) or s.count('^') > 6:
        return None

    # Strip spacing/sizing/text wrappers
    s = re.sub(r'\\(?:left|right|big|Big|bigg|Bigg|displaystyle|quad|qquad)', '', s)
    s = re.sub(r'\\(?:text|mathrm|textrm|mathbf|boldsymbol|bm)\{([^{}]*)\}', r'\1', s)
    s = s.replace(r'\cdot', '*').replace(r'\times', '*')

    # Convert \frac{a}{b} (iteratively for shallow nesting)
    frac_pat = re.compile(r'\\(?:d|t|c)?frac\{([^{}]*)\}\{([^{}]*)\}')
    for _ in range(4):
        new_s = frac_pat.sub(r'((\1)/(\2))', s)
        if new_s == s:
            break
        s = new_s

    # Convert \sqrt[n]{x} and \sqrt{x}
    sqrt_n_pat = re.compile(r'\\sqrt\[([^\]]+)\]\{([^{}]*)\}')
    sqrt_pat = re.compile(r'\\sqrt\{([^{}]*)\}')
    for _ in range(4):
        new_s = sqrt_n_pat.sub(r'((\2)**(1/(\1)))', s)
        new_s = sqrt_pat.sub(r'sqrt(\1)', new_s)
        if new_s == s:
            break
        s = new_s

    # Common functions and Greek symbols
    sym_map = {
        r'\arcsin': 'asin', r'\arccos': 'acos', r'\arctan': 'atan',
        r'\sinh': 'sinh', r'\cosh': 'cosh', r'\tanh': 'tanh',
        r'\sin': 'sin', r'\cos': 'cos', r'\tan': 'tan',
        r'\cot': 'cot', r'\sec': 'sec', r'\csc': 'csc',
        r'\ln': 'log', r'\log': 'log', r'\exp': 'exp',
        r'\pi': 'pi', r'\theta': 'theta', r'\alpha': 'alpha', r'\beta': 'beta',
        r'\gamma': 'gamma', r'\omega': 'omega', r'\Omega': 'Omega',
        r'\mu': 'mu', r'\sigma': 'sigma', r'\lambda': 'lambda',
        r'\phi': 'phi', r'\varphi': 'phi', r'\rho': 'rho', r'\tau': 'tau',
        r'\varepsilon': 'epsilon', r'\epsilon': 'epsilon',
        r'\Delta': 'Delta', r'\delta': 'delta', r'\eta': 'eta',
        r'\kappa': 'kappa', r'\nu': 'nu',
    }
    for k, v in sym_map.items():
        s = re.sub(re.escape(k) + r'(?![a-zA-Z])', v, s)

    # Reject unknown remaining backslash macros
    if '\\' in s:
        return None

    s = re.sub(r'\^\{([^{}]+)\}', r'**(\1)', s)
    s = s.replace('^', '**')
    s = s.replace('{', '(').replace('}', ')')
    s = s.replace('[', '(').replace(']', ')')
    # Reject bare prose / suspiciously long character sequences
    if re.search(r'[a-zA-Z_]{12,}', s):
        return None
    return RE_WHITESPACE.sub(' ', s).strip()


def _try_sympy_equivalent(submitted: str, expected: str) -> bool | None:
    """
    Optionally check symbolic equivalence with SymPy if installed.
    Returns True/False when SymPy evaluates both expressions cleanly, or None if unavailable/unparseable.
    """
    try:
        import sympy
        from sympy.parsing.sympy_parser import (
            parse_expr,
            standard_transformations,
            implicit_multiplication_application,
            convert_xor,
        )
    except ImportError:
        return None

    sub_str = _latex_to_sympy_str(submitted)
    exp_str = _latex_to_sympy_str(expected)
    if not sub_str or not exp_str:
        return None

    transformations = standard_transformations + (implicit_multiplication_application, convert_xor)
    safe_globals = {
        "__builtins__": {},
        "Symbol": sympy.Symbol,
        "Integer": sympy.Integer,
        "Float": sympy.Float,
        "Rational": sympy.Rational,
    }
    safe_locals = {
        "pi": sympy.pi,
        "sqrt": sympy.sqrt,
        "exp": sympy.exp,
        "log": sympy.log,
        "ln": sympy.log,
        "sin": sympy.sin,
        "cos": sympy.cos,
        "tan": sympy.tan,
        "cot": sympy.cot,
        "sec": sympy.sec,
        "csc": sympy.csc,
        "asin": sympy.asin,
        "acos": sympy.acos,
        "atan": sympy.atan,
        "sinh": sympy.sinh,
        "cosh": sympy.cosh,
        "tanh": sympy.tanh,
    }
    try:
        sub_expr = parse_expr(sub_str, local_dict=safe_locals, global_dict=safe_globals, transformations=transformations)
        exp_expr = parse_expr(exp_str, local_dict=safe_locals, global_dict=safe_globals, transformations=transformations)
        diff = sympy.simplify(sub_expr - exp_expr)
        if diff == 0:
            return True
        if diff.equals(0) is True:
            return True
        return False
    except Exception:
        return None


def _check_single_answer(submitted: str, expected: str, custom_tol: float | None = None) -> bool:
    """Helper to check if a single submitted answer matches the expected answer."""
    # 1. Exact match (after normalizing whitespace, basic formatting)
    norm_sub = normalize_answer(submitted)
    norm_ans = normalize_answer(expected)
    if norm_sub and norm_sub == norm_ans:
        return True

    # 2. Try UnitRegistry if available and applicable
    if ureg is not None:
        try:
            sub_clean = _clean_for_pint(submitted)
            ans_clean = _clean_for_pint(expected)
            if sub_clean and ans_clean and _is_safe_for_pint(sub_clean) and _is_safe_for_pint(ans_clean):
                sub_q = ureg(sub_clean)
                ans_q = ureg(ans_clean)
                if hasattr(sub_q, "magnitude") and hasattr(ans_q, "magnitude"):
                    sub_has_units = not sub_q.dimensionless
                    ans_has_units = not ans_q.dimensionless

                    if sub_has_units and ans_has_units:
                        try:
                            sub_converted = sub_q.to(ans_q.units)
                            return _within_tolerance(float(sub_converted.magnitude), float(ans_q.magnitude), custom_tol)
                        except Exception:
                            # Incompatible dimensions (e.g. 5 kg vs 5 m, or 1200 cm vs 1200 m -> False!)
                            return False
                    elif sub_has_units and not ans_has_units:
                        # Expected answer is dimensionless, but user gave physical units
                        return False
                    elif not sub_has_units and ans_has_units:
                        # Pure number without units matches official DB answer with units (CLAUDE.md rule)
                        return _within_tolerance(float(sub_q.magnitude), float(ans_q.magnitude), custom_tol)
                    else:
                        # Both dimensionless
                        return _within_tolerance(float(sub_q.magnitude), float(ans_q.magnitude), custom_tol)
        except Exception:
            pass

    # 3. Extract numeric values with support for \SI, scientific notation, fractions
    sub_val = extract_numeric_value(submitted)
    ans_val = extract_numeric_value(expected)

    if sub_val is not None and ans_val is not None:
        return _within_tolerance(sub_val, ans_val, custom_tol)

    # 4. Optional symbolic equivalence check (SymPy, lazy-imported)
    sym_eq = _try_sympy_equivalent(submitted, expected)
    if sym_eq is True:
        return True

    return False


def parse_multipart_answers(text: str) -> List[str]:
    """
    Parses a multi-part answer string into individual components.
    Supports nested parentheses in values like '(a) (1/2) m (b) 10 s',
    as well as 'a) 5, b) 10', '5, 10', '5; 10', '5 | 10'.
    Guards against splitting numbers with thousands separators like '1,000'.
    """
    if not text:
        return []

    # 1. Check for labeled parts like (a) ... (b) ... or a) ... b) ...
    label_matches = list(RE_PART_LABEL.finditer(text))
    if len(label_matches) > 1:
        parts = []
        for idx, match in enumerate(label_matches):
            start = match.end()
            end = label_matches[idx + 1].start() if idx + 1 < len(label_matches) else len(text)
            segment = text[start:end].strip().rstrip(',;|').strip()
            if segment:
                parts.append(segment)
        if len(parts) > 1:
            return parts

    # 2. Protect thousands separators (e.g. 1,000 -> 1000) before delimiter splitting
    sanitized_text = RE_THOUSANDS_COMMA.sub('', text)

    # 3. Check for delimiter-separated (semicolon, pipe, comma)
    for delimiter in (';', '|', ','):
        if delimiter in sanitized_text:
            parts = [p.strip() for p in sanitized_text.split(delimiter) if p.strip()]
            if len(parts) > 1:
                return parts

    return [text.strip()]


def parse_mcq_answers(text: str) -> list[str]:
    """Parse and canonicalize single or multiple MCQ answer choices (A-E)."""
    if not text:
        return []
    s = text.strip()
    if RE_MCQ_RUN.fullmatch(s):
        return sorted({ch.upper() for ch in s})
    cleaned = RE_MCQ_NOISE.sub(' ', s)
    matches = RE_MCQ_TOKEN.findall(cleaned)
    return sorted({m.upper() for m in matches})


def is_correct_problem_answer(problem: Dict[str, Any], submitted: str) -> bool:
    if not submitted or not submitted.strip():
        return False
    ptype = (problem.get("problem_type") or "").lower()

    if ptype == "mcq" or problem.get("correct_option"):
        expected_raw = problem.get("correct_option") or problem.get("final_answer") or problem.get("answer_latex") or ""
        exp_letters = parse_mcq_answers(str(expected_raw))
        sub_letters = parse_mcq_answers(submitted)
        if exp_letters and sub_letters:
            return exp_letters == sub_letters
        return submitted.strip().upper() == str(expected_raw).strip().upper()

    if ptype == "numerical" and problem.get("numeric_answer") is not None:
        num_ans = float(problem["numeric_answer"])
        num_tol = problem.get("numeric_tolerance")
        custom_tol = float(num_tol) if num_tol is not None else None
        num_unit = (problem.get("numeric_unit") or "").strip()
        expected_str = f"{num_ans} {num_unit}".strip()
        return _check_single_answer(submitted, expected_str, custom_tol=custom_tol)

    expected_raw = problem.get("answer_latex") or problem.get("final_answer") or ""

    # Check if the expected answer is a multi-part answer
    expected_parts = parse_multipart_answers(expected_raw)
    submitted_parts = parse_multipart_answers(submitted)

    if len(expected_parts) > 1:
        if len(submitted_parts) != len(expected_parts):
            return False
        for sub_p, exp_p in zip(submitted_parts, expected_parts):
            if not _check_single_answer(sub_p, exp_p):
                return False
        return True

    return _check_single_answer(submitted, expected_raw)


def resolve_local_image(image_ref: str | None) -> Path | None:
    """Return a Path if image_ref points to an existing image file inside DIAGRAMS_DIR, else None."""
    if not image_ref:
        return None
    s = str(image_ref).strip()
    if s.startswith(("http://", "https://")):
        return None
    p = Path(s)
    if not p.is_absolute():
        p = BASE_DIR / p
    try:
        resolved = p.resolve()
        diagrams_root = DIAGRAMS_DIR.resolve()
        if (
            resolved.is_file()
            and resolved.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS
            and diagrams_root in resolved.parents
        ):
            return resolved
    except Exception:
        pass
    return None


def sanitize_image_ref(image_ref: str | None) -> str | None:
    """Allow only http(s) URLs or image paths confined inside DIAGRAMS_DIR."""
    if not image_ref:
        return None
    s = str(image_ref).strip()
    if not s:
        return None
    if s.startswith(("http://", "https://")):
        return s
    p = Path(s)
    if not p.is_absolute():
        p = BASE_DIR / p
    try:
        resolved = p.resolve()
        diagrams_root = DIAGRAMS_DIR.resolve()
        if diagrams_root in resolved.parents and resolved.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS:
            return str(resolved.relative_to(BASE_DIR.resolve())).replace("\\", "/")
    except Exception:
        pass
    return None


def parse_sources_input(
    source_raw: str | None,
    source_problem_raw: str | None = None,
) -> list[tuple[str, str | None]]:
    """
    Parse single or multiple sources from user text.
    Supports:
      - 'Irodov' with optional source_problem_raw='1.19'
      - 'Irodov | 1.19' or 'Irodov #1.19'
      - Multiple entries separated by ';' or newline (or ',' when no ';'/'\\n'/source_problem_raw)
      - Parallel lists: source_raw='Irodov; Krotov', source_problem_raw='1.19; 2.4'
    Deduplicates case-insensitively while preserving order.
    """
    raw = (source_raw or "").strip()
    num_raw = (source_problem_raw or "").strip()
    if not raw:
        return [("Original", num_raw or None)]

    if ";" in raw or "\n" in raw:
        chunks = [c.strip() for c in re.split(r"[;\n]+", raw) if c.strip()]
    elif "," in raw and not num_raw:
        chunks = [c.strip() for c in raw.split(",") if c.strip()]
    else:
        chunks = [raw]

    if num_raw and (";" in num_raw or "\n" in num_raw or ("," in num_raw and len(chunks) > 1)):
        num_chunks: list[str | None] = [n.strip() or None for n in re.split(r"[;\n,]+", num_raw)]
    else:
        num_chunks = [num_raw] if num_raw else []

    pairs: list[tuple[str, str | None]] = []
    seen: set[tuple[str, str]] = set()
    for idx, chunk in enumerate(chunks):
        name, num = chunk, None
        if "|" in chunk:
            parts = [p.strip() for p in chunk.split("|", 1)]
            name = parts[0]
            num = parts[1] or None
        elif "#" in chunk:
            parts = [p.strip() for p in chunk.split("#", 1)]
            name = parts[0]
            num = parts[1] or None
        if num is None and idx < len(num_chunks):
            num = num_chunks[idx]
        name = (name or "").strip() or "Original"
        num = num.strip() if num and num.strip() else None
        key = (name.lower(), (num or "").lower())
        if key not in seen:
            seen.add(key)
            pairs.append((name, num))
    return pairs or [("Original", None)]


def format_sources(
    sources: list[Any] | None = None,
    fallback_source: str | None = None,
    fallback_problem: str | None = None,
) -> str:
    """Format one or more source entries into a clean human-readable string."""
    items: list[str] = []
    if sources:
        for entry in sources:
            if isinstance(entry, dict):
                name = (entry.get("source") or "").strip()
                num = (entry.get("source_problem") or "").strip()
            else:
                name = (entry[0] or "").strip() if len(entry) > 0 and entry[0] else ""
                num = (entry[1] or "").strip() if len(entry) > 1 and entry[1] else ""
            if not name:
                continue
            items.append(f"{name} #{num}" if num else name)
    if items:
        return ", ".join(items)
    src = (fallback_source or "").strip() or "Original"
    sp = (fallback_problem or "").strip()
    return f"{src} #{sp}" if sp else src


def is_correct_part_answer(part: Dict[str, Any], submitted: str) -> bool:
    """Check a submitted answer against a single subpart using its own problem_type."""
    normalized_part = dict(part)
    if not normalized_part.get("answer_latex") and normalized_part.get("final_answer") is not None:
        normalized_part["answer_latex"] = normalized_part["final_answer"]
    return is_correct_problem_answer(normalized_part, submitted)


def is_proof_part(part: Dict[str, Any]) -> bool:
    """Return True when a subpart is a proof/derivation with no auto-graded answer."""
    ptype = (part.get("problem_type") or "subjective").lower()
    if ptype == "mcq" or part.get("correct_option"):
        return False
    if ptype == "numerical" and part.get("numeric_answer") is not None:
        return False
    ans = (part.get("final_answer") or part.get("answer_latex") or "").strip()
    return not bool(ans)


def problem_embed(problem: Dict[str, Any], statement: str | None = None, stats: Dict | None = None) -> discord.Embed:
    parts = problem.get("parts") or []
    is_mp = bool(problem.get("is_multipart") or parts)
    part_count = len(parts) if parts else int(problem.get("part_count") or 0)
    category_raw = (problem.get("category") or "theory").lower()
    category_label = "Experimental" if category_raw == "experimental" else "Theory"

    has_answer = (
        bool((problem.get("answer_latex") or "").strip())
        or problem.get("numeric_answer") is not None
        or problem.get("problem_type") == "mcq"
    )
    raw_ptype = (problem.get("problem_type") or "subjective").lower()
    if is_mp:
        ptype = f"Multi-Part ({part_count} parts)" if part_count else "Multi-Part"
    elif not has_answer:
        ptype = "Proof / Derivation"
    elif raw_ptype == "mcq":
        ptype = "MCQ"
    else:
        ptype = raw_ptype.title()

    title_prefix = "Experimental Problem" if category_raw == "experimental" else "Problem"
    embed = discord.Embed(
        title=f"{title_prefix} #{problem['id']}",
        color=discord.Color.teal() if category_raw == "experimental" else discord.Color.blurple(),
    )
    if statement is not None:
        embed.description = statement
    elif is_mp and parts:
        summary_lines = []
        for idx, pt in enumerate(parts[:20], 1):
            lbl = pt.get("label") or pt.get("part_label") or f"({idx})"
            pt_type = (pt.get("problem_type") or "subjective").title()
            if is_proof_part(pt):
                pt_type = "Proof"
            pts = pt.get("points")
            pts_str = f" [{pts:g} pts]" if pts is not None else ""
            summary_lines.append(f"• **{lbl}** — {pt_type}{pts_str}")
        if len(parts) > 20:
            summary_lines.append(f"• ... and {len(parts) - 20} more part(s)")
        embed.description = "**Subparts:**\n" + "\n".join(summary_lines)
    else:
        embed.description = ""

    topic_label = problem["subject"].replace("_", " ").title()
    embed.add_field(name="Topic", value=f"||{topic_label}||", inline=True)
    embed.add_field(name="Difficulty", value=f"||D{problem['difficulty']}||", inline=True)
    embed.add_field(name="Category", value=category_label, inline=True)
    embed.add_field(name="Type", value=ptype, inline=True)

    sources_list = problem.get("sources")
    source_str = format_sources(sources_list, problem.get("source"), problem.get("source_problem"))
    citation = (problem.get("citation") or "").strip() or ""
    if citation:
        source_str = f"{source_str} ({citation})"
    if len(source_str) > 1000:
        source_str = source_str[:997] + "..."
    source_label = "Sources" if (sources_list and len(sources_list) > 1) else "Source"

    embed.add_field(name=source_label, value=f"||{source_str}||", inline=True)

    if stats:
        attempts = stats.get("times_attempted", 0)
        solved = stats.get("times_solved", 0)
        solve_rate = stats.get("solve_rate", 0)
        med_rating = stats.get("median_rating", stats.get("average_rating", 0.0))
        rating_count = stats.get("rating_count", 0)

        rating_str = f"{med_rating}/10 ({rating_count})" if rating_count > 0 else "Unrated"
        stats_text = (
            f"Attempted: {attempts} | Solved: {solved} | Solve Rate: {solve_rate}%\n"
            f"Community Rating (Median): {rating_str}"
        )

        embed.add_field(name="Statistics", value=stats_text, inline=False)

    img_ref = problem.get("image_url")
    if img_ref:
        local_path = resolve_local_image(img_ref)
        if local_path:
            embed.set_image(url=f"attachment://{local_path.name}")
        elif str(img_ref).startswith(("http://", "https://")):
            embed.set_image(url=img_ref)

    if is_mp:
        footer_actions = "Select a subpart from the menu or use Prev / Next | Per-part Hint, Submit Answer, View Solution"
    else:
        footer_actions = (
            "Buttons: Hint, Submit Answer, View Solution, Stats, Report, Bookmark, Mark Solved, To-Do, Rate, Next"
            if has_answer
            else "Buttons: Hint, View Solution, Stats, Report, Bookmark, Mark Solved, To-Do, Rate, Next"
        )
    embed.set_footer(text=footer_actions)
    return embed


def part_embed(
    problem: Dict[str, Any],
    part: Dict[str, Any],
    part_index: int,
    total_parts: int,
    status_info: Dict[str, Any] | None = None,
) -> discord.Embed:
    """Build the embed for a specific subpart inside a multi-part problem."""
    lbl = part.get("label") or part.get("part_label") or f"({part_index + 1})"
    pt_type_raw = (part.get("problem_type") or "subjective").lower()
    if is_proof_part(part):
        pt_type_lbl = "Proof / Derivation"
    elif pt_type_raw == "mcq":
        pt_type_lbl = "MCQ"
    elif pt_type_raw == "numerical":
        unit = (part.get("numeric_unit") or "").strip()
        pt_type_lbl = f"Numerical ({unit})" if unit else "Numerical"
    else:
        pt_type_lbl = pt_type_raw.title()

    category_raw = (problem.get("category") or "theory").lower()
    title_prefix = "Experimental Problem" if category_raw == "experimental" else "Problem"
    embed = discord.Embed(
        title=f"{title_prefix} #{problem['id']} — Part {lbl} ({part_index + 1}/{total_parts})",
        color=discord.Color.green() if (status_info and status_info.get("solved")) else (
            discord.Color.teal() if category_raw == "experimental" else discord.Color.blurple()
        ),
    )

    if pt_type_raw == "mcq" and part.get("options"):
        opts = part["options"]
        if isinstance(opts, dict):
            opt_lines = "\n".join(f"**{k})** {v}" for k, v in opts.items())
            embed.description = f"**Options:**\n{opt_lines}"

    embed.add_field(name="Part Type", value=pt_type_lbl, inline=True)
    if part.get("points") is not None:
        embed.add_field(name="Points", value=f"{part['points']:g}", inline=True)
    hints = part.get("hints") or []
    hints_used = (status_info or {}).get("hints_used", 0)
    embed.add_field(name="Hints", value=f"{hints_used}/{len(hints)} viewed", inline=True)

    if status_info and status_info.get("solved"):
        status_txt = "Solved"
    elif status_info and status_info.get("viewed_solution"):
        status_txt = "Solution Viewed"
    elif status_info and status_info.get("attempted"):
        status_txt = f"Attempted ({status_info.get('attempts', 1)})"
    else:
        status_txt = "Unsolved"
    embed.add_field(name="Your Status", value=status_txt, inline=True)

    img_ref = part.get("image_url")
    if img_ref:
        local_path = resolve_local_image(img_ref)
        if local_path:
            embed.set_image(url=f"attachment://{local_path.name}")
        elif str(img_ref).startswith(("http://", "https://")):
            embed.set_image(url=img_ref)

    if is_proof_part(part):
        embed.set_footer(text="Proof / Derivation subpart — use Part Solution to compare | Overview returns to the main statement")
    else:
        embed.set_footer(text="Use Prev / Next or the dropdown to switch parts | Overview returns to the main statement")
    return embed
