# SolidWorks API 함정 모음 (확인된 것만)

SolidWorks 2025 SP5 한국어판, Python 3.12 + pywin32에서 확인했다. 대부분 `scripts/`에 이미 반영돼 있다. 새 함정을 만나면 이 표에 추가한다.

## 연결·세션

| 증상 | 해결 |
|---|---|
| 사용자 세션에 붙어 작업을 망칠 위험 | `GetActiveObject` 금지. 별도 `SLDWORKS.exe` + ROT `SolidWorks_PID_<pid>` (`swconn.get_sw`) |
| 두 번째 인스턴스가 "저널 파일을 만들 수 없습니다" 창에서 멈춤 | 내 PID 소유 대화상자만 자동으로 확인(`swconn`) |
| 치수를 만들 때마다 "수정" 대화상자가 떠서 스크립트가 멈춤 | `SetUserPreferenceToggle(10, False)`. 레지스트리 전역이라 끝나면 원래 값으로(`swconn.finish`) |
| 일부 멤버가 속성인지 메서드인지 환경마다 다름 | `swconn.G(obj, name, *args)` |
| 선택 인자에 None을 넣으면 형식 불일치 | `swconn.EDV()` (빈 IDispatch VARIANT) |
| early-bound 인터페이스 필요(IView, IEdge, IFace2, IDimension …) | `swconn.E(obj, "IView")`. 형식 라이브러리 major = SW 버전(2025 = 33) |
| 외부 프로그램의 COM 호출이 기본 상태에서 한 번에 약 2.7 ms. SolidWorks가 호출마다 별도 명령으로 처리하기 때문 | `swconn.get_sw()`가 내 인스턴스에 `CommandInProgress = True`를 켬 → 호출당 0.1~0.16 ms(모서리 669개 읽기 53초 → 3.3초). `finish()`와 각 프로세스 종료 때 끔 |
| `CommandInProgress`가 켜져 있으면 주석의 `GetExtent`가 갱신되지 않음. 글자 높이를 바꾸거나 옮긴 직후 재면 이전 크기·위치가 나와 주석 블록이 시트 밖으로 감 | 놓고 재는 코드(`note`, `notes`, `scale_text`, 템플릿 분석), 인벤토리 읽기, 인쇄는 `with swconn.live(sw):` 안에서 실행(끄고 다시 켬, 중첩 가능) |
| `CommandInProgress`는 개수를 셈: True를 두 번 켜면 False도 두 번 해야 꺼짐. 앞 프로세스가 켜 둔 채 끝나면 다음 프로세스에서 한 번 끄는 것으로는 안 꺼짐 | `command_in_progress()`: 이미 켜져 있으면 다시 켜지 않음. 끌 때는 False가 읽힐 때까지 반복. 프로세스가 끝날 때(`atexit`) 끔 |
| 주석의 표시 상자(`GetDisplayData`)를 읽으면 주석당 약 40 ms(94개에 13.7초). 이 상자는 PDF 표시 위치 찾기와 수정 전후 비교에만 쓰임 | `finalize`는 `inventory.read_open(d, boxes=False)`: 표시 데이터 없이 빠른 상태로 읽고 노트 상자(`GetExtent`)만 `live`에서 잼(0.8초, 나머지 값은 같음). `markup`과 `revise finish`는 `boxes=True` |
| 인쇄가 끝났는지 1초 간격으로 보면 최소 2초 대기 | 0.2초 간격, 크기 0.6초 동안 그대로 + 끝에 `%%EOF` + PyMuPDF로 열림(`pdfout._pdf_done`) |
| pywin32가 메서드가 돌려준 객체마다 형식을 다시 물음(`GetTypeInfo`+`GetTypeAttr`, 숨은 왕복 2번). `GetTwoAdjacentFaces2`가 2.7 ms가 아니라 28 ms | `swconn._Lazy`: 돌려받은 객체를 처음 속성을 읽을 때까지 포장하지 않음. `E(obj, ...)`, 인자로 넘기기, `==`는 추가 호출 없음. 의심되면 `CLAUDEDRAWING_SLOW_COM=1`로 둘 다 끄고 비교 |
| 파트 형상 읽기가 수천 번 호출(면 265·모서리 669개) | `survey.py`가 면·모서리를 한 번 읽어 `%TEMP%/claudedrawing/_geometry/<파트 sha256>.npz`에 저장하고, `cnc_check.py`는 파트 파일이 같으면 이것을 씀. 의심되면 `cnc_check.py <job> --no-cache` 또는 파일 삭제 |

## 파트 조사

