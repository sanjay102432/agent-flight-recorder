#!/usr/bin/env python3
"""Turn a session, trace.jsonl, or HTML flight report into a diagram.

Examples (run from anywhere; no install or extra packages needed):

    python scripts/diagram.py report.html
    python scripts/diagram.py report.html -o flight.svg
    python scripts/diagram.py report.html --format mermaid -o flight.mmd
    python scripts/diagram.py trace_store/<session-id>
    python scripts/diagram.py <session-id> --store trace_store -o results/flight.html --open

Default output is an SVG next to an input file, or results/diagram-<id>.svg
for a session id. Formats: svg (default), mermaid, html.
"""

from __future__ import annotations

import argparse
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from afr.cli import main as afr_main


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Render an Agent Flight Recorder trace/report as a diagram.")
    p.add_argument("source", nargs="?", default=None,
                   help="report.html, trace.jsonl, session directory, or session id")
    p.add_argument("--report", default=None, help="HTML report path")
    p.add_argument("--session", default=None, help="session id or prefix")
    p.add_argument("--store", default=None, help="trace store root (default ./trace_store)")
    p.add_argument("-o", "--output", default=None,
                   help="output path (.svg default; .mmd mermaid; .html page)")
    p.add_argument("--format", choices=["svg", "mermaid", "html"], default=None)
    p.add_argument("--open", action="store_true", help="open the diagram in a browser")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not (args.source or args.report or args.session):
        build_parser().error("provide a source path or --report/--session")
    forwarded = ["diagram"]
    if args.source:
        forwarded.append(args.source)
    if args.report:
        forwarded += ["--report", args.report]
    if args.session:
        forwarded += ["--session", args.session]
    if args.store:
        forwarded += ["--store", args.store]
    if args.output:
        forwarded += ["-o", args.output]
    if args.format:
        forwarded += ["--format", args.format]
    if args.open:
        forwarded.append("--open")
    return afr_main(forwarded)


if __name__ == "__main__":
    sys.exit(main())
