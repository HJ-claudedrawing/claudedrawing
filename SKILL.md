---
name: claudedrawing
description: SolidWorks 파트(.SLDPRT)로 CNC 가공 도면(machining drawing)을 작성하고, 사용자가 PDF에 표시한 수정 사항만 골라 반영한다. 파트는 읽기 전용으로만 열고, 사용자의 도면 템플릿과 선호 설정(preferences.md)을 따른다. 데이텀 기준 치수, 구멍 주기(8x Ø4.5 관통, ⌴ Ø8 ↧ 4.4, P.C.D), 치수 누락 검사, 가공 불가 내부 R 빨간 원 표시, PDF 인쇄까지 한다. "도면 그려줘", "가공도 작성", "drawing for this part", "이 PDF에 표시한 데 고쳐줘" 같은 요청에 쓴다.
---

# claudedrawing: SolidWorks 가공 도면 스킬

이 스킬은 버튼 하나로 도면을 찍어 내는 도구가 아니다. **에이전트(Claude Code 또는 Codex/GPT)가 파트를 조사하고, 파트마다 빌드 스크립트를 쓰고, 검사기를 돌려 문제가 0이 될 때까지 고치는 작업 방식**과 그 도구 묶음이다. 모든 스크립트는 `scripts/`에 있고, 아래 순서대로 쓴다.

`SKILL_DIR` = 이 파일이 있는 폴더. 명령은 `python SKILL_DIR/scripts/<file>.py ...`처럼 **절대 경로**로 실행한다(`cd`로 스킬 폴더에 들어가지 않는다. 작업 폴더가 따로 있다). 한글이 섞인 출력은 `PYTHONUTF8=1`을 켜고 본다.

**에이전트별 안내를 이어서 읽는다.** 이 파일은 두 에이전트 공통이다. 실행 환경(샌드박스, 명령 시간 제한), 도구 이름, 백그라운드 실행의 도구 제약은 에이전트마다 달라서 따로 두었다. 이 파일 다음에 **자기 것 하나만** 읽는다.
- Claude Code: `references/agent-claude.md`
- Codex(GPT): `references/agent-codex.md`

**읽을 문서** (필요할 때만 더 읽는다. 스크립트 소스는 문서에 없는 것을 찾을 때만 검색으로 본다):
- 새 도면: 이 파일, 자기 에이전트 안내, `references/drawlib-api.md`, `references/callouts.md`, `references/datum-strategy.md`, 파트 분류에 맞는 예시 하나(`examples/build_demo_bracket.py` 사각 / `examples/build_demo_flange.py` 원통)
- `references/api-notes.md`: 문제가 생겼을 때
- `references/cnc-rules.md`: 선호 설정 `cnc_check: true`일 때
- `references/markup-loop.md`: PDF 피드백(4절)일 때

공통: 이 스킬의 명령은 사용자 Windows 계정으로 돈다(SolidWorks 라이선스, HKCU 템플릿 폴더, `~/.claude/claudedrawing` 설정을 쓰기 때문). 렌더 PNG(`model_*.png`, `sheet.png`, 크롭)는 에이전트의 이미지 보기 기능으로 직접 연다.

## 0. 지켜야 할 규칙

1. **파트를 고치지 않는다.** 파트는 내 SolidWorks 인스턴스에서 읽기 전용으로만 연다. 작업 전후에 SHA-256을 비교한다(`finalize.py`가 확인).
2. **사용자 SolidWorks 세션에 붙지 않는다.** `swconn.get_sw()`가 별도 `SLDWORKS.exe`를 띄우고 그 PID에만 연결한다. 끝나면 `swconn.py finish`로 내 인스턴스만 닫고, 레지스트리 토글 10을 원래대로 돌린다.
3. **파일 이름**: `{파트이름}_claudedrawing_v{n}.SLDDRW` / `.pdf`. 버전은 자동으로 올라간다. 기존 파일을 덮어쓰지 않는다.
4. **템플릿**은 사용자 SolidWorks 설정의 템플릿 폴더에서 고른다(`template.py`). 임의 템플릿을 쓰지 않는다.
5. **선호 설정을 먼저 읽는다**: `~/.claude/claudedrawing/preferences.md`. 첫 실행 때 기본값에서 복사된다. 위쪽 값은 스크립트가 읽고, 아래 문장 규칙은 에이전트가 읽고 지킨다. 사용자가 "앞으로는 ~하게"라고 하면 이 파일을 고친다.
   - 위쪽 값은 `python SKILL_DIR/scripts/app.py set <키> <값>`으로 바꾼다. 검증하고, 주석을 유지하고, 백업을 남긴다. 문장 규칙은 파일을 직접 고친다(고치기 전 `app.py`가 쓰는 `backups/`에 사본이 없으면 먼저 `python -c "import sys; sys.path.insert(0,r'SKILL_DIR/scripts'); import prefs_io; prefs_io.backup('claude')"`).
   - 사용자가 "설정 화면 열어줘"라고 하면 `python SKILL_DIR/scripts/app.py settings`를 백그라운드로 실행하고, 출력된 주소를 알려 준다. 사용자가 직접 띄우려면 `claudedrawing settings`.
   - 처음 쓰는 사용자에게는 `claudedrawing login`(또는 `python SKILL_DIR/scripts/app.py login`)을 권한다. 이 명령은 묻는 단계가 있으니 사용자가 직접 터미널에서 실행한다.
   - 프로필(`~/.claude/claudedrawing/profile.json`)의 이름·부서는 표제란 '제도'·'작성부서'가 파트 속성에도 호출 값에도 없을 때만 들어간다. 다른 사람 이름을 지어내지 않는다.
