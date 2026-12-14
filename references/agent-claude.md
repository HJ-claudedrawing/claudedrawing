# Claude Code로 이 스킬을 쓸 때

`SKILL.md`를 읽은 다음 이 파일을 읽는다. 도면 규칙은 모두 `SKILL.md`에 있고, 여기에는 Claude Code에서만 다른 점만 있다. Codex(GPT)는 이 파일을 읽지 않는다(`agent-codex.md`).

## 실행 환경

이 스킬의 명령은 사용자 Windows 계정으로 돌아야 한다. SolidWorks를 사용자 라이선스로 띄우고, 사용자 레지스트리(HKCU)의 SolidWorks 템플릿 폴더와 `~/.claude/claudedrawing`의 설정을 읽기 때문이다. Claude Code의 샌드박스를 켜 두었다면 이 스킬의 명령은 샌드박스 밖에서 돌려야 한다.

- 빌드, `finalize.py`, `revise.py finish`는 몇 분 걸린다. Bash·PowerShell 도구의 `timeout`을 최대(600000 ms = 10분)로 준다.

## 도구

- 명령은 Bash 도구(Git Bash)나 PowerShell 도구로 돌린다. 한글이 섞인 출력은 `PYTHONUTF8=1`을 켜고 본다.
- 파일은 Write·Edit로 만들고 고친다.
- 사용자에게 물을 때는 `AskUserQuestion`을 쓴다. 백그라운드 실행에서는 막혀 있다(아래).
- 렌더 PNG는 Read 도구로 연다.

## 백그라운드 실행 (`SKILL.md` 6절에 더해)

설정 화면이 `claude -p`로 시작한 실행이다.

- `AskUserQuestion`은 막혀 있다. 물을 것은 `questions.json`에 적는다(6절 2번).
- 파일은 Write·Edit로 **작업 폴더 안에만** 쓴다. `build.py` 같은 빌드 스크립트도 `survey.py`가 만든 job 폴더에 쓴다.
- 하위 에이전트(Agent), 웹, MCP 도구는 쓰지 않는다.
