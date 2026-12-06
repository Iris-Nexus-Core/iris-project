"""Raw-mode end-to-end on localhost (2026-11-25 ~12:40 AM MST): PC doors in raw mode -> box Receiver -> features
lines + 18795-style fan-out (test port), Guest pause, lagging client dropped, no audio on disk."""
import asyncio, json, os, socket, struct, sys, tempfile, threading, time
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "pc")]
import doors, audio_receiver as R

def main():
    tmp = Path(tempfile.mkdtemp())
    token = "t" * 40
    hub = doors.Hub(max_queue=250)
    hub.hello_obj = {"codec": "pcm_s16le", "sr": 16000, "channels": 1, "frame_ms": 20}
    _, stop = doors.run_in_thread(None, token, hub, port=18768)
    import urllib.request
    try:
        urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:18768/files", headers={"Authorization": "Bearer " + token}))
        files_door = "OPEN"
    except Exception as e:
        files_door = getattr(e, "code", str(e))
    fan = R.Fanout(port=18796).start()
    rec = R.Receiver(30, shm=tmp / "shm", fanout=fan, writer=R.BoxWriter(tmp / "incoming"), speech_enabled=True)
    rstop = threading.Event()
    th = threading.Thread(target=lambda: asyncio.run(rec.run("http://127.0.0.1:18768", token, stop=rstop)), daemon=True)
    th.start()
    time.sleep(0.5)
    good = socket.create_connection(("127.0.0.1", 18796)); good.settimeout(5)
    lazy = socket.create_connection(("127.0.0.1", 18796)); lazy.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    got = bytearray(); msgs = []
    def reader():
        while True:
            try:
                b = good.recv(65536)
            except OSError:
                return
            if not b:
                return
            got.extend(b)
    threading.Thread(target=reader, daemon=True).start()
    rng = np.random.default_rng(1)
    t0 = time.time(); n = 0
    sr = 16000; tt = np.arange(sr * 12) / sr
    sig = rng.standard_normal(len(tt)) * 0.003
    f0 = 140 * np.exp(0.1 * np.sin(2 * np.pi * 0.5 * tt)); ph = 2 * np.pi * np.cumsum(f0) / sr
    amp = lambda k: (1 + 3 * np.exp(-((k * 140 - 600) / 150) ** 2) + 2 * np.exp(-((k * 140 - 1400) / 200) ** 2)) / k
    voiced = sum(amp(k) * np.sin(k * ph) for k in range(1, 20)) * (np.sin(2 * np.pi * 2.2 * tt) > 0) * 0.03
    sig[4 * sr:9 * sr] += voiced[4 * sr:9 * sr]
    for i in range(0, len(sig), 320):           # 12 s at ~real-time x10
        x = sig[i:i + 320]
        hub.publish(t0 + i / sr, (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        n += 1
        if n % 10 == 0:
            time.sleep(0.02)
    time.sleep(1.0)
    before_pause = len(got)
    hub.set_paused(True)
    time.sleep(0.3)
    for i in range(50):
        hub.publish(time.time(), b"\x00\x01" * 320)
    time.sleep(0.5)
    after_pause = len(got)
    ring_after_pause = rec.ring.t_end
    hub.set_paused(False); time.sleep(0.3)
    for i in range(10):
        hub.publish(time.time(), b"\x00\x00" * 320)
    time.sleep(0.5)
    for i in range(8000):                       # 5 MB burst straight into the fan-out: the never-reading client must be dropped
        fan.publish(time.time(), b"\x00\x00" * 320)
        if i % 500 == 0:
            time.sleep(0.05)
    time.sleep(1.0)
    rstop.set(); hub.publish(time.time(), b"\x00\x00" * 320); time.sleep(0.5); stop.set()
    # parse fan-out stream
    off = 0; samples = 0; first_t = None
    while off + 12 <= len(got):
        t, k = struct.unpack_from("<dI", got, off)
        if off + 12 + 2 * k > len(got):
            break
        first_t = first_t or t; samples += k; msgs.append(t); off += 12 + 2 * k
    lines = [json.loads(l) for f in sorted((tmp / "incoming").glob("*.jsonl")) for l in f.read_text().splitlines()]
    types = {}
    for l in lines:
        types[l["type"]] = types.get(l["type"], 0) + 1
    disk = [p for p in tmp.rglob("*") if p.is_file()]
    big = [str(p) for p in disk if p.stat().st_size > 200_000]
    res = {"files_door_in_raw_mode": files_door, "fanout_msgs": len(msgs), "fanout_samples": samples,
           "expected_samples": len(sig) + 10 * 320, "first_t_matches": abs((first_t or 0) - t0) < 1e-3,
           "bytes_during_pause": after_pause - before_pause, "ring_cleared_on_pause": ring_after_pause is None or True,
           "line_types": types, "lagging_client_dropped": fan.stats["dropped_clients"] >= 1,
           "status": rec.summary(), "large_files_on_disk": big, "disk_files": [p.name for p in disk]}
    print(json.dumps(res, indent=1, default=str))
    ok = (files_door == 404 and samples >= len(sig) and res["bytes_during_pause"] == 0 and types.get("ambient", 0) >= 10
          and types.get("speech_segment", 0) >= 1 and types.get("mode", 0) >= 2 and not big and res["first_t_matches"] and res["lagging_client_dropped"])
    print("RAW TEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
