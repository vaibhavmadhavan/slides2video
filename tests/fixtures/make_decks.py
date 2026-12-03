"""Synthetic decks for tests (no university material in git, evaluation.md §1)."""
from __future__ import annotations

from pathlib import Path

from lxml import etree

OMML_VELOCITY = """
<a14:m xmlns:a14="http://schemas.microsoft.com/office/drawing/2010/main"
       xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
  <m:oMathPara><m:oMath>
    <m:sSub><m:e><m:r><m:t>x</m:t></m:r></m:e><m:sub><m:r><m:t>t+1</m:t></m:r></m:sub></m:sSub>
    <m:r><m:t>=</m:t></m:r>
    <m:sSub><m:e><m:r><m:t>x</m:t></m:r></m:e><m:sub><m:r><m:t>t</m:t></m:r></m:sub></m:sSub>
    <m:r><m:t>+</m:t></m:r>
    <m:sSub><m:e><m:r><m:t>v</m:t></m:r></m:e><m:sub><m:r><m:t>t+1</m:t></m:r></m:sub></m:sSub>
  </m:oMath></m:oMathPara>
</a14:m>
"""


def make_pptx(path: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    # 1 title
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "Particle Swarm Optimisation"
    s.placeholders[1].text = "Lecture 4: swarm intelligence"
    # 2 bullets with notes
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Why swarms?"
    tf = s.placeholders[1].text_frame
    tf.text = "Many simple agents share what they find"
    for t in ["Each particle remembers its own best position", "The swarm shares the best position found so far",
              "No gradients are needed"]:
        p = tf.add_paragraph()
        p.text = t
    s.notes_slide.notes_text_frame.text = ("Think of birds looking for food. Each bird remembers where it found the "
                                           "most food and the flock shares the best spot. Exam next week.")
    # 3 equation (OMML) + text
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Position update"
    tb = s.shapes.add_textbox(Inches(1), Inches(2), Inches(10), Inches(1))
    tb.text_frame.text = "Each particle moves by its new velocity"
    eqbox = s.shapes.add_textbox(Inches(2), Inches(3.5), Inches(8), Inches(1.5))
    para = eqbox.text_frame.paragraphs[0]._p
    para.append(etree.fromstring(OMML_VELOCITY))
    s.notes_slide.notes_text_frame.text = "The new position is the old position plus the new velocity."
    # 4 hidden slide
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Hidden backup slide"
    s.placeholders[1].text = "Should never appear"
    s._element.set("show", "0")
    # 5 table
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Parameter settings"
    rows, cols = 3, 3
    tbl = s.shapes.add_table(rows, cols, Inches(1), Inches(2), Inches(8), Inches(2)).table
    data = [["Parameter", "Symbol", "Typical value"], ["Inertia", "w", "0.7"], ["Cognitive", "c1", "1.5"]]
    for r in range(rows):
        for c in range(cols):
            tbl.cell(r, c).text = data[r][c]
    # 6-8 step run (same title, high overlap)
    for k in range(3):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = "One iteration"
        tf = s.placeholders[1].text_frame
        lines = ["Evaluate every particle", "Update personal bests", "Update the global best",
                 "Move every particle"][: k + 2]
        tf.text = lines[0]
        for t in lines[1:]:
            tf.add_paragraph().text = t
    # 9 references
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Reading"
    s.placeholders[1].text = "Kennedy and Eberhart 1995"
    # 10 figure slide (image_dominant)
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "A swarm in motion"
    fig = path.with_name(path.stem + "_fig.png")
    _swarm_png(fig)
    s.shapes.add_picture(str(fig), Inches(1.5), Inches(1.6), Inches(10), Inches(5.4))
    prs.save(path)
    return path


def _swarm_png(path: Path) -> Path:
    """A simple figure: two clusters of particles and a star at the best point."""
    import random
    from PIL import Image, ImageDraw
    rnd = random.Random(7)
    im = Image.new("RGB", (1000, 540), "white")
    d = ImageDraw.Draw(im)
    for cx, cy, col in [(260, 270, (40, 90, 200)), (720, 250, (200, 80, 40))]:
        for _ in range(25):
            x, y = cx + rnd.gauss(0, 60), cy + rnd.gauss(0, 50)
            d.ellipse([x - 8, y - 8, x + 8, y + 8], fill=col)
    d.polygon([(720, 210), (732, 240), (765, 240), (738, 258), (748, 290), (720, 270), (692, 290), (702, 258),
               (675, 240), (708, 240)], fill=(240, 190, 0))
    im.save(path)
    return path


def make_pdf(path: Path, pages: int = 4) -> Path:
    import pymupdf as fitz
    doc = fitz.open()
    content = [
        ("Gradient Descent", ["A short tour of the basic method", "Course: Optimisation 101"]),
        ("The idea", ["Start from a guess", "Look at the slope", "Step downhill", "Repeat until the steps get small"]),
        ("Step size", ["A large step can overshoot the minimum", "A small step is slow but safe"]),
        ("Summary", ["Follow the negative gradient", "Choose the step size with care"]),
    ][:pages]
    for title, lines in content:
        page = doc.new_page(width=960, height=540)
        page.insert_text((60, 90), title, fontsize=36, fontname="helv")
        y = 170
        for ln in lines:
            page.insert_text((80, y), "• " + ln, fontsize=22, fontname="helv")
            y += 44
        page.insert_text((60, 520), "Optimisation 101", fontsize=10, fontname="helv")
    doc.save(path)
    return path
