"""Run the platform with `uv run -m backend`."""

from argparse import ArgumentParser
from pathlib import Path

import uvicorn


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1", help="监测和检测报告接口监听地址")
    parser.add_argument("--esa-url", help="启用自动评分，例如 http://127.0.0.1:5000")
    parser.add_argument("--esa-view-url", help="主页面的 ESA 详情链接基址，默认与 --esa-url 相同")
    parser.add_argument("--run-dir", type=Path, default=Path(__file__).resolve().parents[1] / "runs")
    parser.add_argument("--report-seconds", type=int, default=60, help="内置验证检测器的报告周期（秒）")
    parser.add_argument("--external-detector", action="store_true", help="等待外部检测器通过 HTTP 提交报告")
    parser.add_argument("--agent-url", help="ws(s)://host:port/v1/stream")
    args = parser.parse_args()
    if not 1 <= args.report_seconds <= 120:
        parser.error("--report-seconds 必须在 1–120 范围内")
    if args.external_detector and not args.esa_url:
        parser.error("--external-detector 需要配置 --esa-url")
    if args.agent_url and not args.esa_url:
        parser.error("--agent-url 需要配置 --esa-url")
    from backend.app import create_app
    from backend.evaluation.worker import Experiments
    from backend.detectors.registry import make_target
    from backend.api.projects import create_workspace_app

    try:
        agent = make_target(args.agent_url) if args.agent_url else None
    except ValueError as exc:
        parser.error(str(exc))

    experiment_store = (Experiments(args.run_dir, args.esa_url, report_seconds=args.report_seconds,
                                    local_detector=not args.external_detector, esa_view_url=args.esa_view_url)
                        if args.esa_url else None)
    if experiment_store:
        app = create_workspace_app(experiment_store, agent=agent)
    else:
        app = create_app(recordings=args.run_dir / "recordings")
    uvicorn.run(app, host=args.host, port=args.port, timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
