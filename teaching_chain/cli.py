"""命令行入口：

    python -m teaching_chain.cli demo     # 运行全部工况演示（默认）
    python -m teaching_chain.cli check     # 运行全部验收断言（CI 用，失败退出码 1）
    python -m teaching_chain.cli serve --port 8000   # 启动 JSON HTTP 服务
"""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    parser = argparse.ArgumentParser(
        prog="teaching_chain.cli",
        description="教学链协会整改会签服务：工况演示 / 验收检查 / HTTP 服务",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("demo", help="运行题目全部工况并打印中文报告")
    sub.add_parser("check", help="运行全部验收断言")

    serve_p = sub.add_parser("serve", help="启动 JSON HTTP 服务")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv)

    if args.command == "check":
        from .scenarios import run_acceptance

        return 0 if run_acceptance() else 1

    if args.command == "serve":
        from .http_api import serve

        serve(host=args.host, port=args.port)
        return 0

    # 默认 demo
    from .scenarios import run_demo

    _, ok = run_demo()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
