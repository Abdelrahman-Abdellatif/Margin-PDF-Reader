"""Builds a small study-guide PDF (original text) with a printed Contents page but no bookmarks.

Used by the tests and for the README screenshots:  python tests/demo_pdf.py examples/demo.pdf
"""
import sys

import pymupdf

W, H = 595, 842
MARGIN = 72

STRUCTURE = [
    ("part", "Part I. Foundations"),
    ("chapter", "1. How Memory Works", [
        ("1.1 Encoding", "When you read something new, your brain does not store a perfect copy. It keeps a "
         "compressed sketch that is linked to things you already know. The more links a new idea has, the "
         "easier it is to find again later. This is why explaining a concept in your own words works so "
         "well: every explanation creates new links."),
        ("1.2 Forgetting", "Forgetting is not a failure of memory but part of how it works. Without review, "
         "most details of a lecture fade within a few days. The good news is that each time you bring an "
         "idea back to mind, it fades more slowly than before."),
    ]),
    ("chapter", "2. Attention", [
        ("2.1 Focus and Distraction", "Attention is a narrow beam, not a floodlight. Switching between "
         "tasks has a cost: after every interruption it takes time to rebuild the picture you were holding "
         "in your head. Short, protected blocks of focus beat long sessions full of small distractions."),
    ]),
    ("part", "Part II. Techniques"),
    ("chapter", "3. Active Recall", [
        ("3.1 Flashcards", "A flashcard asks a question and hides the answer. The effort of retrieving the "
         "answer is what strengthens the memory, so a card you struggle with is doing more work than a card "
         "you find easy. Keep cards small: one idea per card."),
        ("3.2 Practice Testing", "Testing yourself is one of the most reliable ways to learn. Close the book, "
         "write down everything you remember, then open it again and check. The gaps you find show exactly "
         "what to study next."),
    ]),
    ("chapter", "4. Spaced Repetition", [
        ("4.1 Expanding Intervals", "Review a new idea after one day, then after three days, then after a "
         "week, then after a month. Each successful recall lets you wait longer before the next one. "
         "Cramming feels productive, but spacing the same amount of study keeps knowledge for much longer."),
    ]),
    ("chapter", "5. Taking Good Notes", [
        ("5.1 Write Less, Think More", "Good notes are not a transcript. Write down questions, connections "
         "and examples rather than copying sentences. Highlight sparingly: if everything is highlighted, "
         "nothing stands out."),
        ("5.2 Review Your Notes", "Notes are only useful if you come back to them. At the end of each week, "
         "turn your highlights into a few questions and answer them without looking."),
    ]),
    ("back", "Glossary"),
]


def _para(page, y, text, size=11.5):
    r = pymupdf.Rect(MARGIN, y, W - MARGIN, H - MARGIN)
    rc = page.insert_textbox(r, text, fontsize=size, fontname="tiro", lineheight=1.45)
    used = r.height - rc if rc >= 0 else r.height
    return y + used + 10


def build(path):
    doc = pymupdf.open()
    # title page
    p = doc.new_page(width=W, height=H)
    p.insert_text((MARGIN, 300), "A Short Guide to Learning", fontsize=30, fontname="tibo")
    p.insert_text((MARGIN, 340), "How to study well, remember more and stay calm", fontsize=14, fontname="tiro")
    doc.new_page(width=W, height=H)  # contents, filled in at the end

    body_pages, toc_rows = [], []
    for item in STRUCTURE:
        kind, title = item[0], item[1]
        page = doc.new_page(width=W, height=H)
        body_pages.append(page.number)
        printed = len(body_pages)
        if kind == "part":
            page.insert_text((MARGIN, 380), title, fontsize=26, fontname="tibo")
            toc_rows.append((0, title, printed))
            continue
        if kind == "back":
            page.insert_text((MARGIN, 110), title, fontsize=22, fontname="tibo")
            y = 150
            for term, d in (("Active recall", "pulling an idea out of memory instead of re-reading it."),
                            ("Spacing", "spreading reviews out over time."),
                            ("Encoding", "turning what you perceive into a memory.")):
                y = _para(page, y, f"{term}: {d}")
            toc_rows.append((0, title, printed))
            continue
        page.insert_text((MARGIN, 110), title, fontsize=22, fontname="tibo")
        toc_rows.append((1, title, printed))
        y = 150
        y = _para(page, y, "This chapter introduces the main idea and then looks at it from a few angles. "
                  "Read it once quickly, then a second time with a pen in hand.")
        for sec_title, text in item[2]:
            if y > H - 220:
                page = doc.new_page(width=W, height=H)
                body_pages.append(page.number)
                y = 90
            page.insert_text((MARGIN, y + 8), sec_title, fontsize=14, fontname="tibo")
            toc_rows.append((2, sec_title, len(body_pages)))
            y += 28
            y = _para(page, y, text)
            y = _para(page, y, text.split(". ")[0] + ". In practice this means small, regular steps "
                      "rather than rare heroic efforts.")
    # printed page numbers at the bottom of body pages
    for k, pno in enumerate(body_pages, start=1):
        doc[pno].insert_text((W / 2 - 6, H - 40), str(k), fontsize=9, fontname="tiro")
    # the printed contents page
    cp = doc[1]
    cp.insert_text((MARGIN, 110), "Contents", fontsize=24, fontname="tibo")
    y = 160
    for depth, title, printed in toc_rows:
        x = MARGIN + depth * 18
        size = 13 if depth == 0 else (12 if depth == 1 else 11)
        font = "tibo" if depth < 2 else "tiro"
        cp.insert_text((x, y), title, fontsize=size, fontname=font)
        tw = pymupdf.get_text_length(title, fontname=font, fontsize=size)
        dots = "." * max(3, int((W - MARGIN - 30 - x - tw) / 3.2))
        cp.insert_text((x + tw + 6, y), dots, fontsize=size, fontname="tiro")
        cp.insert_text((W - MARGIN - 14, y), str(printed), fontsize=size, fontname="tiro")
        y += 24 if depth == 0 else 20
    doc.set_metadata({"title": "A Short Guide to Learning", "author": "Margin demo"})
    doc.save(path)
    return path


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "demo.pdf")