6. **모르는 값은 지어내지 않는다**: 도번, 수량, 후처리, 공차, 탭 규격은 비워 두고 보고에서 묻는다.
7. **도면 숫자를 모델과 다르게 고치지 않는다.** 치수 값은 항상 모델에서 온다. 형상을 바꾸라는 요청이면 "모델 수정 필요"로 보고한다.
8. **도면 틀·표제란(시트 형식)은 고치지 않는다.** 빌드 스크립트에서 `EditTemplate`로 시트 형식을 편집하지 않는다. 표제란 칸은 `D.title`로만 채운다. 틀이나 표제란에 문제가 있으면 보고한다. `finalize.py`가 빌드 스크립트의 `EditTemplate`를 규칙 위반으로 센다.
9. **저장 위치를 바꾸지 않는다.** `job.json`의 `out_dir`·`drawing`·`pdf`는 `survey.py`가 설정(`output_dir`)대로 정한다. 바꾸면 `D.save()`가 저장을 거부한다.

## 1. 새 도면

```
python SKILL_DIR/scripts/job.py prefs                                  # 선호 설정 + 템플릿(시트·틀·표제란·막힌 영역) 확인
python SKILL_DIR/scripts/survey.py "<part.SLDPRT>" --png              # job 생성 + 조사 -> <work>/survey.json, model_*.png
```
- `survey.py` 출력에서 확인할 것:
  - 구멍 묶음(관통/DP/카운터보어/카운터싱크, 수량, P.C.D)
  - 내부 R과 외부 라운드
  - 축마다의 평면 위치
  - 파트 분류(cylindrical / prismatic / mixed)
  - 데이텀 후보
  - **FILLET / CHAMFER FEATURES**: FeatureManager 트리의 필렛·모따기 피처와 그 위치 목록
  - **THIN FACES**: 폭이 `thin_face_mm`(1.5)보다 좁은 띠 모양 면. 옆에 필렛·모따기가 없는 것만 나온다.
- 렌더 PNG(`model_*.png`)를 직접 보고 형상을 이해한다.
- `survey.py` 출력의 나머지:
  - **FEATURES**: 피처마다 구동 치수(설계 의도)
  - **OBLIQUE PLANES**: 경사면 묶음(법선, 넓이, 위치, 피처)
  - **PREVIOUS BUILDS**: 이 파트의 보관된 빌드(아래)
  - survey.json을 따로 뒤지기 전에 이 출력부터 본다.

**얇은 면(THIN FACES)은 도면을 그리기 전에 사용자에게 묻는다** (사용자 표시 2026-11-26).
- 도면에서 1 mm 남짓한 이중선으로 보인다. 대부분 모델 잔여물이다. 예: 사선 컷의 스케치 끝점이 벽면보다 1 mm 앞에서 끝나 팔 끝에 1 × 0.76 경사면이 남은 경우.
- 출력의 `by`(그 면을 만든 피처)와 `next to`(옆 면의 피처)를 보고, 어느 스케치 끝점이 어느 면에서 얼마나 어긋났는지 적어 보고한다.
- 도면 숫자로 덮지 않는다(규칙 7). 사용자가 "의도한 형상"이라고 하면 치수나 주기로 정의한다. 아니면 "모델 수정 필요"로 보고한다.
- `finalize.py`도 이 면에 빨간 원 `MDL-n`을 단다.

