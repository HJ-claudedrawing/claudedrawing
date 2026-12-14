"""SolidWorks COM connection for claudedrawing.

Rules this module enforces:
  * Never attach to a SolidWorks session the user already has open. A separate SLDWORKS.exe is
    launched (minimised, no focus steal) and reached only through its ROT moniker
    "SolidWorks_PID_<pid>". The PIDs that were running before the launch are remembered as
    "foreign" and are never touched.
  * The session (my PID, foreign PIDs, the original value of user toggle 10) is kept in a small
    JSON state file so several scripts can reuse the same instance.
  * finish() restores toggle 10, closes my documents and quits only my PID.

Speed (every COM call is a round trip to another process):
  * get_sw() sets ISldWorks.CommandInProgress = True on MY instance, so SolidWorks treats the script
    as one long command instead of handling every call as a separate one. Measured: 2.7 ms -> 0.1 ms
    per call. It is a counter in SolidWorks (True twice needs False twice), so command_in_progress()
    never sets it twice and every process clears it when it exits. While it is on, SolidWorks does
    not refresh annotation extents, so code that places a note and then measures it, reads
    annotation boxes or prints runs inside `with live(sw):`.
  * pywin32 asks SolidWorks for the type of every object a method returns (GetTypeInfo +
    GetTypeAttr, two more round trips). Results are wrapped lazily instead (_Lazy): E(obj, 'IFace2')
    needs only the pointer, and an object that is used directly is wrapped as before on first use.
  * CLAUDEDRAWING_SLOW_COM=1 turns both off (to rule them out when something looks wrong).

Parts of the launch / ROT / journal-dialog code are adapted from solidworks-automation-skill
(MIT, https://github.com/wzyn20051216/solidworks-automation-skill).
"""
import atexit
import contextlib
import csv
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import pythoncom
import win32com.client as wc
from win32com.client import VARIANT

STATE_DIR = os.path.join(tempfile.gettempdir(), "claudedrawing")
STATE = os.path.join(STATE_DIR, "sw_session.json")
TYPELIB = "{83A33D31-27C5-11CE-BFD4-00400513BB57}"
TOGGLE_INPUT_DIM_VAL = 10          # swInputDimValOnCreate: opens a modal "Modify" box on every new dim

_mod = None
FAST = os.environ.get("CLAUDEDRAWING_SLOW_COM", "") not in ("1", "true", "yes")


# ----------------------------------------------------------------------------- COM helpers
def G(obj, name, *args):
    """Read a COM member that may be a property or a method in pywin32 late binding."""
    m = getattr(obj, name)
    if args:
        return m(*args)
    if isinstance(m, _Lazy):                      # an object-valued property, not a method
        return m
    try:
        return m() if callable(m) else m
    except Exception as ex:                       # pseudo-callable property
        s = str(ex)
        if "-2147352573" in s or "Member not found" in s or "찾을 수 없" in s:
            return m
        raise


def EDV():
    """Empty dispatch VARIANT for optional COM object arguments (None gives a type mismatch)."""
    return VARIANT(pythoncom.VT_DISPATCH, None)


def bref(v=0):
    return VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, v)


def ob(x):
    return x._oleobj_ if hasattr(x, "_oleobj_") else x


def dvec(vals):
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(v) for v in vals])


def ivec(vals):
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_I4, [int(v) for v in vals])


def mod(sw=None):
    """Early-bound SolidWorks type library (IView, IEdge, IFace2, ...). Major = SW revision major."""
    global _mod
    if _mod is None:
        major = 33
        if sw is not None:
            try:
                major = int(str(G(sw, "RevisionNumber")).split(".")[0])
            except Exception:
                pass
        _mod = wc.gencache.EnsureModule(TYPELIB, 0, major, 0)
        if FAST:
            _mod.Dispatch = _lazy_dispatch                 # generated methods returning one object
            wc._get_good_single_object_ = _lazy_single     # objects inside VARIANT / array results
    return _mod


