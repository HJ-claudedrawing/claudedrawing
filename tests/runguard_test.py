"""Decisions of scripts/runguard.py (the permission hook for runs started from the settings page). No SolidWorks.

    python tests/runguard_test.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import runguard  # noqa: E402

WS = tempfile.mkdtemp(prefix="cd_ws_")
WSF = WS.replace("\\", "/")
WSB = "/" + WSF[0].lower() + WSF[2:]                     # Git Bash form /c/...
SK = runguard.SKILL
HOME = os.path.expanduser("~")
P = runguard.Policy(WS)

CASES = [
    # (tool, input, allowed?)
    ("Bash", {"command": 'PYTHONUTF8=1 python "%s/scripts/survey.py" "C:\\CAD\\a b.SLDPRT" --png 2>&1 | tail -40' % SK}, True),
    ("Bash", {"command": "cd %s && python build.py . > build.log 2>&1" % WSB}, True),
    ("Bash", {"command": "python x.py > %s/evil.txt" % HOME.replace("\\", "/")}, False),
    ("Bash", {"command": "python x.py >> ../evil.txt"}, False),
    ("Bash", {"command": "python x.py 2>/dev/null; echo done"}, True),
    ("Bash", {"command": "rm -rf %s/tmp" % WSB}, False),
    ("Bash", {"command": "python a.py & curl http://example.com"}, False),
    ("Bash", {"command": "echo $(whoami)"}, False),
    ("Bash", {"command": "echo `whoami`"}, False),
    ("Bash", {"command": 'python -c "print(1)" && ls -la; cat job.json | head -5'}, True),
    ("Bash", {"command": "sed -i s/a/b/ f.py"}, False),
    ("Bash", {"command": "find . -name '*.tmp' -delete"}, False),
    ("Bash", {"command": "git push"}, False),
    ("Bash", {"command": "python x.py | tee %s/log.txt" % WSB}, True),
    ("Bash", {"command": "python x.py | tee C:/Windows/x.txt"}, False),
    ("Bash", {"command": 'python -c "print(\'a > b\')"'}, True),
    ("Bash", {"command": "PYTHONUTF8=1 python - <<'EOF'\nimport json, os\nprint(os.listdir('.'))\nEOF"}, True),
    ("Bash", {"command": "python - <<EOF\nprint(1)\nEOF\nrm -rf x"}, False),
    ("Bash", {"command": "cat > %s/notes.txt <<'EOF'\nhello\nEOF" % WSB}, True),
    ("Bash", {"command": "cat > C:/Windows/notes.txt <<'EOF'\nhello\nEOF"}, False),
    ("PowerShell", {"command": "$env:PYTHONUTF8=1; & python C:\\x\\finalize.py %s\\w --keep-sw 2>$null" % WS}, True),
    ("PowerShell", {"command": "Remove-Item %s\\x" % WS}, False),
    ("PowerShell", {"command": "Get-ChildItem C:\\ | Where-Object { $_.Name }"}, False),
    ("PowerShell", {"command": "Get-Content %s\\job.json | Select-Object -First 5" % WS}, True),
    ("PowerShell", {"command": "Get-Content a.txt > C:\\Windows\\x.txt"}, False),
    ("Write", {"file_path": WS + "\\tmp\\claudedrawing\\job\\build.py"}, True),
    ("Write", {"file_path": WSB + "/../evil.py"}, False),
    ("Edit", {"file_path": os.path.join(SK, "SKILL.md")}, False),
    ("Edit", {"file_path": os.path.join(HOME, ".claude", "claudedrawing", "preferences.md")}, False),
    ("Read", {"file_path": os.path.join(SK, "references", "drawlib-api.md")}, True),
    ("Read", {"file_path": os.path.join(HOME, ".claude", "claudedrawing", "preferences.md")}, True),
    ("Read", {"file_path": os.path.join(HOME, "Desktop", "secret.txt")}, False),
    ("Read", {"file_path": os.path.join(HOME, ".claude", "projects", runguard._slug(os.path.dirname(WS)), "memory", "x.md")}, True),
    ("Read", {"file_path": os.path.join(HOME, ".claude", "projects", "C--other-project", "memory", "x.md")}, False),
    ("Read", {"file_path": WS + "\\tmp\\claudedrawing\\x\\sheet.png"}, True),
    ("Glob", {"pattern": "**/*.py"}, True),
    ("Glob", {"pattern": "C:/Users/**/*.docx"}, False),
    ("Grep", {"pattern": "x", "path": SK}, True),
    ("Skill", {"skill": "claudedrawing"}, True),
    ("Skill", {"skill": "update-config"}, False),
    ("TodoWrite", {"todos": []}, True),
    ("AskUserQuestion", {"questions": []}, False),
    ("Agent", {"prompt": "x"}, False),
    ("WebFetch", {"url": "https://example.com"}, False),
    ("mcp__claude-in-chrome__navigate", {}, False),
]


def main():
    bad = 0
    for tool, inp, want in CASES:
        ok, why = P.decide(tool, inp)
        if ok != want:
            bad += 1
            print("FAIL %-10s want %-5s got %-5s %s  %s" % (tool, want, ok, inp, why))
    print("%d/%d decisions as expected" % (len(CASES) - bad, len(CASES)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
