"""Example build script for a CYLINDRICAL part (demo_flange.SLDPRT).

Cylindrical part -> datum A = centre axis (on the Ø100 dimension), datum B = bottom face.
Diameters, P.C.D and angles from the axis; axial heights from B (parallel dims).
Views: top (looking down the axis) + section A-A through the axis, iso.
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import job as jobmod
from drawlib import Drawing

job = jobmod.load_job(sys.argv[1])
D = Drawing(job, need=(300, 220))
P = D.prefs
T = D.base_view(sheet_x="+x", sheet_y="+y", at=(115, 195), scale=1)      # looking down the axis
A = D.section(T, (-62, 0, 40), (62, 0, 40), (115, 95), "A", up="+z")       # cut plane Y = 0, placed below, Z up
na, tb = D.notes_anchor(), D.tinfo.get("title_block")      # keep the iso view under the notes block (top right)
I = D.iso(at=(320, (tb[3] + na[1] - 35) / 2 if na and tb else 175), scale=0.8)
ST = lambda p: D.S(T, p)

# ---------------------------------------------------------------- top view: diameters, P.C.D, angles
O100 = D.A(T, 50, x=0, y=0)
O50 = D.A(T, 25, x=0, y=0)
B25 = D.A(T, 12.5, x=0, y=0, z=32)
D.hole_call(T, B25, (ST((-60, 0, 0))[0], ST((0, -55, 0))[1]), 1, 25)
h6 = D.circle(T, 3.3, (40 * math.cos(math.radians(300)), 40 * math.sin(math.radians(300)), 12))
D.hole_call(T, h6, (ST((52, 0, 0))[0] + 8, ST((0, -52, 0))[1] - 6), 6, 6.6, pcd=(80, 60))
a = math.radians(135)
h4 = D.circle(T, 2.25, (18 * math.cos(a), 18 * math.sin(a), 32))
D.hole_call(T, h4, (ST((-48, 0, 0))[0] - 10, ST((0, 38, 0))[1] + 8), 4, 4.5, cbore=(8, 4.4), pcd=(36, 90))
# centre lines and P.C.D circles; 45° start angle of the 4x pattern
k, ks = D.sk_begin(T)
cx = D.cline(k, (-56, 0, 32), (56, 0, 32))
D.cline(k, (0, -56, 32), (0, 56, 32))
D.ccircle(T, k, ks, (0, 0, 32), 40)
D.ccircle(T, k, ks, (0, 0, 32), 18)
r45 = D.cline(k, (0, 0, 32), (24 * math.cos(math.radians(45)), 24 * math.sin(math.radians(45)), 32))
D.sk_end()
D.dim(T, cx, r45, (ST((27, 0, 0))[0], ST((0, 9, 0))[1]), "start angle 45°", "ang", 45)

# ---------------------------------------------------------------- section A-A: heights from datum B (bottom)
ya0 = D.S(A, (0, 0, 0))[1]
Z0 = D.L(A, "z", 0, "x", 20)
Z12 = D.L(A, "z", 12, "x", 10)
Z32 = D.L(A, "z", 32, "x", 10)
xr = D.S(A, (50, 0, 0))[0]
D.positions(A, (Z0, (50, 0, 0)), [(Z12, (40, 0, 12), 12), (Z32, (20, 0, 32), 32)], first=xr + 10, step=12, tag="A-A Z", kind="v")
# diameters as linear dims across the section (Ø prefix); datum A sits on the Ø100 dimension line = the axis
d100 = D.dim(A, D.L(A, "x", -50, "z", 5), D.L(A, "x", 50, "z", 5), (D.S(A, (0, 0, 0))[0] + 22, ya0 - 19), "Ø100", "h", 100,
             prefix="<MOD-DIAM>")                    # below the automatic 'A-A' label
D.dim(A, D.L(A, "x", -25, "z", 10), D.L(A, "x", 25, "z", 10), (D.S(A, (0, 0, 0))[0] + 15, D.S(A, (0, 0, 32))[1] + 8), "Ø50", "h", 50,
      prefix="<MOD-DIAM>")

# ---------------------------------------------------------------- datums
L = P.get("datum_letters", ["A", "B", "C"])
if P.get("datum_symbols", True):
    D.datum_tag(A, d100, L[0], (D.S(A, (-40, 0, 0))[0], ya0 - 29))
    D.datum_tag(A, Z0, L[1], (D.S(A, (-25, 0, 0))[0], ya0 - 8))

mat = "AL6061-T6"
D.title({"도명": "DEMO FLANGE", "재질": mat, "단위": "mm", "열처리": "-"}, scale="1:1")
D.notes(["주석",
         "1. 가공부 일반공차 KS B ISO 2768-f",
         "2. 지시하지 않은 모따기 및 모깎기",
         "   - 모따기 C0.15 이하, 모깎기 R0.15 이하",
         "3. 재질 : " + mat,
         "4. 데이텀 %s: 중심축, %s: 바닥면. 각도는 X축(중심선) 기준" % (L[0], L[1]),
         "5. 미기입 형상은 3D 모델 기준"])
D.save()