**필렛·모따기는 FeatureManager 기준으로 빠짐없이 넣는다** (사용자 지시 2026-11-26).
- `survey.py`는 면마다 그 면을 만든 피처(`IFace2.GetFeature`)를 읽는다. 패턴·대칭 복사로 생긴 사본은 원본 면과 맞춰 같은 피처로 묶는다.
- 서로 붙은 면끼리는 한 "곳"으로 묶는다. 예: 포켓 모서리 하나, 이어진 모서리 한 줄. 곳마다 `필렛3#2` 같은 id와 위치(중심, 상자, 축 방향)가 붙는다.
- **모든 곳이 도면에서 보여야 한다.** 빌드 스크립트를 쓰기 전에 곳마다 다음 넷을 정한다.
  1. 어느 뷰에서 끝이 보이는지(축과 시선이 평행한 뷰). 없으면 단면이나 상세도를 추가한다.
  2. 어디에 다는지: `D.fillet_call(view, "필렛3#2", at, n=4)`, `D.chamfer_call(view, "모따기1#1", at, n=3)`. 끝이 보이는 호가 있으면 R 치수로, 없으면 그 곳의 모서리에 지시선 주기로 단다.
  3. 같은 크기·방향의 곳을 `Nx`로 묶는다. 패턴 피처는 `R5 / 6x 포켓`처럼 인스턴스 수로 써도 된다.
  4. 작은 R을 일반 주석(`모깎기 R0.15 이하`, `지시하지 않은 모깎기 R3`)으로 처리할지 여부
- 누락 검사(`coverage.py` 4번)가 곳 단위로 대조한다. 판정은 다음 넷 중 하나다.
  - `direct`: 그 곳의 모서리에 붙은 R/C 주기가 있다.
  - `count`: 같은 피처, 뷰에서 뒤에 겹친 곳, 가까운 곳 순으로 `Nx` 개수만큼 인정한다.
  - `pattern`: 주기의 `Nx`가 그 피처의 패턴 인스턴스 수와 같다.
  - `general`: 일반 주석이 그 크기를 덮는다.

  하나도 해당하지 않으면 `MISSING`과 모델 좌표가 나온다. "R5라는 값이 도면 어딘가에 있다"만으로는 통과하지 않는다.
- 피처 치수와 스케치 선분(`survey.json`의 `features`, `sketches`)은 설계 의도를 보여 준다. 예: 모델의 32.6이 P.C.D 반지름인지 판단하는 데 쓴다.

**데이텀과 치수 방식**은 `references/datum-strategy.md`를 따른다.
- 원통형: 중심축을 데이텀 A로 두고, 축 방향 길이는 끝면 B에서 잰다. 지름은 Ø, 구멍 위치는 P.C.D와 각도로 준다.
- 사각 가공품: 방향마다 한쪽 면을 데이텀으로 둔다. 기본 `dim_style: mixed`를 따른다.
  - 피처의 위치는 데이텀에서 한 번 잰다.
  - 크기와 피치는 피처 옆에 둔다.
  - 한쪽에 병렬 치수를 설정 `max_stack`개(기본 3)까지만 쌓는다.
  - 대칭 쌍은 중심선을 긋고 피치 하나로 준다.
  - 병렬 치수 탑은 만들지 않는다(사용자 피드백).
- 혼합형: 피처 묶음마다 데이텀을 정하고, 보고서에 적는다.
- **데이텀 기호는 쓰임이 있을 때만 단다.** 기하공차가 참조하거나, 그 면·축에서 위치 치수를 2개 이상 잴 때만 단다. 두께·Ø·대칭 피치뿐이면 기호 없이 잰다(`references/datum-strategy.md` 첫 절).

**빌드 스크립트 작성.** `<work>/build.py`를 쓴다. 시작점은 다음 순서로 고른다.
1. survey 출력의 **PREVIOUS BUILDS**에 "same part file"이 있으면, 그 폴더의 `build.py`(와 그것이 import하는 파일, `waivers.json`)를 job 폴더로 복사해 고친다. 같은 파트를 다시 그리거나 개정할 때 가장 빠르다. "PART CHANGED"면 참고만 하고, 좌표와 치수는 새 survey로 다시 확인한다.
   - 검사가 0/0/0으로 끝난 빌드는 `finalize.py`가 `~/.claude/claudedrawing/builds/<파트>/<해시8>_v<n>/`에 저장한다. 파트마다 최근 3개를 남긴다.
2. 없으면 뼈대 `examples/build_template.py`를 복사한다.
3. 비슷한 예시: `examples/build_demo_bracket.py`(사각), `examples/build_demo_flange.py`(원통)

