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
| `D.section(parent, p0, p1, at, "A", up="+z", scale=None, slice=False)` | p0→p1 절단선(모델 mm). `up`을 주면 뒤집힌 단면은 절단 방향을 뒤집고, 옆으로 누운 단면(평면도를 가로로 자른 단면)은 90° 돌려 `at`에 놓는다. `scale`은 단면 자체 척도(기본: 부모 척도). `slice=True`는 잘린 면만 보여 준다(팔 단면 뒤로 몸통 전체가 보이는 것을 막음). `scale`로 키운 단면은 이름표를 뷰 아래로 옮긴다 |
| `D.detail(parent, center, r, at, scale, "C")` | 상세도(원 중심·반지름은 모델 mm) |
| `D.move(view, at, unalign=False)` | 뷰 이동 (`at` = 뷰 원점) |
| `D.place(view, at)` | 정렬을 풀고 외곽 중심을 `at`에 맞춤 (단면을 다른 자리에 둘 때) |
| `D.axes(view)` | 시트 (가로, 세로)가 어느 모델 축인지. 예: `('+x', '+z')` |
| `D.outline(view)` | 뷰 외곽 [x0, y0, x1, y1] 시트 mm |
| `D.named_view(vid, at, scale)` | SolidWorks 표준 뷰 번호(1 정면 … 7 등각)로 뷰. 보통은 `base_view`를 쓴다 |
| `D.label_below(view, gap=1.5)` | 뷰 이름표(`A-A (1 : 1)`)를 외곽 아래 가운데로 |
| `D.S(view, p)` / `D.m2s(view, p)` / `D.vxf(view)` | 모델 mm → 시트 mm (x, y) / 모델 mm → 시트 **m** (3) / 뷰 변환 (R 3x3, t, scale) |
| `D.view_sketch(view)` | (모델→뷰 스케치 변환 함수, 척도). 뷰 스케치 좌표가 필요할 때 |
| `D.views()` / `D.view("도면뷰2")` | 모든 시트의 `{이름: 뷰}` / 이름으로 뷰 |
| `D.goto(k)` / `D.sheet_of(view)` / `D.sheet()` | k번 시트로(아래 "여러 장") / 그 뷰의 시트 이름 / 현재 시트 다시 활성화 |

## 모서리 찾기 (치수 대상)

| 함수 | 찾는 것 |
|---|---|
| `D.L(v, "x", 0, "z", 20, y=0)` | x=0인 직선, z 방향 길이 20 이상, (선택) y=0. 고정 좌표 대신 범위도 된다: `y=(10, 40)`이면 모서리 전체가 y 10~40 안에 있다 |
| `D.Le(v, p0, p1)` | 양 끝점이 p0, p1인 직선(모델 mm, 순서 무관, 허용 0.15) |
| `D.Lp(v, lambda a, b: ..., "tag")` | 조건식으로 직선 찾기 (a, b = 양 끝점 모델 mm) |
| `D.A(v, r, x=.., y=.., end={..})` | 반지름 r 원/호, 중심 좌표 지정. `end`로 같은 R 여러 조각 중 선택 |
| `D.circle(v, r, (x, y, z))` | 구멍 원: 그 점을 지나는 구멍 축 위의 반지름 r 원 (깊이 무관) |
| `D.Cv(v, p0, p1)` | 교선 같은 일반 곡선 |

조건에 맞는 모서리가 여럿이면 **목록의 첫 번째**를 돌려준다. 후보들이 시트의 다른 자리에 있으면(`L`·`Lp`·`A`) 로그에 `?? ambiguous ... first taken (x, y); others [...]`가 찍힌다. 앞뒤로 겹쳐 같은 선으로 보이는 모서리는 조용히 넘어간다. 경고가 나오면 범위·`Le`·`Lp` 조건으로 좁힌다.
못 찾으면 로그에 `!! ... not found`가 찍히고 None이 돌아간다. 그 치수는 만들어지지 않는다.

### 모서리 목록 (`D.edges`)과 필렛·모따기 위치 (`D.where`)

