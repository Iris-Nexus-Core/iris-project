"""Detect when a voice call is in progress on this PC.

Used by the capture tool and its watcher. This does not change IrisCall
or Grok Bot. It only reads the same Windows microphone-in-use record
the system already keeps for privacy, and whether that app is running.

A call is treated as active when an application other than this capture
tool, IrisCall, and a few Windows system apps is using the microphone.
That is the default, no-opt-in rule: any such session is captured.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes, byref, Structure, sizeof, POINTER
from pathlib import Path

kernel32 = ctypes.windll.kernel32
TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

MIC_STORE = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion"
    r"\CapabilityAccessManager\ConsentStore\microphone"
)

# Path fragments that are this tool, IrisCall, or Windows UI — not a call.
_EXCLUDE_PARTS = (
    "grokbot-callcapture",
    "iriscall-windows",
    "immersivecontrolpanel",
    "systemsettings",
    "windows.immersivecontrolpanel",
    "microsoft.windowscamera",
    "microsoft.windowssoundrecorder",
    "microsoft.windowsfeedbackhub",
    "microsoft.windowsstore",
    "microsoft.gamingapp",
    "microsoft.xboxgamingoverlay",
    "microsoft.microsoftofficehub",
    "microsoft.office.onenote",
    "microsoft.mixedreality",
    "microsoft.win32webviewhost",
)

# python.exe / pythonw.exe on this PC is IrisCall, this tool, or a helper.
# IrisCall already writes its own transcripts; treating it as a call would
# also keep capture running forever, because this tool uses the same Python.
_EXCLUDE_EXES = (
    "python.exe",
    "pythonw.exe",
    "py.exe",
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "conhost.exe",
    "explorer.exe",
    "searchhost.exe",
    "runtimebroker.exe",
    "taskhostw.exe",
    "shellhost.exe",
    "applicationframehost.exe",
    "systemsettings.exe",
    "soundrecorder.exe",
    "windowscamera.exe",
)

# Friendly names for the log header. Unknown exes use a cleaned filename.
FRIENDLY = {
    "grok bot.exe": "Grok Bot",
    "zoom.exe": "Zoom",
    "cpthost.exe": "Zoom",
    "teams.exe": "Teams",
    "ms-teams.exe": "Teams",
    "teams_wld.exe": "Teams",
    "discord.exe": "Discord",
    "slack.exe": "Slack",
    "skype.exe": "Skype",
    "skypeapp.exe": "Skype",
    "chrome.exe": "Chrome",
    "brave.exe": "Brave",
    "msedge.exe": "Edge",
    "firefox.exe": "Firefox",
    "whatsapp.exe": "WhatsApp",
    "telegram.exe": "Telegram",
    "signal.exe": "Signal",
    "webex.exe": "Webex",
    "ciscocollabhost.exe": "Webex",
    "ptoneclk.exe": "Webex",
    "obsidian.exe": "Obsidian",
    "spotify.exe": "Spotify",
    "steamwebhelper.exe": "Steam",
    "steam.exe": "Steam",
    "outlook.exe": "Outlook",
    "lync.exe": "Skype",
}


class PROCESSENTRY32W(Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", POINTER(wintypes.ULONG)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _norm(s):
    return (s or "").lower().replace("/", "\\").replace("#", "\\")


def is_excluded(path_or_name):
    n = _norm(path_or_name)
    exe = n.replace("/", "\\").rstrip("\\").split("\\")[-1]
    if exe in _EXCLUDE_EXES:
        return True
    for part in _EXCLUDE_PARTS:
        if part in n:
            return True
    return False


def friendly_name(exe_or_path):
    n = _norm(exe_or_path)
    exe = n.replace("/", "\\").rstrip("\\").split("\\")[-1]
    if exe in FRIENDLY:
        return FRIENDLY[exe]
    if exe.endswith(".exe"):
        stem = exe[:-4]
    else:
        stem = exe or "App"
    return stem.replace("_", " ").replace("-", " ").title()


def speaker_label(exe_or_path):
    """Remote-side label in the conversation log.

    Grok Bot keeps 'Bot' so existing logs stay consistent. Other apps
    use 'Them'.
    """
    if friendly_name(exe_or_path) == "Grok Bot":
        return "Bot"
    return "Them"


def list_processes():
    CreateToolhelp32Snapshot = kernel32.CreateToolhelp32Snapshot
    CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    Process32FirstW = kernel32.Process32FirstW
    Process32FirstW.argtypes = [wintypes.HANDLE, POINTER(PROCESSENTRY32W)]
    Process32FirstW.restype = wintypes.BOOL
    Process32NextW = kernel32.Process32NextW
    Process32NextW.argtypes = [wintypes.HANDLE, POINTER(PROCESSENTRY32W)]
    Process32NextW.restype = wintypes.BOOL
    snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or not snap:
        return []
    try:
        ent = PROCESSENTRY32W()
        ent.dwSize = sizeof(PROCESSENTRY32W)
        ok = Process32FirstW(snap, byref(ent))
        out = []
        while ok:
            out.append((ent.th32ProcessID, ent.th32ParentProcessID, ent.szExeFile))
            ok = Process32NextW(snap, byref(ent))
        return out
    finally:
        kernel32.CloseHandle(snap)


def find_main_pid(exe_name):
    """The process whose parent is not the same executable (the process tree root)."""
    if not exe_name:
        return None
    want = exe_name.lower()
    if not want.endswith(".exe"):
        # already a filename
        pass
    procs = list_processes()
    by_pid = {pid: (ppid, name) for pid, ppid, name in procs}
    mains = []
    for pid, ppid, name in procs:
        if name.lower() != want:
            continue
        parent_name = by_pid.get(ppid, (None, ""))[1]
        if parent_name.lower() != want:
            mains.append(pid)
    if not mains:
        return None
    return mains[0]


def exe_is_running(exe_name):
    if not exe_name:
        return False
    want = exe_name.lower()
    for _pid, _ppid, name in list_processes():
        if name.lower() == want:
            return True
    return False


def _filetime_in_use(start, stop):
    if not start:
        return False
    if stop is None or int(stop) == 0:
        return True
    return False


def _walk_mic_keys():
    """Yield (key_name, path_hint, start, stop) for every mic-consent entry."""
    import winreg
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, MIC_STORE)
    except FileNotFoundError:
        return
    try:
        def walk(key, rel):
            # values at this key
            start = stop = None
            i = 0
            while True:
                try:
                    n, v, _t = winreg.EnumValue(key, i)
                    i += 1
                except OSError:
                    break
                if n == "LastUsedTimeStart":
                    start = v
                elif n == "LastUsedTimeStop":
                    stop = v
            if start is not None or stop is not None:
                yield (rel, rel, start, stop)
            i = 0
            subs = []
            while True:
                try:
                    subs.append(winreg.EnumKey(key, i))
                    i += 1
                except OSError:
                    break
            for s in subs:
                try:
                    sk = winreg.OpenKey(key, s)
                except OSError:
                    continue
                try:
                    child = (rel + "\\" + s) if rel else s
                    yield from walk(sk, child)
                finally:
                    sk.Close()

        yield from walk(root, "")
    finally:
        root.Close()


def _exe_from_key(rel):
    """Turn a consent-store key path into an .exe file name when we can."""
    n = _norm(rel)
    # NonPackaged\c:\users\...\grok bot.exe  (stored with #)
    leaf = n.replace("/", "\\").rstrip("\\").split("\\")[-1]
    if leaf.endswith(".exe"):
        # restore original casing from the last segment of rel
        raw = rel.replace("#", "\\").replace("/", "\\").rstrip("\\").split("\\")[-1]
        return raw
    return None


def mic_apps_in_use():
    """Apps Windows currently records as using the microphone, unfiltered."""
    out = []
    seen = set()
    for rel, _hint, start, stop in _walk_mic_keys() or []:
        if not _filetime_in_use(start, stop):
            continue
        exe = _exe_from_key(rel)
        key = (exe or rel).lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"key": rel, "exe": exe, "friendly": friendly_name(exe or rel)})
    return out


def active_call_apps():
    """Call-like sessions: mic in use, not this tool / IrisCall / system UI,
    and the executable is actually running (when we know the exe name).
    """
    apps = []
    for app in mic_apps_in_use():
        pathish = app["exe"] or app["key"]
        if is_excluded(pathish) or is_excluded(app["key"]):
            continue
        exe = app["exe"]
        if exe and not exe_is_running(exe):
            continue
        # Packaged apps with no .exe in the key: include if we can map,
        # otherwise include as a call so we still capture the microphone.
        apps.append(app)
    return apps


def call_is_active():
    return bool(active_call_apps())


def primary_call_app(preferred_exe=None):
    """The app we should capture right now.

    If preferred_exe is given and that app is in the active list, use it.
    Otherwise prefer Grok Bot when it is among the active apps, then the
    first remaining app.
    """
    apps = active_call_apps()
    if preferred_exe:
        want = preferred_exe.lower()
        for a in apps:
            if (a["exe"] or "").lower() == want:
                return a
        # Preferred may have been passed at launch; still return a stub
        # so capture can try that process.
        if exe_is_running(preferred_exe):
            return {
                "key": preferred_exe,
                "exe": preferred_exe,
                "friendly": friendly_name(preferred_exe),
            }
    for a in apps:
        if friendly_name(a["exe"] or "") == "Grok Bot":
            return a
    if apps:
        return apps[0]
    return None


def describe_active():
    apps = active_call_apps()
    if not apps:
        return "none"
    return ", ".join(
        f"{a['friendly']}" + (f" ({a['exe']})" if a.get("exe") else "")
        for a in apps
    )
