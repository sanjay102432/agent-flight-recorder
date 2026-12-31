"""Replay: walk a recorded trace and re-produce the agent session's *shape*
without re-running anything -- or, optionally, re-checking read-only steps
against the live workspace.

Two replay modes, same walker:

  recorded (default)   No tool, no model, no network runs. The step plan is
                       re-derived from the trace and every result comes from
                       the recorded event. This is the "flight simulator"
                       mode: same walk, zero I/O, used for debugging and audit.

  verify               Like recorded, but for every *read-only* tool call
                       the tool is re-executed NOW and compared to the
                       recorded result. Writes and network are skipped
                       without exception. This is the "does this trace
                       still hold true in my workspace" mode, and it is the
                       bridge the prefetch engine drives on.

Both modes end with a ReplayReport whose most important number is
``deviations``: 0 means the session replays exactly. Anything else is
lexicographically pinned to the step that drifted.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .schema import (
    RUN_END, RUN_START, STEP_END, STEP_START, LLM_RESPONSE,
    TOOL_INTENT, TOOL_RESULT,
    Event, text_sha256,
)
from .tools import SPECULATIVE_CLASSES, ToolRegistry


@dataclass
class StepPlan:
    """One tool call (or LLM-only turn) extracted from the trace.

    ``call_index`` distinguishes multiple tool calls that share one loop
    ``step`` (parallel/multi-tool turns); 0 is the common single-call case.
    """
    step: int
    call_index: int = 0
    llm_response: Optional[str] = None
    tool: Optional[str] = None
    args: Optional[Dict[str, Any]] = None
    result: Optional[Any] = None
    ok: Optional[bool] = None
    receipt: Optional[Dict[str, Any]] = None
    status: str = ""

    @property
    def label(self) -> str:
        return step_label(self.step, self.call_index)

    def to_dict(self) -> Dict[str, Any]:
        d = {k: v for k, v in asdict(self).items() if v is not None}
        d["label"] = self.label
        return d


@dataclass
class ReplayReport:
    session_id: str
    mode: str
    steps: int = 0
    tool_calls: int = 0
    verified_calls: int = 0
    deviations: int = 0
    trace_ok: bool = True
    notes: List[str] = field(default_factory=list)
    plan: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        # A clean plan inside an unclosed / headless trace is NOT a clean run.
        return self.deviations == 0 and self.trace_ok

    def add_note(self, msg: str) -> None:
        self.notes.append(msg)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id, "mode": self.mode,
            "steps": self.steps, "tool_calls": self.tool_calls,
            "verified_calls": self.verified_calls, "deviations": self.deviations,
            "trace_ok": self.trace_ok, "ok": self.ok,
            "notes": self.notes, "plan": self.plan,
        }


def step_label(step: int, call_index: int = 0) -> str:
    """Human label: ``2`` for the first call, ``2.2`` for a second call."""
    return f"{step}.{call_index + 1}" if call_index else str(step)


def extract_plan(events: List[Event]) -> List[StepPlan]:
    """Group a flat event list into one plan entry per tool call.

    Multiple tool calls sharing the same ``payload.step`` are preserved in
    event order and distinguished by ``call_index``.  An intent with no
    result is kept as a broken entry rather than silently dropped.
    """
    meta: Dict[int, Dict[str, Any]] = {}
    calls: Dict[int, List[Dict[str, Any]]] = {}
    pending: Dict[int, List[int]] = {}

    def ensure(st: int) -> Dict[str, Any]:
        return meta.setdefault(st, {"llm_response": None, "status": ""})

    for ev in events:
        if ev.type not in (STEP_START, STEP_END, LLM_RESPONSE, TOOL_INTENT, TOOL_RESULT):
            continue
        st = int(ev.payload.get("step", -1))
        m = ensure(st)
        if ev.type == STEP_END:
            m["status"] = ev.payload.get("status", "")
        elif ev.type == LLM_RESPONSE:
            m["llm_response"] = ev.payload.get("response")
        elif ev.type == TOOL_INTENT:
            idx = len(calls.setdefault(st, []))
            calls[st].append({"intent": ev.payload, "result": None})
            pending.setdefault(st, []).append(idx)
        elif ev.type == TOOL_RESULT:
            queue = pending.setdefault(st, [])
            if queue:
                idx = queue.pop(0)
            else:
                idx = len(calls.setdefault(st, []))
                calls[st].append({"intent": None, "result": None})
            calls[st][idx]["result"] = ev.payload

    out: List[StepPlan] = []
    for st in sorted(meta):
        m = meta[st]
        step_calls = calls.get(st, [])
        if not step_calls:
            out.append(StepPlan(step=st, llm_response=m["llm_response"],
                                status=m["status"]))
            continue
        for ci, call in enumerate(step_calls):
            intent = call["intent"] or {}
            res = call["result"] or {}
            intent_only = bool(intent) and not bool(res)
            out.append(StepPlan(
                step=st,
                call_index=ci,
                llm_response=m["llm_response"] if ci == 0 else None,
                tool=res.get("tool") or intent.get("tool"),
                args=res.get("args") if res else (intent.get("args") if intent else None),
                result=res.get("result") if res else None,
                ok=res.get("ok") if res else None,
                receipt=res.get("receipt") if res else None,
                status=(m["status"] if ci == 0 else
                        ("intent-no-result" if intent_only else m["status"])),
            ))
    return out


def _same(actual: Any, recorded: Any) -> bool:
    """Result comparison. Recorded text can be compared verbatim; other
    kinds fall back to canonical repr hashes, which is exactly how the
    recorder hashed them at write time."""
    if isinstance(actual, str) and isinstance(recorded, str):
        return actual == recorded
    return text_sha256(repr(actual)) == text_sha256(repr(recorded))


def replay(trace_events: List[Event],
           registry: Optional[ToolRegistry] = None,
           mode: str = "recorded",
           workspace: Optional[str] = None) -> ReplayReport:
    """Re-walk a recorded session. See module docstring for the two modes.

    ``workspace`` is required when mode='verify' (read-only re-execution).
    """
    if mode not in ("recorded", "verify"):
        raise ValueError(f"unknown replay mode {mode!r}")
    if mode == "verify" and registry is None:
        raise ValueError("mode='verify' needs a ToolRegistry to re-execute")

    report = ReplayReport(session_id=_session_id_of(trace_events), mode=mode)

    plan = extract_plan(trace_events)
    report.steps = len(plan)
    report.plan = [p.to_dict() for p in plan]

    started = [e for e in trace_events if e.type == RUN_START]
    if not started:
        report.trace_ok = False
        report.add_note("trace has no run.start; refusing to rate it")
    elif not any(e.type == RUN_END for e in trace_events):
        report.trace_ok = False
        report.add_note("trace has run.start but no run.end (interrupted run?)")

    for p in plan:
        if p.tool is None:
            continue
        report.tool_calls += 1
        if p.receipt is None or p.ok is None:
            report.deviations += 1
            report.add_note(f"step {p.label}: tool intent without recorded result")
            continue

        if mode == "verify" and p.tool in registry.tools:
            spec = registry.tools[p.tool]
            if spec.safety in SPECULATIVE_CLASSES:
                try:
                    out = spec.fn(**(p.args or {}))
                    now_result, now_receipt = out if isinstance(out, tuple) else (_str(out), None)
                    if not _same(now_result, p.result):
                        report.deviations += 1
                        report.add_note(
                            f"step {p.label}: {p.tool} result drifted "
                            f"recorded={str(p.result)[:60]!r} now={str(now_result)[:60]!r}"
                        )
                    else:
                        report.verified_calls += 1
                except Exception as exc:
                    report.deviations += 1
                    report.add_note(f"step {p.label}: {p.tool} now raises {type(exc).__name__}: {exc}")
            else:
                report.add_note(f"step {p.label}: {p.tool} is {spec.safety}; skipped verification by policy")
        elif mode == "verify":
            report.add_note(f"step {p.label}: {p.tool} is not in the verify registry; skipped")

    if mode == "verify" and registry is not None and workspace is None:
        report.add_note("note: verify mode allowed without workspace; fs tools are root-locked per registry")
    return report


def _session_id_of(events: List[Event]) -> str:
    for ev in events:
        return ev.session_id
    return "(empty trace)"


def _str(out: Any) -> str:
    if isinstance(out, str):
        return out
    from .recorder import _textify
    return _textify(out)