| 함수 | |
|---|---|
| `D.dump_edges({"F": F, "T": T})` | 뷰마다 축·외곽·모서리 목록을 `<work>/edges.json`에 쓰고 `D.where`도 로그에 남긴다. 조회는 `python SKILL_DIR/scripts/edges.py <work> F [--kind arc] [--r 5] [--at x=12.5] [--near x,y,z]`. 줄 앞 번호는 `D.edges(v)`의 순번이다 |
| `D.edges(v)` | 그 뷰에 보이는 모델 모서리 목록(뷰마다 캐시). 원소는 튜플 7개짜리: 호·원 `("arc", e, 중심, r, 끝a, 끝b, 축)`, 직선·곡선 `("line" 또는 "crv", e, 끝a, 끝b, None, None, None)`. 좌표는 모델 mm(numpy 배열), `r`은 float, `e`는 COM 객체 |
| `D.where({"F": F, "T": T, ...})` | 필렛·모따기 곳마다 어느 뷰에서 보이는지: `{'필렛3#2': {'T': 'arc', 'F': 'line'}}`. `arc`면 R 치수, `line`·`crv`·`edge`면 지시선. 로그 `WHERE ... NOT VISIBLE`이면 단면·상세도를 더한다 |
| `D.survey()` | `<work>/survey.json` (dict, 한 번 읽어 둠) |
| `D.edge_mid(e)` | 모서리 가운데의 모델 점. `D.lnote(v, e, text, at, label, pick=D.edge_mid(e))`로 화살표 끝을 거기에 |
| `D.describe(e)` | 모서리·스케치 요소의 모델 기하(기록용 dict) |
| `D.select(v, e, append)` / `D.select_at(v, e, p)` | 직접 API를 쓸 때의 선택 / 모델 점 p에서 클릭해 선택(지시선 시작점) |

뷰 단계(`python <work>/build.py <work> views`, 뼈대 `examples/build_template.py`):
```python
VIEWS = {"F": F, "T": T}
if STAGE == "views":
    D.dump_edges(VIEWS)                       # edges.json + 곳마다 WHERE 한 줄
    sys.exit(0)                               # 저장하지 않는다
```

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
| `D.fedge(v, place_id)` / `D.fplace(place_id)` | 그 곳이 뷰에 보이는 모서리 `(kind, edge)` (kind: `arc`=그 R의 호, `line`·`crv`·`edge`=지시선용) / survey의 (피처, 곳) |
| `D.pattern_note(v, 16, at, "톱니", pitch=None)` | 등간격 패턴의 한 개만 보여 주는 뷰(상세도) 아래 `톱니 16x 등간격 (22.5°)` (`pattern_format`, 피치각 기본 360/n). **그 뷰의 주기보다 먼저** 부른다. 이후 그 뷰의 `hole_call`·`radius_call`·`fillet_call`·`chamfer_call`·`tap_call`에는 전체 수량(64)을 주면 설정 `count_per_instance`대로 `4x` 또는 `64x`로 써진다 |
| `D.tap_call(v, circle, at, n, "M4", depth=8)` | `4x M4 탭 DP 8` (지시선 노트; 탭 규격은 사용자에게 받은 값) |
| `D.lnote(v, edge, "text", at, "label")` | 모서리에 붙는 지시선 노트 |
| `D.datum_tag(v, edge_or_dim, "A", at)` | 데이텀 기호. 면 데이텀 = 모서리, 축 데이텀 = Ø 치수(`dim()` 반환값) |
| `D.sk_begin(v)` → `k, ks`; `D.cline(k, p0, p1)`, `D.ccircle(v, k, ks, c, r)`, `D.carc3(k, a, b, mid)`, `D.spoint(k, p)`; `D.sk_end()` | 뷰 스케치: 중심선, P.C.D 원, 가상 꼭짓점. 이것들끼리 치수 가능(각도 = 중심선 2개). 필렛에 가린 경사면은 그 면의 연장선 위 두 점(가상 꼭짓점)을 `spoint`로 찍고 가로·세로 치수 2개를 주면 누락 검사 6번(경사면 윤곽)이 통과한다. 예: `P1 = D.spoint(k, (-32, 46, 50))`, `P2 = D.spoint(k, (5, 10, 50))`, `D.dim(F, P1, P2, at, "run 37", "h", 37)`, `D.dim(F, P1, P2, at2, "rise 36", "v", 36)` |
| `D.centermarks(v, [circles])` | 중심 표시 |
| `D.qty(n)` | 수량 접두어(설정 표기, `16x `). 직선 패턴의 피치 치수 `D.dim(v, e1, e2, at, "pitch 16", "h", 16, prefix=D.qty(16))` → `16x 16`, 홈 폭 `17x 10.8`. 누락 검사 2가 줄 전체를 잇는다(`references/callouts.md`) |
| `D.hole_text(n, dia, ...)` / `D.pattern_text(n, pitch, name)` | `hole_call`·`pattern_note`가 쓰는 글자만 만든다(설정의 표기). `lnote`·`below=`에 넣을 때 |
| `D.dim(..., expect=값)` | **모든 치수에 `expect`를 준다.** 없으면 로그에 `UNCHECKED`가 찍히고 finalize가 lookup failure로 센다 |

