from lxml import etree

from s2v.contracts.deck import Slide, TextBlock
from s2v.ingest.analysis import compute_flags, detect_groups
from s2v.ingest.latex import braces_balanced, normalize, to_plain
from s2v.ingest.omml import M_NS, linearize


# ---------------------------------------------------------------- LaTeX normaliser

def test_normalize_unicode_greek_and_operators():
    out = normalize("α + β ≤ ∑ x")
    assert r"\alpha" in out and r"\beta" in out and r"\le" in out and r"\sum" in out


def test_normalize_math_alphanumerics():
    assert "x" in normalize("𝑥 + 𝑦")
    assert "𝑥" not in normalize("𝑥 + 𝑦")


def test_braces_balanced():
    assert braces_balanced(r"\frac{a}{b}")
    assert not braces_balanced(r"\frac{a}{b")
    assert not braces_balanced("}{")
    assert braces_balanced(r"\{ a \}")


def test_to_plain_readable():
    assert to_plain("{x}_{t+1}={x}_{t}+{v}_{t+1}") == "xₜ₊₁ = xₜ + vₜ₊₁"
    assert to_plain(r"\frac{\partial L}{\partial w}") == "(∂ L)/(∂ w)"
    assert to_plain("x^{2}+y^2") == "x² + y²"
    assert "\\" not in to_plain(r"\alpha \cdot \beta_i")


# ---------------------------------------------------------------- OMML fallback converter

def _omml(xml: str):
    return etree.fromstring(f'<m:oMath xmlns:m="{M_NS}">{xml}</m:oMath>')


def test_linearize_fraction_and_subscript():
    el = _omml("<m:f><m:num><m:r><m:t>a</m:t></m:r></m:num><m:den><m:r><m:t>b</m:t></m:r></m:den></m:f>"
               "<m:r><m:t>+</m:t></m:r>"
               "<m:sSub><m:e><m:r><m:t>x</m:t></m:r></m:e><m:sub><m:r><m:t>i</m:t></m:r></m:sub></m:sSub>")
    assert linearize(el) == r"\frac{a}{b}+{x}_{i}"


def test_linearize_nary_sum():
    el = _omml('<m:nary><m:naryPr><m:chr m:val="∑"/></m:naryPr><m:sub><m:r><m:t>i</m:t></m:r></m:sub>'
               "<m:sup><m:r><m:t>n</m:t></m:r></m:sup><m:e><m:r><m:t>x</m:t></m:r></m:e></m:nary>")
    assert linearize(el).startswith(r"\sum_{i}^{n}")


# ---------------------------------------------------------------- flags and groups

def _slide(idx, title, lines):
    return Slide(idx=idx, title=title, text=[TextBlock(id=f"x{idx}.{i}", text=t) for i, t in enumerate(lines)])


def test_low_text_flag():
    assert "low_text" in compute_flags(_slide(1, "Title", ["two words"]))
    assert "low_text" not in compute_flags(_slide(1, "T", ["one two three four five six seven eight nine"]))


def test_step_group_detection_same_title():
    s = [_slide(1, "Algo", ["evaluate every particle", "update personal bests"]),
         _slide(2, "Algo", ["evaluate every particle", "update personal bests", "update global best"]),
         _slide(3, "Algo", ["evaluate every particle", "update personal bests", "update global best", "move"]),
         _slide(4, "Other", ["completely different words here"])]
    detect_groups(s)
    assert [x.step_group for x in s] == ["g1", "g1", "g1", None]


def test_repeat_group_detection():
    s = [_slide(1, "Examples (1/2)", ["apples and pears are fruit"]),
         _slide(2, "Examples (2/2)", ["cars and buses are vehicles"])]
    detect_groups(s)
    assert s[0].repeat_group == s[1].repeat_group == "r1"
    assert s[0].step_group is None


# ---------------------------------------------------------------- PPTX extraction (synthetic deck)

def test_pptx_ingest(ingested):
    deck = ingested.deck_data()
    assert len(deck.slides) == 10
    assert deck.slide(10).images and "image_dominant" in deck.slide(10).flags
    assert deck.slide(4).hidden
    s2 = deck.slide(2)
    assert s2.title == "Why swarms?"
    assert len(s2.text) == 4
    assert "birds" in s2.notes
    eq = deck.slide(3).equations
    assert len(eq) == 1 and "x" in eq[0].latex and "t+1" in eq[0].latex.replace(" ", "")  # pandoc spaces ops
    t = deck.slide(5).tables[0]
    assert t.rows[0] == ["Parameter", "Symbol", "Typical value"]
    assert [deck.slide(i).step_group for i in (6, 7, 8)] == ["g1"] * 3
    assert (ingested.root / "ingest" / "coverage.md").exists()


def test_digest(ingested):
    d = ingested.p("digest.md").read_text()
    assert "## 2 Why swarms?" in d
    assert "Hidden backup slide" not in d
    assert "[group: g1]" in d
    assert "eq e3.1" in d


def test_pdf_ingest(decks, tmp_path):
    from s2v.ingest import run_ingest
    from s2v.workspace import Workspace
    ws = Workspace("gd-demo", root=tmp_path)
    ws.init(decks["pdf"])
    run_ingest(ws)
    deck = ws.deck_data()
    assert len(deck.slides) == 4
    assert deck.slide(2).title == "The idea"
    texts = [t.text for t in deck.slide(2).text]
    assert any("Step downhill" in t for t in texts)
    # repeated footer stripped (F9)
    assert not any("Optimisation 101" == t for t in texts)
