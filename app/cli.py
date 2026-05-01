"""CLI entrypoint — `python -m app.cli --pdf <path> --gold <path>`.

Useful for iterating on prompts and accuracy without the web UI.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from app.runner import run_takeoff


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", action="append", required=True, help="PDF input(s); repeatable")
    parser.add_argument("--gold", help="optional gold XLSX for scoring")
    parser.add_argument("--name", default="TAKEOFF-52 Lovesac Corner Shoppes at Stadium")
    parser.add_argument("--job-id", default=None)
    args = parser.parse_args(argv)

    pdfs = [Path(p) for p in args.pdf]
    for p in pdfs:
        if not p.exists():
            print(f"missing: {p}", file=sys.stderr)
            return 2

    gold = Path(args.gold) if args.gold else None
    job_id = args.job_id or uuid.uuid4().hex[:10]
    res = run_takeoff(pdfs, job_id, gold_xlsx=gold, project_name=args.name)
    print(json.dumps({k: v for k, v in res.items() if k != "items"}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