글자 위치 `at`은 시트 mm. 구멍 콜아웃은 구멍 바로 옆(10–25 mm), **위치 치수가 걸리지 않은 구멍**에 단다.

## 여러 장 (A1 여러 장에 나눠 그리기)

```python
D = Drawing(job, need=(700, 450), sheets=3)   # 템플릿 첫 시트와 같은 형식·표제란·크기로 3장
D.goto(2)                                     # 이후 새 뷰, D.note / D.notes는 2번 시트에
B = D.base_view(sheet_x="+x", sheet_y="-y", at=(420, 318), scale=1)
D.goto(3)
K = D.base_view("+x", "+y", at=(690, 145), scale=0.25)        # 단면 위치도: 단면의 부모는 같은 시트에 둔다
SA = D.section(K, (-316, 0, 30), (316, 0, 30), (420, 505), "A", up="+z", scale=1)
D.goto(1)
D.title({...}, scale="1:1")                   # 모든 시트의 표제란을 채운다 (scale은 시트별 리스트도 가능)
```

- 이미 만든 뷰에 치수·주기를 달면 그 뷰의 시트로 저절로 넘어간다. `D.goto`는 새 뷰와 자유 노트에만 필요하다.
- 단면·상세도는 부모 뷰가 있는 시트에 생긴다. 다른 시트에 단면을 두려면 그 시트에 작은 위치도(예: 1:4)를 놓고 거기서 자른다.
- 인쇄 PDF는 시트당 한 페이지다. `finalize`는 `sheet.png`, `sheet_2.png`…, 배치 검사는 `issues.png`, `issues_2.png`…를 만든다. 확대 렌더는 `pdfout.py render <pdf> <png> 200 x0 y0 x1 y1 --page 2`.
- 모든 시트는 같은 크기여야 한다(보정 하나로 모든 페이지를 쓴다).

## 표제란·주석·저장

| 함수 | |
|---|---|
| `D.title({"도명": ..., "재질": ..., "단위": "mm", "열처리": "-"}, scale="1:1")` | 템플릿의 `$PRPSHEET`(파트 속성) 칸을 도면 속성 `$PRP`로 다시 연결해서 채운다. 파트는 안 건드림. 중량은 자동 |
| `D.notes([...])` | 주석 블록. 기본: 오른쪽 위 수정 내용 표 아래, 표 왼쪽 선에 맞춤(`notes_gap_mm` 아래). 설정 `notes_under_revision: false`이거나 `left_x`/`bottom_y`를 주면 왼쪽 아래 |
| `D.notes_anchor()` | 주석 블록 왼쪽 위 모서리 (x, y) 시트 mm. 표가 없거나 설정이 꺼져 있으면 None. 뷰 배치 때 이 아래를 비워 둔다 |
| `D.note(text, left_x, top_y)` | 자유 노트 |
| `D.revision_table()` | 수정 내용 표 (없으면 None) |
| `D.scale_text(scale)` | 척도 글자 (`1:2`) |
| `D.save()` | job의 경로로 저장, `<work>/build.log`, `build_records.json`, `build_stamp.json`(빌드 스크립트 해시) 기록, 내 도면 창 닫기. `job.json`의 저장 경로가 바뀌었거나 다른 경로를 주면 저장을 거부한다 |
| `D.log(...)` | 출력과 `build.log`에 한 줄 |

도면 틀·표제란(시트 형식)은 고치지 않는다(`EditTemplate` 금지, SKILL.md 규칙 8).

## 수정 모드 (revise.py start 뒤)

```python
D = Drawing(job, edit=True)                   # v(n+1) 복사본을 연다
D.view("도면뷰2")                              # 이름으로 뷰
D.move_ann("도면뷰2", "RD24", (140, 151))      # (뷰, 주석 이름)은 markup.json에 나온 그대로
D.set_dim_text("도면뷰2", "RD6", 4, "아래 줄") # 1 앞, 2 뒤, 3 위, 4 아래 (값은 못 바꿈: 모델에서 옴)
D.set_note_text("도면뷰1", "DetailItem12", "새 문구")
D.delete_ann("도면뷰2", "RD30")
D.ann("도면뷰2", "RD6")                        # 주석 객체 (직접 API를 쓸 때)
D.save()
```
