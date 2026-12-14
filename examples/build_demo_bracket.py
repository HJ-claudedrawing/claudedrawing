"""Example per-part build script (what Claude writes for each part), for demo_bracket.SLDPRT.

    python build_demo_bracket.py <job dir>

Prismatic part -> one face datum per direction (A: bottom Z=0, B: left X=0, C: front Y=0).
Dimension style 'mixed' (preferences dim_style): each feature is LOCATED once from the datum, its size /
pitch is given locally next to it, and position dims go to the side of the view nearer to the feature with
at most max_stack (a preference, default 3) parallel dims per side - no tower of 8 parallel dims.
Views (third angle, 1:1, laid out for an A3 frame; on a bigger sheet the layout sits top-left):
front = looking at the Y=0 face (sheet x = +X, y = +Z), top above it, iso.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import job as jobmod
from drawlib import Drawing

job = jobmod.load_job(sys.argv[1])
D = Drawing(job, need=(330, 230))
P = D.prefs
fx0, fy0, fx1, fy1 = D.tinfo["frame"]
OX, OY = fx0 - 20, fy1 - 272.03                    # layout designed for the A3 frame; keep it at the top-left

# ---------------------------------------------------------------- views
F = D.base_view(sheet_x="+x", sheet_y="+z", at=(110 + OX, 108 + OY), scale=1)     # front: X right, Z up
T = D.projected(F, at=(110 + OX, 200 + OY))                                        # top: X right, Y up
# the notes block hangs below the revision table (D.notes_anchor): put the iso view between it and the title block
na, tb = D.notes_anchor(), D.tinfo.get("title_block")
I = D.iso(at=(335 + OX, (tb[3] + na[1] - 35) / 2 if na and tb else 200 + OY), scale=0.6)
S, ST = D.S, (lambda p: D.S(T, p))
x0 = S(F, (0, 0, 0))[0]

# ---------------------------------------------------------------- front view (X, Z)
Z0 = D.L(F, "z", 0, "x", 50, y=0)            # bottom edge (datum A)
X0 = D.L(F, "x", 0, "z", 20)                 # left silhouette (tangent edge of the R5 round)
Z30 = D.L(F, "z", 30, "x", 50)
Z18 = D.L(F, "z", 18, "x", 10)
X95 = D.L(F, "x", 95, "z", 5)
X120 = D.L(F, "x", 120, "z", 10)
H5 = D.circle(F, 2.5, (60, 0, 15))
yb = S(F, (0, 0, 0))[1]
D.positions(F, (X0, (0, 0, 0)), [(H5, (60, 0, 0), 60), (X95, (95, 0, 0), 95), (X120, (120, 0, 0), 120)],   # all below F
            first=yb - 8, step=-7, tag="front X", kind="h")
xr = S(F, (120, 0, 0))[0]
D.positions(F, (Z0, (0, 0, 0)), [(H5, (60, 0, 15), 15), (Z18, (120, 0, 18), 18), (Z30, (0, 0, 30), 30)],
            first=xr + 10, step=10, tag="front Z", kind="v")
D.hole_call(F, H5, (S(F, (60, 0, 15))[0] + 16, S(F, (60, 0, 15))[1] + 8), 1, 5, thru=False, depth=10)

# ---------------------------------------------------------------- top view (X, Y)
X0t = D.L(T, "x", 0, "y", 20)
Y0t = D.L(T, "y", 0, "x", 50)
c = {k: D.circle(T, r, p) for k, r, p in (("h1", 3.3, (8, 8, 30)), ("h2", 3.3, (8, 72, 30)), ("h3", 3.3, (107.5, 8, 18)),
                                         ("h4", 3.3, (107.5, 72, 18)), ("cb1", 2.75, (40, 10, 30)), ("cb2", 2.75, (40, 70, 30)))}
P1L, P1B = D.L(T, "x", 15, "y", 20), D.L(T, "y", 20, "x", 30)
P1R, P1T = D.L(T, "x", 65, "y", 20), D.L(T, "y", 60, "x", 30)
P2L, P2B, P2R, P2T = D.L(T, "x", 70, "y", 10), D.L(T, "y", 25, "x", 10), D.L(T, "x", 88, "y", 10), D.L(T, "y", 43, "x", 10)
SLL, SLB, SLR, SLT = D.L(T, "x", 72, "y", 5), D.L(T, "y", 52, "x", 10), D.L(T, "x", 86, "y", 5), D.L(T, "y", 60, "x", 10, z=30)
yt0, yt1 = ST((0, 0, 0))[1], ST((0, 80, 0))[1]
xt0, xt1 = ST((0, 0, 0))[0], ST((120, 0, 0))[0]
# X: features near the front edge are located below the view, the pockets above it (mixed, <= 3 a side).
# The slot is centred on pocket P2 (centre line x = 79), so it needs only its width.
D.positions(T, (X0t, (0, 0, 30)), [(c["h1"], (8, 8, 30), 8), (c["cb1"], (40, 10, 30), 40), (c["h3"], (107.5, 8, 18), 107.5),
                                   (P1L, (15, 60, 30), 15), (P2L, (70, 43, 30), 70)],
            first=yt0 - 8, step=-7, other=yt1 + 7, tag="top X", kind="h")
Y80 = D.L(T, "y", 80, "x", 50)
# Y: left-hand features located on the left, right-hand ones on the right. Hole pairs and P1 are symmetric
# about the part's centre line (y = 40): they get a pitch / size across it instead of two positions each.
D.positions(T, (Y0t, (0, 0, 30)), [(P1B, (30, 20, 30), 20), (P2B, (75, 25, 30), 25), (SLB, (75, 52, 30), 52), (Y80, (110, 80, 30), 80)],
            first=xt1 + 10, step=10, other=xt0 - 20, tag="top Y", kind="v")
D.dim(T, c["h3"], c["h4"], (ST((114, 0, 0))[0], ST((0, 48, 0))[1]), "hole pitch 64", "v", 64, text_at=True)
D.dim(T, c["cb1"], c["cb2"], (xt0 - 10, ST((0, 48, 0))[1]), "cbore pitch 60", "v", 60, text_at=True)
k, ks = D.sk_begin(T)
D.cline(k, (-6, 40, 30), (126, 40, 30))           # symmetry line of the hole pairs and P1
D.cline(k, (79, 22, 30), (79, 44, 30))            # P2 / slot centre line (gap for the DP note)
D.cline(k, (79, 52, 30), (79, 62, 30))
D.sk_end()
# feature sizes (local, inside / next to the feature)
D.dim(T, P1L, P1R, (ST((40, 0, 0))[0], ST((0, 56, 0))[1]), "P1 50", "h", 50)
D.dim(T, P1B, P1T, (ST((19, 0, 0))[0], ST((0, 33, 0))[1]), "P1 40", "v", 40, text_at=True)
D.dim(T, P2L, P2R, (ST((74, 0, 0))[0], ST((0, 39, 0))[1]), "P2 18", "h", 18, text_at=True)
D.dim(T, P2B, P2T, (ST((84, 0, 0))[0], ST((0, 34, 0))[1]), "P2 18", "v", 18)
D.dim(T, SLL, SLR, (ST((75, 0, 0))[0], ST((0, 64, 0))[1]), "slot 14", "h", 14, text_at=True)
D.dim(T, SLB, SLT, (ST((92, 0, 0))[0], ST((0, 56, 0))[1]), "slot 8", "v", 8)
DP = D.prefs.get("depth_prefix", "DP ")                     # the user's depth word, like hole_call / tap_call use
D.radius_call(T, D.A(T, 6, x=59, y=54), (ST((50, 0, 0))[0], ST((0, 47, 0))[1]), 4, 6, below="포켓 %s10" % DP)
# inside the 18 mm pocket: the leader already points at the pocket, so only the depth (room for 'DEPTH 8' too)
D.lnote(T, P2T, "%s8" % DP, (ST((70, 0, 0))[0] + 2, ST((0, 48, 0))[1]), "P2 depth")
D.radius_call(T, D.A(T, 0.5, x=85.5, y=59.5), (ST((100, 0, 0))[0], yt1 + 8), 4, 0.5, below="슬롯 %s6" % DP)
# text centre 18 mm right of the hole: clear of the 107.5 extension line also with a longer notation ('4-Ø6.6 THRU')
D.hole_call(T, c["h3"], (ST((107.5, 0, 0))[0] + 18, yt0 - 8), 4, 6.6)
D.hole_call(T, c["cb1"], (ST((42, 0, 0))[0], ST((0, 30, 0))[1]), 2, 5.5, cbore=(9.5, 5.4))   # text inside pocket P1
D.radius_call(T, D.A(T, 5, x=5, y=75), (ST((-12, 0, 0))[0], ST((0, 86, 0))[1]), 2, 5)

# ---------------------------------------------------------------- datums
L = P.get("datum_letters", ["A", "B", "C"])
if P.get("datum_symbols", True):
    D.datum_tag(F, Z0, L[0], (S(F, (128, 0, 0))[0], yb - 8))
    D.datum_tag(F, X0, L[1], (x0 - 14, S(F, (0, 0, 22))[1]))
    D.datum_tag(T, Y0t, L[2], (ST((-12, 0, 0))[0], yt0 - 7))

# ---------------------------------------------------------------- title, notes, save
mat = "AL6061-T6"
D.title({"도명": "DEMO BRACKET", "재질": mat, "단위": "mm", "열처리": "-"}, scale="1:1")
D.notes(["주석",
         "1. 가공부 일반공차 KS B ISO 2768-f",
         "2. 지시하지 않은 모따기 및 모깎기",
         "   - 모따기 C0.15 이하, 모깎기 R0.15 이하",
         "3. 재질 : " + mat,
         "4. 위치 치수 기준: 데이텀 %s(바닥), %s(왼쪽 면), %s(앞면)" % tuple(L[:3]),
         "5. 미기입 형상은 3D 모델 기준"])
D.save()
