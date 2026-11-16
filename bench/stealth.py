#!/usr/bin/env python3
"""Opt-in live generic-ladder benchmark. Never uses Gaddi or a login."""

from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

# Also work when invoked directly from an uninstalled source checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omniread import ladder, stealth
from omniread.types import OmniReadError


def benchmark(url: str, *, without_stealth: bool = False) -> dict:
    attempts = []
    original = ladder._attempt

    def record(*args, **kwargs):
        attempt = original(*args, **kwargs)
        attempts.append({
            "tier": attempt.tier,
            "failure": str(attempt.failure) if attempt.failure else None,
            "verdict": attempt.completeness.status if attempt.completeness else None,
            "error": str(attempt.error) if attempt.error else None,
        })
        return attempt

    row = {"url": url, "attempts": attempts}
    started = time.monotonic()
    try:
        with (
            patch.object(ladder, "_attempt", record),
            patch.object(stealth, "available", return_value=False) if without_stealth else nullcontext(),
        ):
            # Anonymous generic ladder only. Do not route recipes or use real Chrome.
            result = ladder.read(url, clock=lambda: datetime.now(UTC))
        row.update(tier=result.provenance.tier, engine=result.provenance.engine,
                   verdict=result.completeness.status, chars=len(result.content),
                   reason=result.completeness.reason)
    except OmniReadError as exc:
        row.update(tier=None, verdict="error", chars=0, reason=str(exc))
    row["seconds"] = round(time.monotonic() - started, 2)
    return row


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("urls", nargs="*", help="Public HTTP(S) URLs")
    parser.add_argument("--urls-file", type=Path, help="One URL per line; # comments allowed")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--without-stealth", action="store_true", help="Baseline ladder for A/B comparison")
    args = parser.parse_args(argv)
    urls = list(args.urls)
    if args.urls_file:
        urls.extend(line.strip() for line in args.urls_file.read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith("#"))
    if not urls:
        parser.error("provide URLs or --urls-file")
    print("Datacenter IP results are not home-connection results. Repeat on the owner's Mac.",
          file=sys.stderr)
    if not args.as_json:
        print("| URL | Attempts (tier:failure) | Selected tier | Verdict | Chars | Seconds |")
        print("|---|---|---|---|---:|---:|")
    rows = []
    for url in urls:
        row = benchmark(url, without_stealth=args.without_stealth)
        rows.append(row)
        if not args.as_json:
            trace = ", ".join(f"{a['tier']}:{a['failure'] or 'ok'}" for a in row["attempts"])
            print(f"| {url.replace('|', '%7C')} | {trace} | {row['tier']} | "
                  f"{row['verdict']} | {row['chars']} | {row['seconds']} |", flush=True)
    if args.as_json:
        print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
