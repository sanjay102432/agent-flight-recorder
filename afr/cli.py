"""Command line front door.

    flight AGENT                        test an agent end-to-end, write report
    flight test AGENT [-o DIR]          same thing, with explicit options
    flight record [WORKSPACE]           record the demo agent on a workspace
    flight view SESSION                 flight report on the terminal + a .md file
    flight replay SESSION [--verify]    replay (or verify) a recorded session
    flight prefetch SESSION --workspace W  price prefetch against the trace
    flight diff SESSION_A SESSION_B     plan-diff two sessions
    flight list                         list sessions in the trace store
    flight verify SESSION               integrity-check the trace file
    flight diagram SESSION              trace/report -> SVG sequence diagram

`afr` is an alias for the same CLI. Identities: sessions are referenced by
their id (directory name in the trace store), which `flight list` prints in
full; prefixes work too. Every forensic command exits 0 on a clean verdict,
non-zero otherwise.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from .diff import diff_sessions
from .diagram import default_output, infer_format, resolve_events, write_diagram
from .demo_agent import (
    DemoAgent, MockProvider,
    auditor_script, builder_script, failing_script, planner_script, build_workspace,
)
from .prefetch import PrefetchEngine, NGramPredictor
from .recorder import Recorder
from .replay import replay
from .report import build_terminal_report, write_markdown_report, write_report
from .schema import Event
from .store import TraceStore
from .tools import make_tools

def _resolve_session(store_root: str, ref: str) -> Optional[str]:
    """Accept exact ids or unambiguous prefixes."""
    if not os.path.isdir(store_root):
        return None
    candidates = sorted(d for d in os.listdir(store_root)
                        if d.startswith(ref) and os.path.isdir(os.path.join(store_root, d)))
    if ref in candidates:
        return ref
    if len(candidates) == 1:
        return candidates[0]
    return None


def _load(store_root: str, ref: str) -> Optional[List[Event]]:
    sid = _resolve_session(store_root, ref)
    if sid is None:
        return None
    return TraceStore(store_root, sid, create=False).read_events()


def _print_json(data: Dict[str, Any]) -> None:
    print(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True))


def _sane(text: str) -> str:
    """Strip braces so a human summary never breaks JSON-parsing consumers."""
    return str(text).replace("{", "(").replace("}", ")")


DEFAULT_STORE = os.path.join(os.getcwd(), "trace_store")

# The built-in scripted agents (one per bundled scenario).
AGENTS = ("planner", "auditor", "builder", "failing")


# ------------------------------------------------------------------- record


def _record_run(workspace: str, store_root: str, scenario: str,
                task: Optional[str] = None) -> Tuple[TraceStore, Dict[str, Any]]:
    """Record one scripted agent run and return (store, outcome)."""
    build_workspace(workspace)
    registry = make_tools(workspace)
    provider = MockProvider({
        "planner": planner_script(), "auditor": auditor_script(),
        "builder": builder_script(), "failing": failing_script(),
    }[scenario])
    store = TraceStore(store_root)
    recorder = Recorder(
        store, registry,
        agent_meta={"name": "demo", "provider": provider.name,
                    "model": provider.model, "scenario": scenario},
    )
    outcome = DemoAgent(recorder, provider).run(task or f"scenario:{scenario}")
    return store, outcome


def cmd_record(args: argparse.Namespace) -> int:
    workspace = os.path.abspath(args.workspace or "workspace")   # safe default
    store_root = args.store or DEFAULT_STORE
    store, outcome = _record_run(workspace, store_root, args.scenario, args.task)
    sid = store.session_id
    print(f"recorded session {sid}")
    print(f"  scenario {args.scenario}  ok={outcome['ok']}  steps={outcome['steps']}")
    if outcome.get("final"):
        print(f"  agent said: {_sane(outcome['final'].splitlines()[0][:120])}")
    print(f"  trace: {store.trace_path}")
    print("  next steps:")
    print(f"    flight view    {sid}    # flight report on the terminal + a .md file")
    print(f"    flight replay  {sid}    # re-walk the plan without re-running it")
    print(f"    flight verify  {sid}    # tamper-evidence check")
    return 0 if outcome["ok"] else 1


# ----------------------------------------------------------- agent test


def _agent_run_dir(root: str, agent: str) -> str:
    """Create and return a fresh run folder under ``root``."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(root, f"{agent}-{stamp}")
    path, n = base, 2
    while os.path.exists(path):
        path = f"{base}-{n}"
        n += 1
    os.makedirs(path)
    return path


