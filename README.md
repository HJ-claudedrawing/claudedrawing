# claudedrawing

**SolidWorks 파트로 CNC 가공 도면을 그리는 AI 에이전트 스킬. Claude Code와 Codex(GPT) 둘 다에서 돌아갑니다.** 파트는 읽기만 합니다. 사용자의 템플릿과 선호 설정을 따르고, 치수 누락과 가공 불가 내부 R을 검사합니다. 사용자가 PDF에 표시한 곳만 고치는 수정 루프도 있습니다.

**사용 가이드: [claudedrawing 사용 가이드 열기](https://claude.ai/artifact/CZE61xQjJjMdTLreDbpSx5)** (누르면 바로 열림). 설치(PowerShell 열기부터 단계마다 할 일과 결과), 설정 화면(`claudedrawing settings`) 쓰는 법, 파일 위치를 짧게 담았습니다.
같은 내용이 [docs/guide.html](docs/guide.html)에도 있습니다. GitHub에서 이 파일을 누르면 HTML 코드가 보이니, 스킬을 받은 뒤 그 폴더에서 더블클릭해 여세요.

> An agent skill (Claude Code or OpenAI Codex) that drafts machining drawings from SolidWorks parts (read-only), in your own template and dimensioning style, checks for missing dimensions and non-machinable internal corners, prints a PDF, and applies only the changes you mark up on that PDF. Korean-first; English summary at the end.

## 하는 일

| | |
|---|---|
| 파트는 건드리지 않음 | 별도 SolidWorks 인스턴스에서 읽기 전용으로 열고, 작업 전후 SHA-256으로 확인 |
| 이름 규칙 | `gun_mount.SLDPRT` → `gun_mount_claudedrawing_v1.SLDDRW` / `.pdf` (버전 자동 증가) |
| 템플릿 | SolidWorks 설정의 템플릿 폴더에서 크기에 맞는 것을 고름. 도면틀·표제란 위치를 자동 분석 |
| 누락 검사 | 구멍 수량·주기 형식, 모든 면 위치와 구멍 중심이 데이텀까지 치수로 이어지는지, R·지름 |
| 필렛·모따기 | FeatureManager의 필렛·모따기 피처를 패턴·대칭 사본까지 위치별로 읽어, 모든 곳에 R/C 주기가 붙었는지 곳 단위로 검사 |
| 데이텀 | 원통형은 중심축 + 끝면, 사각형은 방향마다 한쪽 면. 혼합형은 묶음별 |
| 치수 방식 | `mixed`(기본): 위치는 데이텀에서 한 번, 크기·피치는 피처 옆, 한쪽에 병렬 치수 최대 3단. `baseline`, `chain`으로 바꿀 수 있음 |
| 선호 설정 | `~/.claude/claudedrawing/preferences.md`를 한국어로 고치면 다음 도면부터 반영 |
| PDF + CNC 검사 | Microsoft Print to PDF로 인쇄. 엔드밀로 못 깎는 내부 모서리와 작은 R에 빨간 원(지울 수 있는 PDF 주석) |
| 모델 확인 (MDL) | 폭 1.5 mm 미만의 띠 면(필렛·모따기 옆 제외)을 찾아 빨간 원 `MDL-n`. 스케치 끝점이 면에서 조금 어긋난 모델 잔여물이 도면에 이중선으로 나오는 경우 |
| 수정 루프 | PDF에 원·메모를 달아 돌려주면 그 부분만 고친 v2를 만들고, 나머지가 그대로인지 검증 |

예시 결과(데모 파트):
- `examples/build_demo_bracket.py`: 사각 브래킷. mixed 치수(대칭 피치, 한쪽 최대 3단), 데이텀 A·B·C, 카운터보어, 막힌 구멍, CNC 표시 8곳
- `examples/build_demo_flange.py`: 원통 플랜지. 축 데이텀, P.C.D, 시작각, 단면 A-A

## 요구사항

- Windows 10/11
- SolidWorks(라이선스) 설치. 2025 SP5 한국어판에서 검증했고, 영문판은 뷰 이름 대응만 있고 미검증
- Python 3.10 이상 + `pip install -r requirements.txt` (pywin32, numpy, pymupdf)
- Windows 기본 프린터 "Microsoft Print to PDF"
- AI 에이전트 하나: Claude Code(최소 Opus 5.5 high, **Opus 5.5 xhigh 이상 권장**), 또는 Codex CLI(GPT, ChatGPT Plus 이상 계정). Codex는 `codex -s danger-full-access`로 실행해야 합니다(아래 "Codex(GPT)로 쓰기")

## 설치

```powershell
gh repo clone HJ-claudedrawing/claudedrawing "$env:USERPROFILE\.claude\skills\claudedrawing"   # 비공개: 관리자에게 읽기 초대를 받은 뒤
python -m pip install -r "$env:USERPROFILE\.claude\skills\claudedrawing\requirements.txt"
```

그다음 시작 설정을 한 번 실행합니다.

```powershell
python "$env:USERPROFILE\.claude\skills\claudedrawing\scripts\app.py" login
```

`login`은 다섯 단계입니다.
1. 이름과 부서를 받습니다. 이 PC에만 저장되고, 도면 표제란의 '제도'·'작성부서' 칸이 비어 있으면 채웁니다.
2. GitHub 로그인(`gh`)과 저장소 접근을 확인합니다. 업데이트를 받을 때 씁니다.
3. 환경을 점검합니다: SolidWorks, 템플릿, Python 패키지, PDF 프린터.
4. 설치된 AI 도구가 스킬을 찾도록 연결합니다. Claude Code는 `~\.claude\skills\claudedrawing`, Codex는 `~\.agents\skills\claudedrawing`에 스킬 폴더로 가는 정션을 만듭니다. 이미 있는 것은 건드리지 않습니다. 나중에 도구를 설치했으면 `claudedrawing link`.
5. `claudedrawing` 명령을 사용자 PATH에 등록할지 묻습니다. 등록하면 새 터미널부터 어디서나 `claudedrawing`으로 실행됩니다.

Claude Code나 Codex를 다시 시작하면 스킬 목록에 `claudedrawing`이 보입니다.

### Codex(GPT)로 쓰기

```powershell
winget install -e --id OpenAI.Codex     # 처음 한 번. 실행하면 'Sign in with ChatGPT'로 로그인
codex -s danger-full-access              # 파트가 있는 폴더에서
```
```
$claudedrawing "C:\CAD\gun_mount.SLDPRT" 가공 도면 그려줘
```
- `-s danger-full-access`가 필요한 이유: Codex의 Windows 기본 샌드박스는 명령을 다른 Windows 사용자(`codexsandboxoffline`)로 실행합니다. 그 안에서는 사용자 Python을 찾지 못하고(`CreateProcessAsUserW failed: 2`), SolidWorks 라이선스·템플릿 레지스트리·설정 폴더에도 닿지 못합니다. 스킬은 파트를 읽기 전용으로 열고 해시로 확인하지만, 이 모드에서는 Codex가 PC의 다른 파일에도 손댈 수 있으니 작업 폴더에서만 여세요.
- `$claudedrawing`은 스킬을 직접 부르는 표기입니다. 그냥 "가공 도면 그려줘"라고 해도 설명을 보고 스킬을 고릅니다.
- 설정 파일은 Codex만 써도 `~\.claude\claudedrawing\`에 있습니다.

## 설정 화면과 명령

```powershell
claudedrawing settings     # 설정 화면 (브라우저에 이 PC 전용 페이지가 열림)
claudedrawing doctor       # 환경 점검
claudedrawing link         # Claude Code·Codex가 스킬을 찾도록 연결
claudedrawing jobs         # 최근 도면과 검사 결과
claudedrawing get [키]      # 설정 값 보기
claudedrawing set dim_style chain
claudedrawing export / import <파일>   # 설정 파일 주고받기
claudedrawing update       # 스킬 업데이트 (git pull --ff-only)
claudedrawing finish       # claudedrawing이 띄운 SolidWorks만 닫기
```

설정 화면에는 탭이 여섯 개 있습니다.

| 탭 | 하는 일 |
|---|---|
| 도면 그리기 | Claude 로그인 상태를 보고, 전용 작업 폴더를 정한 뒤, 파트를 골라 바로 그립니다. 한 번에 한 장씩, 나머지는 대기열. 진행 단계·경과 시간·5시간 사용 한도·작업 기록이 보이고, 중지·이어서 하기, 끝난 뒤 질문에 답해 새 버전 그리기가 됩니다 (아래) |
| 설정 | 치수 방식을 그림 카드(혼합·병렬·직렬)로 고릅니다. 나머지 값은 표에서 바꾸고, 기본값과 비교하며 하나씩 되돌릴 수 있습니다. 주기 표기는 `8x Ø4.5 관통`처럼 바로 미리 보입니다 |
| 문장 규칙 | Claude가 읽는 문장 규칙(`preferences.md` 아래쪽)을 목차를 보며 고칩니다 |
| 최근 도면 | 만든 도면과 검사 결과(불일치·배치·누락·CNC)를 보고, PDF나 폴더를 엽니다 |
| 환경 점검 | `doctor`와 같은 내용입니다. 해결 명령은 복사 버튼으로 복사합니다 |
| 공유·백업 | 설정 파일 내보내기·가져오기(바뀌는 값을 보여 주고 고른 것만 적용). 저장할 때마다 이전 파일을 백업하므로 되돌릴 수 있습니다(최근 30개) |

- 설정 화면은 `127.0.0.1`에서만 열리고 실행할 때마다 새 토큰이 붙은 주소를 씁니다. 설정 화면 자체는 외부로 보내는 것이 없습니다(GitHub 확인만 `gh`가 GitHub에 묻습니다). 도면 그리기는 Claude Code(`claude -p`)를 사용자의 Claude 로그인으로 실행하므로, 터미널에서 Claude Code를 쓸 때와 같이 Anthropic과 통신합니다.
- 페이지를 닫으면 5분 뒤 스스로 꺼집니다(그리는 중이거나 대기열이 있으면 꺼지지 않음). `preferences.md`를 직접 고쳐도 됩니다. 화면은 주석과 순서를 그대로 둡니다.
- 프로필(이름·부서)은 내보내기 파일에 들어가지 않습니다.

### 설정 화면에서 바로 그리기 (`scripts/runner.py`, `scripts/runguard.py`)

- **작업 폴더:** 처음에 전용 폴더를 하나 정합니다(비어 있거나 새 폴더만). AI는 이 폴더 안에서만 파일을 쓰고, 명령은 python과 읽기 명령만 실행합니다. 이 규칙은 PreToolUse 훅(`runguard.py`)으로 강제합니다. Claude Code는 `--permission-mode dontAsk`도 함께 씁니다. 사고 방지 장치이지 샌드박스는 아닙니다(python 스크립트는 사용자 권한으로 돕니다).
- **실행:** `claude -p --output-format stream-json --model claude-opus-5-5 --effort xhigh` 를 작업 폴더에서, `TEMP=<작업 폴더>\tmp`로 실행합니다. 그래서 job 폴더와 내 SolidWorks 상태 파일도 작업 폴더 안에 생깁니다. MCP 서버와 Chrome 연결은 끕니다.
- **질문:** 백그라운드 실행은 묻지 않고 끝까지 그린 뒤, 물을 것을 `runs/<id>/questions.json`에 적습니다(SKILL.md 6절). 화면에서 답하면 같은 세션(`--resume`)으로 새 버전을 그립니다.
- **기록:** `<작업 폴더>\runs\<id>\`에 `run.json`(상태·시간·토큰·사용 한도), `events.jsonl`(원본 스트림), `guard.log`(허용·차단), `prompt.txt`가 남습니다.
- **중지·정리:** 중지하면 Claude와 그 하위 프로세스를 멈추고(SolidWorks 제외), `swconn.py finish`로 내 SolidWorks를 닫아 토글 10을 되돌립니다. 설정 화면이 비정상으로 꺼졌다면 다음에 열 때 남은 실행을 '중단됨'으로 정리합니다.
- **GPT(Codex):** 같은 화면에서 AI를 **GPT**로 고르면 `codex exec --json -m <모델> -c model_reasoning_effort=<effort>`로 그립니다. 작업 폴더·대기열·질문·이어서 하기·중지는 Claude와 같습니다.
  - 로그인은 `codex login`(ChatGPT 계정)이고, 모델 목록은 `codex debug models`에서 읽습니다.
  - SolidWorks가 Codex 샌드박스 안에서는 돌지 않아 샌드박스를 끄고(`--dangerously-bypass-approvals-and-sandbox`), 같은 `runguard.py`를 `-c hooks.PreToolUse=...`로 겁니다. Codex는 명령을 PowerShell로 돌리고 파일은 `apply_patch`로 고치므로, 훅이 둘 다 검사합니다.
  - Codex는 훅이 실패하면 도구를 막지 않고 통과시킵니다. 그래서 `runner.py`가 도구가 시작될 때마다 `guard.log`에 훅 기록이 있는지 보고, 없으면 그 즉시 실행을 멈춥니다.
  - 실행이 성공으로 끝났는데 새 job 폴더도 질문도 없으면 '도면 없이 끝남'으로 표시합니다. AI가 파트를 거절한 경우(예: GPT는 무기 체계 부품의 제작 도면을 거절할 수 있음)가 여기에 해당합니다.
  - 사용 한도(주간 등)는 Codex 세션 파일(`$CODEX_HOME\sessions\…\rollout-*.jsonl`)의 `rate_limits`에서 읽습니다. 요금 환산은 Codex가 주지 않아 표시하지 않습니다.

## 사용 예

```
"C:\CAD\gun_mount.SLDPRT" 가공 도면 그려줘. 수량 2EA, 흑색 아노다이징.
```
```
이 PDF에 표시한 데 고쳐줘: "C:\...\gun_mount_claudedrawing_v1_표시.pdf"
```
```
앞으로 위치 치수는 직렬로 해줘.        ← preferences.md의 dim_style을 바꿔 줍니다
```

PDF에 표시하는 법:
1. PDF 뷰어(Acrobat Reader, Edge 등)에서 **원·사각형·펜**으로 표시합니다.
2. 메모를 달고 저장합니다. Edge·Chrome 펜으로 그려 저장한 PDF(표시가 페이지에 합쳐진 것)도 읽습니다.
3. 손글씨 스캔은 읽지 않습니다.

## 구성

```
SKILL.md                 Claude가 따르는 작업 순서와 규칙
preferences.default.md   선호 설정 기본값 (사용자 폴더로 복사됨)
scripts/                 swconn(연결), job(이름·버전·선호), survey(조사), template(템플릿 분석),
                         drawlib(도면 작성), inventory(도면 읽기), coverage(누락 검사), check(배치 검사),
                         cnc_check(가공성), pdfout(인쇄·좌표·주석), markup·revise(수정 루프), finalize(마무리 일괄)
references/              API 함정, 주기 형식, 데이텀 전략, CNC 기준, 수정 루프, drawlib API
examples/                데모 파트 생성기, 빌드 스크립트 예, 수정 스크립트 예
scripts/app.py           login, settings(로컬 설정 화면 = webui.html), doctor, jobs, get/set, export/import, update
scripts/runner.py        설정 화면에서 그리기: 작업 폴더, 대기열, claude -p / codex exec 실행·중지·이어서, 질문
scripts/runguard.py      그 실행의 권한 훅 (작업 폴더 안 쓰기, python·읽기 명령만)
scripts/prefs_io.py      preferences.md 읽기·쓰기(주석 유지), 백업, 내보내기·가져오기, 프로필
bin/                     claudedrawing.cmd (Windows), claudedrawing (Git Bash)
tests/                   smoke.py (전체 흐름), fake_markup.py (사용자 표시 흉내),
                         app_test.py (설정 파일·서버), webui_test.py (헤드리스 Edge로 설정 화면 클릭 시험),
                         notation_test.py (주기 표기를 바꿔도 누락 검사 결과가 같은지)
```

## 점검

```powershell
python tests\smoke.py      # 데모 파트 생성 → 도면 → 검사 → 표시 → v2 → 비교 (SolidWorks 필요, 약 10분)
python tests\app_test.py   # 설정 파일 읽기·쓰기, 백업, 가져오기, 설정 화면 서버 (SolidWorks 불필요, 수 초)
python tests\webui_test.py # 설정 화면을 헤드리스 Edge로 눌러 보는 시험. 도면 그리기는 가짜 claude·codex(tests/fake_claude.py, fake_codex.py)로 대기열·질문·답 흐름과 훅 동작까지 (Edge 또는 Chrome 필요, 약 2분)
python tests\runguard_test.py   # 설정 화면 실행의 권한 훅 판정 69가지 (Claude 45 + Codex 24, SolidWorks 불필요, 수 초)
python tests\runner_test.py     # 설정 화면 실행의 단계 표시, 질문 파일 읽기, 작업 폴더 검사 (수 초)
python tests\notation_test.py           # 주기 표기 5가지로 누락 검사 결과 비교 (SolidWorks 불필요, 수 초)
python tests\smoke.py --fresh-home --notation   # 다른 주기 표기(6-Ø6.6 THRU, PCD Ø80 / 60°)로 전체 흐름
```

## 한계

- 아무 파트나 완전 자동으로 그리는 도구가 아닙니다. Claude가 파트마다 빌드 스크립트를 쓰고, 검사 결과가 0이 될 때까지 고칩니다.
- 누락 검사는 축 방향(±X/Y/Z) 평면과 구멍에 강합니다. 기울어진 면과 자유곡면은 "사람 확인"으로 남깁니다.
- CNC 검사는 3축(±X/Y/Z 공구 방향) 기준이고, 공구 굵기는 고려하지 않습니다.
- 좌표 치수(ordinate)는 아직 병렬 치수로 대체됩니다.
- 회사 템플릿, 파트, 도면은 저장소에 넣지 마세요. `.gitignore`가 막아 둡니다.

## 라이선스

MIT. 자세한 내용은 `LICENSE`.

---

### English summary

`claudedrawing` lets an AI coding agent (Claude Code, or OpenAI Codex with GPT) draft machining drawings from SolidWorks parts. With Codex, start it as `codex -s danger-full-access`: the default Windows sandbox runs commands as a separate Windows user, which cannot see your Python, SolidWorks license, templates or settings.
- **Part safety:** the part is opened read-only in a separate SolidWorks instance, and its SHA-256 is checked before and after.
- **Your conventions:** your company template is picked from SolidWorks' own settings. Datum-based dimensions and your callout style come from an editable `preferences.md`.
- **Checks:** a coverage check verifies that every hole, face position and radius is defined. A CNC check marks internal corners an end mill cannot cut with red circles on the printed PDF.
- **Revisions:** mark the PDF with circles and comments and only those places change in the next version. A before/after comparison proves nothing else moved.
- **Settings app:** `python scripts/app.py login` sets up a local profile (name/department for the title block), checks GitHub access and the environment, and can add a `claudedrawing` command to PATH. `claudedrawing settings` opens a local page (127.0.0.1 only, per-run token) to pick the dimensioning style from pictures, edit preferences in a table, edit the rule text, see recent drawings with their check results, run the environment check, and export/import settings with automatic backups.
- **Draw from the page:** the 도면 그리기 tab shows the Claude login, asks for a dedicated work folder, and runs `claude -p` (Opus 5.5, effort xhigh by default) on the chosen parts one at a time with a queue. A PreToolUse hook (`scripts/runguard.py`) lets the run write only inside the work folder and run only python and read-only commands. The run never stops to ask: its questions are shown on the page afterwards, and answering resumes the same session to make the next version. Stop, continue after a usage limit, elapsed time, tokens and plan usage are on the page. Pick **GPT** instead and the same flow runs `codex exec --json` (ChatGPT sign-in) with the same hook passed through `-c hooks.PreToolUse`; because Codex lets a tool through when a hook fails, the runner stops any run whose tool did not appear in the hook's log.

Requires Windows, licensed SolidWorks, Python 3.10+ (pywin32, numpy, pymupdf) and Claude Code or Codex CLI. Install by cloning into `~/.claude/skills/claudedrawing`; `login` (or `claudedrawing link`) also links it into `~/.agents/skills` for Codex.