def E(obj, iface):
    """Cast a late-bound object to an early-bound interface, e.g. E(view, 'IView')."""
    return getattr(mod(), iface)(ob(obj))


# ----------------------------------------------------------------------------- fewer round trips
_PyIDispatchType = pythoncom.TypeIIDs[pythoncom.IID_IDispatch]
_orig_dispatch = wc.Dispatch
_orig_single = wc._get_good_single_object_


class _Lazy:
    """A COM object returned by an early-bound method, wrapped by pywin32 only when it is used.

    pywin32 would wrap it at once and ask SolidWorks for its type on the way (two round trips per
    object). Here the raw pointer is kept: E(x, 'IEdge'), passing x as an argument and x == y need
    nothing more. Reading an attribute wraps it exactly as pywin32 would have, once."""
    __slots__ = ("_oleobj_", "_lazy_name", "_lazy_obj")

    def __init__(self, o, name):
        object.__setattr__(self, "_oleobj_", o)
        object.__setattr__(self, "_lazy_name", name)
        object.__setattr__(self, "_lazy_obj", None)

    def _lazy_real(self):
        r = self._lazy_obj
        if r is None:
            r = _orig_dispatch(self._oleobj_, self._lazy_name, None)
            object.__setattr__(self, "_lazy_obj", r)
        return r

    def __getattr__(self, a):
        return getattr(self._lazy_real(), a)

    def __setattr__(self, a, v):
        setattr(self._lazy_real(), a, v)

    def __call__(self, *a, **k):
        return self._lazy_real()(*a, **k)

    def __iter__(self):
        return iter(self._lazy_real())

    def __len__(self):
        return len(self._lazy_real())

    def __getitem__(self, i):
        return self._lazy_real()[i]

    def __bool__(self):
        return True

    def __eq__(self, other):
        return self._oleobj_ == getattr(other, "_oleobj_", other)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return hash(self._lazy_real())

    def __repr__(self):
        return repr(self._lazy_real())

    def __str__(self):
        return str(self._lazy_real())


def _lazy_dispatch(dispatch, userName=None, resultCLSID=None, *a, **k):
    if resultCLSID is None and not a and not k and isinstance(dispatch, _PyIDispatchType):
        return _Lazy(dispatch, userName)
    return _orig_dispatch(dispatch, userName, resultCLSID, *a, **k)


def _lazy_single(obj, obUserName=None, resultCLSID=None):
    if resultCLSID is None and isinstance(obj, _PyIDispatchType):
        return _Lazy(obj, obUserName)
    return _orig_single(obj, obUserName, resultCLSID)


_live_depth = 0


def command_in_progress(sw, on):
    """Tell MY SolidWorks that one long command is running (fast API calls) or that it has ended.

    SolidWorks counts it: True twice needs False twice (measured). So True is set only when it is
    off, and False is repeated until it reads False. Every process turns it off when it exits, so a
    script never starts with a count left over by an earlier one (that left note extents stale even
    inside live())."""
    if on and not FAST:
        on = False                                  # slow mode: also clear a flag an earlier run left on
    elif on and _live_depth:
        return
    try:
        if on:
            if not sw.CommandInProgress:
                sw.CommandInProgress = True
            if not _exit_hook:
                _exit_hook.append(atexit.register(_reset_at_exit, sw))
        else:
            _clear(sw)
    except Exception as ex:
        print("[claudedrawing] could not set CommandInProgress=%s: %s" % (on, ex))


_exit_hook = []


def _clear(sw):
    for _ in range(100):
        if not sw.CommandInProgress:
            break
        sw.CommandInProgress = False


def _reset_at_exit(sw):
    try:
        _clear(sw)
    except Exception:                               # finish() may already have closed SolidWorks
        pass


