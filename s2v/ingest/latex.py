"""Equation normaliser and compile check (F5).

- Unicode symbols -> LaTeX commands (∇ -> \\nabla, θ -> \\theta, …)
- Mathematical alphanumerics (𝑥, 𝐯) -> ASCII
- Letter-by-letter runs like \\mathbf{m}\\mathbf{a}\\mathbf{x} -> \\max
- Compile check in batches with the same preamble Manim uses; failures are bisected.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path

from ..util import atomic_write_json, read_json, sha256_text, which

UNICODE_MAP = {
    # Greek lower
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta", "ε": r"\varepsilon", "ϵ": r"\epsilon",
    "ζ": r"\zeta", "η": r"\eta", "θ": r"\theta", "ϑ": r"\vartheta", "ι": r"\iota", "κ": r"\kappa",
    "λ": r"\lambda", "μ": r"\mu", "ν": r"\nu", "ξ": r"\xi", "π": r"\pi", "ϖ": r"\varpi", "ρ": r"\rho",
    "ϱ": r"\varrho", "σ": r"\sigma", "ς": r"\varsigma", "τ": r"\tau", "υ": r"\upsilon", "ϕ": r"\phi",
    "φ": r"\varphi", "χ": r"\chi", "ψ": r"\psi", "ω": r"\omega",
    # Greek upper
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda", "Ξ": r"\Xi", "Π": r"\Pi",
    "Σ": r"\Sigma", "Υ": r"\Upsilon", "Φ": r"\Phi", "Ψ": r"\Psi", "Ω": r"\Omega",
    # operators and relations
    "∇": r"\nabla", "∂": r"\partial", "∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∮": r"\oint",
    "∞": r"\infty", "≤": r"\leq", "≥": r"\geq", "≠": r"\neq", "≈": r"\approx", "≡": r"\equiv",
    "∼": r"\sim", "≃": r"\simeq", "∝": r"\propto", "×": r"\times", "·": r"\cdot", "⋅": r"\cdot",
    "∗": "*", "∘": r"\circ", "÷": r"\div", "±": r"\pm", "∓": r"\mp", "−": "-", "–": "-",
    "∈": r"\in", "∉": r"\notin", "∋": r"\ni", "⊂": r"\subset", "⊆": r"\subseteq", "⊃": r"\supset",
    "⊇": r"\supseteq", "∪": r"\cup", "∩": r"\cap", "∅": r"\emptyset", "∀": r"\forall", "∃": r"\exists",
    "¬": r"\neg", "∧": r"\wedge", "∨": r"\vee", "⊕": r"\oplus", "⊗": r"\otimes", "⊤": r"\top",
    "⊥": r"\perp", "→": r"\to", "←": r"\leftarrow", "↔": r"\leftrightarrow", "⇒": r"\Rightarrow",
    "⇐": r"\Leftarrow", "⇔": r"\Leftrightarrow", "↦": r"\mapsto", "√": r"\sqrt", "‖": r"\|",
    "…": r"\ldots", "⋯": r"\cdots", "⋮": r"\vdots", "⋱": r"\ddots", "′": "'", "″": "''",
    "⟨": r"\langle", "⟩": r"\rangle", "⌊": r"\lfloor", "⌋": r"\rfloor", "⌈": r"\lceil", "⌉": r"\rceil",
    "ℝ": r"\mathbb{R}", "ℕ": r"\mathbb{N}", "ℤ": r"\mathbb{Z}", "ℚ": r"\mathbb{Q}", "ℂ": r"\mathbb{C}",
    "ℓ": r"\ell", "ℏ": r"\hbar", "°": r"^{\circ}", "\u00a0": " ", "\u2009": " ", "\u200b": "",
}

OPERATORS = ["arg", "max", "min", "argmax", "argmin", "log", "ln", "exp", "sin", "cos", "tan", "sec",
             "csc", "cot", "sinh", "cosh", "tanh", "lim", "sup", "inf", "det", "dim", "ker", "deg",
             "gcd", "Pr", "mod", "tr", "diag", "sgn", "softmax"]
BUILTIN_OPS = {"arg", "max", "min", "log", "ln", "exp", "sin", "cos", "tan", "sec", "csc", "cot",
               "sinh", "cosh", "tanh", "lim", "sup", "inf", "det", "dim", "ker", "deg", "gcd", "Pr"}

_RUN = re.compile(r"((?:\\(mathbf|mathrm|mathit|boldsymbol|textbf|text)\{[A-Za-z]\}\s*){2,})")
_ONE = re.compile(r"\\(mathbf|mathrm|mathit|boldsymbol|textbf|text)\{([A-Za-z])\}")
_WORD_CMD = re.compile(r"\\(mathrm|text|operatorname|mathit)\{([A-Za-z]+)\}")


def _alnum_to_ascii(ch: str) -> str:
    if 0x1D400 <= ord(ch) <= 0x1D7FF:
        return unicodedata.normalize("NFKC", ch)
    return ch


def _op(word: str) -> str:
    if word in BUILTIN_OPS:
        return "\\" + word
    if word in ("argmax", "argmin"):
        return rf"\operatorname*{{{word}}}"
    return rf"\operatorname{{{word}}}"


def normalize(latex: str) -> str:
    s = "".join(_alnum_to_ascii(c) for c in latex)
    out = []
    for i, ch in enumerate(s):
        rep = UNICODE_MAP.get(ch)
        if rep is None:
            out.append(ch)
            continue
        out.append(rep)
        nxt = s[i + 1] if i + 1 < len(s) else ""
        if rep.startswith("\\") and rep[-1].isalpha() and nxt.isalpha():
            out.append(" ")
    s = "".join(out)

    def merge_run(m: re.Match) -> str:
        cmds = _ONE.findall(m.group(1))
        kinds = {k for k, _ in cmds}
        word = "".join(c for _, c in cmds)
        if word in OPERATORS:
            return _op(word) + " "
        if len(kinds) == 1:
            return rf"\{kinds.pop()}{{{word}}}"
        return m.group(1)

    s = _RUN.sub(merge_run, s)
    s = _WORD_CMD.sub(lambda m: _op(m.group(2)) if m.group(2) in OPERATORS else m.group(0), s)
    s = re.sub(r"(\\operatorname\*?\{[a-z]+\}|\\[a-z]+) +(?=[\^_{(\[])", r"\1", s)
    s = re.sub(r"[ \t]+", " ", s).strip()
    if s.startswith("$") and s.endswith("$"):
        s = s.strip("$").strip()
    s = re.sub(r"^\\\[|\\\]$", "", s).strip()
    s = re.sub(r"^\\\(|\\\)$", "", s).strip()
    return s


def braces_balanced(s: str) -> bool:
    depth = 0
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0


# ---------------------------------------------------------------- compile check

def preamble() -> str:
    """Same preamble as Manim's default TexTemplate, so 'compiles' means 'renders in MathTex'."""
    try:
        from manim import TexTemplate
        return TexTemplate().preamble
    except Exception:
        return ("\\usepackage[english]{babel}\n\\usepackage{amsmath}\n\\usepackage{amssymb}\n"
                "\\usepackage{dsfont}\n\\usepackage{setspace}\n\\usepackage{tipa}\n\\usepackage{relsize}\n"
                "\\usepackage{textcomp}\n\\usepackage{mathrsfs}\n\\usepackage{calligra}\n"
                "\\usepackage{wasysym}\n\\usepackage{ragged2e}\n\\usepackage{physics}\n"
                "\\usepackage{xcolor}\n\\usepackage{microtype}")


