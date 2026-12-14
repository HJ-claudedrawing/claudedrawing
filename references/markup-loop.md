# PDF 표시 → 부분 수정 루프

## 사용자 안내 (그대로 전달해도 됨)

1. 받은 `..._claudedrawing_vN.pdf`를 PDF 뷰어(Acrobat Reader, Edge, Foxit 등)로 연다.
2. 고칠 곳에 **원·사각형·펜** 주석을 그린다.
3. 그 주석에 메모를 단다. 또는 바로 옆에 **메모(스티커)·텍스트 상자**를 둔다. 예: "이 치수 오른쪽으로", "여기 위치 치수 빠짐", "R3으로".
4. 저장해서 돌려준다. 파일 이름은 바꿔도 된다. PDF 안에 도면 경로와 좌표 보정값이 들어 있어서 그걸로 찾는다.
   - Edge·Chrome 펜으로 그리고 저장해도 된다. 이때 표시는 페이지 그림으로 바뀌고 보정값도 사라진다. 그래도 원본 PDF를 글자 위치로 찾아 맞춘다.
- 종이에 손으로 쓰고 스캔한 파일은 읽지 않는다. 표시가 없는 PDF는 "표시를 찾지 못함"으로 끝난다.
- 빨간 CNC 원(작성자 claudedrawing)은 무시한다. 지우지 않아도 된다.

## 에이전트 절차

0. 메모 없이 원만 있거나 무엇을 고칠지 애매하면, 새 버전을 만들기 전에 `python scripts/markup.py <표시된.pdf> --out <json>`으로 표시만 읽는다.
   - 원 안의 모델 모서리마다 그 양쪽 면을 만든 피처(`faces by`)가 나온다.
   - 그것으로 형상을 설명하고 사용자에게 묻는다. 모델 문제면 "모델 수정 필요"로 보고한다.
1. `python scripts/revise.py start <표시된.pdf>` (원본을 못 찾으면 `--ref <원본.pdf>`)
   - 표시마다 메모, 그 안에 글자가 있는 주석(뷰, 이름, 값), 그 안의 모델 모서리가 나온다.
   - 보조선만 지나가는 치수는 `lines_through`로 따로 나온다. 보통은 대상이 아니다.
   - 이전 도면 이후 파트가 바뀌었으면 경고가 나온다. 그 경우 뷰가 새 형상으로 바뀌므로 "표시한 곳만"이 성립하지 않는다. 사용자에게 알린다.
2. 메모를 해석해서 `<work>/revise.py`를 쓴다(`references/drawlib-api.md`의 수정 모드).
   - 위치·문구 수정: `move_ann`, `set_dim_text`, `set_note_text`
   - 삭제: `delete_ann`
   - 추가(빠진 치수): 생성 함수. 새 주석은 표시 근처에 둔다.
   - 형상 변경 요청(R, 길이 값 자체)은 도면을 고치지 않고 "모델 수정 필요"로 보고한다.
   - 메모가 애매하면 사용자에게 묻는다.
3~4. `python SKILL_DIR/scripts/cycle.py <work> --script revise.py [--keep-sw]` (수정 스크립트가 성공했을 때만 finish). 따로 돌리면 `python <work>/revise.py <work>` 다음 `python SKILL_DIR/scripts/revise.py finish <work>`
   - `finalize.py`가 하는 일(인쇄, 배치·누락·CNC 검사, 파트 해시)을 모두 하고 전후 비교를 더한다. `finalize.py`를 따로 돌리지 않는다.
   - `CHANGED OUTSIDE MARKS: 0`을 확인한다(표시 밖은 그대로). 모든 표시에서 25 mm 넘게 떨어진 곳에 새로 생긴 주석도 여기에 센다.
   - `changed inside`와 `added`가 의도와 맞는지 본다.
   - 요약(MISMATCH, 배치, 누락, CNC)을 보고한다.