| 증상 | 해결 |
|---|---|
| 구멍 원통면이 반쪽 두 개로 나뉨 | 같은 축·반지름 조각을 합친 뒤 각도 범위로 완전 원통 판정(`survey.merge_cylinders`) |
| 테셀레이션이 거칠어 완전 원통을 부분 원통으로 오판 | 최대 각도 간격이 중앙값의 2.5배 이하면 완전 원통 |
| 4개 구멍 직사각형 배치를 P.C.D로 오인 | 등간격이거나 중심이 원형 형상의 축일 때만 P.C.D |
| 구멍 바닥·카운터보어 바닥이 일반 평면 위치에 섞임 | 구멍 축 안의 평면은 `hole_faces`로 분리 |
| `GetMaterialPropertyName2` 형식 불일치 | early-bound `IPartDoc`으로 호출 |
| 같은 구멍 묶음이 2개 + 1개로 쪼개짐 | 축 벡터에 `-0.0`이 섞여 json 키가 달라짐 → `np.round(ax, 4) + 0.0` |
| 필렛이 패턴·대칭 복사로 늘어나면 `IFeature.GetFaces`만으로는 원본 곳만 나옴 | 모든 면에서 `IFace2.GetFeature()`로 만든 피처를 읽고, 패턴 피처 소유 면은 원본 필렛 면과 (종류, R, 면적 ±2%)로 맞춰 같은 필렛에 넣음 |
| "R5가 도면 어딘가에 있음"만 보는 누락 검사가 같은 R의 다른 위치 누락을 놓침 | 필렛·모따기는 곳(이어진 면 묶음) 단위로, 주석이 붙은 모서리 끝점이 그 곳의 면 위에 있는지 확인(`geom.on_surface`) |
| R 치수 글자를 호의 범위 밖에 두면 호 연장선(반원)이 그려짐 | `fillet_call`이 글자 방향과 호의 범위를 비교해 범위 밖이면 지시선 노트로 바꿈 |
| 지시선 끝을 `SetLeaderAttachmentPointAtIndex`로 옮기면 모서리와의 연결이 끊김(누락 검사가 잡음) | 노트 만들기 전에 모서리를 `SelectByID2("", "EDGE", 시트 x, y)`로 그 점에서 집어 선택(`lnote(pick=D.edge_mid(e))`) |
| 부분 원호 위 구멍(예: 틸트 축 둘레 45° 간격 4개)이 P.C.D로 안 잡힘 | 중심을 구멍 무게중심이 아니라 평행한 원통면(R ≥ 5, 부분 원통 포함) 축에서 찾고, 가장 큰 간격 하나를 뺀 나머지가 같으면 부분 원호 등간격으로 인정 |

## 뷰

| 증상 | 해결 |
|---|---|
| 이름이 "정면"인 뷰가 템플릿마다 방향이 다름(Z-up 템플릿 정면 = Y×Z) | 축으로 고른다: `base_view(sheet_x, sheet_y)`. 맞는 게 없으면 같은 방향 뷰를 `view.Angle`로 회전 |
| 한국어판에서 `"*Front"`가 None | 이름 후보 목록(`*정면`, `*Front` …)을 차례로 시도 |
| 단면이 위아래 뒤집힘 | `section(..., up="+z")`가 확인 후 `IDrSection.SetReversedCutDirection`으로 뒤집고, 실제 외곽 중심 기준으로 다시 옮긴다(정렬 해제) |
| 정렬된 뷰 `Position`이 안 먹음 | `IView.RemoveAlignment()` 후 late-bound `view.Position = VARIANT(VT_ARRAY\|VT_R8, [x, y])` |
| 척도가 안 바뀜 | `UseSheetScale=False` + `ScaleDecimal` |
| 자동 중심 표시가 지저분함 | 문서 토글 189/190/308/309/402 False |

## 모서리·치수

