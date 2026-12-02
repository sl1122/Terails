from __future__ import annotations

import argparse
import json
import sys

import uvicorn

from .core.capabilities import probe_capabilities


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gis-advisor", description="GIS Advisor v2 CLI")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("doctor", help="探测本机 GIS 工具链能力矩阵")

    web_p = sub.add_parser("web", help="启动 A+B 融合学术工作台服务")
    web_p.add_argument("--host", default="127.0.0.1")
    web_p.add_argument("--port", type=int, default=8766)

    args = parser.parse_args(argv)
    if args.cmd == "doctor":
        print(json.dumps(probe_capabilities().to_dict(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "web":
        uvicorn.run("gis_advisor.server:app", host=args.host, port=args.port, reload=False)
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
