"""OMML (native PowerPoint equations) -> LaTeX via pandoc (F4).

All equations of a deck go into one minimal .docx, one paragraph each between marker paragraphs,
so pandoc runs once per deck. Without pandoc, a crude text linearisation is used and the
compile check / review decide whether it is usable.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from lxml import etree

from ..util import which

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_CT = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
       '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
       '<Default Extension="xml" ContentType="application/xml"/>'
       '<Override PartName="/word/document.xml" '
       'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
       '</Types>')
_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
         'Target="word/document.xml"/></Relationships>')


def _marker(i: int) -> str:
    return f'<w:p><w:r><w:t>S2VEQ{i:05d}</w:t></w:r></w:p>'


def _docx(omml_elems: list[etree._Element]) -> bytes:
    paras = []
    for i, el in enumerate(omml_elems):
        paras.append(_marker(i))
        xml = etree.tostring(el, encoding="unicode")
        if el.tag == f"{{{M_NS}}}oMathPara":
            paras.append(f"<w:p>{xml}</w:p>")
        else:
            paras.append(f"<w:p>{xml}</w:p>")
    paras.append(_marker(len(omml_elems)))
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document xmlns:w="{W_NS}" xmlns:m="{M_NS}"><w:body>{"".join(paras)}</w:body></w:document>')
    with tempfile.SpooledTemporaryFile() as buf:
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", _CT)
            z.writestr("_rels/.rels", _RELS)
            z.writestr("word/document.xml", doc)
        buf.seek(0)
        return buf.read()


def _m(tag: str) -> str:
    return f"{{{M_NS}}}{tag}"


NARY = {"∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∬": r"\iint", "∮": r"\oint", "⋃": r"\bigcup", "⋂": r"\bigcap"}
ACCENT = {"̂": r"\hat", "̃": r"\tilde", "̄": r"\bar", "⃗": r"\vec", "̇": r"\dot", "̈": r"\ddot"}


def _attr(el, path: str, default: str | None = None) -> str | None:
    node = el.find(path)
    if node is None:
        return default
    return node.get(_m("val"), default)


def _conv(el) -> str:
    """Small OMML -> LaTeX converter used when pandoc is missing (covers common structures)."""
    if el is None:
        return ""
    tag = etree.QName(el).localname
    kids = lambda name: _conv(el.find(_m(name)))  # noqa: E731
    if tag in ("oMathPara", "oMath", "e", "num", "den", "sub", "sup", "deg", "lim", "fName"):
        return "".join(_conv(c) for c in el if etree.QName(c).localname not in ("oMathParaPr", "argPr", "ctrlPr"))
    if tag == "r":
        return "".join(t.text or "" for t in el.iter(_m("t")))
    if tag == "f":
        return rf"\frac{{{kids('num')}}}{{{kids('den')}}}"
    if tag == "sSub":
        return f"{{{kids('e')}}}_{{{kids('sub')}}}"
    if tag == "sSup":
        return f"{{{kids('e')}}}^{{{kids('sup')}}}"
    if tag == "sSubSup":
        return f"{{{kids('e')}}}_{{{kids('sub')}}}^{{{kids('sup')}}}"
    if tag == "rad":
        deg = kids("deg")
        return rf"\sqrt[{deg}]{{{kids('e')}}}" if deg.strip() else rf"\sqrt{{{kids('e')}}}"
    if tag == "d":
        beg = _attr(el, f"{_m('dPr')}/{_m('begChr')}", "(")
        end = _attr(el, f"{_m('dPr')}/{_m('endChr')}", ")")
        sep = _attr(el, f"{_m('dPr')}/{_m('sepChr')}", ",")
        inner = sep.join(_conv(e) for e in el.findall(_m("e")))
        b = {"{": r"\{", "|": "|", "‖": r"\|", "": "."}.get(beg, beg)
        e = {"}": r"\}", "|": "|", "‖": r"\|", "": "."}.get(end, end)
        return rf"\left{b}{inner}\right{e}"
    if tag == "nary":
        ch = _attr(el, f"{_m('naryPr')}/{_m('chr')}", "∫")
        op = NARY.get(ch, ch)
        sub, sup = kids("sub"), kids("sup")
        return op + (f"_{{{sub}}}" if sub.strip() else "") + (f"^{{{sup}}}" if sup.strip() else "") + " " + kids("e")
    if tag == "func":
        name = kids("fName").strip()
        return (f"\\{name}" if name in ("sin", "cos", "tan", "log", "ln", "exp", "max", "min") else
                rf"\operatorname{{{name}}}") + " " + kids("e")
    if tag == "limLow":
        return f"{kids('e')}_{{{kids('lim')}}}"
    if tag == "limUpp":
        return f"{kids('e')}^{{{kids('lim')}}}"
    if tag == "acc":
        ch = _attr(el, f"{_m('accPr')}/{_m('chr')}", "̂")
        return f"{ACCENT.get(ch, r'hat')}{{{kids('e')}}}"
    if tag == "bar":
        return rf"\overline{{{kids('e')}}}"
    if tag == "m":
        rows = [" & ".join(_conv(e) for e in mr.findall(_m("e"))) for mr in el.findall(_m("mr"))]
        return r"\begin{matrix}" + r" \\ ".join(rows) + r"\end{matrix}"
    if tag in ("box", "borderBox", "groupChr"):
        return kids("e")
    if tag.endswith("Pr"):
        return ""
    return "".join(_conv(c) for c in el)


def linearize(el: etree._Element) -> str:
    """Fallback without pandoc."""
    try:
        return _conv(el)
    except Exception:
        return "".join(t.text or "" for t in el.iter(f"{{{M_NS}}}t"))


_MATH = re.compile(r"\\\[(.*?)\\\]|\\\((.*?)\\\)|\$\$(.*?)\$\$|\$(.*?)\$", re.S)


def omml_to_latex(omml_elems: list[etree._Element]) -> list[str]:
    if not omml_elems:
        return []
    pandoc = which("pandoc")
    if not pandoc:
        return [linearize(e) for e in omml_elems]
    with tempfile.TemporaryDirectory() as d:
        src = Path(d, "eqs.docx")
        src.write_bytes(_docx(omml_elems))
        try:
            p = subprocess.run([pandoc, "-f", "docx", "-t", "latex", "--wrap=none", str(src)],
                               capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            return [linearize(e) for e in omml_elems]
    if p.returncode != 0:
        return [linearize(e) for e in omml_elems]
    out = p.stdout
    results = []
    for i, el in enumerate(omml_elems):
        a = out.find(f"S2VEQ{i:05d}")
        b = out.find(f"S2VEQ{i + 1:05d}")
        chunk = out[a + 10:b] if a >= 0 and b > a else ""
        found = [next(g for g in m.groups() if g is not None) for m in _MATH.finditer(chunk)]
        results.append(" ".join(f.strip() for f in found) if found else linearize(el))
    return results


def find_omml(xml_root: etree._Element) -> list[tuple[etree._Element, bool]]:
    """Math elements in document order: (element, display). oMath inside oMathPara is not repeated."""
    found = []
    for el in xml_root.iter(f"{{{M_NS}}}oMathPara", f"{{{M_NS}}}oMath"):
        if el.tag == f"{{{M_NS}}}oMath" and el.getparent() is not None and \
                el.getparent().tag == f"{{{M_NS}}}oMathPara":
            continue
        found.append((el, el.tag == f"{{{M_NS}}}oMathPara"))
    return found