| 증상 | 해결 |
|---|---|
| 좌표 클릭 선택이 상세도·단면도에서 뷰 자체를 잡음 | `IView.GetVisibleEntities2(None,1)`로 모서리를 받아 모델 좌표로 찾고 `IView.SelectEntity` |
| 원 사이 선형 치수가 가끔 접선까지 잼(8 → 4.7) | 만든 직후 `IDimension.SetArcEndCondition(i, 0)` (0 중심, 2 최소, 3 최대). `dim()`에서 기본 적용 |
| 원 반지름 허용오차가 크면 0.025 mm 구멍 마법사 원까지 잡힘 | 반지름 허용오차 0.01 |
| 정면으로 보이는 원형 모서리는 직선이 아니라 호로 나옴 | `A(v, r, ...)`로 찾는다. 세로 치수는 정상으로 나옴 |
| 150.32가 150.3으로 표시 | 0.1의 배수가 아니면 `SetPrecision3(2,2,2,2)` |
| `SetText(1, ...)`가 Ø/R 기호를 지움 | 앞 문구에 `<MOD-DIAM>` / `R`을 직접 넣음 |
| 스케치 점과 모델 모서리 사이 치수 실패, 혼합 선택 불안정 | 뷰 스케치 요소끼리 치수(가상 꼭짓점은 점 + 보조선) |
| 데이텀을 치수에 붙이면 위치 x가 0으로 고정됨 | 치수를 `SelectByID2(GetNameForSelection(), "DIMENSION", x, 치수선 y)`로 선택한 뒤 `InsertDatumTag2`. 붙는 x = 선택 x |
| `Annotation.Select3(False, None)` 형식 불일치 | `Select3(False, EDV())` |
| 가로/세로 치수 글자를 지정한 x(또는 y)에 두어도 가운데로 돌아감(중심선이 글자를 관통) | 만든 뒤 `GetAnnotation().SetPosition2(x, y, 0)` (`dim(..., text_at=True)`) |
| 두 치수를 같은 열에 이어 두면(4 + 10) 작은 치수의 바깥 화살표 꼬리가 옆 치수 글자를 관통 | 작은 치수는 한 열 옆으로 |

## 노트·표제란

| 증상 | 해결 |
|---|---|
| 한 줄 노트에 원 테두리 | `SetBalloon(0, 0)` |
| 노트 글자가 큼 | `GetTextFormat(0)` → `CharHeight` → `SetTextFormat(0, False, tf)` |
| 노트가 시트 밖(음수)에 생김 | 뷰 스케치가 활성 상태였음 → `ActivateSheet` 후 `InsertNote` |
| `InsertNote` 기준점이 왼쪽 위가 아님 | `GetExtent`로 실제 상자를 읽고 보정 |
| 표제란이 파트 속성(`$PRPSHEET`)을 읽어서, 파트를 안 고치면 SLDDRW를 다시 열 때 빈칸 | `EditTemplate`에서 시트 형식 노트 링크를 `$PRP:`로 바꾸고 도면 사용자 정의 속성에 값 저장(`title()`) |
| 링크를 바꾸면 파트에 있던 값(예: 작성부서)이 사라짐 | 파트 사용자 정의 속성을 모두 도면 속성으로 복사. late-bound `Get6`는 형식 불일치(출력 인자) → `E(cpm, "ICustomPropertyManager").Get6(name, False)` = (상태, 원문, 해석값, …) |
| 도명이 길면 표제란 밖으로 넘침 | 짧게(배치 검사 `text-outside-frame`로 잡힘) |
| 척도 칸 위치를 API로 못 찾음(라벨이 벡터 글꼴) | 단위·중량 칸 간격으로 추정, 또는 선호 `scale_note_xy` |

## PDF

| 증상 | 해결 |
|---|---|
| 백그라운드 인스턴스 `SaveAs(.pdf)`에서 치수·표·표제란 글자가 빠짐 | 인쇄: 읽기 전용으로 다시 열기(`UserControlBackground=True`) → `PrintOut3(..., "Microsoft Print to PDF", path)` |
| 용지 코드 | 프린터 드라이버 목록(`DeviceCapabilities`)에서 ISO 이름으로 찾음. 기본 A3 = 8, A2 = 66, A1 = 170 |
| 시트 ↔ PDF 좌표 | ScaleToFit은 균일 배율로 가운데 정렬. 계산식 + 노트 글자 위치로 검증하고 PDF 메타데이터에 저장 |
| 도면틀·표제란 위치를 API로 못 읽음 | 빈 템플릿을 한 번 인쇄해서 벡터 선으로 분석(`template.py`, 캐시). 표제란은 계단 모양 |
| FreeText 주석이 메모 내용을 그대로 표시 | 라벨용 FreeText의 내용은 짧게, 설명은 원 주석의 메모에 |
| Edge·Chrome(PDFium)에서 펜으로 그리고 저장하면 주석이 0개, 메타데이터(보정값)도 없음 | 펜 자국은 채워진 색 경로로 페이지에 들어간다. 이전 작업 PDF 중 글자와 위치가 가장 많이 겹치는 것(Jaccard)을 원본으로 찾고, 원본에 없는 색 경로를 표시로 읽는다. 우리 빨간 원도 같이 평탄화되므로 원본의 claudedrawing 주석 상자 안은 뺀다(`markup.flat_marks`) |
| PyMuPDF `page.get_drawings()`가 주석 모양까지 돌려줘서, 정상 원 주석·CNC 원이 평탄화 표시로 한 번 더 잡힘 | 메모리 사본에서 주석을 지운 페이지로 본문만 읽는다(`markup._content`) |
| 고치지 않은 표제란 노트의 글자 상자가 다시 열 때마다 0.1~0.3 mm 흔들려 "표시 밖 변경"으로 잡힘 | 전후 비교에서 글자·값은 그대로 비교하고 상자는 0.5 mm까지 허용(`revise._same`) |

