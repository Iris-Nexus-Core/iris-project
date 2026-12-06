#!/usr/bin/env python3
"""Capture a voice call on this PC and write a live speech log.

Two streams:
  - You: Windows default input (the Brio microphone)
  - The other side: Windows per-app process loopback of the app on the
        call (Grok Bot, Zoom, Teams, a browser, and others), not a full
        headphone mix

Each stream is transcribed with the English faster-whisper model already
downloaded for IrisCall. The raw audio is discarded immediately after
transcription. Only the text log is kept, with timestamps and speaker labels.

This tool is standalone. It does not change IrisCall or Grok Bot, and it
does not install packages. It uses the IrisCall virtual environment only
to load libraries that are already there (sounddevice, comtypes, numpy,
faster-whisper).

Usage:
  python capture_call.py          # run until STOP file or Ctrl+C
  python capture_call.py --probe  # short device check, no model, then exit

Stop by creating a file named STOP in this folder, or by ending the process.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import queue
import sys
import threading
import time
import traceback
import wave
from ctypes import HRESULT, POINTER, Structure, byref, c_byte, c_int, c_int64
from ctypes import c_uint32, c_uint64, c_ubyte, c_ushort, c_void_p, c_wchar, sizeof
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
from pathlib import Path

import call_detect

# ---------------------------------------------------------------------------
# Paths. Kept outside IrisCall and Grok Bot so those trees are never touched.
# ---------------------------------------------------------------------------
APP_DIR = Path(__file__).resolve().parent
LOG_DIR = APP_DIR / "logs"
AUDIO_DIR = APP_DIR / "audio"
STATUS_PATH = APP_DIR / "capture_status.log"
PID_PATH = APP_DIR / "capture.pid"
STOP_PATH = APP_DIR / "STOP"
WHISPER_SNAPSHOT = Path(
    r"C:\Users\<PC_USER>\IrisCall-Windows\models"
    r"\models--Systran--faster-whisper-base.en"
    r"\snapshots\3d3d5dee26484f91867d81cb899cfcf72b96be6c"
)
WHISPER_DOWNLOAD_ROOT = Path(r"C:\Users\<PC_USER>\IrisCall-Windows\models")
VENV_PYTHON = Path(r"C:\Users\<PC_USER>\IrisCall-Windows\.venv\Scripts\python.exe")

TARGET_RATE = 16000
BLOCK_SECONDS = 0.03
SILENCE_SECONDS = 0.7
MIN_SPEECH_SECONDS = 0.35
MAX_SPEECH_SECONDS = 30.0
VAD_THRESHOLD = 0.015  # RMS on float32 audio in [-1, 1]
GROK_EXE = "Grok Bot.exe"

try:
    from zoneinfo import ZoneInfo
    PHOENIX = ZoneInfo("America/Phoenix")
except Exception:
    PHOENIX = timezone(timedelta(hours=-7), "MST")


def now():
    return datetime.now(PHOENIX)


def stamp(dt=None):
    dt = dt or now()
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{dt:%Y-%m-%d} {hour}:{dt:%M:%S} {ampm} {dt.tzname() or 'MST'}"


def status(msg):
    line = f"{stamp()}  {msg}"
    try:
        with open(STATUS_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
    except OSError:
        pass
    try:
        print(line, flush=True)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# COM / WASAPI process-loopback (Windows 10 2004+, no extra packages)
# ---------------------------------------------------------------------------
ole32 = ctypes.windll.ole32
kernel32 = ctypes.windll.kernel32

try:
    from comtypes import COMMETHOD, COMObject, GUID, IUnknown, CoInitialize, CoUninitialize
except ImportError as e:  # pragma: no cover
    COMObject = None
    _COMTYPES_ERR = e
else:
    _COMTYPES_ERR = None

VT_BLOB = 0x41
COINIT_MULTITHREADED = 0x0
COINIT_APARTMENTTHREADED = 0x2
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_BUFFERFLAGS_SILENT = 0x1
AUDCLNT_E_BUFFER_EMPTY = 0x08890001
VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0
PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE = 1
S_OK = 0
WAVE_FORMAT_PCM = 1
WAVE_FORMAT_IEEE_FLOAT = 3
WAVE_FORMAT_EXTENSIBLE = 0xFFFE
KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = GUID("{00000003-0000-0010-8000-00aa00389b71}") if not _COMTYPES_ERR else None
KSDATAFORMAT_SUBTYPE_PCM = GUID("{00000001-0000-0010-8000-00aa00389b71}") if not _COMTYPES_ERR else None

HR_NAMES = {
    0: "S_OK",
    1: "S_FALSE",
    0x80004002: "E_NOINTERFACE",
    0x80004003: "E_POINTER",
    0x80004005: "E_FAIL",
    0x80070005: "E_ACCESSDENIED",
    0x80070057: "E_INVALIDARG",
    0x88890001: "AUDCLNT_E_NOT_INITIALIZED",
    0x88890002: "AUDCLNT_E_ALREADY_INITIALIZED",
    0x88890003: "AUDCLNT_E_WRONG_ENDPOINT_TYPE",
    0x88890008: "AUDCLNT_E_UNSUPPORTED_FORMAT",
    0x8889000A: "AUDCLNT_E_DEVICE_IN_USE",
    0x8889000E: "AUDCLNT_E_EXCLUSIVE_MODE_NOT_ALLOWED",
    0x88890010: "AUDCLNT_E_SERVICE_NOT_RUNNING",
    0x88890014: "AUDCLNT_E_ENDPOINT_CREATE_FAILED",
    0x88890019: "AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED",
    0x88890020: "AUDCLNT_E_ENGINE_FORMAT_LOCKED",
}


def hr_str(hr):
    if hr is None:
        return "None"
    try:
        u = int(hr) & 0xFFFFFFFF
    except Exception:
        return repr(hr)
    name = HR_NAMES.get(u, "")
    return f"0x{u:08X}" + (f" ({name})" if name else "")


class WAVEFORMATEX(Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEFORMATEXTENSIBLE(Structure):
    _fields_ = [
        ("Format", WAVEFORMATEX),
        ("wValidBitsPerSample", wintypes.WORD),
        ("dwChannelMask", wintypes.DWORD),
        ("SubFormat", ctypes.c_byte * 16),
    ]


class AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(Structure):
    _fields_ = [
        ("TargetProcessId", wintypes.DWORD),
        ("ProcessLoopbackMode", wintypes.DWORD),
    ]


class AUDIOCLIENT_ACTIVATION_PARAMS(Structure):
    _fields_ = [
        ("ActivationType", wintypes.DWORD),
        ("ProcessLoopbackParams", AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS),
    ]


class BLOB(Structure):
    _fields_ = [
        ("cbSize", wintypes.ULONG),
        ("pBlobData", c_void_p),
    ]


class PROPVARIANT(Structure):
    # 24 bytes on 64-bit Windows: 8-byte header, ULONG cbSize, 4-byte pad, pointer.
    _fields_ = [
        ("vt", c_ushort),
        ("wReserved1", c_ushort),
        ("wReserved2", c_ushort),
        ("wReserved3", c_ushort),
        ("blob_cbSize", wintypes.ULONG),
        ("_align", wintypes.ULONG),
        ("blob_pBlobData", c_void_p),
    ]


# Process snapshot (no PowerShell needed for the main PID)
TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class PROCESSENTRY32W(Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(wintypes.ULONG)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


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
        raise OSError("CreateToolhelp32Snapshot failed")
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


def find_grok_bot_main_pid():
    """The Grok Bot.exe whose parent is not also Grok Bot.exe."""
    procs = list_processes()
    by_pid = {pid: (ppid, name) for pid, ppid, name in procs}
    mains = []
    for pid, ppid, name in procs:
        if name.lower() != GROK_EXE.lower():
            continue
        parent_name = by_pid.get(ppid, (None, ""))[1]
        if parent_name.lower() != GROK_EXE.lower():
            mains.append(pid)
    if not mains:
        return None
    return mains[0]


def find_grok_audio_pid(main_pid):
    """Child process that hosts Chromium's audio service, if we can see it."""
    try:
        import subprocess
        cmd = (
            "Get-CimInstance Win32_Process -Filter \"ParentProcessId=%d\" | "
            "Where-Object { $_.CommandLine -like '*audio.mojom.AudioService*' } | "
            "Select-Object -ExpandProperty ProcessId"
        ) % int(main_pid)
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, timeout=20,
        )
        for tok in (r.stdout or "").split():
            if tok.strip().isdigit():
                return int(tok.strip())
    except Exception as e:
        status(f"Could not look up Grok Bot audio process: {e}")
    return None


