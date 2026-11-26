"""Simulate a user marking up a drawing PDF (for tests): circles / rectangles with comments.

    python fake_markup.py <in.pdf> <out.pdf> "x0,y0,x1,y1|comment" ["circle"|"square"|"flat"] ...

Boxes are SHEET mm (x right, y up). Annotations are authored as 'user', like a PDF viewer would.
"flat" imitates Edge / Chrome: a red pen ring drawn INTO the page, every annotation (our CNC circles)
baked into the page, and the metadata (our calibration) dropped.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import pymupdf
import pdfout


def mark(src, dst, marks):
    c = pdfout.read_meta(src)
    doc = pymupdf.open(src)
    page = doc[0]
    flat = False
    for box, comment, kind in marks:
        ax, ay = pdfout.to_page(c, box[0], box[3])
        bx, by = pdfout.to_page(c, box[2], box[1])
        r = pymupdf.Rect(ax * pdfout.PT, ay * pdfout.PT, bx * pdfout.PT, by * pdfout.PT)
        if kind == "flat":
            page.draw_oval(r, color=(0.92, 0.26, 0.21), width=2.5)
            flat = True
            continue
        a = page.add_circle_annot(r) if kind == "circle" else page.add_rect_annot(r)
        a.set_colors(stroke=(0, 0, 1))
        a.set_info(title="user", content=comment)
        a.update()
    if flat:
        doc.bake()
        doc.set_metadata({})
    doc.save(dst)
    return dst


if __name__ == "__main__":
    items, kind = [], "circle"
    for a in sys.argv[3:]:
        if a in ("circle", "square", "flat"):
            kind = a
            continue
        b, cm = a.split("|", 1)
        items.append(([float(x) for x in b.split(",")], cm, kind))
    print(mark(sys.argv[1], sys.argv[2], items))