API는 `references/drawlib-api.md`에 있다.
- 뷰는 `D.base_view(sheet_x="+x", sheet_y="+z", ...)`처럼 축으로 고른다. 이름(정면/윗면)은 템플릿마다 방향이 달라서 쓰지 않는다.
  - 파트가 Y-up이든 Z-up이든 원하는 시트 축만 주면 된다. 표준 뷰나 회전한 뷰를 고른다.
  - 다른 자리에 둘 단면은 `D.place(view, at)`로 정렬을 풀고 옮긴다.
- **뷰 단계**: 뷰만 만든 뒤 `python <work>/build.py <work> views`를 돌린다(뼈대에 들어 있다). `D.dump_edges(VIEWS)`가 모서리를 `<work>/edges.json`에 쓰고, 필렛·모따기 곳마다 어느 뷰에서 보이는지(`WHERE`)를 로그에 남긴다. 저장은 하지 않는다.
  - 모서리는 `python SKILL_DIR/scripts/edges.py <work> F --kind arc --r 5`처럼 조건을 걸어 본다(`--at x=12.5`, `--near x,y,z`). edges.json을 통째로 읽거나 조회 스크립트를 새로 쓰지 않는다.
  - 찾기 조건에 맞는 모서리가 시트의 다른 자리에 여럿 있으면 빌드 로그에 `?? ambiguous`가 찍힌다. 첫 번째가 맞는지 확인하고 조건을 좁힌다(`L`의 범위 인자, `D.Le` 양 끝점).
  - 경사면과 원의 교선은 원이 아니라 곡선(crv)으로 나온다.
  - 이런 모서리에 R 주기를 달 때는 `D.lnote`로 단다.
- 3각법으로 배치한다: 위 = 윗면, 오른쪽 = 우측면. 필요하면 단면(`up="+z"`)이나 상세도를 쓴다.
- 치수는 `D.positions(...)`로 넣는다. 데이텀에서 시작하고, `dim_style`을 따른다.
- 크기는 `D.dim`, 구멍은 `D.hole_call`, 스케치 R은 `D.radius_call`, **필렛·모따기 피처는 `D.fillet_call` / `D.chamfer_call`**(곳 id로 지정), 탭은 `D.tap_call`, 데이텀은 `D.datum_tag`으로 넣는다.
- 주기 형식은 `references/callouts.md`와 선호 설정을 따른다.
  - `DP`, `관통`, `8x` 같은 표기 글자를 build.py에 직접 쓰지 않는다. `hole_call`·`tap_call`·`fillet_call`을 쓰거나, `lnote`·`below=` 글에는 `D.prefs["depth_prefix"]` 같은 설정 값을 넣는다.
  - 그래야 사용자가 표기를 바꿔도 도면이 같은 표기로 나온다. 누락 검사도 설정의 표기로 읽으므로 표기를 바꿔도 결과가 같다.
- 등간격 패턴(톱니·슬롯 등)의 한 개만 확대한 상세도는 주기보다 먼저 `D.pattern_note(view, 16, at, "톱니")`를 단다. 그 상세도의 주기에는 전체 수량(64)을 넘긴다. 설정 `count_per_instance`(기본 true)에 따라 `4x R1`(한 개 기준) 또는 `64x R1`로 써지고, 누락 검사도 그렇게 센다(사용자 지시 2026-12-03).
- 표제란은 `D.title({...}, scale="1:1")`로 채운다. 파트가 아니라 도면 속성에 쓴다.
- 큰 파트를 여러 장에 나눌 때는 `Drawing(job, sheets=N)`과 `D.goto(k)`를 쓴다(`references/drawlib-api.md` "여러 장"). 단면의 부모 뷰는 같은 시트에 있어야 하므로, 단면만 모은 시트에는 작은 위치도를 놓고 거기서 자른다.
- 주석 블록은 `D.notes([...])`, 저장은 `D.save()`로 한다.
  - 주석 블록은 오른쪽 위 수정 내용 표 아래, 표 왼쪽 선에 맞춰 놓인다(사용자 지시 2026-12-03, 설정 `notes_under_revision`·`notes_gap_mm`). 위치는 `D.notes_anchor()`(왼쪽 위 모서리)로 미리 알 수 있으니 뷰를 배치할 때 그 아래 자리를 비워 둔다.
- 모든 치수에 `expect=` 값을 준다. 로그에 MISMATCH가 나오면 잘못 잡은 모서리다.

```
python SKILL_DIR/scripts/cycle.py <work> --keep-sw   # 빌드(<work>/build.py) -> 성공했을 때만 finalize
                                                      # finalize = 인쇄 + 배치 검사 + 누락 검사 + CNC 검사 + 파트 해시
```

