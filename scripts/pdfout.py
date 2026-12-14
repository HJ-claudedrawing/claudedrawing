"""PDF output: print with 'Microsoft Print to PDF', sheet<->PDF calibration, PNG crops, red-circle notes.

    python pdfout.py print  <drawing.SLDDRW> <out.pdf>
    python pdfout.py render <file.pdf> <out.png> [dpi] [x0 y0 x1 y1] [--page N]   (clip in SHEET mm, y up; N from 1)
    python pdfout.py calib  <file.pdf>

Why print instead of SaveAs(.pdf): a background SolidWorks instance drops dimensions, tables and
title-block text from SaveAs PDF. Printing after re-opening with UserControlBackground=True works.

Calibration (sheet mm, x right / y up -> page mm, x right / y down):
    px = ox + s * x,   py = oy - s * y
Printing uses ScaleToFit, which scales the sheet uniformly and centres it; that gives s, ox, oy
analytically. The result is checked against the printed positions of the drawing's notes and
stored in the PDF metadata (keywords "claudedrawing:{json}") so a PDF that comes back with the
user's markup still carries its own calibration.

A drawing with several sheets prints one page per sheet, in sheet order. All sheets must have the same
size: one calibration serves every page. Page indices in the code are 0-based (page 0 = sheet 1).
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np
from swconn import G, E, ivec, get_sw, open_readonly, activate, close, close_drawings, live

PT = 72 / 25.4
META_KEY = "claudedrawing:"
ISO = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}


def paper_for(sheet_w, sheet_h):
    """smallest ISO landscape sheet that holds the drawing sheet"""
    for name in ("A4", "A3", "A2", "A1", "A0"):
        w, h = ISO[name]
        if sheet_w <= w + 0.5 and sheet_h <= h + 0.5:
            return name
    return "A0"


def paper_code(printer, name):
    """Windows paper id for an ISO size on this printer (from the driver's own list)."""
    import win32print
    try:
        ids = win32print.DeviceCapabilities(printer, "", 2)            # DC_PAPERS
        names = win32print.DeviceCapabilities(printer, "", 16)         # DC_PAPERNAMES
    except Exception:
        ids, names = [], []
    for i, n in zip(ids or [], names or []):
        nn = str(n).replace(" ", "").upper()
        if nn == name or nn == "ISO" + name or nn.startswith(name + "(") or nn == name + "SIZE":
            return int(i)
    return {"A4": 9, "A3": 8, "A2": 66, "A1": 170, "A0": 171}[name]


def sheet_notes(d):
    """(text, extent mm [x0,y0,x1,y1]) of every non-empty note on the sheet and in the views"""
    out = []
    v = G(d, "GetFirstView")
    while v is not None:
        for n in (G(v, "GetNotes") or []):
            try:
                t = (G(n, "GetText") or "").strip()
                ext = G(n, "GetExtent")
                if t and ext:
                    e = np.array(ext) * 1000
                    out.append((t, [e[0], e[1], e[3], e[4]]))
            except Exception:
                pass
        v = G(v, "GetNextView")
    return out


def analytic_calib(sheet_w, sheet_h, page_w, page_h):
    s = min(page_w / sheet_w, page_h / sheet_h)
    return {"s": s, "ox": (page_w - s * sheet_w) / 2, "oy": page_h - (page_h - s * sheet_h) / 2,
            "sheet": [sheet_w, sheet_h], "page": [page_w, page_h]}


def to_page(c, x, y):
    return c["ox"] + c["s"] * x, c["oy"] - c["s"] * y


def to_sheet(c, px, py):
    return (px - c["ox"]) / c["s"], (c["oy"] - py) / c["s"]


def check_calib(page, c, notes):
    """compare predicted note boxes with where their first word was printed; returns residual mm list"""
    res = []
    for text, ext in notes:
        word = text.splitlines()[0].strip().split()[0] if text.strip() else ""
        if len(word) < 2:
            continue
        hits = page.search_for(word)
        if not hits:
            continue
        px0, py_top = to_page(c, ext[0], ext[3])
        best = min(hits, key=lambda r: abs(r.x0 / PT - px0) + abs(r.y0 / PT - py_top))
        res.append((word, round(best.x0 / PT - px0, 2), round(best.y0 / PT - py_top, 2)))
    return res


def write_meta(pdf, info):
    import pymupdf
    doc = pymupdf.open(pdf)
    md = doc.metadata or {}
    md["keywords"] = META_KEY + json.dumps(info, ensure_ascii=False)
    md["creator"] = "claudedrawing"
    doc.set_metadata(md)
    tmp = pdf + ".tmp"
    doc.save(tmp, garbage=1, deflate=True)
    doc.close()
    os.replace(tmp, pdf)


def read_meta(pdf):
    import pymupdf
    doc = pymupdf.open(pdf)
    kw = (doc.metadata or {}).get("keywords") or ""
    doc.close()
    if kw.startswith(META_KEY):
        return json.loads(kw[len(META_KEY):])
    return None


def print_pdf(sw, drawing, pdf, printer="Microsoft Print to PDF", extra_meta=None, keep_open=False):
    """Print every sheet of a saved drawing to PDF (one page per sheet). Returns the calibration dict, or
    (calibration, open drawing) with keep_open=True (finalize reads the inventory from the same open; the
    caller closes it)."""
    with live(sw):                               # a few calls; printing and note extents as SW does them
        return _print_pdf(sw, drawing, pdf, printer, extra_meta, keep_open)


def _pdf_done(pdf, last, stable):
    """(size, stable count, done): the printer driver has finished the file when its size has not changed for
    3 polls (0.6 s), it ends with %%EOF and it opens as a PDF"""
    if not os.path.exists(pdf):
        return -1, 0, False
    s = os.path.getsize(pdf)
    stable = stable + 1 if s == last and s > 2000 else 0
    if stable < 3:
        return s, stable, False
    try:
        with open(pdf, "rb") as f:
            f.seek(max(0, s - 1024))
            if b"%%EOF" not in f.read():
                return s, stable, False
        import pymupdf
        with pymupdf.open(pdf) as doc:
            return s, stable, doc.page_count > 0
    except Exception:
        return s, stable, False


def _print_pdf(sw, drawing, pdf, printer, extra_meta, keep_open=False):
    import pymupdf
    close_drawings(sw)
    sw.UserControlBackground = True
    d = open_readonly(sw, drawing)
    activate(sw, d)
    G(d, "ForceRebuild3", False)
    sw.UserControlBackground = False
    G(d, "GraphicsRedraw2")
    time.sleep(1)
    names = list(G(d, "GetSheetNames") or [])
    if len(names) > 1 and G(G(d, "GetCurrentSheet"), "GetName") != names[0]:
        G(d, "ActivateSheet", names[0])              # the calibration check reads sheet 1's notes
    sizes = []
    for nm in names or [None]:
        sh = G(d, "Sheet", nm) if nm else G(d, "GetCurrentSheet")
        pr = list(G(sh, "GetProperties2"))
        sizes.append((round(pr[5] * 1000, 1), round(pr[6] * 1000, 1)))
    if len(set(sizes)) > 1:
        close(sw, d)
        raise RuntimeError("sheets of different sizes %s: one PDF calibration needs one sheet size" % dict(zip(names, sizes)))
    sheet_w, sheet_h = sizes[0]
    paper = paper_for(sheet_w, sheet_h)
    notes = sheet_notes(d)
    ps = G(d, "PageSetup")
    ps.Orientation = 2
    ps.PrinterPaperSize = paper_code(printer, paper)
    ps.ScaleToFit = True
    ps.DrawingColor = 3
    if os.path.exists(pdf):
        os.remove(pdf)
    n = max(len(names), 1)
    G(d, "Extension").PrintOut3(ivec([1, n] if n > 1 else [1]), 1, True, printer, pdf, False)   # page range 1..n
    last, stable, end = -1, 0, time.monotonic() + 120
    while time.monotonic() < end:
        time.sleep(0.2)
        last, stable, done = _pdf_done(pdf, last, stable)
        if done:
            break
    if not keep_open:
        close(sw, d)
    if not os.path.exists(pdf):
        raise RuntimeError("printing produced no PDF")
    doc = pymupdf.open(pdf)
    page = doc[0]
    pw, ph = page.rect.width / PT, page.rect.height / PT
    c = analytic_calib(sheet_w, sheet_h, pw, ph)
    res = check_calib(page, c, notes)
    pages = doc.page_count
    doc.close()
    if pages != n:
        print("!! the PDF has %d pages for %d sheets" % (pages, n))
    c["pages"] = pages
    c["sheets"] = n
    if n > 1:
        c["sheet_names"] = names
    c["paper"] = paper
    c["residual_mm"] = res
    c["drawing"] = os.path.abspath(drawing)
    if extra_meta:
        c.update(extra_meta)
    bad = [r for r in res if abs(r[1]) > 3 or abs(r[2]) > 3]
    if res and len(bad) > len(res) / 2:
        print("!! calibration check: printed notes are off by more than 3 mm:", bad[:5])
    write_meta(pdf, c)
    return (c, d) if keep_open else c


def render(pdf, png, dpi=100, clip=None, page=0):
    """clip = (x0, y0, x1, y1) in SHEET mm (y up). Uses the calibration stored in the PDF. page: 0-based"""
    import pymupdf
    c = read_meta(pdf)
    doc = pymupdf.open(pdf)
    pg = doc[page]
    if clip and c:
        ax, ay = to_page(c, clip[0], clip[3])
        bx, by = to_page(c, clip[2], clip[1])
        r = pymupdf.Rect(ax * PT, ay * PT, bx * PT, by * PT)
        pg.get_pixmap(dpi=dpi, clip=r).save(png)
    else:
        pg.get_pixmap(dpi=dpi).save(png)
    doc.close()
    return png


def add_marks(pdf_in, pdf_out, marks, color=(1, 0, 0)):
    """marks: [{'x','y','r' (sheet mm), 'label', 'text', 'page' (0-based, default 0)}] -> red circle annotations
    with comments. Annotations are PDF comments: they can be hidden or deleted in any PDF viewer."""
    import pymupdf
    c = read_meta(pdf_in)
    if not c:
        raise RuntimeError("PDF has no claudedrawing calibration: %s" % pdf_in)
    doc = pymupdf.open(pdf_in)
    rects = []
    for m in marks:
        px, py = to_page(c, m["x"], m["y"])
        r = m.get("r", 6) * c["s"]
        rects.append(pymupdf.Rect((px - r) * PT, (py - r) * PT, (px + r) * PT, (py + r) * PT))
    taken = [(m.get("page", 0), q) for m, q in zip(marks, rects)]          # circles, then labels as they are placed
    for m, rect in zip(marks, rects):
        page = doc[m.get("page", 0)]
        a = page.add_circle_annot(rect)
        a.set_colors(stroke=color)
        a.set_border(width=2)
        a.set_info(title="claudedrawing", content=m.get("text", ""), subject=m.get("group") or m.get("label") or "CNC")
        a.update()
    for m, rect in zip(marks, rects):
        if not m.get("label"):                   # short ASCII tag; the explanation lives in the comment
            continue
        pg = m.get("page", 0)
        w = pymupdf.get_text_length(m["label"], fontname="helv", fontsize=8) + 6
        # top right of the circle unless that covers another circle or tag: then top left, bottom right, bottom left
        cands = [pymupdf.Rect(rect.x1 - 2, rect.y0 - 12, rect.x1 - 2 + w, rect.y0 + 1),
                 pymupdf.Rect(rect.x0 + 2 - w, rect.y0 - 12, rect.x0 + 2, rect.y0 + 1),
                 pymupdf.Rect(rect.x1 - 2, rect.y1 - 1, rect.x1 - 2 + w, rect.y1 + 12),
                 pymupdf.Rect(rect.x0 + 2 - w, rect.y1 - 1, rect.x0 + 2, rect.y1 + 12)]
        others = [q for p, q in taken if p == pg and q != rect]
        lab = next((q for q in cands if not any(q.intersects(o) for o in others)), cands[0])
        taken.append((pg, lab))
        t = doc[pg].add_freetext_annot(lab, m["label"], fontsize=8, text_color=color, fill_color=None, border_width=0)
        t.set_info(title="claudedrawing", subject=m["label"])   # a FreeText shows its content: keep it the label
        t.update()
    tmp = pdf_out + ".tmp"
    doc.save(tmp, garbage=1, deflate=True)
    doc.close()
    os.replace(tmp, pdf_out)
    return pdf_out


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "print":
        sw, pid = get_sw()
        c = print_pdf(sw, sys.argv[2], sys.argv[3])
        print(json.dumps(c, ensure_ascii=False))
    elif cmd == "render":
        a = sys.argv
        pg = 0
        if "--page" in a:
            k = a.index("--page")
            pg = int(a[k + 1]) - 1
            a = a[:k] + a[k + 2:]
        dpi = int(a[4]) if len(a) > 4 else 100
        clip = tuple(float(x) for x in a[5:9]) if len(a) > 8 else None
        print(render(a[2], a[3], dpi, clip, pg))
    elif cmd == "calib":
        print(json.dumps(read_meta(sys.argv[2]), ensure_ascii=False, indent=1))
    else:
        print(__doc__)