@contextlib.contextmanager
def live(sw):
    """CommandInProgress off inside: SolidWorks refreshes what it displays after every call.
    Needed wherever a script measures an annotation it has just placed (GetExtent after SetPosition2
    comes back stale otherwise: a notes block landed off the sheet), reads annotation boxes
    (inventory) or prints. Nests."""
    global _live_depth
    if _live_depth == 0:
        command_in_progress(sw, False)
    _live_depth += 1
    try:
        yield
    finally:
        _live_depth -= 1
        if _live_depth == 0:
            command_in_progress(sw, True)


# ----------------------------------------------------------------------------- processes
def sw_pids():
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq SLDWORKS.exe"],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return None
    pids = []
    for row in csv.reader(io.StringIO(out)):
        if len(row) > 1 and row[0].lower() == "sldworks.exe":
            pids.append(int(row[1]))
    return pids


def find_exe():
    import winreg
    cands = []
    for root in (winreg.HKEY_LOCAL_MACHINE,):
        try:
            k = winreg.OpenKey(root, r"SOFTWARE\SolidWorks")
        except OSError:
            continue
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(k, i)
            except OSError:
                break
            i += 1
            if not sub.upper().startswith("SOLIDWORKS 20"):
                continue
            try:
                s = winreg.OpenKey(k, sub + r"\Setup")
                folder = winreg.QueryValueEx(s, "SolidWorks Folder")[0]
                exe = os.path.join(folder, "SLDWORKS.exe")
                if os.path.exists(exe):
                    cands.append((sub, exe))
            except OSError:
                pass
    if cands:
        return sorted(cands)[-1][1]
    exe = r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe"
    if os.path.exists(exe):
        return exe
    raise RuntimeError("SLDWORKS.exe not found (SolidWorks must be installed)")


def attach_by_pid(pid, timeout=0.0):
    deadline = time.monotonic() + max(0.0, float(timeout))
    target = "SolidWorks_PID_%d" % int(pid)
    while True:
        try:
            rot = pythoncom.GetRunningObjectTable()
            ctx = pythoncom.CreateBindCtx(0)
            for mk in rot.EnumRunning():
                try:
                    name = mk.GetDisplayName(ctx, None)
                except Exception:
                    continue
                if target in str(name):
                    unk = rot.GetObject(mk)
                    return wc.Dispatch(unk.QueryInterface(pythoncom.IID_IDispatch))
        except Exception:
            pass
        if time.monotonic() >= deadline:
            return None
        time.sleep(1.0)


def _dismiss_journal_dialog(pid, seconds):
    """A second SW instance warns that it cannot create the journal file. Click OK on dialogs owned by
    *my* PID only (the warning has a single button)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    keys = ("저널", "journal")

    def text(h):
        n = user32.GetWindowTextLengthW(h)
        b = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, b, n + 1)
        return b.value

    def cls(h):
        b = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(h, b, 64)
        return b.value

    def work():
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                hits = []

                def top(h, _):
                    owner = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(h, ctypes.byref(owner))
                    if owner.value != pid or cls(h) != "#32770" or not user32.IsWindowVisible(h):
                        return True
                    texts, buttons = [], []

                    def child(c, _):
                        texts.append(text(c))
                        if cls(c).lower() == "button":
                            buttons.append(c)
                        return True
                    user32.EnumChildWindows(h, proto(child), 0)
                    if len(buttons) == 1 and any(k in t.lower() for t in texts for k in keys):
                        hits.append((h, buttons[0]))
                    return True
                user32.EnumWindows(proto(top), 0)
                for h, b in hits:
                    user32.PostMessageW(h, 0x0111, user32.GetDlgCtrlID(b), b)
            except Exception:
                pass
            time.sleep(0.5)
    threading.Thread(target=work, daemon=True).start()


@contextlib.contextmanager
def dialog_guard(pid, keys):
    """While inside: cancel (WM_CLOSE) modal dialogs of MY SolidWorks (pid) whose title contains one of
    `keys`. Some API calls open a dialog and wait for it, e.g. NewSheet4 always shows 'sheet format / size'
    in this SolidWorks; the call returns once the dialog is closed. Other processes are never touched."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    keys = [k.lower() for k in keys]
    stop = threading.Event()
    closed = []

    def work():
        while not stop.is_set():
            try:
                hits = []

                def top(h, _):
                    owner = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(h, ctypes.byref(owner))
                    if owner.value != pid or not user32.IsWindowVisible(h):
                        return True
                    b = ctypes.create_unicode_buffer(64)
                    user32.GetClassNameW(h, b, 64)
                    if b.value != "#32770":
                        return True
                    n = user32.GetWindowTextLengthW(h)
                    t = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(h, t, n + 1)
                    if any(k in t.value.lower() for k in keys):
                        hits.append((h, t.value))
                    return True
                user32.EnumWindows(proto(top), 0)
                for h, t in hits:
                    user32.PostMessageW(h, 0x0010, 0, 0)           # WM_CLOSE = cancel
                    closed.append(t)
            except Exception:
                pass
            stop.wait(0.2)
    th = threading.Thread(target=work, daemon=True)
    th.start()
    try:
        yield closed
    finally:
        stop.set()
        th.join(2)