def cmd_test(args: argparse.Namespace) -> int:
    """One-command agent test: record, report, diagram, and integrity check.

    Everything lands in one folder (default ``./workspace/<agent>-<stamp>/``):
    the agent's workspace, its trace, ``report.md``, ``report.html``, and
    ``diagram.svg``. Exits 0 only if the agent run succeeded and the trace
    verified clean.
    """
    agent = args.agent
    if agent not in AGENTS:
        print(f"unknown agent {agent!r}; available agents: {', '.join(AGENTS)}",
              file=sys.stderr)
        return 2

    if args.out:
        run_dir = os.path.abspath(args.out)
        os.makedirs(run_dir, exist_ok=True)
    else:
        run_dir = _agent_run_dir(os.path.abspath("workspace"), agent)

    workspace = (os.path.abspath(args.workspace) if args.workspace
                 else os.path.join(run_dir, "workspace"))
    store_root = (os.path.abspath(args.store) if args.store
                  else os.path.join(run_dir, "trace_store"))

    store, outcome = _record_run(workspace, store_root, agent, args.task)
    sid = store.session_id
    events = TraceStore(store_root, sid, create=False).read_events()

    report_md = os.path.join(run_dir, "report.md")
    report_html = os.path.join(run_dir, "report.html")
    diagram_svg = os.path.join(run_dir, "diagram.svg")
    write_markdown_report(events, report_md, trace_path=store.trace_path)
    write_report(events, report_html)
    write_diagram(events, diagram_svg)
    verdict = TraceStore(store_root, sid, create=False).verify_integrity()
    integrity_ok = bool(verdict["ok"] and verdict["complete"])

    print(build_terminal_report(events))
    print()
    print(f"flight test  agent={agent}  session={sid}  ok={bool(outcome.get('ok'))}")
    print(f"  folder:    {run_dir}")
    print(f"  report:    {report_md}")
    print(f"  html:      {report_html}")
    print(f"  diagram:   {diagram_svg}")
    print(f"  trace:     {store.trace_path}")
    print(f"  integrity: {'CLEAN' if integrity_ok else 'FAILED'}"
          f"  (verify: flight verify {sid} --store {store_root})")
    return 0 if (outcome.get("ok") and integrity_ok) else 1


# ------------------------------------------------------------ replay/verify


def cmd_replay(args: argparse.Namespace) -> int:
    events = _load(args.store or DEFAULT_STORE, args.session)
    if events is None:
        print(f"no session matches {args.session!r} (try: afr list)", file=sys.stderr)
        return 2
    workspace = args.workspace
    if workspace:
        workspace = os.path.abspath(workspace)
        registry = make_tools(workspace)
    else:
        registry = None
    mode = "verify" if args.verify else "recorded"
    report = replay(events, registry=registry, mode=mode, workspace=workspace)
    _print_replay_summary(report)
    _print_json(report.to_dict())
    return 0 if report.ok else 1


def _print_replay_summary(report) -> None:
    """Human-readable verdict lines, then the JSON block follows verbatim."""
    print(f"replay {report.session_id}   (mode={report.mode})")
    print(f"  steps {report.steps} | tool calls {report.tool_calls} | "
          f"re-checked {report.verified_calls} | deviations {report.deviations}")
    if report.ok:
        print("  verdict: CLEAN - the recorded plan replays exactly")
    elif not report.trace_ok and report.deviations == 0:
        print("  verdict: INCOMPLETE - the trace is not a closed run (missing run.start/run.end)")
    else:
        print(f"  verdict: DRIFT - {report.deviations} step(s) did not replay as recorded")
    for note in report.notes:
        print(f"  note: {_sane(note)}")
    print()


