"""Example revision script (what Claude writes after `revise.py start`): change only what was marked.

M1 '이 콜아웃을 포켓 밖 아래쪽 빈 곳으로 빼 주세요'  -> move the 2x Ø5.5 callout (RD24) below the part
M2 '107.5 글자를 오른쪽 끝(구멍 위)으로 옮겨 주세요' -> slide the 107.5 dimension text (RD6) to the right
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import job as jobmod
from drawlib import Drawing

D = Drawing(jobmod.load_job(sys.argv[1]), edit=True)
T = D.view("도면뷰2")
D.move_ann("도면뷰2", "RD24", (140, 151))
D.move_ann("도면뷰2", "RD6", (D.S(T, (100, 0, 0))[0], 260))
D.save()