def _load_state():
    try:
        return json.load(open(STATE, encoding="utf-8"))
    except Exception:
        return None


def _save_state(st):
    os.makedirs(STATE_DIR, exist_ok=True)
    json.dump(st, open(STATE, "w", encoding="utf-8"), indent=1)


def get_sw(launch_timeout=300):
    """Return (sw, pid) for MY SolidWorks instance; launch one if needed. Never the user's session."""
    pythoncom.CoInitialize()
    st = _load_state()
    running = sw_pids()
    if running is None:
        raise RuntimeError("cannot list SolidWorks processes; refusing to guess which one is mine")
    if st and st.get("pid") in running and st["pid"] not in st.get("foreign", []):
        sw = attach_by_pid(st["pid"], 5)
        if sw is not None and int(G(sw, "GetProcessID")) == st["pid"]:
            mod(sw)
            command_in_progress(sw, True)
            return sw, st["pid"]
    foreign = list(running)
    exe = find_exe()
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 7                        # SW_SHOWMINNOACTIVE
    try:                                      # out of the settings page's job object (runner.KillJob): when that page dies,
        proc = subprocess.Popen([exe], startupinfo=si, creationflags=0x01000000)   # the agent goes with it, but my
    except OSError:                           # SolidWorks is closed the normal way (toggle 10 restored) by recover()
        proc = subprocess.Popen([exe], startupinfo=si)        # a job that forbids breakaway (some terminals): as before
    pid = proc.pid
    print("[claudedrawing] started a separate SolidWorks (PID %d); not touching %s" % (pid, foreign or "none"), flush=True)
    _dismiss_journal_dialog(pid, launch_timeout + 120)
    sw = attach_by_pid(pid, launch_timeout)
    if sw is None:
        proc.terminate()
        raise RuntimeError("separate SolidWorks (PID %d) did not register in the ROT" % pid)
    end = time.monotonic() + 120
    while time.monotonic() < end:
        try:
            G(sw, "RevisionNumber")
            break
        except Exception:
            time.sleep(0.5)
    assert int(G(sw, "GetProcessID")) == pid and pid not in foreign
    mod(sw)
    orig10 = bool(G(sw, "GetUserPreferenceToggle", TOGGLE_INPUT_DIM_VAL))
    _save_state({"pid": pid, "foreign": foreign, "toggle10": orig10, "started": time.time()})
    command_in_progress(sw, True)
    return sw, pid


def quiet_dims(sw):
    """Turn off the modal 'Modify' dialog on new dimensions (registry-wide; finish() restores it)."""
    G(sw, "SetUserPreferenceToggle", TOGGLE_INPUT_DIM_VAL, False)


