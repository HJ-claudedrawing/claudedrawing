# claudedrawing

**SolidWorks 파트로 CNC 가공 도면을 그리는 AI 에이전트 스킬입니다.** Claude Code와 Codex(GPT)에서 돌아갑니다.

- 파트는 읽기만 합니다.
- 내 도면 템플릿과 치수 습관을 따릅니다.
- 치수 누락과 엔드밀로 못 깎는 내부 R을 검사합니다.
- PDF에 표시한 곳만 고쳐 다음 버전을 만듭니다.

> **English:** an agent skill for Claude Code or OpenAI Codex that drafts machining drawings from SolidWorks parts (read-only), in your own template and dimensioning style. It checks for missing dimensions and corners an end mill cannot cut, prints a PDF, and applies only the changes you mark on that PDF. The docs are Korean-first; see [English](#english) at the end.

```
"C:\CAD\bracket.SLDPRT" 가공 도면 그려줘. 수량 2EA, 흑색 아노다이징.
```
→ `bracket_claudedrawing_v1.SLDDRW` + `.pdf`, 검사 결과, 물어볼 것 목록

## 하는 일

| | |
|---|---|
| 파트는 건드리지 않음 | 별도 SolidWorks 인스턴스에서 읽기 전용으로 열고, 작업 전후 SHA-256으로 확인합니다. 사용자가 열어 둔 SolidWorks에는 붙지 않습니다 |
| 이름 규칙 | `bracket.SLDPRT` → `bracket_claudedrawing_v1.SLDDRW` / `.pdf`. 버전은 자동으로 올라가고, 기존 파일을 덮어쓰지 않습니다 |
| 템플릿 | SolidWorks 설정의 템플릿 폴더에서 크기에 맞는 것을 고르고, 도면틀과 표제란 위치를 자동으로 분석합니다 |
| 데이텀 | 원통형은 중심축과 끝면, 사각형은 방향마다 한쪽 면을 씁니다. 혼합형은 피처 묶음별로 정합니다 |
| 치수 방식 | 기본은 `mixed`입니다. 위치는 데이텀에서 한 번 재고, 크기와 피치는 피처 옆에 두며, 한쪽에 병렬 치수를 최대 3단까지 쌓습니다. `baseline`, `chain`으로 바꿀 수 있습니다 |
| 누락 검사 | 구멍 수량과 주기 형식을 봅니다. 모든 면 위치와 구멍 중심이 치수로 데이텀까지 이어지는지, R과 지름이 있는지도 봅니다 |
| 필렛·모따기 | FeatureManager의 필렛·모따기 피처를 패턴·대칭 사본까지 위치별로 읽습니다. 그리고 모든 곳에 R/C 주기가 붙었는지 확인합니다 |
| CNC 검사 | 엔드밀로 못 깎는 내부 모서리와 작은 R에 빨간 원을 그립니다. 원은 지울 수 있는 PDF 주석입니다 |
| 모델 확인 | 스케치 끝점이 조금 어긋나 생긴 1.5 mm 미만의 띠 면을 찾아 `MDL-n`으로 표시합니다. 이런 면은 도면에서 이중선으로 보입니다 |
| 수정 루프 | PDF에 원·메모를 달아 돌려주면 그 부분만 고친 v2를 만들고, 나머지가 그대로인지 검증합니다 |
| 선호 설정 | `~/.claude/claudedrawing/preferences.md`를 한국어로 고치면 다음 도면부터 반영됩니다 |
| 설정 화면 | 브라우저에 이 PC 전용 페이지가 열립니다. 설정, 최근 도면, 환경 점검을 보고, 파트를 골라 바로 그릴 수 있습니다 |

데모(저장소에 포함, 파트도 스크립트로 생성):
- `examples/build_demo_bracket.py`: 사각 브래킷입니다. mixed 치수, 데이텀 A·B·C, 카운터보어, 막힌 구멍, CNC 표시 8곳이 들어 있습니다.
- `examples/build_demo_flange.py`: 원통 플랜지입니다. 축 데이텀, P.C.D, 시작각, 단면 A-A가 들어 있습니다.

## 요구사항

- Windows 10/11
- SolidWorks (라이선스). 2025 SP5 한국어판에서 검증했습니다. 영문판은 뷰 이름 대응만 넣었고 시험하지 않았습니다.
- Python 3.10 이상과 `requirements.txt`의 패키지(pywin32, numpy, pymupdf)
- Windows 기본 프린터 "Microsoft Print to PDF"
- AI 에이전트 하나
  - **Claude Code**: 최소 Opus 5.5 high. **Opus 5.5 xhigh 이상을 권장**합니다.
  - **Codex CLI (GPT)**: ChatGPT Plus 이상 계정이 필요합니다. 아래 "Codex(GPT)로 쓰기"를 보세요.

## 설치

PowerShell에서:

```powershell
git clone https://github.com/HJ-claudedrawing/claudedrawing "$env:USERPROFILE\.claude\skills\claudedrawing"
python -m pip install -r "$env:USERPROFILE\.claude\skills\claudedrawing\requirements.txt"
python "$env:USERPROFILE\.claude\skills\claudedrawing\scripts\app.py" login
```

`login`은 다섯 단계입니다.
1. **프로필**: 이름과 부서를 받습니다. 이 PC에만 저장하고, 도면 표제란의 '제도'·'작성부서' 칸이 비어 있을 때만 채웁니다.
2. **GitHub (선택)**: 공개 저장소라 로그인하지 않아도 받고 업데이트할 수 있습니다.
3. **환경 점검**: SolidWorks, 템플릿, Python 패키지, PDF 프린터를 확인합니다.
4. **AI 도구 연결**: 설치된 AI 도구가 스킬을 찾도록 정션을 만듭니다. Claude Code는 `~\.claude\skills\claudedrawing`, Codex는 `~\.agents\skills\claudedrawing`입니다. 이미 있는 것은 건드리지 않습니다. 도구를 나중에 설치했으면 `claudedrawing link`를 실행하세요.
5. **명령 등록**: `claudedrawing` 명령을 사용자 PATH에 등록할지 묻습니다.

Claude Code나 Codex를 다시 시작하면 스킬 목록에 `claudedrawing`이 보입니다.

단계마다 화면에 무엇이 나와야 하는지는 **[사용 가이드](https://claude.ai/artifact/CZE61xQjJjMdTLreDbpSx5)**에 있습니다. 같은 내용이 [docs/guide.html](docs/guide.html)에도 있습니다. GitHub에서는 이 파일이 HTML 코드로 보이니, 받은 폴더에서 더블클릭해 여세요.

업데이트는 `claudedrawing update`(= `git pull --ff-only`)로 합니다.

### Codex(GPT)로 쓰기

```powershell
winget install -e --id OpenAI.Codex     # 처음 한 번. 실행하면 'Sign in with ChatGPT'로 로그인
codex -s danger-full-access              # 파트가 있는 폴더에서
```
```
$claudedrawing "C:\CAD\bracket.SLDPRT" 가공 도면 그려줘
```
- **`-s danger-full-access`가 필요한 이유**: Codex의 Windows 기본 샌드박스는 명령을 다른 Windows 사용자로 실행합니다. 그 사용자는 사용자의 Python, SolidWorks 라이선스, 템플릿 레지스트리, 설정 폴더에 닿지 못합니다.
  - 이 모드에서는 Codex가 PC의 다른 파일에도 손댈 수 있으니, 작업 폴더에서만 여세요.
  - 설정 화면에서 그리면 대신 아래의 권한 훅이 걸립니다.
- **`$claudedrawing`**: 스킬을 직접 부르는 표기입니다. 그냥 "가공 도면 그려줘"라고 해도 됩니다.
- **AI가 파트를 거절하는 경우**: 파트에 따라 AI가 도면 작성을 거절할 수 있습니다. 예를 들어 GPT는 무기 체계 부품의 제작 도면을 거절합니다. 이 스킬은 그런 거절을 우회하지 않습니다.

## 사용 예

```
"C:\CAD\bracket.SLDPRT" 가공 도면 그려줘. 수량 2EA, 흑색 아노다이징.
```
```
이 PDF에 표시한 데 고쳐줘: "C:\CAD\bracket_claudedrawing_v1_표시.pdf"
```
```
앞으로 위치 치수는 직렬로 해줘.        ← preferences.md의 dim_style을 바꿉니다
```

AI는 모르는 값을 지어내지 않습니다. 도번, 수량, 후처리, 공차, 탭 규격은 비워 두고 끝에 묻습니다.

**PDF에 표시하는 법**
- PDF 뷰어(Acrobat Reader, Edge 등)에서 원·사각형·펜으로 표시하고, 메모를 달고 저장합니다.
- Edge·Chrome 펜으로 그려 저장한 PDF(표시가 페이지에 합쳐진 것)도 읽습니다.
- 손글씨 스캔은 읽지 않습니다.

## 설정 화면과 명령

```powershell
claudedrawing settings     # 설정 화면 (브라우저에 이 PC 전용 페이지가 열림)
claudedrawing doctor       # 환경 점검
claudedrawing link         # Claude Code·Codex가 스킬을 찾도록 연결
claudedrawing jobs         # 최근 도면과 검사 결과
claudedrawing get [키]      # 설정 값 보기
claudedrawing set dim_style chain
claudedrawing export / import <파일>   # 설정 파일 주고받기
claudedrawing update       # 스킬 업데이트
claudedrawing finish       # claudedrawing이 띄운 SolidWorks만 닫기
```

| 탭 | 하는 일 |
|---|---|
| 도면 그리기 | AI(Claude 또는 GPT)와 모델을 고르고, 파트를 골라 바로 그립니다. 한 번에 한 장씩 그리고 나머지는 대기열에 둡니다. 진행 단계, 시간, 사용 한도가 보이고, 끝난 뒤 질문에 답하면 새 버전을 그립니다 |
| 설정 | 치수 방식을 그림 카드로 고르고, 나머지 값을 표에서 바꿉니다. 주기 표기(`8x Ø4.5 관통` 등)는 바로 미리 보입니다 |
| 문장 규칙 | AI가 읽는 문장 규칙(`preferences.md` 아래쪽)을 고칩니다 |
| 최근 도면 | 만든 도면과 검사 결과를 보고, PDF나 폴더를 엽니다 |
| 환경 점검 | `doctor`와 같은 내용입니다 |
| 공유·백업 | 설정 파일을 내보내고 가져옵니다. 저장할 때마다 이전 파일을 백업합니다(최근 30개) |

### 설정 화면에서 바로 그릴 때의 안전장치

- **작업 폴더**: 처음에 비어 있는 전용 폴더를 하나 정합니다.
- **권한 훅**: AI는 그 폴더 안에만 파일을 쓰고, python과 읽기 명령만 실행합니다. 이 규칙은 PreToolUse 훅(`scripts/runguard.py`)이 강제합니다. 사고를 막는 장치이지 샌드박스는 아닙니다. python 스크립트는 사용자 권한으로 돕니다.
- **Claude**: `claude -p --permission-mode dontAsk`로 실행하고, MCP 서버와 Chrome 연결은 끕니다.
- **GPT**: `codex exec --json`으로 실행합니다. SolidWorks가 Codex 샌드박스 안에서 돌지 않아 샌드박스는 끄고, 같은 훅을 `-c hooks.PreToolUse`로 겁니다.
  - Codex는 훅이 실패하면 도구를 그냥 통과시킵니다.
  - 그래서 훅 기록 없이 도구가 실행되면 `runner.py`가 그 즉시 실행을 멈춥니다.
- **질문**: 실행 중에는 묻지 않고 끝까지 그린 뒤, 물을 것을 남깁니다. 화면에서 답하면 같은 세션을 이어서 새 버전을 그립니다.
- **기록**: `<작업 폴더>\runs\<id>\`에 상태, 원본 이벤트, 허용·차단 기록이 남습니다.
- **도면 없이 끝남**: 실행이 끝났는데 도면도 질문도 없으면 이렇게 표시합니다. AI가 파트를 거절한 경우가 여기에 해당합니다.
- **검사 미통과**: AI는 끝났다고 했지만 마지막 도면이 끝나지 않은 상태입니다. 예를 들어 PDF가 없거나, 검사를 안 했거나, 마지막 저장 뒤에 검사하지 않았거나, MISMATCH·배치·누락이 0이 아닌 경우입니다. **자세히**에 이유가 나오고, **이어서 하기**로 마저 고칠 수 있습니다. **자세히**에는 단계별 걸린 시간도 나옵니다.
- 설정 화면 창을 그냥 닫아도 그리던 AI는 함께 끝나고, 내 SolidWorks는 정상 절차로 닫힙니다(토글 10 복원).

## 데이터와 개인정보

- **파트와 도면**: 파트와 도면 파일은 PC 밖으로 보내지 않습니다. 다만 AI 에이전트(Claude Code 또는 Codex)는 작업 중에 읽은 내용을 그 서비스로 보냅니다. 조사 결과, 치수, 렌더 그림 등이 해당합니다. 회사 규정상 외부 AI에 보내면 안 되는 파트에는 쓰지 마세요.
- **설정 화면**: `127.0.0.1`에서만 열리고, 실행할 때마다 새 토큰이 붙은 주소를 씁니다. 화면 자체가 외부로 보내는 것은 없습니다.
- **프로필**: 이름과 부서는 이 PC에만 저장하고, 내보내기 파일에도 넣지 않습니다.

## 구성

```
SKILL.md                 AI가 따르는 작업 순서와 규칙 (Claude·GPT 공통)
preferences.default.md   선호 설정 기본값 (첫 실행 때 사용자 폴더로 복사)
scripts/                 swconn(연결), job(이름·버전·선호), survey(조사), template(템플릿 분석),
                         drawlib(도면 작성), inventory(도면 읽기), coverage(누락 검사), check(배치 검사),
                         cnc_check(가공성), pdfout(인쇄·좌표·주석), markup·revise(수정 루프), finalize(마무리 일괄)
scripts/app.py           login, settings(설정 화면 = webui.html), doctor, jobs, get/set, export/import, update
scripts/runner.py        설정 화면에서 그리기: 작업 폴더, 대기열, claude -p / codex exec 실행·중지·이어서, 질문
scripts/runguard.py      그 실행의 권한 훅
references/              SolidWorks API 함정, 주기 형식, 데이텀 전략, CNC 기준, 수정 루프, drawlib API
references/agent-claude.md · agent-codex.md
                         AI마다 다른 점(실행 환경, 도구, 백그라운드 제약). 자기 것 하나만 읽음
examples/                데모 파트 생성기, 빌드 스크립트 예, 수정 스크립트 예
docs/guide.html          사용 가이드 (설치 단계별 화면)
bin/                     claudedrawing.cmd (Windows), claudedrawing (Git Bash)
tests/                   아래 점검
```

## 점검

```powershell
python tests\smoke.py            # 데모 파트 → 도면 → 검사 → 표시 → v2 → 비교 (SolidWorks 필요, 약 10분)
python tests\app_test.py         # 설정 파일, 백업, 가져오기, 설정 화면 서버 (수 초)
python tests\webui_test.py       # 헤드리스 Edge로 설정 화면을 눌러 보는 시험. 가짜 claude·codex로 대기열·질문·훅까지 (약 2분)
python tests\runguard_test.py    # 권한 훅 판정 69가지 (Claude 45 + Codex 24)
python tests\runner_test.py      # 진행 단계 표시, 질문 파일, 작업 폴더 검사
python tests\notation_test.py    # 주기 표기 5가지로 누락 검사 결과 비교
```

`smoke.py`만 SolidWorks가 필요합니다.

## 한계

- 아무 파트나 버튼 한 번으로 그리는 도구가 아닙니다. AI가 파트마다 빌드 스크립트를 쓰고, 검사 결과가 0이 될 때까지 고칩니다. 결과 도면은 사람이 검토해야 합니다.
- 누락 검사는 축 방향(±X/Y/Z) 평면과 구멍에 강합니다. 기울어진 면과 자유곡면은 "사람 확인"으로 남깁니다.
- CNC 검사는 3축 기준이고, 공구 굵기는 고려하지 않습니다.
- 좌표 치수(ordinate)는 아직 병렬 치수로 대신합니다.

## 기여

버그 신고와 제안은 Issues로, 수정은 Pull Request로 보내 주세요.

**회사 템플릿, 파트, 도면, PDF는 이슈나 PR에 올리지 마세요.** 재현이 필요하면 `examples/`의 데모 파트처럼 스크립트로 만든 파트를 써 주세요. `.gitignore`가 CAD 파일과 PDF를 막아 둡니다.

## 라이선스

MIT입니다. 자세한 내용은 [LICENSE](LICENSE)를 보세요.

SolidWorks 실행·연결 코드 일부(`scripts/swconn.py`)는 [solidworks-automation-skill](https://github.com/wzyn20051216/solidworks-automation-skill)에서 가져와 고쳤습니다. 원본도 MIT이며, 저작권 표시는 LICENSE 아래쪽에 있습니다.

SolidWorks는 Dassault Systèmes의 상표입니다. 이 프로젝트는 Dassault Systèmes, Anthropic, OpenAI와 관계가 없습니다.

---

## English

`claudedrawing` lets an AI coding agent (Claude Code, or OpenAI Codex with GPT) draft machining drawings from SolidWorks parts.

- **Part safety:** the part is opened read-only in a separate SolidWorks instance, never in the session you have open, and its SHA-256 is checked before and after.
- **Your conventions:** the drawing template is picked from SolidWorks' own template folder. Datum-based dimensions and your callout style come from an editable `preferences.md`.
- **Checks:**
  - A coverage check verifies that every hole, face position, radius and fillet/chamfer feature is defined.
  - A CNC check marks internal corners an end mill cannot cut, as removable red circles on the printed PDF.
- **Revisions:** circle places on the PDF and add comments. Only those places change in the next version, and a before/after comparison shows that nothing else moved.
- **Settings page:** `claudedrawing settings` opens a local page (127.0.0.1 only, new token each run). On it you can:
  - pick the dimensioning style and edit preferences
  - see recent drawings with their check results
  - export and import settings, with automatic backups
  - draw parts directly with Claude or GPT, from a queue, inside a dedicated work folder enforced by a PreToolUse hook
- **Requirements:** Windows, licensed SolidWorks (tested on 2025 SP5, Korean UI), Python 3.10+ and Claude Code or Codex CLI.

Install:

```powershell
git clone https://github.com/HJ-claudedrawing/claudedrawing "$env:USERPROFILE\.claude\skills\claudedrawing"
python -m pip install -r "$env:USERPROFILE\.claude\skills\claudedrawing\requirements.txt"
python "$env:USERPROFILE\.claude\skills\claudedrawing\scripts\app.py" login
```

`login` also links the skill into `~/.agents/skills` for Codex. Run Codex as `codex -s danger-full-access`: its default Windows sandbox runs commands as another Windows user, who cannot reach your Python, SolidWorks license or templates.

Your AI agent sends what it reads (survey results, dimensions, rendered images) to its provider. Do not use it on parts your company does not allow to leave the building.

MIT licensed. Part of `scripts/swconn.py` is adapted from [solidworks-automation-skill](https://github.com/wzyn20051216/solidworks-automation-skill) (MIT).
