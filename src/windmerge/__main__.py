from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from .acceptance import (
    double_deduction_control,
    run_full_acceptance,
    zero_fill_control,
)
from .app import WindDispatchApplication
from .http_api import serve


def output(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="python -m windmerge")
    commands = root.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="run staged multi-site dispatch")
    demo.add_argument("--db", default="", help="SQLite path; defaults to a temporary file")
    bench = commands.add_parser("bench", help="measure linear batch reduction")
    bench.add_argument("--items", type=int, default=2000)
    fuzz = commands.add_parser("fuzz", help="replay shuffled and chunked shards")
    fuzz.add_argument("--iterations", type=int, default=40)
    accept = commands.add_parser(
        "accept", help="run the full A/B/C acceptance record and negative controls"
    )
    accept.add_argument(
        "--db", default="", help="SQLite path for the restart read-back stage"
    )
    serve_command = commands.add_parser("serve", help="start HTTP service")
    serve_command.add_argument("--db", default="var/windmerge.sqlite3")
    serve_command.add_argument("--host", default="127.0.0.1")
    serve_command.add_argument(
        "--port", type=int, default=int(os.environ.get("WINDMERGE_PORT", "24420"))
    )
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "bench":
        with WindDispatchApplication(":memory:") as app:
            output(app.probe().bench(args.items))
        return 0
    if args.command == "fuzz":
        with WindDispatchApplication(":memory:") as app:
            result = app.probe().fuzz(args.iterations)
            output(result.as_dict())
        return 0 if result.passed else 1
    if args.command == "accept":
        with tempfile.TemporaryDirectory(prefix="windmerge-accept-") as directory:
            database = args.db or str(Path(directory) / "accept.sqlite3")
            record = run_full_acceptance(database)
            record["negative_controls"] = {
                "double_deduction": double_deduction_control(),
                "zero_fill": zero_fill_control(),
            }
            output(record)
        return 0 if record["passed"] else 1
    if args.command == "serve":
        with WindDispatchApplication(args.db) as app:
            app.bootstrap("v1")
            serve(app, args.host, args.port)
        return 0
    with tempfile.TemporaryDirectory(prefix="windmerge-") as directory:
        database = args.db or str(Path(directory) / "dispatch.sqlite3")
        with WindDispatchApplication(database) as app:
            output(app.demo())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
