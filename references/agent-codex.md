# Codex(GPT)로 이 스킬을 쓸 때

`SKILL.md`를 읽은 다음 이 파일을 읽는다. 도면 규칙은 모두 `SKILL.md`에 있고, 여기에는 Codex에서만 다른 점만 있다. Claude Code는 이 파일을 읽지 않는다(`agent-claude.md`).

## 실행 환경

이 스킬의 명령은 사용자 Windows 계정으로, **샌드박스 밖에서** 돌아야 한다. SolidWorks를 사용자 라이선스로 띄우고, 사용자 레지스트리(HKCU)의 SolidWorks 템플릿 폴더와 `~/.claude/claudedrawing`의 설정을 읽기 때문이다.

- Codex의 Windows 샌드박스는 명령을 다른 Windows 사용자(`codexsandboxoffline`)로 실행한다. 그 안에서는 `python`부터 못 찾는다(`CreateProcessAsUserW failed: 2`).
- 이런 오류가 나면 같은 명령을 권한 상승(escalated)으로 다시 요청하거나, 사용자에게 `codex -s danger-full-access`로 다시 시작해 달라고 한다. 샌드박스 안에서 우회하지 않는다.
- 빌드, `finalize.py`, `revise.py finish`는 몇 분 걸린다. 명령 시간 제한을 15분 정도로 넉넉히 준다.

## 도구

- 명령(Codex의 셸 도구)은 Windows에서 **PowerShell**로 돈다. bash 문법(`&&`, `$(...)`, `export`)을 쓰지 않는다.
- 파일은 `apply_patch`로 만들고 고친다.
- 사용자에게 물을 때는 `request_user_input`을 쓴다. 백그라운드 실행에서는 막혀 있다(아래).

## 백그라운드 실행 (`SKILL.md` 6절에 더해)

설정 화면이 `codex exec`로 시작한 실행이다. 환경 변수 `CLAUDEDRAWING_AGENT=gpt`가 켜져 있다.

- `request_user_input`은 막혀 있다. 물을 것은 `questions.json`에 적는다(6절 2번).
- 명령은 PowerShell에서 돈다. 변수 대입(`$x = ...`), 스크립트 블록(`{ }`), 파일을 쓰는 cmdlet, 명령 치환도 막힌다. 그런 일은 작업 폴더 안에 python 스크립트를 써서 python으로 돌린다. python 코드는 작은따옴표 here-string(`@' ... '@ | python -`)으로 넘겨도 된다.
- 파일은 `apply_patch`로 **작업 폴더 안에만** 만든다. `build.py` 같은 빌드 스크립트도 `survey.py`가 만든 job 폴더에 쓴다.
- `job.json`의 `out_dir`·`drawing`·`pdf`나 템플릿 캐시 위치를 작업 폴더로 바꾸지 않는다. GPT가 실제로 이렇게 바꾼 적이 있다(2026-12-09). 완성 도면은 스크립트가 설정의 저장 폴더에 저장하고, 이것은 허용된 동작이다(6절 3번).
- Codex는 훅이 실행되지 못하면 도구를 그냥 통과시킨다. 그래서 설정 화면은 훅 기록(`guard.log`)에 없는 도구가 실행되면 그 즉시 실행을 멈춘다. 훅을 피하는 방법을 찾지 않는다.
