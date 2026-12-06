"""Entry point for OwnedAppCaptureSource.windows.

  pythonw.exe -B iris_capture_app.py run          the logon-task daemon (idle until a call opens)
  python.exe  -B iris_capture_app.py call-open    'start on call open' hook: writes CALL_OPEN (no audio)
  python.exe  -B iris_capture_app.py call-end     removes CALL_OPEN
  python.exe  -B iris_capture_app.py status       prints status.json
  python.exe  -B iris_capture_app.py selftest     synthetic tone through resampler/framer (no devices, no network)
  python.exe  -B iris_capture_app.py devices      lists mic and loopback devices (opens nothing)
"""
import asyncio
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd == "run":
        from iris_capture.app import CaptureApp
        asyncio.run(CaptureApp(HERE).run())
    elif cmd == "call-open":
        (HERE / "CALL_OPEN").write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
        print("CALL_OPEN set")
    elif cmd == "call-end":
        (HERE / "CALL_OPEN").unlink(missing_ok=True)
        print("CALL_OPEN cleared")
    elif cmd == "status":
        print((HERE / "status.json").read_text(encoding="utf-8") if (HERE / "status.json").exists() else "{}")
    elif cmd == "devices":
        import soundcard as sc
        print("default mic:", sc.default_microphone().name)
        print("default speaker (loopback source):", sc.default_speaker().name)
        for m in sc.all_microphones(include_loopback=True):
            print(" -", m.name, "(loopback)" if getattr(m, "isloopback", False) else "")
    elif cmd == "selftest":
        import numpy as np
        from iris_capture.framer import Framer, Resampler, to_mono
        r, f = Resampler(48000), Framer()
        out = []
        t = np.arange(48000) / 48000.0
        x = np.stack([0.3 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
        for i in range(0, 48000, 960):
            out += f.push(r.process(to_mono(x[i:i + 960])), time.time())
        ok = len(out) >= 48 and all(len(p) == 640 for _, p in out)
        print(json.dumps({"selftest": "ok" if ok else "FAIL", "frames": len(out)}))
        return 0 if ok else 1
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
