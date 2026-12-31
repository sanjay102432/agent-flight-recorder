"""One-command tour of the flight recorder. Runs in ~5 seconds, fully offline.

    python scripts/demo.py            (from the repo root)

It records two agent sessions (planner, auditor) in ./examples/trace,
replays them, prices prefetch in both offline and live modes, diffs the
two plans, captures integrity verdicts, writes the flight report as
markdown (examples/report-<session>.md) and HTML, and renders the trace
as a sequence diagram (examples/diagram-<session>.svg and .html).
Everything it prints is either a receipt, a measured number, or a diff --
no `trust me` sentences.
"""

from __future__ import annotations

import os
import sys
import time
from typing import List

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from afr.cli import (
    cmd_diff, cmd_prefetch, cmd_replay, cmd_record, cmd_verify, cmd_view,
)
from afr.diagram import write_diagram
from afr.store import TraceStore


class Args:
    def __init__(self, **kwargs) -> None:
        self.store = None
        self.workspace = None
        self.verify = False
        self.json = False
        self.p_min = 0.5
        self.live = False
        self.train = None
        self.model_path = None
        self.out = None
        self.output = None
        self.html = False
        self.open = False
        self.session = None
        self.session_a = None
        self.session_b = None
        self.scenario = "planner"
        self.task = None
        for k, v in kwargs.items():
            setattr(self, k, v)


def banner(title: str) -> None:
    print()
    print("=" * 72)
    print(title)
    print("=" * 72)


def _fresh_slate(paths: List[str]) -> None:
    """Wipe the demo's outputs so re-runs are idempotent. Deleting a trace
    directory is safe BY DESIGN: traces are append-only files; this scrubs
    the workspace, not the store semantics. Without this, a second demo
    run leaves the examples dir with two extra sessions."""
    import shutil

    for p in paths:
        if os.path.isdir(p):
            shutil.rmtree(p)
        os.makedirs(p, exist_ok=True)


def main() -> int:
    import os

    t0 = time.perf_counter()
    store = os.path.join(REPO, "examples", "trace")
    wsA = os.path.join(REPO, "examples", "ws-run-a")
    wsB = os.path.join(REPO, "examples", "ws-run-b")
    results_dir = os.path.join(REPO, "results")

    print("clearing previous demo outputs...")
    _fresh_slate([store, results_dir, wsA, wsB])

    banner("1) record: two agents (planner + auditor) in two workspaces")

    def _record(**kwargs) -> str:
        # Session ids embed a random suffix, so their sort order is not
        # creation order. Capture the directory each call actually created.
        before = set(os.listdir(store))
        rc = cmd_record(Args(store=store, **kwargs))
        if rc != 0:
            raise SystemExit(rc)
        created = set(os.listdir(store)) - before
        if len(created) != 1:
            raise RuntimeError(f"expected one new session, got {sorted(created)}")
        return created.pop()

    a = _record(workspace=wsA, scenario="planner")
    b = _record(workspace=wsB, scenario="auditor")
    print(f"  (sessions: planner={a} | auditor={b})")

    banner("2) replay: deterministic walk of the first session")
    rc = cmd_replay(Args(store=store, session=a))
    if rc != 0:
        return rc

    banner("3) verify: replay + re-run the read-only tools against the live workspace")
    cmd_replay(Args(store=store, session=a, verify=True, workspace=wsA))

    banner("4) integrity: tamper-evidence of the trace file")
    cmd_verify(Args(store=store, session=a))

    banner("5) prefetch: offline ledger (forecast only; no shadow execution)")
    cmd_prefetch(Args(store=store, session=a, workspace=wsA,
                      train=os.path.join(REPO, "results", "predictor.json"),
                      out=os.path.join(REPO, "results", "ledger-offline.json")))

    banner("6) prefetch: LIVE ledger (shadow-executes predictions; measures overhead + wasted_ms)")
    cmd_prefetch(Args(store=store, session=b, workspace=wsB, live=True,
                      model_path=os.path.join(REPO, "results", "predictor.json"),
                      out=os.path.join(REPO, "results", "ledger-live.json")))

    banner("7) diff: what changed between the two agent runs")
    cmd_diff(Args(store=store, session_a=a, session_b=b, json=True))

    banner("8) view: the flight report (terminal + markdown; HTML on disk too)")
    md_out = os.path.join(REPO, "examples", f"report-{a}.md")
    html_out = os.path.join(REPO, "examples", f"report-{a}.html")
    cmd_view(Args(store=store, session=a, output=md_out, html=True, open_browser=False))

    banner("9) diagram: turn the recorded run into SVG + standalone HTML")
    events_a = TraceStore(store, a, create=False).read_events()
    svg_out = os.path.join(REPO, "examples", f"diagram-{a}.svg")
    diag_html = os.path.join(REPO, "examples", f"diagram-{a}.html")
    write_diagram(events_a, svg_out)
    write_diagram(events_a, diag_html)
    print(f"  svg : {svg_out}")
    print(f"  html: {diag_html}")

    banner(f"done in {time.perf_counter() - t0:.1f}s.  Reports written:")
    print(f"    {md_out}")
    print(f"    {html_out}")
    print(f"    {svg_out}")
    print(f"    {diag_html}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