if not _COMTYPES_ERR:
    IID_IAudioClient = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
    IID_IAudioCaptureClient = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
    IID_IActivateAudioInterfaceCompletionHandler = GUID(
        "{41D949AB-9862-444A-80F6-C261334DA5EB}"
    )
    IID_IActivateAudioInterfaceAsyncOperation = GUID(
        "{72A22D78-CDE4-431D-B8CC-843A71199B6D}"
    )

    class IAudioCaptureClient(IUnknown):
        _iid_ = IID_IAudioCaptureClient
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "GetBuffer",
                (["out"], POINTER(POINTER(c_ubyte)), "ppData"),
                (["out"], POINTER(c_uint32), "pNumFramesToRead"),
                (["out"], POINTER(wintypes.DWORD), "pdwFlags"),
                (["out"], POINTER(c_uint64), "pu64DevicePosition"),
                (["out"], POINTER(c_uint64), "pu64QPCPosition"),
            ),
            COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "NumFramesRead")),
            COMMETHOD(
                [], HRESULT, "GetNextPacketSize",
                (["out"], POINTER(c_uint32), "pNumFramesInNextPacket"),
            ),
        ]

    class IAudioClient(IUnknown):
        _iid_ = IID_IAudioClient
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "Initialize",
                (["in"], c_int, "ShareMode"),
                (["in"], wintypes.DWORD, "StreamFlags"),
                (["in"], c_int64, "hnsBufferDuration"),
                (["in"], c_int64, "hnsPeriodicity"),
                (["in"], POINTER(WAVEFORMATEX), "pFormat"),
                (["in"], POINTER(GUID), "AudioSessionGuid"),
            ),
            COMMETHOD([], HRESULT, "GetBufferSize", (["out"], POINTER(c_uint32), "pNumBufferFrames")),
            COMMETHOD([], HRESULT, "GetStreamLatency", (["out"], POINTER(c_int64), "phnsLatency")),
            COMMETHOD([], HRESULT, "GetCurrentPadding", (["out"], POINTER(c_uint32), "pNumPaddingFrames")),
            COMMETHOD(
                [], HRESULT, "IsFormatSupported",
                (["in"], c_int, "ShareMode"),
                (["in"], POINTER(WAVEFORMATEX), "pFormat"),
                (["out"], POINTER(POINTER(WAVEFORMATEX)), "ppClosestMatch"),
            ),
            COMMETHOD(
                [], HRESULT, "GetMixFormat",
                (["out", "retval"], POINTER(POINTER(WAVEFORMATEX)), "ppDeviceFormat"),
            ),
            COMMETHOD(
                [], HRESULT, "GetDevicePeriod",
                (["out"], POINTER(c_int64), "phnsDefaultDevicePeriod"),
                (["out"], POINTER(c_int64), "phnsMinimumDevicePeriod"),
            ),
            COMMETHOD([], HRESULT, "Start"),
            COMMETHOD([], HRESULT, "Stop"),
            COMMETHOD([], HRESULT, "Reset"),
            COMMETHOD([], HRESULT, "SetEventHandle", (["in"], wintypes.HANDLE, "eventHandle")),
            COMMETHOD(
                [], HRESULT, "GetService",
                (["in"], POINTER(GUID), "riid"),
                (["out", "retval"], POINTER(c_void_p), "ppv"),
            ),
        ]

    class IActivateAudioInterfaceAsyncOperation(IUnknown):
        _iid_ = IID_IActivateAudioInterfaceAsyncOperation
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "GetActivateResult",
                (["out"], POINTER(HRESULT), "activateResult"),
                (["out"], POINTER(POINTER(IUnknown)), "activatedInterface"),
            ),
        ]

    IID_IAgileObject = GUID("{94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90}")

    class IAgileObject(IUnknown):
        """Marker interface: this COM object can be called from any apartment."""
        _iid_ = IID_IAgileObject
        _methods_ = []

    class IActivateAudioInterfaceCompletionHandler(IUnknown):
        _iid_ = IID_IActivateAudioInterfaceCompletionHandler
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "ActivateCompleted",
                (["in"], POINTER(IActivateAudioInterfaceAsyncOperation), "activateOperation"),
            ),
        ]

    class CompletionHandler(COMObject):
        _com_interfaces_ = [IActivateAudioInterfaceCompletionHandler, IAgileObject]

        def __init__(self):
            super().__init__()
            self.event = threading.Event()
            self.activate_hr = None
            self.client = None
            self.error = None

        def ActivateCompleted(self, *args):
            op = args[-1] if args else None
            try:
                if op is None:
                    raise RuntimeError("ActivateCompleted had no operation")
                # comtypes may pass a raw pointer; wrap it if needed.
                if not hasattr(op, "GetActivateResult"):
                    op = ctypes.cast(op, POINTER(IActivateAudioInterfaceAsyncOperation))
                    if hasattr(op, "contents"):
                        # Use the interface pointer itself
                        op = IActivateAudioInterfaceAsyncOperation(op)
                    else:
                        op = op[0] if False else ctypes.cast(
                            ctypes.addressof(op.contents) if hasattr(op, "contents") else op,
                            POINTER(IActivateAudioInterfaceAsyncOperation),
                        )
                result = op.GetActivateResult()
                if isinstance(result, tuple):
                    activate_hr, punk = result
                else:
                    activate_hr, punk = result, None
                self.activate_hr = activate_hr
                if int(activate_hr) == 0 and punk is not None:
                    self.client = punk.QueryInterface(IAudioClient)
            except Exception as e:
                self.error = e
                status(f"Process-loopback ActivateCompleted error: {e!r}")
                status(traceback.format_exc())
            finally:
                self.event.set()
            return 0


