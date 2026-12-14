"""Build-script skeleton: copy it to <work>/build.py and fill in the TODO parts.

    python <work>/build.py <work> views    -> make the views, dump their edges to <work>/edges.json, log WHERE
                                             for every fillet / chamfer place, stop (nothing saved)
    python SKILL_DIR/scripts/cycle.py <work> --keep-sw   -> the whole build, then finalize

Look edges up with  python SKILL_DIR/scripts/edges.py <work> F --kind arc --r 5  (never read edges.json whole).
A previous build of the same part (survey prints PREVIOUS BUILDS) is a better start than this file.
Notation words (관통, DP, 8x ...) come from the preferences through hole_call / tap_call / fillet_call or
D.prefs[...]; do not type them here. Every D.dim gets expect= (the model value from survey.json).
"""
import os
import sys

SKILL_DIR = r"SKILL_DIR"                                   # TODO: the skill's folder (absolute)
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import job as jobmod                                       # noqa: E402
from drawlib import Drawing                                # noqa: E402

STAGE = sys.argv[2] if len(sys.argv) > 2 else "all"
job = jobmod.load_job(sys.argv[1])
D = Drawing(job, need=(300, 200))                          # TODO: room the views need (mm) -> picks the sheet
P = D.prefs
fx0, fy0, fx1, fy1 = D.tinfo["frame"]                      # sheet mm, x right / y up
na, tb = D.notes_anchor(), D.tinfo.get("title_block")      # notes block hangs below na; title block box tb

# ---------------------------------------------------------------- views (third angle: top above, right side right)
F = D.base_view(sheet_x="+x", sheet_y="+z", at=(fx0 + 120, fy0 + 140), scale=1)     # TODO: axes, place, scale
T = D.projected(F, at=(fx0 + 120, fy0 + 260))                                         # TODO
VIEWS = {"F": F, "T": T}                                   # TODO: add sections / details (D.section, D.detail)

if STAGE == "views":
    D.dump_edges(VIEWS)
    sys.exit(0)

# ---------------------------------------------------------------- datums and positions (references/datum-strategy.md)
# TODO: D.positions(view, (datum_edge, datum_pt), [(edge, pt, distance), ...], first, step, tag, "h" or "v")
#       sizes and pitches next to the feature with D.dim(..., expect=...)

# ---------------------------------------------------------------- holes, taps, radii
# TODO: D.hole_call(view, D.circle(view, r, centre), at, n, dia, thru=True / depth=..., pcd=(PCD, pitch_deg))
#       D.tap_call(...) only with a thread size the user gave

# ---------------------------------------------------------------- fillet / chamfer places (survey FILLET / CHAMFER FEATURES)
# TODO: one call per place (or Nx group), in a view where D.where() showed it:
#       D.fillet_call(T, "필렛3#2", at, n=4)   D.chamfer_call(F, "모따기1#1", at, n=3)

# ---------------------------------------------------------------- title block, notes, save
D.title({"도명": "TODO", "재질": "", "단위": "mm"}, scale="1:1")      # unknown values stay empty (SKILL.md rule 6)
D.notes(["주석",
         "1. TODO"])
D.save()
