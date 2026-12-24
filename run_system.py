"""Start the monitor and bundled ESA evaluator in the repository environment."""

from argparse import ArgumentParser
from contextlib import contextmanager, ExitStack
import secrets
import socket
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent


def project_python(directory):
    return directory / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def wait_for_http(url, process, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise OSError(f"服务启动失败，退出码 {process.returncode}")
        try:
            with urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(.2)
    raise TimeoutError(f"服务启动超时：{url}")


def stop_process(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@contextmanager
def simulation_service(url=None, basilisk=False):
    if url:
        if basilisk:
            raise ValueError("外部仿真服务请在服务端开启 Basilisk")
        yield url.rstrip("/")
        return
    directory = Path(os.environ.get("SIMULATION_DIR", ROOT.parent / "simulation-agent")).resolve()
    python = project_python(directory)
    if not python.is_file():
        raise OSError("请先在仿真仓库运行 uv sync --frozen 或设置 SIMULATION_URL")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    cmd = [str(python), "-m", "simulation_agent", "--port", str(port)]
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "LANG", "TMPDIR", "SYSTEMROOT"}}
    proc = subprocess.Popen(cmd + (["--basilisk"] if basilisk else []), cwd=directory, env=env)
    try:
        wait_for_http(url + "/health", proc)
        yield url
    finally:
        stop_process(proc)


@contextmanager
def feedback_service(monitor_url, key):
    external = os.getenv("FEEDBACK_URL")
    if external:
        yield external
        return
    directory = Path(os.environ.get("FEEDBACK_DIR", ROOT.parent / "feedback-agent")).resolve()
    if not (directory / "feedback_agent/service.py").is_file():
        yield ""
        return
    python = project_python(directory)
    if not python.is_file():
        python = Path(sys.executable)  # standard library only
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "LANG", "TMPDIR", "SYSTEMROOT"}}
    env["FEEDBACK_HISTORY_KEY"] = key
    cmd = [str(python), "-B", "-m", "feedback_agent", "service", "--port", str(port),
           "--platform", monitor_url]
    proc = subprocess.Popen(cmd, cwd=directory, env=env)
    try:
        wait_for_http(url + "/health", proc)
        yield url
    finally:
        stop_process(proc)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--esa-port", type=int, default=5000)
    parser.add_argument("--esa-view-url", help="浏览器访问 ESA 的地址；默认本机 ESA 地址")
    parser.add_argument("--monitor-view-url", help="ESA 返回主工作台的地址；默认本机监测地址")
    parser.add_argument("--run-dir", type=Path, default=ROOT / "runs")
    parser.add_argument("--report-seconds", type=int, default=60)
    parser.add_argument("--simulation-url", default=os.getenv("SIMULATION_URL"))
    parser.add_argument("--basilisk", action="store_true", help="用官方 Basilisk 为六类内置模型提供工况")
    parser.add_argument("--external-detector", action="store_true")
    parser.add_argument("--agent-url", help="在工作台启用 Detector Agent 联调，支持 ws(s)://host:port/v1/stream")
    args = parser.parse_args()
    if any(not 1 <= port <= 65535 for port in (args.port, args.esa_port)) or args.port == args.esa_port:
        parser.error("端口需在 1–65535，两个网页的端口不能相同")
    if args.simulation_url and args.basilisk:
        parser.error("外部仿真服务请在服务端开启 Basilisk")
    if not 1 <= args.report_seconds <= 120:
        parser.error("--report-seconds 必须在 1–120 范围内")
    esa_dir = ROOT / "evaluator"
    esa_url = f"http://127.0.0.1:{args.esa_port}"
    monitor_url = f"http://127.0.0.1:{args.port}"
    run_dir = args.run_dir.resolve()
    env = dict(os.environ, PORT=str(args.esa_port), TELEMETRY_RESULTS_DIR=str(run_dir / "results"),
               TELEMETRY_MONITOR_URL=args.monitor_view_url or (monitor_url + "/"))
    options = ["--host", args.host, "--port", str(args.port), "--esa-url", esa_url,
               "--esa-view-url", args.esa_view_url or esa_url, "--run-dir", str(run_dir),
               "--report-seconds", str(args.report_seconds)]
    if args.external_detector:
        options.append("--external-detector")
    if args.agent_url:
        options += ["--agent-url", args.agent_url]

    esa = monitor = None
    stack = ExitStack()
    try:
        url = stack.enter_context(simulation_service(args.simulation_url, args.basilisk))
        esa = subprocess.Popen([sys.executable, "-B", "app.py"], cwd=esa_dir, env=env)
        wait_for_http(esa_url + "/health", esa)
        key = os.getenv("FEEDBACK_HISTORY_KEY")
        if not key:
            key_file = Path.home() / ".config" / "telemetry-platform" / "history.key"
            key_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                with os.fdopen(os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                    f.write(secrets.token_hex(32))
            except FileExistsError:
                pass
            key = key_file.read_text().strip()
            if not key:
                raise RuntimeError("反馈归档密钥为空")
        feedback = stack.enter_context(feedback_service(monitor_url, key))
        monitor = subprocess.Popen([sys.executable, "-B", "-m", "backend", *options], cwd=ROOT,
                                   env=dict(os.environ, SIMULATION_URL=url, FEEDBACK_URL=feedback, FEEDBACK_HISTORY_KEY=key))
        wait_for_http(monitor_url + "/api/projects", monitor)
        print(f"Telemetry monitor: {monitor_url}/", flush=True)
        while monitor.poll() is None and esa.poll() is None:
            time.sleep(.3)
        return monitor.returncode or esa.returncode or 0
    except KeyboardInterrupt:
        for process in (monitor, esa):
            if process:
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    pass
        return 0
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        stop_process(monitor)
        stop_process(esa)
        stack.close()


if __name__ == "__main__":
    raise SystemExit(main())