## 2. 검사 → 고치기 반복 (0 / 0 / 0이 될 때까지)

`cycle.py`(= 빌드 + `finalize.py`) 요약에서 다음 넷이 모두 0이어야 끝난다.
- `cycle.py`는 빌드가 실패하면(종료 코드가 0이 아님) finalize를 돌리지 않고, 트레이스백 끝부분을 보여 준다. 전체 출력은 `<work>/cycle.log`에 있다.
- `finalize.py`를 따로 돌릴 때도, 빌드 스크립트가 마지막 저장 뒤에 바뀌었거나 마지막 빌드가 오류로 끝났으면 `STALE DRAWING`으로 멈춘다(종료 코드 2). 이전 도면을 이번 빌드의 결과로 검사하지 않기 위해서다.

| 항목 | 0이 아니면 |
|---|---|
| dimension MISMATCH / lookup failures | 모서리 찾기(`L`, `A`, `circle`) 조건을 고친다. `expect`는 모델(survey의 피처 치수·좌표)에서 온 값이다. 측정된 값으로 덮어 맞추지 않고, 잡힌 모서리가 맞는지 먼저 본다. lookup failures에는 `expect=` 없는 치수(값 검증 안 됨)와 규칙 위반(`EditTemplate`)도 들어간다 |
| layout issues | 요약의 문제마다 그 글자를 만든 빌드 호출(`<- 라벨 (뷰, at ...)`)과 비는 자리(`free if moved +3,+0 mm (at=...)`)가 붙는다. 먼저 이 줄로 `at`을 옮기고, 애매할 때만 `<work>/issues.png`(여러 장이면 `issues_2.png`…, 빨간 상자)를 본다. 옮긴 뒤에도 마지막 육안 검토는 한다. 겹침, 글자 위를 지나는 선, 표제란 침범이 대상. `no-template-blank` 한 건이면 배치 검사를 못 한 것이다: 메시지의 `template.py info <템플릿> --refresh`를 돌린다 |
| coverage missing | 빠진 치수·주기를 넣는다. 필렛·모따기 `MISSING 필렛5#3 at [...]`이면 그 곳이 끝에서 보이는 뷰에 `D.fillet_call`을 단다. 주석으로 대신했다면 `<work>/waivers.json`에 이유를 적는다(`{"what": "필렛5#3", ...}` 또는 피처 이름). `oblique face N … NOT DEFINED`는 아래 "경사면 윤곽" |

**누락 검사 6항목** (원본: `scripts/coverage.py` 머리말. 예외는 `<work>/waivers.json`에 `{"what": <키>, "reason": "..."}`):

| # | 보는 것 | 통과 조건 | 예외 키 |
|---|---|---|---|
| 1 | 구멍 묶음 | 지름별 주기 수량 = 구멍 수. 관통 / DP n / ⌴ / ⌵ / P.C.D가 **값까지 맞게** 있다(DP 51.35는 51.3이 아니다. 설정의 표기로 읽음). 반대쪽 카운터보어는 `(양면)`이나 그 값의 줄, P.C.D 피치각은 실제 등간격 피치와 같아야 하고, 등간격이 아니면 피치 하나로 주지 않는다. 탭은 `Nx M12x1.5 탭 ...` 지시선 | `4x Ø4.5 관통`, `2x Ø2.5 DP 4.725` |
| 2 | 위치 | 축마다 모든 평면 위치(바깥면·단차·포켓 벽·바닥)와 구멍 중심이 선형 치수로 데이텀에 이어진다. 대칭 치수는 양쪽을, P.C.D 주기는 그 구멍들을 잇는다. **직선 패턴**: 수량을 붙인 피치 치수(`16x` + 16)는 그 줄의 모든 위치가 실제로 있을 때 줄 전체를 잇고, 수량을 붙인 폭 치수(`17x` + 10.8)는 그 줄의 모든 위치에 같은 간격을 잇는다 | `plane z 24.6` |
| 3 | 내부 R·외부 라운드 | 그 R 값이 반지름 치수나 노트에 있다. 스케치로 만든 내부 R은 곳 수도 센다: 주기의 `Nx` 합이 곳 수보다 적으면 **경고**(지금은 누락으로 세지 않음) | `R2.5` |
| 4 | 필렛·모따기 피처 | 곳마다 direct / count / pattern / general 중 하나(1절). 주기의 `Nx`가 같은 모양의 곳 수보다 크면(`99x R1`에 곳 64) 누락 1건 | `필렛3`, `필렛3#2` |
| 5 | 바깥 지름(원통형) | 그 지름 값이 치수에 있다 | `Ø50` |
| 6 | 경사면 윤곽 | 아래 "경사면 윤곽". 각도 노트는 그 면의 실제 각도(축이나 축에 수직인 면과 이루는 각, ±0.5°)일 때만 인정한다. 넓이가 같아도 방향이 무관한 면은 다른 묶음이다 | `oblique face 157` |