def _doc(eqs: list[str]) -> str:
    body = "\n\n".join(f"\\begin{{align*}}{e}\\end{{align*}}" for e in eqs)
    return f"\\documentclass[preview]{{standalone}}\n{preamble()}\n\\begin{{document}}\n{body}\n\\end{{document}}\n"


def _compiles_batch(eqs: list[str], latex_bin: str) -> bool:
    with tempfile.TemporaryDirectory() as d:
        Path(d, "x.tex").write_text(_doc(eqs))
        try:
            p = subprocess.run([latex_bin, "-interaction=nonstopmode", "-halt-on-error", "x.tex"],
                               cwd=d, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return False
        return p.returncode == 0


def check_compiles(eqs: list[str], cache_file: Path | None = None) -> list[bool | None]:
    """Returns compile result per equation; None for all if no LaTeX is installed."""
    latex_bin = which("latex")
    if not latex_bin:
        return [None] * len(eqs)
    cache = read_json(cache_file) if cache_file and cache_file.exists() else {}
    keys = [sha256_text(e)[:16] for e in eqs]
    todo = sorted({i for i, k in enumerate(keys) if k not in cache}, key=lambda i: i)
    unique: dict[str, str] = {}
    for i in todo:
        unique.setdefault(keys[i], eqs[i])
    items = list(unique.items())

    def solve(batch: list[tuple[str, str]]):
        if not batch:
            return
        ok = all(braces_balanced(e) for _, e in batch) and _compiles_batch([e for _, e in batch], latex_bin)
        if ok:
            for k, _ in batch:
                cache[k] = True
        elif len(batch) == 1:
            cache[batch[0][0]] = False
        else:
            mid = len(batch) // 2
            solve(batch[:mid])
            solve(batch[mid:])

    for i in range(0, len(items), 40):
        solve(items[i:i + 40])
    if cache_file:
        atomic_write_json(cache_file, cache)
    return [cache.get(k) for k in keys]


# ---------------------------------------------------------------- LaTeX -> readable plain text

_GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
          "eta": "η", "theta": "θ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
          "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ",
          "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Pi": "Π", "Sigma": "Σ",
          "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω"}
