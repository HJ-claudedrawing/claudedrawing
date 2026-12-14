# Claude Code로 이 스킬을 쓸 때

`SKILL.md`를 읽은 다음 이 파일을 읽는다. 도면 규칙은 모두 `SKILL.md`에 있고, 여기에는 Claude Code에서만 다른 점만 있다. Codex(GPT)는 이 파일을 읽지 않는다(`agent-codex.md`).

## 실행 환경

이 스킬의 명령은 사용자 Windows 계정으로 돌아야 한다. SolidWorks를 사용자 라이선스로 띄우고, 사용자 레지스트리(HKCU)의 SolidWorks 템플릿 폴더와 `~/.claude/claudedrawing`의 설정을 읽기 때문이다. Claude Code의 샌드박스를 켜 두었다면 이 스킬의 명령은 샌드박스 밖에서 돌려야 한다.

- 빌드, `finalize.py`, `revise.py finish`는 몇 분 걸린다. Bash·PowerShell 도구의 `timeout`을 최대(600000 ms = 10분)로 준다.

## 도구

- 명령은 Bash 도구(Git Bash)나 PowerShell 도구로 돌린다. 한글이 섞인 출력은 `PYTHONUTF8=1`을 켜고 본다.
- 스킬 스크립트는 절대 경로로 부른다(`python "<SKILL_DIR>/scripts/cycle.py" "<work>" --keep-sw`). `cd`로 스킬 폴더에 들어가지 않는다.
- **빌드와 검사는 `cycle.py` 한 명령으로** 돌린다. 빌드가 실패하면 finalize를 건너뛰고 트레이스백을 보여 준다. 따로 돌릴 때는 `&&`로 잇고(`;` 금지), 빌드 출력을 `| grep`·`| tail`로 거르지 않는다. 트레이스백이 사라져 실패를 못 본다(2026-12-07, 실패한 빌드 뒤에 이전 도면을 검사한 적이 있다).
- 파일은 Write·Edit로 만들고 고친다. **build.py는 Edit로만 고친다.** 여러 곳이면 Edit를 여러 번(한 메시지에 묶어) 쓴다. python·heredoc·sed로 build.py를 다시 쓰지 않는다. 한글·Ø가 깨지거나 문자열에 줄바꿈이 들어가 SyntaxError가 난 적이 있다.
- 서로 무관한 Read(렌더 PNG 여러 장, 문서 여러 개)와 조회는 한 메시지에 묶어 함께 부른다. `survey.py`는 `run_in_background`로 돌리고 그동안 문서를 읽는다.
- 사용자에게 물을 때는 `AskUserQuestion`을 쓴다. 백그라운드 실행에서는 막혀 있다(아래).
- 렌더 PNG는 Read 도구로 연다.

## 백그라운드 실행 (`SKILL.md` 6절에 더해)

설정 화면이 `claude -p`로 시작한 실행이다.

- `AskUserQuestion`은 막혀 있다. 물을 것은 `questions.json`에 적는다(6절 2번).
- 파일은 Write·Edit로 **작업 폴더 안에만** 쓴다. `build.py` 같은 빌드 스크립트도 `survey.py`가 만든 job 폴더에 쓴다.
- 하위 에이전트(Agent), 웹, MCP 도구는 쓰지 않는다.