def _co_init():
    # ActivateAudioInterfaceAsync is a WinRT-style API. RoInitialize sets up
    # that apartment; CoInitializeEx alone can yield 0x8000000E.
    RO_INIT_MULTITHREADED = 1
    ro_hr = 0x80004001  # E_NOTIMPL if combase is missing
    try:
        combase = ctypes.WinDLL("combase")
        RoInitialize = combase.RoInitialize
        RoInitialize.argtypes = [ctypes.c_int]
        RoInitialize.restype = ctypes.c_long
        ro_hr = RoInitialize(RO_INIT_MULTITHREADED) & 0xFFFFFFFF
        status(f"RoInitialize(MTA): {hr_str(ro_hr)}")
        if ro_hr in (0, 1):  # S_OK or S_FALSE
            return ro_hr
    except Exception as e:
        status(f"RoInitialize not used: {e}")
    hr = ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
    return hr & 0xFFFFFFFF


def _co_uninit():
    try:
        ole32.CoUninitialize()
    except Exception:
        pass


def _parse_mix_format(pwfx):
    """Return dict: rate, channels, bits, is_float, frame_bytes, pointer."""
    wfx = pwfx.contents
    tag = wfx.wFormatTag
    channels = wfx.nChannels
    rate = wfx.nSamplesPerSec
    bits = wfx.wBitsPerSample
    is_float = tag == WAVE_FORMAT_IEEE_FLOAT
    if tag == WAVE_FORMAT_EXTENSIBLE and wfx.cbSize >= 22:
        ext = ctypes.cast(pwfx, POINTER(WAVEFORMATEXTENSIBLE)).contents
        sub = bytes(ext.SubFormat)
        float_guid = bytes(KSDATAFORMAT_SUBTYPE_IEEE_FLOAT)
        pcm_guid = bytes(KSDATAFORMAT_SUBTYPE_PCM)
        if sub == float_guid:
            is_float = True
        elif sub == pcm_guid:
            is_float = False
        if ext.wValidBitsPerSample:
            bits = ext.wValidBitsPerSample
    frame_bytes = wfx.nBlockAlign
    return {
        "rate": int(rate),
        "channels": int(channels),
        "bits": int(bits),
        "is_float": bool(is_float),
        "frame_bytes": int(frame_bytes),
        "tag": int(tag),
    }