- 예외(`waivers.json`)에는 이유(`reason`)가 있어야 한다. 이유가 빈 예외는 무시하고 목록으로 보여 준다. 쓰이지 않은 예외도 `NOT USED`로 보여 주니 지운다.

- 선호 설정 `cnc_check: false`면 CNC 검사(가공 불가 내부 R·언더컷·깊은 구멍)와 CNC 빨간 원을 건너뛴다. 얇은 면(MDL)은 그대로 본다. 보고에 "CNC 검사 꺼짐"이라고 적는다.
- **경사면 윤곽** (누락 검사 6번, 2026-12-04 추가): x·y·z에 수직이 아닌 평면(경사 리브, 방사형 포켓 옆면, 노치 빗면)은 방향과 위치가 도면에 있어야 한다. 다음 중 하나가 있으면 통과한다.
  - 그 면의 모서리에 건 각도 치수
  - 그 면 위 두 점까지의 선형 치수 2개. 점은 그 면의 모서리이거나 `D.spoint`로 찍은 가상 꼭짓점이다. 필렛에 가려 모서리가 없으면 가상 꼭짓점을 쓴다.
  - 각도(°)가 적힌 지시선 주기
  - 이미 정의된 경사면과 평행한 면이면 선형 치수 하나. 예: 경사벽 두께 5. 방향은 평행한 면에서 오고, 치수 하나가 위치를 정한다.

  넓이가 같은 면(패턴·대칭 복사)은 한 묶음으로 보고, 하나만 정의돼도 통과한다. "미기입 형상은 3D 모델 기준" 같은 일반 주석은 인정하지 않는다. 정말 치수를 주지 않을 이유가 있으면 `waivers.json`에 `{"what": "oblique face 157", "reason": "..."}`로 이유를 남긴다(예: "삼각 포켓 빗변: 두 변 29.5, 31과 R5로 정해짐").
  - 위치 연결 검사(2번)는 축에 수직인 면만 보기 때문에, 이 검사가 없으면 아무도 위치를 주지 않은 경사면이 있어도 0/0/0이 나온다. 2026-12-04 effort 비교에서 medium과 high 도면이 실제로 이렇게 통과했다.
- CNC 검사 결과는 실패가 아니다. 사용자에게 알릴 내용이다. PDF에 빨간 원 주석(CNC-1 …)으로 들어간다. 얇은 면은 `MDL-1 …`로 들어간다.
- 판단 기준은 `references/cnc-rules.md`에 있다. 최소 공구 R과 깊이 비율은 선호 설정에서 읽는다.
- 마지막에는 `<work>/sheet.png`와 확대 크롭을 **직접 눈으로 본다**:
  ```
  python SKILL_DIR/scripts/pdfout.py render <pdf> <png> 200 x0 y0 x1 y1 [--page N]   # x0..y1 = 시트 mm(y 위쪽), N은 1부터
  ```
  자동 검사는 보조 수단이다.

## 3. 보고

사용자에게 다음을 알린다.
1. 파일 경로(SLDDRW, PDF)
2. 뷰 구성과 데이텀
3. 치수 수와 MISMATCH 0
4. 누락 검사 결과(예외로 둔 항목 포함). 필렛·모따기 피처마다 몇 곳이고 어떻게 표시했는지 포함
5. CNC·MDL 빨간 원 목록. MDL은 어느 피처의 어느 스케치가 얼마나 어긋났는지 포함
6. 비워 둔 칸(도번, 수량, 후처리 등)
7. 모델 값이 의심스러운 곳. 예: P.C.D가 반지름 값처럼 보이는 경우

끝나면 `python SKILL_DIR/scripts/swconn.py finish`(또는 `--keep-sw` 없이 finalize)로 내 SolidWorks를 닫는다.

## 4. PDF 피드백 반영 (표시한 곳만 수정)

