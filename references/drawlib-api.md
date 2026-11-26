# drawlib API (빌드·수정 스크립트용)

빌드 스크립트 첫 줄 (SKILL_DIR은 이 스킬의 실제 설치 폴더):

```python
import os, sys, math
sys.path.insert(0, r"SKILL_DIR\scripts")
import job as jobmod
from drawlib import Drawing
job = jobmod.load_job(sys.argv[1])          # <work> 폴더
D = Drawing(job, need=(가로mm, 세로mm))       # 파트를 읽기 전용으로 열고 템플릿을 고른다
```

좌표 약속: **모델 좌표 = 파트 mm**, **시트 좌표 = 시트 mm (x 오른쪽, y 위)**. `D.S(view, (x, y, z))`는 모델 점을 시트 좌표로 바꾼다.

## 뷰

| 함수 | 설명 |
|---|---|
| `D.base_view(sheet_x="+x", sheet_y="+z", at=(x,y), scale=1)` | 주 뷰. 시트 가로/세로가 될 모델 축으로 고른다. 맞는 표준 뷰가 없으면 같은 방향 뷰를 돌린다 |
| `D.projected(parent, at)` | 투영 뷰(3각법). 위=윗면, 오른쪽=우측면 … |
| `D.iso(at, scale)` | 등각 |
| `D.section(parent, p0, p1, at, "A", up="+z")` | p0→p1 절단선(모델 mm). `up`을 주면 뒤집힌 단면을 자동으로 바로잡는다 |
| `D.detail(parent, center, r, at, scale, "C")` | 상세도(원 중심·반지름은 모델 mm) |
| `D.move(view, at, unalign=False)` | 뷰 이동 (`at` = 뷰 원점) |
| `D.place(view, at)` | 정렬을 풀고 외곽 중심을 `at`에 맞춤 (단면을 다른 자리에 둘 때) |
| `D.axes(view)` | 시트 (가로, 세로)가 어느 모델 축인지. 예: `('+x', '+z')` |
| `D.outline(view)` | 뷰 외곽 [x0, y0, x1, y1] 시트 mm |

## 모서리 찾기 (치수 대상)

| 함수 | 찾는 것 |
|---|---|
| `D.L(v, "x", 0, "z", 20, y=0)` | x=0인 직선, z 방향 길이 20 이상, (선택) y=0 |
| `D.Lp(v, lambda a, b: ..., "tag")` | 조건식으로 직선 찾기 (a, b = 양 끝점 모델 mm) |
| `D.A(v, r, x=.., y=.., end={..})` | 반지름 r 원/호, 중심 좌표 지정. `end`로 같은 R 여러 조각 중 선택 |
| `D.circle(v, r, (x, y, z))` | 구멍 원: 그 점을 지나는 구멍 축 위의 반지름 r 원 (깊이 무관) |
| `D.Cv(v, p0, p1)` | 교선 같은 일반 곡선 |

못 찾으면 로그에 `!! ... not found`가 찍히고 None이 돌아간다. 그 치수는 만들어지지 않는다.

## 치수·주기