def open_process_loopback(pid, include_tree=True, timeout=15.0):
    """Activate a WASAPI capture client for one process (and optionally its tree).

    Returns (audio_client, capture_client, format_dict). The caller must keep
    both COM objects alive and call Start/Stop. Does not start the stream.
    """
    if _COMTYPES_ERR:
        raise RuntimeError(f"comtypes is not available: {_COMTYPES_ERR}")
    if not pid:
        raise RuntimeError("No process id for per-app capture")

    init_hr = _co_init()
    status(f"CoInitializeEx on loopback thread: {hr_str(init_hr)}; "
           f"PROPVARIANT size={sizeof(PROPVARIANT)} (want 24), "
           f"cbSize off={PROPVARIANT.blob_cbSize.offset}, "
           f"pBlob off={PROPVARIANT.blob_pBlobData.offset}, "
           f"ACTIVATION_PARAMS size={sizeof(AUDIOCLIENT_ACTIVATION_PARAMS)}")

    params = AUDIOCLIENT_ACTIVATION_PARAMS()
    params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
    params.ProcessLoopbackParams.TargetProcessId = int(pid)
    params.ProcessLoopbackParams.ProcessLoopbackMode = (
        PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE
        if include_tree
        else PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE
    )

    propvar = PROPVARIANT()
    propvar.vt = VT_BLOB
    propvar.blob_cbSize = sizeof(AUDIOCLIENT_ACTIVATION_PARAMS)
    propvar._align = 0
    propvar.blob_pBlobData = ctypes.addressof(params)

    handler = CompletionHandler()
    handler_iface = handler.QueryInterface(IActivateAudioInterfaceCompletionHandler)
    handler_ptr = ctypes.cast(handler_iface, c_void_p)

    mmdevapi = ctypes.WinDLL("Mmdevapi")
    Activate = mmdevapi.ActivateAudioInterfaceAsync
    Activate.restype = ctypes.c_long  # do not auto-raise on failed HRESULT
    Activate.argtypes = [
        wintypes.LPCWSTR,
        POINTER(GUID),
        POINTER(PROPVARIANT),
        c_void_p,
        POINTER(c_void_p),
    ]
    async_op = c_void_p()
    iid = IID_IAudioClient
    hr = Activate(
        VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
        byref(iid),
        byref(propvar),
        handler_ptr,
        byref(async_op),
    )
    if int(hr) != 0:
        raise RuntimeError(f"ActivateAudioInterfaceAsync failed: {hr_str(hr)}")

    if not handler.event.wait(timeout):
        raise RuntimeError("Timed out waiting for process-loopback activation")
    if handler.error:
        raise RuntimeError(f"Process-loopback activation callback failed: {handler.error}")
    if handler.activate_hr is not None and int(handler.activate_hr) != 0:
        raise RuntimeError(
            f"Process-loopback activation result: {hr_str(handler.activate_hr)} "
            f"(pid {pid}, include_tree={include_tree})"
        )
    client = handler.client
    if client is None:
        raise RuntimeError("Process-loopback activation returned no audio client")

    pwfx = None
    owned = []
    fmt = None
    try:
        pwfx = client.GetMixFormat()
        if pwfx:
            fmt = _parse_mix_format(pwfx)
            fmt["_pwfx"] = pwfx
            status(
                f"Bot loopback mix format: {fmt['rate']} Hz, {fmt['channels']} ch, "
                f"{fmt['bits']} bit, {'float' if fmt['is_float'] else 'pcm'}"
            )
    except Exception as e:
        status(f"GetMixFormat failed ({e}); will Initialize with a standard format")

    def _make_wfx(tag, channels, rate, bits, is_float):
        wfx = WAVEFORMATEX()
        wfx.wFormatTag = tag
        wfx.nChannels = channels
        wfx.nSamplesPerSec = rate
        wfx.wBitsPerSample = bits
        wfx.nBlockAlign = channels * (bits // 8)
        wfx.nAvgBytesPerSec = rate * wfx.nBlockAlign
        wfx.cbSize = 0
        owned.append(wfx)
        return ctypes.pointer(wfx), {
            "rate": rate,
            "channels": channels,
            "bits": bits,
            "is_float": is_float,
            "frame_bytes": int(wfx.nBlockAlign),
            "tag": tag,
            "_owned_wfx": wfx,
        }

    format_tries = []
    if pwfx is not None and fmt is not None:
        format_tries.append((pwfx, fmt, "mix format"))
    format_tries.extend([
        (*_make_wfx(WAVE_FORMAT_IEEE_FLOAT, 2, 48000, 32, True), "48kHz float stereo"),
        (*_make_wfx(WAVE_FORMAT_IEEE_FLOAT, 1, 48000, 32, True), "48kHz float mono"),
        (*_make_wfx(WAVE_FORMAT_PCM, 2, 48000, 16, False), "48kHz PCM16 stereo"),
        (*_make_wfx(WAVE_FORMAT_PCM, 1, 16000, 16, False), "16kHz PCM16 mono"),
        (*_make_wfx(WAVE_FORMAT_IEEE_FLOAT, 2, 44100, 32, True), "44.1kHz float stereo"),
    ])

    hns = 10_000_000  # 1 second
    last_err = None
    initialized = False
    for flags in (
        AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
        0,
        AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,
        AUDCLNT_STREAMFLAGS_LOOPBACK,
    ):
        for ptr, candidate, label in format_tries:
            try:
                client.Initialize(
                    AUDCLNT_SHAREMODE_SHARED,
                    flags,
                    hns,
                    0,
                    ptr,
                    None,
                )
                fmt = candidate
                fmt["init_flags"] = flags
                status(f"Bot loopback Initialize ok, {label}, flags=0x{flags:08X}")
                last_err = None
                initialized = True
                break
            except Exception as e:
                last_err = e
                status(f"Bot loopback Initialize {label} flags=0x{flags:08X} failed: {e}")
        if initialized:
            break
    if not initialized:
        raise RuntimeError(f"IAudioClient.Initialize failed: {last_err}") from last_err
    fmt["_owned"] = owned

    svc = client.GetService(IID_IAudioCaptureClient)
    if not svc:
        raise RuntimeError("GetService(IAudioCaptureClient) returned nothing")
    capture = ctypes.cast(svc, POINTER(IAudioCaptureClient))
    # QueryInterface via wrapping
    try:
        capture = IAudioCaptureClient(svc)
    except Exception:
        # svc may already be a usable pointer object
        try:
            capture = ctypes.cast(c_void_p(svc), POINTER(IAudioCaptureClient))[0]
        except Exception:
            capture = ctypes.cast(svc, POINTER(IAudioCaptureClient))
    return client, capture, fmt, handler, async_op


def frames_to_float_mono(data, fmt):
    import numpy as np
    if not data:
        return np.zeros(0, dtype="float32")
    channels = fmt["channels"]
    if fmt["is_float"]:
        x = np.frombuffer(data, dtype=np.float32).copy()
    elif fmt["bits"] == 16:
        x = np.frombuffer(data, dtype=np.int16).astype("float32") / 32768.0
    elif fmt["bits"] == 32:
        x = np.frombuffer(data, dtype=np.int32).astype("float32") / 2147483648.0
    else:
        raise RuntimeError(f"Unsupported sample format: {fmt}")
    if channels > 1:
        n = (len(x) // channels) * channels
        x = x[:n].reshape(-1, channels).mean(axis=1)
    if fmt["rate"] != TARGET_RATE and len(x):
        n = int(len(x) * TARGET_RATE / fmt["rate"])
        if n <= 0:
            return np.zeros(0, dtype="float32")
        x = np.interp(
            np.linspace(0, len(x), n, endpoint=False),
            np.arange(len(x)),
            x,
        ).astype("float32")
    else:
        x = x.astype("float32", copy=False)
    return x


def float_to_pcm16(x):
    import numpy as np
    return np.clip(x * 32768.0, -32768, 32767).astype(np.int16).tobytes()


# ---------------------------------------------------------------------------
# Growing WAV (raw capture of each stream at 16 kHz mono PCM)
# ---------------------------------------------------------------------------
class GrowingWav:
    def __init__(self, path, rate=TARGET_RATE):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.rate = rate
        self.nframes = 0
        self._lock = threading.Lock()
        self._f = open(self.path, "wb")
        self._write_header()
        self._since_header = 0

    def _write_header(self):
        # Standard 44-byte 16-bit mono PCM header; sizes updated as we go.
        data_bytes = self.nframes * 2
        riff_size = 36 + data_bytes
        self._f.seek(0)
        self._f.write(b"RIFF")
        self._f.write(riff_size.to_bytes(4, "little"))
        self._f.write(b"WAVE")
        self._f.write(b"fmt ")
        self._f.write((16).to_bytes(4, "little"))
        self._f.write((1).to_bytes(2, "little"))  # PCM
        self._f.write((1).to_bytes(2, "little"))  # mono
        self._f.write(int(self.rate).to_bytes(4, "little"))
        self._f.write(int(self.rate * 2).to_bytes(4, "little"))
        self._f.write((2).to_bytes(2, "little"))
        self._f.write((16).to_bytes(2, "little"))
        self._f.write(b"data")
        self._f.write(data_bytes.to_bytes(4, "little"))
        self._f.seek(0, os.SEEK_END)
        self._f.flush()

    def write_float(self, x):
        if x is None or len(x) == 0:
            return
        pcm = float_to_pcm16(x)
        with self._lock:
            self._f.write(pcm)
            self.nframes += len(pcm) // 2
            self._since_header += len(pcm)
            if self._since_header >= self.rate * 2 * 2:  # every ~2 seconds
                self._write_header()
                self._since_header = 0

    def close(self):
        with self._lock:
            try:
                self._write_header()
            finally:
                self._f.close()


# ---------------------------------------------------------------------------
# Energy VAD: collect a turn, then hand it to the transcriber
# ---------------------------------------------------------------------------
class TurnCollector:
    def __init__(self, speaker, on_turn, rate=TARGET_RATE):
        self.speaker = speaker
        self.on_turn = on_turn
        self.rate = rate
        self.block = int(rate * BLOCK_SECONDS)
        self.silence_blocks = max(1, int(SILENCE_SECONDS / BLOCK_SECONDS))
        self.min_samples = int(rate * MIN_SPEECH_SECONDS)
        self.max_samples = int(rate * MAX_SPEECH_SECONDS)
        self._buf = []
        self._pending = []
        self._speech = False
        self._silent = 0
        self._started = None
        self._lock = threading.Lock()
        self.speech_blocks_seen = 0
        self.blocks_seen = 0
        self.peak_rms = 0.0

    def push(self, samples):
        import numpy as np
        if samples is None or len(samples) == 0:
            return
        with self._lock:
            self._buf.append(np.asarray(samples, dtype="float32"))
            self._drain()

    def _drain(self):
        import numpy as np
        if not self._buf:
            return
        data = np.concatenate(self._buf)
        self._buf.clear()
        i = 0
        while i + self.block <= len(data):
            block = data[i:i + self.block]
            i += self.block
            self._accept_block(block)
        if i < len(data):
            self._buf.append(data[i:])

    def _accept_block(self, block):
        import numpy as np
        self.blocks_seen += 1
        rms = float(np.sqrt(np.mean(np.square(block), dtype=np.float64)))
        if rms > self.peak_rms:
            self.peak_rms = rms
        speaking = rms >= VAD_THRESHOLD
        if speaking:
            self.speech_blocks_seen += 1
            if not self._speech:
                self._speech = True
                self._started = now()
                self._pending = [block]
                self._silent = 0
            else:
                self._pending.append(block)
                self._silent = 0
            total = sum(len(p) for p in self._pending)
            if total >= self.max_samples:
                self._emit()
        else:
            if self._speech:
                self._pending.append(block)
                self._silent += 1
                if self._silent >= self.silence_blocks:
                    self._emit()

    def _emit(self):
        import numpy as np
        pending = self._pending
        started = self._started
        self._pending = []
        self._speech = False
        self._silent = 0
        self._started = None
        if not pending:
            return
        audio = np.concatenate(pending)
        if len(audio) < self.min_samples:
            return
        self.on_turn(self.speaker, started or now(), audio)

    def flush(self):
        with self._lock:
            self._drain()
            if self._speech:
                self._emit()


# ---------------------------------------------------------------------------
# Log
# ---------------------------------------------------------------------------
def next_session_paths():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    day = now().strftime("%Y-%m-%d")
    n = 1
    while True:
        log_path = LOG_DIR / f"call-{day}-{n:02d}.txt"
        if not log_path.exists():
            break
        n += 1
    stem = f"call-{day}-{n:02d}"
    return log_path, AUDIO_DIR / f"{stem}-you.wav", AUDIO_DIR / f"{stem}-bot.wav"


class CallLog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._f = open(self.path, "a", encoding="utf-8")

    def write_header(self, lines):
        with self._lock:
            for line in lines:
                self._f.write(line.rstrip() + "\n")
            self._f.write("\n")
            self._f.flush()
            try:
                os.fsync(self._f.fileno())
            except OSError:
                pass

    def append(self, speaker, when, text):
        text = (text or "").strip()
        if not text:
            return
        line = f"{stamp(when)}  {speaker}: {text}"
        with self._lock:
            self._f.write(line + "\n")
            self._f.flush()
            try:
                os.fsync(self._f.fileno())
            except OSError:
                pass
        status(f"LOG  {line}")

    def write_end_marker(self):
        """Write a close line when the call ends, then flush. Safe to call once."""
        with self._lock:
            if getattr(self, "_ended", False) or self._f.closed:
                return
            self._f.write(f"# Ended {stamp()}\n")
            self._f.flush()
            try:
                os.fsync(self._f.fileno())
            except OSError:
                pass
            self._ended = True

    def close(self):
        with self._lock:
            try:
                if not self._f.closed:
                    self._f.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Mic capture (sounddevice, default input, shared mode)
# ---------------------------------------------------------------------------
def _resample_float(samples, src_rate, dst_rate):
    import numpy as np
    if src_rate == dst_rate or len(samples) == 0:
        return np.asarray(samples, dtype="float32")
    n = int(len(samples) * dst_rate / src_rate)
    if n <= 0:
        return np.zeros(0, dtype="float32")
    x = np.asarray(samples, dtype="float32")
    return np.interp(
        np.linspace(0, len(x), n, endpoint=False),
        np.arange(len(x)),
        x,
    ).astype("float32")


def open_mic_stream(callback):
    """Open the default / Brio microphone in shared mode at its native rate."""
    import sounddevice as sd
    import numpy as np

    dev = sd.default.device[0]
    info = sd.query_devices(dev)
    chosen = dev
    host_name = sd.query_hostapis(info["hostapi"])["name"]
    name = f"{info['name']} ({host_name})"
    # Prefer WASAPI Brio when we can open it, for cleaner sharing with Grok Bot.
    try:
        for i, d in enumerate(sd.query_devices()):
            host = sd.query_hostapis(d["hostapi"])["name"]
            if (
                d["max_input_channels"] > 0
                and "brio" in d["name"].lower()
                and "WASAPI" in host
            ):
                chosen = i
                name = f"{d['name']} (WASAPI)"
                info = d
                host_name = host
                break
    except Exception:
        pass

    native = int(info.get("default_samplerate") or 48000)
    extra = None
    if "WASAPI" in host_name:
        try:
            extra = sd.WasapiSettings(exclusive=False, auto_convert=True)
        except Exception:
            extra = None

    def _cb(indata, frames, t, st, _rate=native):
        samples = np.asarray(indata[:, 0] if indata.ndim > 1 else indata, dtype="float32")
        callback(_resample_float(samples, _rate, TARGET_RATE))

    # Try native rate first (WASAPI Brio is 48 kHz and rejects 16 kHz without conversion).
    attempts = [
        dict(samplerate=native, extra_settings=extra, device=chosen, label=name),
        dict(samplerate=native, extra_settings=None, device=chosen, label=name),
        dict(samplerate=native, extra_settings=None, device=dev, label=f"{sd.query_devices(dev)['name']} (default)"),
        dict(samplerate=TARGET_RATE, extra_settings=None, device=dev, label=f"{sd.query_devices(dev)['name']} (default, 16 kHz)"),
    ]
    last = None
    for att in attempts:
        kwargs = dict(
            samplerate=att["samplerate"],
            channels=1,
            dtype="float32",
            device=att["device"],
            blocksize=int(att["samplerate"] * BLOCK_SECONDS),
            callback=lambda indata, frames, t, st, _r=att["samplerate"]: callback(
                _resample_float(
                    np.asarray(indata[:, 0] if indata.ndim > 1 else indata, dtype="float32"),
                    _r,
                    TARGET_RATE,
                )
            ),
        )
        if att["extra_settings"] is not None:
            kwargs["extra_settings"] = att["extra_settings"]
        try:
            stream = sd.InputStream(**kwargs)
            return stream, att["label"], att["device"]
        except Exception as e:
            last = e
            status(f"Mic open {att['label']} at {att['samplerate']} Hz failed: {e}")
    raise last


# ---------------------------------------------------------------------------
# Bot loopback reader thread
# ---------------------------------------------------------------------------
def loopback_reader(capture, fmt, running, on_samples, on_error):
    import numpy as np
    frames_got = 0
    silent_pkts = 0
    try:
        while running.is_set():
            try:
                nxt = capture.GetNextPacketSize()
            except Exception as e:
                # Some wrappers return a COMError with BUFFER_EMPTY
                msg = str(e)
                if "08890001" in msg or "BUFFER_EMPTY" in msg:
                    time.sleep(0.01)
                    continue
                raise
            if not nxt:
                time.sleep(0.01)
                continue
            while nxt and running.is_set():
                data_ptr, nframes, flags, _pos, _qpc = capture.GetBuffer()
                try:
                    nbytes = int(nframes) * int(fmt["frame_bytes"])
                    if int(flags) & AUDCLNT_BUFFERFLAGS_SILENT or not data_ptr or nframes == 0:
                        silent_pkts += 1
                        samples = np.zeros(
                            max(1, int(nframes * TARGET_RATE / fmt["rate"])),
                            dtype="float32",
                        )[: int(nframes * TARGET_RATE / fmt["rate"]) or 0]
                    else:
                        raw = ctypes.string_at(data_ptr, nbytes)
                        samples = frames_to_float_mono(raw, fmt)
                        frames_got += int(nframes)
                    if samples is not None and len(samples):
                        on_samples(samples)
                finally:
                    capture.ReleaseBuffer(nframes)
                try:
                    nxt = capture.GetNextPacketSize()
                except Exception:
                    nxt = 0
    except Exception as e:
        if running.is_set():
            on_error(e)
            status(f"Bot loopback reader stopped: {e!r}")
            status(traceback.format_exc())
    status(f"Bot loopback reader exit (frames={frames_got}, silent_packets={silent_pkts})")


# ---------------------------------------------------------------------------
# Process loopback session on a dedicated MTA thread
# ---------------------------------------------------------------------------
class ProcessLoopbackSession:
    """Open and read process loopback entirely on one MTA COM thread."""

    def __init__(self, pid, include_tree, on_samples, on_error):
        self.pid = pid
        self.include_tree = include_tree
        self.on_samples = on_samples
        self.on_error = on_error
        self._running = threading.Event()
        self._ready = threading.Event()
        self._thread = None
        self.error = None
        self.fmt = None
        self._keep = []

    def start(self, timeout=20):
        self._running.set()
        self._thread = threading.Thread(target=self._run, name="bot-loopback", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            self._running.clear()
            raise RuntimeError("Timed out opening process loopback on its thread")
        if self.error:
            raise RuntimeError(str(self.error)) from self.error
        return self.fmt

    def _run(self):
        client = capture = None
        try:
            client, capture, fmt, handler, async_op = open_process_loopback(
                self.pid, include_tree=self.include_tree
            )
            self._keep.extend([handler, async_op, client, capture])
            self.fmt = fmt
            client.Start()
            self._ready.set()
            loopback_reader(capture, fmt, self._running, self.on_samples, self.on_error)
        except Exception as e:
            self.error = e
            status(f"ProcessLoopbackSession error: {e!r}")
            status(traceback.format_exc())
            self._ready.set()
        finally:
            try:
                if client:
                    client.Stop()
            except Exception:
                pass
            try:
                _co_uninit()
            except Exception:
                pass

    def stop(self):
        self._running.clear()
        if self._thread:
            self._thread.join(timeout=5)


# ---------------------------------------------------------------------------
# Transcriber
# ---------------------------------------------------------------------------
class Transcriber:
    def __init__(self, log: CallLog):
        self.log = log
        self._q = queue.Queue(maxsize=32)
        self._thread = None
        self._model = None

    def start(self):
        status(f"Loading English speech model from {WHISPER_SNAPSHOT}")
        from faster_whisper import WhisperModel
        if not WHISPER_SNAPSHOT.exists():
            raise RuntimeError(f"Speech model is not on this PC at {WHISPER_SNAPSHOT}")
        self._model = WhisperModel(
            str(WHISPER_SNAPSHOT),
            device="cpu",
            compute_type="int8",
            local_files_only=True,
        )
        status("Speech model loaded (base.en, local, no download)")
        self._thread = threading.Thread(target=self._run, name="transcribe", daemon=True)
        self._thread.start()

    def submit(self, speaker, started, audio):
        try:
            self._q.put_nowait((speaker, started, audio))
        except queue.Full:
            status(f"Transcription queue full; dropping a {speaker} turn")

    def _run(self):
        import numpy as np
        while True:
            item = self._q.get()
            if item is None:
                return
            speaker, started, audio = item
            try:
                audio = np.asarray(audio, dtype="float32")
                segments, _info = self._model.transcribe(
                    audio,
                    language="en",
                    vad_filter=False,
                    condition_on_previous_text=False,
                    without_timestamps=True,
                )
                text = " ".join(s.text.strip() for s in segments).strip()
                if text:
                    self.log.append(speaker, started, text)
                else:
                    status(f"Empty transcript for {speaker} ({len(audio)/TARGET_RATE:.2f}s)")
            except Exception as e:
                status(f"Transcription failed for {speaker}: {e!r}")
                status(traceback.format_exc())
            finally:
                # Discard the raw audio immediately after transcription.
                audio = None
                item = None

    def stop(self):
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        if self._thread:
            self._thread.join(timeout=30)


# ---------------------------------------------------------------------------
# PID file / single instance
# ---------------------------------------------------------------------------
def already_running():
    if not PID_PATH.exists():
        return None
    try:
        pid = int(PID_PATH.read_text(encoding="utf-8").strip())
    except Exception:
        return None
    if pid == os.getpid():
        return None
    # Still alive?
    STILL_ACTIVE = 259
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(handle, byref(code)) and code.value == STILL_ACTIVE:
            return pid
    finally:
        kernel32.CloseHandle(handle)
    return None


def write_pid():
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")


def clear_pid():
    try:
        if PID_PATH.exists():
            text = PID_PATH.read_text(encoding="utf-8").strip()
            if text == str(os.getpid()):
                PID_PATH.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Probe and main run
# ---------------------------------------------------------------------------
def probe():
    status("Probe starting (about 4 seconds, no speech model)")
    mic_frames = {"n": 0, "peak": 0.0}
    bot_frames = {"n": 0, "peak": 0.0}
    errors = []

    def mic_cb(samples):
        import numpy as np
        mic_frames["n"] += len(samples)
        rms = float(np.sqrt(np.mean(np.square(samples), dtype=np.float64))) if len(samples) else 0
        if rms > mic_frames["peak"]:
            mic_frames["peak"] = rms

    stream = name = None
    try:
        stream, name, idx = open_mic_stream(mic_cb)
        stream.start()
        status(f"Mic opened: {name} (device {idx})")
    except Exception as e:
        errors.append(f"mic: {e}")
        status(f"Mic failed: {e!r}")
        status(traceback.format_exc())

    client = capture = None
    keep = []
    pid = find_grok_bot_main_pid()
    status(f"Grok Bot main process: {pid}")
    if pid:
        audio_pid = find_grok_audio_pid(pid)
        status(f"Grok Bot audio process: {audio_pid}")
        opened = False

        def on_samples(samples, _bf=bot_frames):
            import numpy as np
            _bf["n"] += len(samples)
            if len(samples):
                rms = float(np.sqrt(np.mean(np.square(samples), dtype=np.float64)))
                if rms > _bf["peak"]:
                    _bf["peak"] = rms

        def on_err(e, _errors=errors):
            _errors.append(f"loopback reader: {e}")

        for try_pid, tree, label in (
            (pid, True, f"main pid {pid} (process tree)"),
            (audio_pid, False, f"audio pid {audio_pid} (that process only)"),
            (audio_pid, True, f"audio pid {audio_pid} (process tree)"),
        ):
            if not try_pid:
                continue
            sess = None
            try:
                sess = ProcessLoopbackSession(try_pid, tree, on_samples, on_err)
                sess.start()
                status(f"Loopback opened via {label}")
                opened = True
                time.sleep(4.0)
                sess.stop()
                break
            except Exception as e:
                status(f"Loopback via {label} failed: {e}")
                status(traceback.format_exc())
                errors.append(f"loopback {label}: {e}")
                if sess:
                    try:
                        sess.stop()
                    except Exception:
                        pass
        if not opened:
            errors.append("loopback: all attempts failed")
    else:
        errors.append("Grok Bot is not running")
        time.sleep(4.0 if stream else 0)

    if stream:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass

    status(
        f"Probe result: mic samples={mic_frames['n']} peak_rms={mic_frames['peak']:.4f}; "
        f"bot samples={bot_frames['n']} peak_rms={bot_frames['peak']:.4f}"
    )
    if errors:
        status("Probe errors: " + " | ".join(errors))
        return 1
    if mic_frames["n"] == 0:
        status("Probe: microphone produced no samples")
        return 1
    if bot_frames["n"] == 0:
        status("Probe: process loopback produced no samples (the call may have been silent)")
        # Still a successful open if we got a client; zero samples can be silence.
        return 0
    return 0


def should_stop(running):
    if not running.is_set():
        return True
    if STOP_PATH.exists():
        return True
    return False


def run(target_exe=None, append_log=None):
    existing = already_running()
    if existing:
        status(f"Already running as PID {existing}; not starting a second copy")
        print(f"Already running as PID {existing}")
        return 0
    if STOP_PATH.exists():
        try:
            STOP_PATH.unlink()
        except OSError:
            pass

    write_pid()
    # Inject the size-capped presence window (most recent spoken text,
    # about 100 KB, no clock) before this session's own audio or log
    # lines. Failure here must not block capture.
    try:
        import call_context
        hw_path, _hw_text = call_context.write_hot_window()
        status(f"Hot window written to {hw_path}")
    except Exception as e:
        status(f"Hot window failed (capture continues): {e}")

    if append_log:
        log_path = Path(append_log)
        if not log_path.is_absolute():
            log_path = LOG_DIR / log_path
    else:
        log_path, _unused_you, _unused_bot = next_session_paths()
    call_log = CallLog(log_path)
    running = threading.Event()
    running.set()
    keep = []
    stream = None
    client = None
    transcriber = None
    fmt = None
    loop_thread = None
    loop_running = threading.Event()

    def request_stop(*_a):
        running.clear()

    import signal
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    try:
        app = call_detect.primary_call_app(preferred_exe=target_exe)
        exe = (app and app.get("exe")) or target_exe or "Grok Bot.exe"
        friendly = call_detect.friendly_name(exe) if exe else "App"
        remote_label = call_detect.speaker_label(exe) if exe else "Them"
        pid = call_detect.find_main_pid(exe) if exe else None
        if pid is None and friendly == "Grok Bot":
            pid = find_grok_bot_main_pid()
        audio_pid = find_grok_audio_pid(pid) if pid else None
        mic_name = "(not opened)"
        loop_label = "(not opened)"
        status(f"Call app: {friendly}" + (f" (pid {pid})" if pid else " (process not found yet)"))

        # Speech model first so we are ready as soon as audio arrives.
        transcriber = Transcriber(call_log)
        transcriber.start()

        def on_turn(speaker, started, audio):
            transcriber.submit(speaker, started, audio)

        you_vad = TurnCollector("You", on_turn)
        bot_vad = TurnCollector(remote_label, on_turn)

        def on_mic(samples):
            you_vad.push(samples)

        def on_bot(samples):
            bot_vad.push(samples)

        stream, mic_name, idx = open_mic_stream(on_mic)
        stream.start()
        status(f"Mic capturing: {mic_name} (device {idx})")

        last_err = None
        bot_session = None

        def on_loop_err(e):
            status(f"{remote_label} loopback error: {e}")

        attempts = []
        if pid:
            attempts.append((pid, True, f"{friendly} main process {pid}, including its process tree"))
        if audio_pid:
            attempts.append((audio_pid, False, f"{friendly} audio process {audio_pid} only"))
            attempts.append((audio_pid, True, f"{friendly} audio process {audio_pid}, including its process tree"))

        for try_pid, tree, label in attempts:
            if not try_pid:
                continue
            try:
                bot_session = ProcessLoopbackSession(try_pid, tree, on_bot, on_loop_err)
                bot_session.start()
                loop_label = label
                status(f"{remote_label} audio capturing via {label}")
                last_err = None
                break
            except Exception as e:
                last_err = e
                status(f"Could not open loopback via {label}: {e}")
                try:
                    if bot_session:
                        bot_session.stop()
                except Exception:
                    pass
                bot_session = None
        if bot_session is None:
            # Still capture the microphone so this side of any call is kept.
            if not pid:
                loop_label = f"(microphone only; {friendly} process not found)"
            else:
                loop_label = f"(microphone only; loopback failed: {last_err})"
            status(f"Could not open process loopback for {friendly}; continuing with the microphone only")
        else:
            keep.append(bot_session)

        if append_log:
            call_log.write_header([
                f"# {stamp()}: capture continued on this log.",
                f"# Raw audio is no longer saved. Each stream is transcribed, then discarded.",
                f"# Only this text log is kept. IrisCall and Grok Bot were not changed.",
            ])
        else:
            call_log.write_header([
                f"# Call capture log ({friendly})",
                f"# Started {stamp()}",
                f"# You: {mic_name} (Windows default / Brio microphone)",
                f"# {remote_label}: Windows per-app capture, {loop_label}",
                f"# Not a full headphone mix. IrisCall and Grok Bot were not changed.",
                f"# Audio is transcribed and then discarded. Only this text log is kept.",
                f"# Speech model: IrisCall faster-whisper base.en (already on this PC)",
                f"# Stop: create {STOP_PATH}",
            ])
        status(f"Running. Conversation log: {log_path}")
        status("Raw audio is discarded after transcription; only the text log is kept")

        last_beat = time.time()
        while running.is_set() and not STOP_PATH.exists():
            time.sleep(0.2)
            if time.time() - last_beat >= 30:
                last_beat = time.time()
                status(
                    f"Heartbeat: you blocks={you_vad.blocks_seen} "
                    f"speech={you_vad.speech_blocks_seen} peak_rms={you_vad.peak_rms:.4f}; "
                    f"bot blocks={bot_vad.blocks_seen} "
                    f"speech={bot_vad.speech_blocks_seen} peak_rms={bot_vad.peak_rms:.4f}; "
                    f"{friendly} pid={call_detect.find_main_pid(exe) if exe else None}"
                )
            # If Grok Bot exits, keep the mic side and note it once.
        status("Stop requested")
    except Exception as e:
        status(f"Capture failed: {e}")
        status(traceback.format_exc())
        try:
            call_log.append("System", now(), f"[capture error: {e}]")
        except Exception:
            pass
        return 1
    finally:
        running.clear()
        loop_running.clear()
        try:
            if stream:
                stream.stop()
                stream.close()
        except Exception:
            pass
        try:
            for obj in keep:
                if isinstance(obj, ProcessLoopbackSession):
                    obj.stop()
            if client:
                client.Stop()
        except Exception:
            pass
        if loop_thread:
            loop_thread.join(timeout=3)
        try:
            you_vad.flush()
            bot_vad.flush()
        except Exception:
            pass
        if transcriber:
            # Give in-flight transcription a moment
            time.sleep(0.5)
            transcriber.stop()
        try:
            call_log.write_end_marker()
        except Exception:
            pass
        try:
            call_log.close()
        except Exception:
            pass
        clear_pid()
        if STOP_PATH.exists():
            try:
                STOP_PATH.unlink()
            except OSError:
                pass
        status("Capture stopped")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="Capture a voice call and write a live speech log.")
    p.add_argument("--probe", action="store_true", help="Short device check, then exit")
    p.add_argument(
        "--target",
        default=None,
        help="Executable name of the app on the call (for example 'Grok Bot.exe' or 'Zoom.exe'). If omitted, the app currently using the microphone is used.",
    )
    p.add_argument(
        "--append",
        default=None,
        help="Continue an existing conversation log instead of starting a new numbered file.",
    )
    args = p.parse_args(argv)
    APP_DIR.mkdir(parents=True, exist_ok=True)
    if args.probe:
        return probe()
    return run(target_exe=args.target, append_log=args.append)


if __name__ == "__main__":
    sys.exit(main())