사용자는 PDF 뷰어(Acrobat, Edge 등)에서 **원·사각형·펜으로 표시하고 메모를 단** PDF를 돌려준다. 손글씨 스캔은 지원하지 않는다. 그런 파일이 오면 주석이 없다고 알린다.
- Edge·Chrome에서 펜으로 그리고 저장하면 표시가 주석이 아니라 페이지 그림으로 바뀌고, 보정 메타데이터도 사라진다(평탄화). 이런 표시도 읽는다.
  - 원본 PDF는 이전 작업들 중에서 글자 위치가 맞는 것으로 자동으로 찾는다. 못 찾으면 `--ref <원본.pdf>`를 준다.
  - 원본에 없던 색 선이 표시가 되고, 새로 생긴 글자는 메모가 된다.
- **메모 없이 원만 있으면** 원 안의 모서리가 무엇인지(`markup.py` 출력의 `faces by` = 그 모서리 양쪽 면을 만든 피처) 먼저 조사해서 설명한다. 무엇을 고칠지는 짐작하지 않는다.

```
python SKILL_DIR/scripts/revise.py start "<표시된.pdf>"     # 표시 읽기 + v(n+1) 복사본 + 수정 전 인벤토리
python SKILL_DIR/scripts/markup.py "<표시된.pdf>" --out <json>   # 고치기 전에 표시만 읽어 볼 때 (새 버전을 만들지 않음)
```
- 출력에는 표시(M1, M2 …)마다 메모와, 그 안에 글자가 있는 치수·주기의 (뷰, 이름)이 나온다. 원 안 모델 모서리와 그 면을 만든 피처도 나온다. 자세한 내용은 `<work>/markup.json`에 있다.
- `<work>/revise.py`를 쓴다. 표시된 것만 다룬다.
  ```python
  D = Drawing(job, edit=True)
  D.move_ann(view, name, (x, y))
  D.set_dim_text(view, name, 4, "...")
  D.delete_ann(view, name)
  ```
  새 치수가 필요하면 `D.dim` 같은 생성 함수를 쓴다(뷰는 `D.view("도면뷰2")`). 마지막에 `D.save()`.
- 메모가 형상 변경이면(예: "R3으로") 도면만 고치지 않는다. 모델 수정이 필요하다고 보고한다.

```
python SKILL_DIR/scripts/revise.py finish <work> [--keep-sw]   # finalize 전부(인쇄·배치·누락·CNC·파트 해시) + 전후 비교
python SKILL_DIR/scripts/cycle.py <work> --script revise.py [--keep-sw]   # 수정 스크립트 실행 -> 성공했을 때만 finish
```
- `CHANGED OUTSIDE MARKS`가 0이어야 한다. 0이 아니면 표시 밖이 바뀐 것이니 원인을 찾아 되돌린다. 모든 표시에서 25 mm 넘게 떨어진 곳에 새로 생긴 주석도 여기에 들어간다.
- `finish`가 `finalize.py`의 검사를 모두 하므로 `finalize.py`를 따로 돌리지 않는다. 요약 형식도 같다.

## 5. 문제가 생기면

- 먼저 `python SKILL_DIR/scripts/app.py doctor`로 환경을 점검한다(SolidWorks, 템플릿, 패키지, PDF 프린터, 남은 내 인스턴스, GitHub).
- `references/api-notes.md`: SolidWorks API 함정과 해결법. 예: PDF는 인쇄로 만든다, 원 치수는 중심 기준으로 고정한다, 단면이 뒤집힌다, 데이텀을 치수에 붙인다.
- 템플릿 분석이 이상하면 `python SKILL_DIR/scripts/template.py info <tpl> --refresh`를 돌린다. 결과는 `~/.claude/claudedrawing/templates.json`에, 배치 검사가 빼는 빈 템플릿 인쇄본은 `~/.claude/claudedrawing/_templates/`에 저장된다. 인쇄본이 없어지면 다음 분석 때 다시 만든다.
- 내 SolidWorks가 남아 있으면 `python SKILL_DIR/scripts/swconn.py finish`. 사용자 PID는 절대 건드리지 않는다.
- CNC 검사는 조사 때 저장한 파트 형상(`%TEMP%/claudedrawing/_geometry/<sha256>.npz`)을 쓴다. 파트 파일이 한 바이트라도 바뀌면 자동으로 다시 읽는다. 결과가 이상하면 `python SKILL_DIR/scripts/cnc_check.py <work> --no-cache`로 새로 읽어 비교한다.
- `swconn`은 COM 호출을 빠르게 하는 두 가지를 기본으로 켠다: 내 인스턴스의 `CommandInProgress`와 돌려받은 객체의 지연 포장(`references/api-notes.md`). 도면이 이상하게 나오면 `CLAUDEDRAWING_SLOW_COM=1`을 설정하고 다시 돌려 비교한다. 빌드 스크립트에서 주석을 놓은 뒤 `GetExtent`로 크기를 재서 다시 옮기는 코드를 직접 쓸 때는 `with live(D.sw):` 안에서 한다. 밖에서는 이전 크기가 나온다.