def cmd_verify(args: argparse.Namespace) -> int:
    sid = _resolve_session(args.store or DEFAULT_STORE, args.session)
    if sid is None:
        print(f"no session matches {args.session!r}", file=sys.stderr)
        return 2
    verdict = TraceStore(args.store or DEFAULT_STORE, sid, create=False).verify_integrity()
    print(f"verify {sid}")
    print(f"  events {verdict['events']} | timestamps in order: {verdict['monotonic_ts']} "
          f"| prev-hash chain: {verdict['prev_hash_ok']} "
          f"| manifest digest: {verdict['chain_ok']} "
          f"| event count: {verdict['count_ok']}")
    if verdict["ok"] and verdict["complete"]:
        print("  verdict: CLEAN - trace, hash chain and manifest are consistent")
    elif verdict["ok"]:
        print("  verdict: INCOMPLETE - intact so far, but the session never closed (no run.end)")
    else:
        reasons = []
        if not verdict["monotonic_ts"]:
            reasons.append("timestamps out of order")
        if not verdict["prev_hash_ok"]:
            reasons.append("prev_line_hash chain broken")
        if not verdict["chain_ok"]:
            reasons.append("trace/manifest digest mismatch or missing manifest")
        if not verdict["count_ok"]:
            reasons.append("event count differs from manifest")
        print("  verdict: FAILED - " + "; ".join(reasons or ["integrity check failed"]))
    print()
    _print_json(verdict)
    return 0 if (verdict["ok"] and verdict["complete"]) else 1


def cmd_list(args: argparse.Namespace) -> int:
    root = args.store or DEFAULT_STORE
    if not os.path.isdir(root):
        print("(no sessions yet -- try: afr record)")
        return 0
    for sid in sorted(d for d in os.listdir(root)
                      if os.path.isdir(os.path.join(root, d))):
        try:
            store = TraceStore(root, sid, create=False)
        except FileNotFoundError:
            continue
        events = store.read_events()
        n = len(events)
        done = "complete" if any(e.type == "run.end" for e in events) else "INTERRUPTED"
        agent = next((e.payload.get("agent", {}) for e in events if e.type == "run.start"), {})
        print(f"{sid}  events={n:4d}  {done:11s}  "
              f"agent={agent.get('name', 'unknown')}:{agent.get('scenario', '-')}")
    return 0


# ---------------------------------------------------------------- prefetch


def cmd_prefetch(args: argparse.Namespace) -> int:
    events = _load(args.store or DEFAULT_STORE, args.session)
    if events is None:
        print(f"no session matches {args.session!r}", file=sys.stderr)
        return 2
    workspace = os.path.abspath(args.workspace) if args.workspace else _first_workspace(events)
    if not os.path.isdir(workspace):
        print(f"workspace {workspace!r} not found; pass --workspace", file=sys.stderr)
        return 2

    predictor = NGramPredictor.from_trace(events)
    if args.model_path and os.path.exists(args.model_path):
        predictor = NGramPredictor.load(args.model_path)
    registry = make_tools(workspace)
    engine = PrefetchEngine(predictor, registry, workspace, p_min=args.p_min)

    if args.train:
        # record→train→save: hand-traces are free training data. This is
        # the loop a real user runs: record once, prefetch in later runs.
        predictor.save(args.train)
        print(f"predictor trained on {len(events)} events; saved to {args.train}", file=sys.stderr)

    ledger = engine.evaluate(events, live=args.live)
    if args.out:
        engine.save_ledger(args.out, ledger)
        print(f"ledger saved: {args.out}", file=sys.stderr)
    _print_json(ledger)
    return 0


