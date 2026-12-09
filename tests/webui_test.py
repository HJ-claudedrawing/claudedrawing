"""Browser test of the settings page: starts `app.py settings` in a throw-away home with CD_SELFTEST=1 (the server
then injects tests/webui_selftest.js), loads it in headless Edge (or Chrome) and reads the results from the DOM.
The real preferences are never touched. Optional: --shots <dir> also saves a screenshot of every tab.

    python tests/webui_test.py [--shots <dir>]
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)


def browser():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"):
        if os.path.exists(p):
            return p
    return None


def main():
    exe = browser()
    if not exe:
        print("SKIP: Edge/Chrome not found")
        return 0
    shots = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
    home = tempfile.mkdtemp(prefix="cd_webui_test_")
    prof = tempfile.mkdtemp(prefix="cd_webui_browser_")
    os.makedirs(os.path.join(home, "parts"))
    open(os.path.join(home, "parts", "Fake_Part.SLDPRT"), "wb").write(b"not a real part")
    env = dict(os.environ, USERPROFILE=home, HOME=home, PYTHONUTF8="1", CD_SELFTEST="1",
               CLAUDEDRAWING_AGENT_CMD=os.path.join(HERE, "fake_claude.py"), FAKE_CLAUDE_SECONDS="3",
               CLAUDEDRAWING_CODEX_CMD=os.path.join(HERE, "fake_codex.py"), CODEX_HOME=os.path.join(home, ".codex"))
    srv = subprocess.Popen([sys.executable, os.path.join(SKILL, "scripts", "app.py"), "settings", "--no-browser"], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    try:
        url = None
        t = time.time()
        while time.time() - t < 30 and not url:
            m = re.search(r"(http://127\.0\.0\.1:\d+/\?t=\S+)", srv.stdout.readline() or "")
            url = m.group(1) if m else None
        assert url, "server did not start"
        if shots:
            os.makedirs(shots, exist_ok=True)
            for tab in ("draw", "settings", "rules", "jobs", "doctor", "share"):
                subprocess.run([exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--user-data-dir=" + prof,
                                "--window-size=1400,1700", "--virtual-time-budget=30000",
                                "--screenshot=" + os.path.join(shots, "tab_%s.png" % tab), url + "#" + tab],
                               capture_output=True, timeout=120)
        r = subprocess.run([exe, "--headless=new", "--disable-gpu", "--user-data-dir=" + prof, "--virtual-time-budget=180000",
                            "--dump-dom", url + "&selftest=1"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        m = re.search(r'<pre id="selftest">(.*?)</pre>', r.stdout, re.S)
        if not m:
            print("FAIL: no self-test output (page did not finish)")
            print(r.stdout[-2000:], r.stderr[-2000:])
            return 1
        text = m.group(1).replace("&gt;", ">").replace("&lt;", "<").replace("&amp;", "&").replace("&quot;", '"')
        print(text)
        lines = [l for l in text.splitlines() if l.startswith(("ok", "FAIL"))]
        bad = [l for l in lines if l.startswith("FAIL")]
        print("\n%d ok, %d failed" % (len(lines) - len(bad), len(bad)))
        return 1 if bad or "SELFTEST-DONE" not in text else 0
    finally:
        try:
            tok = url.split("t=")[1]
            req = urllib.request.Request(url.split("/?")[0] + "/api/quit", data=b'{"force": true}', method="POST",
                                         headers={"X-CD-Token": tok, "Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).read()
        except Exception:
            pass
        try:
            srv.wait(10)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(prof, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
