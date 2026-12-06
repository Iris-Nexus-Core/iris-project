"""Local stand-in for the PC's /play endpoint (smoke test only): serves the REAL pc_host.PullEndpoint handler on
127.0.0.1:8795 so the box's return line is exercised end to end; audio bytes are counted (no sound device on the box)."""
import asyncio, os, sys
from pathlib import Path
ROOT = Path("/workspace/iris")
sys.path.insert(0, str(ROOT / "jobs/audio-cortex"))
os.environ.setdefault("IRIS_FEATURES_TOKEN", str(ROOT / "jobs/audio-enrich/secrets/features_token.txt"))
os.environ.setdefault("IRIS_CORTEX_HOST_DIR", "/tmp/iris-standin-host")
import pc_host as H
from websockets.asyncio.server import serve


async def main():
    ep = H.PullEndpoint(lambda: None, H.PullGate(), secret_path="/tmp/iris-standin-host/none", log=lambda m: print("host:", m, flush=True))
    async def route(ws):                       # same routing as browser_ingest._handler
        path = ws.request.path.split("?", 1)[0]
        if path in ("/pull", "/play"):
            return await ep.handler(ws, play=path == "/play")
        await ws.close(4404, "no route")
    async with serve(route, "127.0.0.1", 8795):
        await asyncio.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 60)

asyncio.run(main())