| 함수 | 결과 |
|---|---|
| `D.dim(v, e1, e2, at, "label", kind, expect)` | kind: `h` 가로, `v` 세로, `lin` 정렬, `ang` 각도, `rad`, `dia`. `prefix/suffix/below/above` 문구. 원에 걸린 선형 치수는 자동으로 **중심 기준**(`arc=("min","max")`로 바꿀 수 있음). SolidWorks는 선형 치수 글자를 가운데로 되돌리므로, 중심선을 피해 옮기려면 `text_at=True` |
| `D.positions(v, (datum_e, datum_pt), [(e, pt, 거리), ...], first, step, tag, "h"/"v", other=None, max_stack=None)` | 데이텀 기준 위치 치수. 선호 `dim_style`(기본 mixed): 각 치수를 `pt`가 가까운 쪽(`first` 쪽 / `other` 쪽, 없으면 뷰 반대편 대칭 위치)으로 보내고, 한쪽 `max_stack`개 초과분은 직렬로 이음. `style="baseline"`으로 강제 가능 |
| `D.baseline(...)`, `D.chain(...)` | 방식을 직접 고를 때 |
| `D.hole_call(v, circle, at, n, dia, thru=True, depth=None, cbore=(d, dp), csk=(d, ang), pcd=(PCD, 피치각), both_sides=False)` | `8x Ø4.5 관통` / `4x Ø5 DP 10` / `⌴ Ø8 ↧ 4.4` / `P.C.D: Ø70, 120°` |
| `D.radius_call(v, arc, at, n, r, below="포켓 DP 10")` | `4x R6` (+ 아래 줄) |
| `D.fillet_call(v, "필렛3#2", at, n=4, below=None)` | FeatureManager 필렛의 한 곳(`survey.json` `fillet_features[].chains[].id`). 뷰에서 그 곳의 호가 끝으로 보이면 `4x R5` 반지름 치수, 아니면 그 곳의 모서리에 지시선 노트 |
| `D.chamfer_call(v, "모따기1#1", at, n=3, text=None)` | 모따기 한 곳에 `3x C12` 지시선 노트. 거리가 다른 모따기는 `text=`로 |
| `D.fedge(v, place_id)` / `D.fplace(place_id)` | 그 곳이 뷰에 보이는 모서리 `(kind, edge)` / survey의 (피처, 곳) |
| `D.tap_call(v, circle, at, n, "M4", depth=8)` | `4x M4 탭 DP 8` (지시선 노트; 탭 규격은 사용자에게 받은 값) |
| `D.lnote(v, edge, "text", at, "label")` | 모서리에 붙는 지시선 노트 |
| `D.datum_tag(v, edge_or_dim, "A", at)` | 데이텀 기호. 면 데이텀 = 모서리, 축 데이텀 = Ø 치수(`dim()` 반환값) |
| `D.sk_begin(v)` → `k, ks`; `D.cline(k, p0, p1)`, `D.ccircle(v, k, ks, c, r)`, `D.carc3(k, a, b, mid)`, `D.spoint(k, p)`; `D.sk_end()` | 뷰 스케치: 중심선, P.C.D 원, 가상 꼭짓점. 이것들끼리 치수 가능(각도 = 중심선 2개) |
| `D.centermarks(v, [circles])` | 중심 표시 |

글자 위치 `at`은 시트 mm. 구멍 콜아웃은 구멍 바로 옆(10–25 mm), **위치 치수가 걸리지 않은 구멍**에 단다.

## 표제란·주석·저장

| 함수 | |
|---|---|
| `D.title({"도명": ..., "재질": ..., "단위": "mm", "열처리": "-"}, scale="1:1")` | 템플릿의 `$PRPSHEET`(파트 속성) 칸을 도면 속성 `$PRP`로 다시 연결해서 채운다. 파트는 안 건드림. 중량은 자동 |
| `D.notes([...])` | 주석 블록 (기본 위치: 왼쪽 아래) |
| `D.note(text, left_x, top_y)` | 자유 노트 |
| `D.save()` | job의 경로로 저장, `<work>/build.log`, `build_records.json` 기록, 내 도면 창 닫기 |

## 수정 모드 (revise.py start 뒤)

```python
D = Drawing(job, edit=True)                   # v(n+1) 복사본을 연다
D.view("도면뷰2")                              # 이름으로 뷰
D.move_ann("도면뷰2", "RD24", (140, 151))      # (뷰, 주석 이름)은 markup.json에 나온 그대로
D.set_dim_text("도면뷰2", "RD6", 4, "아래 줄") # 1 앞, 2 뒤, 3 위, 4 아래 (값은 못 바꿈: 모델에서 옴)
D.set_note_text("도면뷰1", "DetailItem12", "새 문구")
D.delete_ann("도면뷰2", "RD30")
D.save()
```