_SYMS = {"cdot": "·", "times": "×", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "neq": "≠", "approx": "≈",
         "in": "∈", "sum": "∑", "prod": "∏", "int": "∫", "partial": "∂", "nabla": "∇", "infty": "∞",
         "rightarrow": "→", "to": "→", "leftarrow": "←", "pm": "±", "sqrt": "√", "forall": "∀", "exists": "∃",
         "ldots": "…", "cdots": "⋯", "min": "min", "max": "max", "log": "log", "exp": "exp", "sin": "sin",
         "cos": "cos", "arg": "arg"}
_SUB = str.maketrans("0123456789+-=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ")
_SUP = str.maketrans("0123456789+-=()in", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁱⁿ")


def _script(body: str, table: dict, mark: str) -> str:
    t = body.translate(table)
    if all(ch != o for ch, o in zip(t, body)) or len(body) == 0:
        return t
    return f"{mark}({body})" if len(body) > 1 else mark + body


def to_plain(latex: str) -> str:
    """Best-effort readable text for an equation shown without LaTeX (fallback scenes)."""
    s = latex.replace("$", "")
    s = re.sub(r"\\(?:left|right|big|Big|bigg|Bigg)([()\[\]|.]|\\[{}])", r"\1", s)
    s = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", s)
    s = re.sub(r"\\(?:mathrm|mathbf|mathit|text|operatorname|boldsymbol|vec|hat|bar|tilde)\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\([A-Za-z]+)", lambda m: _GREEK.get(m.group(1), _SYMS.get(m.group(1), m.group(1))), s)
    s = s.replace(r"\{", "{").replace(r"\}", "}").replace(r"\,", " ").replace(r"\;", " ").replace("\\\\", "; ")
    for _ in range(3):
        s = re.sub(r"_\{([^{}]*)\}", lambda m: _script(m.group(1).replace(" ", ""), _SUB, "_"), s)
        s = re.sub(r"\^\{([^{}]*)\}", lambda m: _script(m.group(1).replace(" ", ""), _SUP, "^"), s)
        s = re.sub(r"_([A-Za-z0-9])", lambda m: _script(m.group(1), _SUB, "_"), s)
        s = re.sub(r"\^([A-Za-z0-9])", lambda m: _script(m.group(1), _SUP, "^"), s)
        s = re.sub(r"\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\s*([=<>≤≥≠≈+])\s*", r" \1 ", s)
    return " ".join(s.split())



def latex_available() -> bool:
    """MathTex needs latex and dvisvgm. Without them, maths is shown as plain text or by slide fallback."""
    import os
    if os.environ.get("S2V_NO_LATEX"):       # tests / forcing the no-LaTeX path
        return False
    return which("latex") is not None and which("dvisvgm") is not None