def finish():
    """Restore toggle 10, close my documents, quit my instance only, delete the state file."""
    st = _load_state()
    if not st:
        print("[claudedrawing] no session state; nothing to close")
        return
    sw = attach_by_pid(st["pid"], 5)
    if sw is not None and int(G(sw, "GetProcessID")) == st["pid"] and st["pid"] not in st.get("foreign", []):
        command_in_progress(sw, False)
        G(sw, "SetUserPreferenceToggle", TOGGLE_INPUT_DIM_VAL, bool(st.get("toggle10", True)))
        print("[claudedrawing] toggle 10 restored ->", G(sw, "GetUserPreferenceToggle", TOGGLE_INPUT_DIM_VAL))
        G(sw, "CloseAllDocuments", True)
        try:
            G(sw, "ExitApp")
        except Exception:
            pass
        print("[claudedrawing] my SolidWorks (PID %d) closed" % st["pid"])
    for _ in range(30):
        if st["pid"] not in (sw_pids() or []):
            break
        time.sleep(1)
    os.remove(STATE)
    left = sw_pids() or []
    print("[claudedrawing] SolidWorks still running:", left, "(foreign at launch: %s)" % st.get("foreign"))


# ----------------------------------------------------------------------------- documents
def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_open(sw, path):
    for d in (G(sw, "GetDocuments") or []):
        if (G(d, "GetPathName") or "").lower() == os.path.abspath(path).lower():
            return d
    return None


def open_readonly(sw, path):
    """Open a part/assembly/drawing read-only in my instance. Raises if SW did not honour read-only."""
    d = find_open(sw, path)
    if d is None:
        spec = G(sw, "GetOpenDocSpec", path)
        spec.ReadOnly = True
        spec.Silent = True
        d = G(sw, "OpenDoc7", spec)
        if d is None:
            raise RuntimeError("open failed: %s (error %s)" % (path, spec.Error))
    if not G(d, "IsOpenedReadOnly"):
        G(sw, "CloseDoc", G(d, "GetTitle"))
        raise RuntimeError("SolidWorks did not open %s read-only; refusing to continue" % path)
    return d


def open_rw(sw, path):
    """Open a drawing this skill created (never a user part) for editing."""
    d = find_open(sw, path)
    if d is None:
        spec = G(sw, "GetOpenDocSpec", path)
        spec.ReadOnly = False
        spec.Silent = True
        d = G(sw, "OpenDoc7", spec)
        if d is None:
            raise RuntimeError("open failed: %s (error %s)" % (path, spec.Error))
    return d


def activate(sw, d):
    return G(sw, "ActivateDoc3", G(d, "GetTitle"), True, 0, bref())


def close(sw, d):
    try:
        G(sw, "CloseDoc", G(d, "GetTitle"))
    except Exception:
        pass


def close_drawings(sw):
    for d in (G(sw, "GetDocuments") or []):
        if G(d, "GetType") == 3:
            close(sw, d)


def each_sheet(d):
    """(index, name) of every sheet of drawing d with that sheet active, in sheet order (= PDF page order).
    GetFirstView / GetNextView only walk the active sheet. The sheet active before is active again after."""
    names = list(G(d, "GetSheetNames") or [])
    if len(names) < 2:
        yield 0, (names[0] if names else None)
        return
    was = G(G(d, "GetCurrentSheet"), "GetName")
    try:
        for k, nm in enumerate(names):
            G(d, "ActivateSheet", nm)
            yield k, nm
    finally:
        G(d, "ActivateSheet", was)


def save_as(d, path):
    if os.path.exists(path):
        os.remove(path)
    e, w = bref(), bref()
    ok = G(d, "Extension").SaveAs(path, 0, 1, EDV(), e, w)
    if not ok or not os.path.exists(path):
        raise RuntimeError("SaveAs failed %s (err %s warn %s)" % (path, e.value, w.value))
    return path


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "finish":
        finish()
    else:
        sw, pid = get_sw()
        print("my SolidWorks PID", pid, "revision", G(sw, "RevisionNumber"))