def _first_workspace(events: List[Event]) -> str:
    for ev in events:
        if ev.type == "run.start":
            snap = ev.payload.get("env_snapshot", {}) or {}
            if snap.get("workspace"):
                return snap["workspace"]
            return snap.get("cwd") or "."
    return "."


# -------------------------------------------------------------------- diff


def cmd_diff(args: argparse.Namespace) -> int:
    ea = _load(args.store or DEFAULT_STORE, args.session_a)
    eb = _load(args.store or DEFAULT_STORE, args.session_b)
    if ea is None or eb is None:
        print("both sessions must exist (try: afr list)", file=sys.stderr)
        return 2
    td = diff_sessions(ea, eb, label_a=args.session_a, label_b=args.session_b)
    print(td.summary())
    if args.json:
        _print_json(td.to_dict())
    return 0


# -------------------------------------------------------------------- view


def cmd_view(args: argparse.Namespace) -> int:
    events = _load(args.store or DEFAULT_STORE, args.session)
    if events is None:
        print(f"no session matches {args.session!r}", file=sys.stderr)
        return 2
    # -o report.html -> self-contained HTML (kept for CI scripts); default:
    # terminal-form report on stdout + markdown (.md) file on disk
    if args.output and args.output.lower().endswith(".html"):
        path = write_report(events, args.output, open_browser=args.open)
        print(f"report written: {path}")
        if args.open:
            print("opened in your browser")
        return 0
    trace_path = os.path.join(os.path.abspath(args.store or DEFAULT_STORE),
                              events[0].session_id, "trace.jsonl")
    out = args.output or os.path.join("results", f"report-{events[0].session_id}.md")
    out = write_markdown_report(events, out, trace_path=trace_path)
    print(build_terminal_report(events))
    print(f"markdown report written: {out}")
    if args.html or args.open:
        html_path = os.path.splitext(out)[0] + ".html"
        write_report(events, html_path, open_browser=args.open)
        print(f"html report written:    {html_path}")
        if args.open:
            print("opened html in your browser")
    return 0


# ------------------------------------------------------------------ diagram


def cmd_diagram(args: argparse.Namespace) -> int:
    """Render a trace or HTML report as an SVG / Mermaid / HTML diagram."""
    events = resolve_events(source=args.source, report=args.report,
                            session=args.session, store=args.store)
    fmt = infer_format(args.output, args.format)
    out = args.output or default_output(events, args.report or args.source, fmt)
    path = write_diagram(events, out, fmt=fmt)
    print(f"diagram written: {path} ({fmt})")
    if args.open:
        import webbrowser
        webbrowser.open("file://" + path.replace("\\", "/"))
        print("opened diagram in your browser")
    return 0


# ------------------------------------------------------------------ wiring


def _prog_name() -> str:
    base = os.path.splitext(os.path.basename(sys.argv[0] or ""))[0].lower()
    return base if base in ("flight", "afr") else "flight"