## 6. 백그라운드 실행 (설정 화면에서 시작)

설정 화면의 **도면 그리기** 탭에서 시작한 실행은 사람이 지켜보지 않는다. 환경 변수 `CLAUDEDRAWING_BACKGROUND=1`이 켜져 있고, 프롬프트에도 그렇게 적혀 있다. 이때는 위 절차에 아래를 더한다 (사용자 결정 2026-12-07). Claude와 GPT 모두 같은 규칙이고, 에이전트마다 다른 도구 제약은 `references/agent-claude.md` / `references/agent-codex.md`의 "백그라운드 실행"에 있다.

1. **묻지 않고 끝까지 그린다.** 검사가 0 / 0 / 0이 될 때까지 간다. 사용자에게 묻는 도구는 막혀 있다.
   - 1절의 "얇은 면은 그리기 전에 묻는다"는 여기서는 "도면에 덮지 않고(MDL 빨간 원이 남게) 그리고, 질문으로 남긴다"로 바뀐다.
   - 모르는 값(도번, 수량, 후처리, 탭 깊이 등)은 비워 두고 질문으로 남긴다. 지어내지 않는다(규칙 6).
   - 판단이 갈리는 것(일반 주석으로 처리할지, 예외로 둘지)은 안전한 쪽으로 그리고, 고른 것을 질문으로 남긴다.
2. **질문은 `$CLAUDEDRAWING_RUN_DIR/questions.json`에 적는다** (프롬프트에 경로가 있다). 질문이 없으면 파일을 만들지 않는다. 설정 화면이 끝난 뒤 카드로 보여 주고, 사용자가 답하면 같은 대화가 이어진다.
   ```json
   {"questions": [
     {"id": "Q1", "topic": "얇은 면 MDL-1",
      "text": "팔 끝에 1 × 0.76 경사면이 있습니다. 사선 컷4 스케치 끝점이 벽면보다 1 mm 앞에서 끝나 생긴 것으로 보입니다. 의도한 형상인가요?",
      "options": ["의도한 형상 — 치수로 정의", "모델 수정 필요 — 도면은 그대로"],
      "where": "MDL-1, 시트 1 정면도"}
   ]}
   ```
   - `text`는 도면을 보지 않은 사람도 알 수 있게 쓴다(무엇이, 어디에, 왜 묻는지). `options`는 2~4개, 없으면 빈 목록(직접 입력).
3. **파일은 작업 폴더 안에만 쓴다** (`$CLAUDEDRAWING_WORKSPACE`). TEMP가 `<작업 폴더>/tmp`로 잡혀 있어 job 폴더는 저절로 그 안에 생긴다. 완성 도면은 스크립트가 평소처럼 설정의 저장 폴더에 저장한다. 이것은 허용된 동작이니 `job.json`의 `out_dir`·`drawing`·`pdf`나 템플릿 캐시 위치를 작업 폴더로 바꾸지 않는다.
4. **명령은 python과 읽기 명령만** 통과한다(`scripts/runguard.py`). `rm`, `git`, `$( )`, PowerShell 스크립트 블록 등은 막힌다. 막히면 같은 일을 하는 python 스크립트를 작업 폴더에 써서 돌린다. 하위 에이전트·웹·MCP는 쓰지 않는다.
5. **끝나면 내 SolidWorks를 닫는다** (`--keep-sw` 없이 finalize, 또는 `swconn.py finish`). 설정 화면도 실행이 끝나면 한 번 더 확인해 닫는다.
6. **마지막 응답은 3절 보고를 짧게** 쓴다. 설정 화면의 실행 기록에 그대로 보인다.
7. **답을 받아 이어지는 실행**("사용자가 질문에 답했다")에서는 `survey.py`로 새 job(v n+1)을 만들고, 이전 job의 빌드 스크립트(`build.py`와 그것이 import하는 파일)·`waivers.json`을 가져와 고친다. 가져온 코드에 저장 경로나 템플릿 캐시를 바꾸는 줄이 있으면 지운다(규칙 9). 이전 버전 파일은 덮어쓰지 않는다. "모델 수정 필요" 답은 도면 숫자를 바꾸지 않고 보고에 남긴다(규칙 7).
8. **멈췄다가 이어지는 실행**(중지, 사용량 한도)에서는 마지막 job 폴더와 `report.json`부터 보고 남은 일을 한다. 내 SolidWorks는 닫혀 있으니 `get_sw`가 새로 띄운다.
