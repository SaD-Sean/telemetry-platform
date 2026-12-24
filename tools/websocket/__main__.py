"""Local playground. Start an isolated workbench and a loopback detector."""
import asyncio
import json
import os
from pathlib import Path
import signal
import sys
from urllib.request import build_opener, ProxyHandler, Request

from websockets.asyncio.server import serve

from .peer import demo_peer

BASE = "http://127.0.0.1:18763"
WS = "ws://127.0.0.1:18765/v1/stream"


def setup():
    opener = build_opener(ProxyHandler({}))

    def api(path, payload=None):
        body = None if payload is None else json.dumps(payload).encode()
        with opener.open(Request(BASE + path, body, {"Content-Type": "application/json"}), timeout=5) as res:
            return json.load(res)

    device = next(d for d in api("/api/detection-systems")["devices"] if d["key"] == "demo")
    item = next((s for s in device["algorithms"] if s["algorithm"] == "monitor-demo" and s["version"] == "1.0"), None)
    if not item:
        item = api("/api/detector-devices/demo/algorithms", dict(algorithm="monitor-demo", name="Monitor 演示", version="1.0"))
    detector = dict(adapter="system", algorithm="monitor-demo", system_id=item["id"])
    name = "Monitor 多通道演示"
    project = next((p for p in api("/api/projects")["projects"] if p["name"] == name
                    and p["detector"].get("system_id") == item["id"]), None)
    if not project:
        project = api("/api/projects", dict(name=name, detector=detector))
    if not project["detector"].get("config_id"):
        content = Path(__file__).with_name("monitor-demo.json").read_text(encoding="utf-8")
        api("/api/projects/" + project["id"] + "/configs",
            dict(system_id=item["id"], version="V1", source="initial", format="json", content=content))
    return project["id"]


async def main():
    env = dict(os.environ, NO_PROXY="localhost,127.0.0.1", no_proxy="localhost,127.0.0.1",
               DETECTOR_AGENT_ENDPOINTS=json.dumps({"demo": {"url": WS}}))
    async with serve(demo_peer, "127.0.0.1", 18765, compression=None):
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-u", "run_system.py", "--port", "18763", "--esa-port", "18764",
            "--run-dir", "runs/ws-demo", cwd=Path(__file__).resolve().parents[2], env=env,
            stdout=asyncio.subprocess.PIPE, start_new_session=True)
        try:
            async with asyncio.timeout(40):
                while line := await proc.stdout.readline():
                    if line.startswith(b"Telemetry monitor:"):
                        project = await asyncio.to_thread(setup)
                        print(f"演示实验 {BASE}/projects/{project}/", flush=True)
                        break
                else:
                    raise RuntimeError("平台启动失败，请检查本机端口是否占用")
            while line := await proc.stdout.readline():
                print(line.decode().rstrip())
            return await proc.wait()
        finally:
            if proc.returncode is None:
                os.killpg(proc.pid, signal.SIGINT)
                await proc.wait()


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        pass