def build_parser(prog: Optional[str] = None) -> argparse.ArgumentParser:
    prog = prog or _prog_name()
    epilog = (
        "quick start:\n"
        f"  {prog} {AGENTS[0]:<10}  test the planner agent: records it and writes\n"
        "                    report.md, report.html, diagram.svg, and the trace\n"
        "                    into ./workspace/<agent>-<timestamp>/\n"
        f"  {prog} test -h   options for the one-command agent test\n"
        f"  {prog} -h        this help\n"
        "\n"
        "agents: " + ", ".join(AGENTS)
    )
    p = argparse.ArgumentParser(
        prog=prog,
        description="Agent Flight Recorder - record, replay, verify and report agent runs.",
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def store_arg(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--store", default=None, help="trace store root (default ./trace_store)")

    t = sub.add_parser(
        "test",
        help="test an agent end-to-end: record, verify, report, and diagram in one folder",
    )
    store_arg(t)
    t.add_argument("agent", help="agent to test: " + ", ".join(AGENTS))
    t.add_argument("-o", "--out", default=None, metavar="DIR",
                   help="output folder (default ./workspace/<agent>-<timestamp>/)")
    t.add_argument("-w", "--workspace", default=None, metavar="DIR",
                   help="agent workspace (default <out>/workspace)")
    t.add_argument("--task", default=None)
    t.set_defaults(fn=cmd_test)

    r = sub.add_parser("record", help="record the demo agent on a workspace")
    store_arg(r)
    r.add_argument("workspace", nargs="?", default=None, help="workspace dir for the demo agent (created if missing)")
    r.add_argument("--scenario", default="planner", choices=["planner", "auditor", "builder", "failing"])
    r.add_argument("--task", default=None)
    r.set_defaults(fn=cmd_record)

    p1 = sub.add_parser("replay", help="replay a recorded session deterministically")
    store_arg(p1)
    p1.add_argument("session")
    p1.add_argument("--verify", action="store_true", help="re-execute read-only tools and compare")
    p1.add_argument("--workspace", default=None, help="workspace for verify mode")
    p1.set_defaults(fn=cmd_replay)

    v = sub.add_parser("verify", help="trace-file integrity check")
    store_arg(v)
    v.add_argument("session")
    v.set_defaults(fn=cmd_verify)

    ls = sub.add_parser("list", help="list recorded sessions")
    store_arg(ls)
    ls.set_defaults(fn=cmd_list)

    pf = sub.add_parser("prefetch", help="price prefetch against a recorded trace")
    store_arg(pf)
    pf.add_argument("session")
    pf.add_argument("--workspace", default=None)
    pf.add_argument("--p-min", type=float, default=0.5)
    pf.add_argument("--live", action="store_true", help="shadow-execute predictions; measure overhead + wasted_ms")
    pf.add_argument("--train", default=None, metavar="MODEL.json", help="save the fitted predictor here")
    pf.add_argument("--model-path", default=None, metavar="MODEL.json", help="load a previously fitted predictor")
    pf.add_argument("--out", default=None, metavar="LEDGER.json", help="write the cost ledger")
    pf.set_defaults(fn=cmd_prefetch)

    d = sub.add_parser("diff", help="plan-diff two sessions")
    store_arg(d)
    d.add_argument("session_a")
    d.add_argument("session_b")
    d.add_argument("--json", action="store_true")
    d.set_defaults(fn=cmd_diff)

    vi = sub.add_parser("view", help="flight report: terminal summary + markdown .md file")
    store_arg(vi)
    vi.add_argument("session")
    vi.add_argument("-o", "--output", default=None,
                    help="markdown report path (default results/report-<session>.md; "
                         "ends with .html -> write the web report there instead)")
    vi.add_argument("--html", action="store_true", help="also write the self-contained HTML report")
    vi.add_argument("--open", action="store_true", help="also open the HTML report in your browser")
    vi.set_defaults(fn=cmd_view)

    dg = sub.add_parser(
        "diagram",
        help="turn a trace, session, or HTML report into a sequence diagram")
    store_arg(dg)
    dg.add_argument("source", nargs="?", default=None,
                    help="trace.jsonl, session directory, report.html, or session id")
    dg.add_argument("--report", default=None,
                    help="HTML report to read the embedded trace from")
    dg.add_argument("--session", default=None, help="session id or prefix in --store")
    dg.add_argument("-o", "--output", default=None,
                    help="output path (.svg default, .mmd mermaid, .html page)")
    dg.add_argument("--format", choices=["svg", "mermaid", "html"], default=None,
                    help="override the output format inferred from --output")
    dg.add_argument("--open", action="store_true", help="open the diagram in a browser")
    dg.set_defaults(fn=cmd_diagram)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = list(argv)
    if not argv:
        build_parser().print_help()
        return 0
    # `flight planner` is shorthand for `flight test planner`.
    if argv[0] in AGENTS:
        argv = ["test"] + argv
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # CLI never dumps a stack at users; debug via AFR_TRACEBACK=1
        if os.environ.get("AFR_TRACEBACK"):
            raise
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