## 모델 확인

| 증상 | 해결 |
|---|---|
| 탭 구멍이 누락으로 나온다(조사는 탭 드릴 Ø10.5를 본다) | 탭은 지름 치수가 아니라 지시선 주기 'Nx M12x1.5 탭 …'로 단다. `coverage`는 구멍 축 위 원에 붙은 탭 주기를 그 구멍 묶음의 주기로 센다 |
| 필렛 R 치수가 엉뚱한 원(구멍 테두리)에 달려 MISMATCH | 필렛 곳의 모서리 중 그 R이 아닌 원은 `fedge`가 'edge'로 돌려줘서 `fillet_call`이 지시선 주기로 단다 |
| 도면에 1 mm 남짓한 이중선이 생김(예: 팔 끝 1 × 0.76 경사면) | 사선 컷의 스케치 끝점이 벽면보다 1 mm 앞에서 끝나 남은 띠 면이다. 도면 문제가 아니라 모델 문제다. `survey.thin_faces`가 폭 < `thin_face_mm`인 띠를 찾고, 필렛·모따기 옆 랜드는 뺀다. 면을 만든 피처는 `IFace2.GetFeature`, 원 안 모서리의 피처는 `IEdge.GetTwoAdjacentFaces2`로 읽는다 |

## 여러 장

| 증상 | 해결 |
|---|---|
| `NewSheet3/4`가 '시트 형식/크기' 대화상자를 띄우고 멈춘다(옵션 `swDrawingShowSheetFormatDialog`(353)이 꺼져 있어도) | `swconn.dialog_guard(pid, ...)`로 **내 PID의** 그 대화상자만 닫는다(취소). 시트는 만들어진다 |
| 새 시트에 표제란이 없다 | 템플릿이 가리키는 `.slddrt`가 이 PC에 없다(다른 회사 경로). 첫 시트에서 `ISheet.SaveFormat(path)`로 저장하고, 새 시트에 `SetTemplateName(path)` + `ReloadTemplate(False)` |
| 빈 시트 복사(`EditCopy` + `PasteSheet`)는 빠르지만 가끔 실패한다 | Windows 클립보드를 거친다(사용자 클립보드를 덮어쓰고, 다른 프로그램이 쓰는 중이면 실패). 쓰지 않는다 |
| `ISheet.SetName`이 실패를 돌려주는데 이름은 바뀌어 있다 | 반환값을 믿지 말고 `GetSheetNames`로 다시 읽는다 |
| 여러 장 인쇄 | `PrintOut3`의 페이지 배열은 범위 쌍: `[1, n]`이 1~n쪽 |
| `GetFirstView`/`GetNextView`는 활성 시트만 돈다 | `swconn.each_sheet(d)`로 시트를 하나씩 활성화하며 읽는다(인벤토리, 모서리) |
| 부모 척도로 만든 단면을 `scale`로 키우면 이름표('A-A (1 : 1)')가 단면 선 위에 남는다 | 이름표는 그 뷰의 빈 글자 노트다. `D.section(..., scale=)`이 `D.label_below(v)`로 외곽 아래로 옮긴다 |
| 단면 뒤로 다른 형상이 다 보인다(팔 단면에 몸통 전체) | `IDrSection.SetDisplayOnlySurfaceCut(True)` = `D.section(..., slice=True)` |

## 수정 모드

| 증상 | 해결 |
|---|---|
| 편집하려고 연 도면의 `~$` 잠금 파일을 사용자 세션으로 오인 | 잠금 검사는 열기 전에만, 저장 시 제자리 저장은 `Save3` |
| 치수 상자에 보조선까지 포함돼 표시 영역에 엉뚱한 치수가 걸림 | 글자 상자(`box`)와 전체 상자(`full_box`)를 구분 |

## 셸

- Git Bash heredoc 안에 한글, `Ø`, `…`가 들어가면 깨진다. 스크립트는 파일로 써서 실행한다.
- 한글 출력은 `PYTHONUTF8=1`.
- `python -I`(격리 모드)는 `PYTHONUTF8`을 무시한다. 한글이 `����`로 보이면 데이터가 아니라 콘솔 인코딩 문제다. `python -X utf8 -I`로 실행한다.
