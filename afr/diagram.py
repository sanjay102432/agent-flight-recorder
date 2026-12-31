"""Trace -> diagram renderers.

Turns a recorded trace (or an existing HTML flight report) into a clean
sequence diagram without external dependencies:

* ``build_svg``      -- print-ready vector diagram (no JavaScript)
* ``build_mermaid``  -- Mermaid ``sequenceDiagram`` source for docs/PRs
* ``build_diagram_html`` -- self-contained HTML page wrapping the SVG

Every label is escaped.  The diagram is derived only from trace facts; it
never invents a message that is not in the event stream.
"""

from __future__ import annotations

import html as _html
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .report import _assemble, _created, _receipt_phrase
from .schema import (
    ERROR, LLM_REQUEST, LLM_RESPONSE, RUN_END, RUN_START, STEP_END,
    STEP_START, TOOL_INTENT, TOOL_RESULT, Event, read_trace,
)

_W = 1480
_HEADER_H = 104
_ACTOR_Y = 128
_ACTOR_H = 54
_CONTENT_TOP = 222
_STEP_H = 38
_MSG_H = 54
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# lane order + geometry
_LANES = {
    "A": {"x": 170, "title": "AGENT LOOP", "sub": "orchestration", "color": "#1d4ed8"},
    "M": {"x": 520, "title": "MODEL", "sub": "LLM turn", "color": "#6d28d9"},
    "T": {"x": 870, "title": "TOOLS", "sub": "registered calls", "color": "#0f766e"},
    "W": {"x": 1220, "title": "WORKSPACE", "sub": "files / shell / world", "color": "#b45309"},
}
_TONES = {
    "llm": "#4f46e5",
    "call": "#0369a1",
    "ok": "#059669",
    "warn": "#b45309",
    "err": "#dc2626",
    "effect": "#0e7490",
}


# ---------------------------------------------------------------- helpers


def _x(value: Any) -> str:
    return _html.escape(str(value), quote=True)


def _one_line(value: Any, n: int = 80) -> str:
    s = "" if value is None else str(value)
    s = _CTRL_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > n:
        s = s[: max(1, n - 3)].rstrip() + "..."
    return s


def _flatten(obj: Any, n: int = 90) -> str:
    if isinstance(obj, dict):
        inner = ", ".join(f"{k}={_flatten(v, n)}" for k, v in obj.items())
        s = "{" + inner + "}"
    elif isinstance(obj, (list, tuple)):
        s = "[" + ", ".join(_flatten(v, n) for v in obj) + "]"
    else:
        s = "" if obj is None else str(obj)
    return _one_line(s, n)


def _receipt_effect(rcpt: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """Return (tone, title) for receipts that touch the workspace."""
    kind = rcpt.get("kind")
    if kind in ("fs_read", "fs_write", "shell_execution"):
        tone = "warn" if kind in ("fs_write", "shell_execution") else "effect"
        return tone, _one_line(_receipt_phrase(rcpt), 64)
    return None


def _rows(events: List[Event]) -> List[Dict[str, Any]]:
    """Project events into ordered sequence rows (step markers + messages)."""
    rows: List[Dict[str, Any]] = []
    last_step: Any = object()
    intent_safety: Dict[Any, str] = {}
    open_calls: Dict[Any, List[Dict[str, Any]]] = {}

    def mark(st: Any) -> None:
        nonlocal last_step
        if st is None:
            return
        if st != last_step:
            rows.append({"kind": "step", "label": f"STEP {st}"})
            last_step = st

    def msg(src: str, dst: str, tone: str, pose: str, title: str,
            detail: str = "") -> Dict[str, Any]:
        row = {"kind": "msg", "src": src, "dst": dst, "tone": tone,
               "pose": pose, "title": _one_line(title, 70),
               "detail": _one_line(detail, 96), "resolved": True}
        rows.append(row)
        return row

    for ev in events:
        p = ev.payload
        st = p.get("step")
        if ev.type in (RUN_START, RUN_END, STEP_START, STEP_END):
            continue
        if ev.type == LLM_REQUEST:
            mark(st)
            prompt = str(p.get("prompt") or "")
            msg("A", "M", "llm", "call", f"prompt - {len(prompt):,} chars",
                "prompt_sha " + str(p.get("prompt_sha") or ""))
        elif ev.type == LLM_RESPONSE:
            mark(st)
            resp = str(p.get("response") or "")
            msg("M", "A", "llm", "return",
                f"response - {len(resp):,} chars", resp)
        elif ev.type == TOOL_INTENT:
            mark(st)
            tool = str(p.get("tool") or "?")
            intent_safety[st] = str(p.get("safety") or "")
            row = msg("A", "T", "call", "call", tool, _flatten(p.get("args") or {}))
            row["resolved"] = False
            open_calls.setdefault(st, []).append(row)
        elif ev.type == TOOL_RESULT:
            mark(st)
            queue = open_calls.setdefault(st, [])
            if queue:
                queue.pop(0)["resolved"] = True
            ok = p.get("ok") is not False
            safety = str(intent_safety.get(st) or "")
            rcpt = p.get("receipt") or {}
            effect = _receipt_effect(rcpt)
            if effect and ok:
                tone, title = effect
                msg("T", "W", tone, "call", title, f"receipt: {rcpt.get('kind')}")
            dur = p.get("duration_ns")
            dur_txt = f"{float(dur) / 1e6:.2f} ms" if isinstance(dur, (int, float)) else "n/a"
            if not ok:
                ret_tone = "err"
                ret_title = f"ERROR - {p.get('tool', '?')} - {dur_txt}"
            else:
                ret_tone = "warn" if safety in ("write", "network", "dangerous") else "ok"
                ret_title = f"ok - {p.get('tool', '?')} - {dur_txt}"
            msg("T", "A", ret_tone, "return", ret_title, p.get("result"))
        elif ev.type == ERROR:
            mark(st)
            msg("T", "A", "err", "return", f"error - {p.get('kind', 'error')}",
                p.get("message"))

    # surface intents that never got a result instead of hiding them
    for queue in open_calls.values():
        for row in queue:
            if not row.get("resolved", True):
                msg("T", "A", "err", "return", "missing result",
                    f"{row['title']} was intended but never returned")
    return rows


def _outcome(d: Dict[str, Any]) -> Tuple[str, str]:
    if d.get("empty"):
        return "EMPTY", "#64748b"
    if d.get("outcome") is True:
        return "OK", "#34d399"
    if d.get("outcome") is False:
        return "FAILED", "#f87171"
    return "INCOMPLETE", "#fbbf24"


def _agent_label(d: Dict[str, Any]) -> str:
    agent = d.get("agent") or {}
    name = agent.get("name") or "unknown"
    model = agent.get("model") or "unknown"
    prov = agent.get("provider") or "unknown"
    return f"{name} ({prov} / {model})"


def _side_effects_text(d: Dict[str, Any]) -> str:
    bits: List[str] = []
    if d.get("files_read"):
        bits.append("read " + ", ".join(str(p) for p in d["files_read"][:8]))
    for w in d.get("files_written", [])[:8]:
        verb = "overwrote" if w.get("existed_before") else "created"
        size = f" ({w.get('n_bytes')} B)" if w.get("n_bytes") is not None else ""
        bits.append(f"{verb} {w.get('path')}{size}")
    for c in d.get("commands", [])[:4]:
        bits.append(f"shell exit {c.get('returncode')}: {c.get('command')}")
    return "; ".join(bits) if bits else "none recorded"


def _empty_svg(message: str = "No events to diagram yet.") -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_W} 420" '
        f'width="{_W}" height="420" role="img" aria-label="Empty flight diagram">'
        '<defs><linearGradient id="accent" x1="0" x2="1"><stop offset="0" '
        'stop-color="#3b82f6"/><stop offset="1" stop-color="#8b5cf6"/>'
        '</linearGradient></defs>'
        f'<rect width="{_W}" height="420" fill="#f8fafc"/>'
        f'<rect width="{_W}" height="8" fill="url(#accent)"/>'
        '<text x="64" y="104" font-family="Segoe UI, Arial, sans-serif" '
        'font-size="13" font-weight="700" letter-spacing="2" fill="#64748b">'
        'AGENT FLIGHT RECORDER</text>'
        '<text x="64" y="146" font-family="Segoe UI, Arial, sans-serif" '
        'font-size="28" font-weight="800" fill="#0f172a">Flight path diagram</text>'
        f'<text x="64" y="190" font-family="Segoe UI, Arial, sans-serif" '
        f'font-size="15" fill="#475569">{_x(message)}</text>'
        '</svg>'
    )


# ---------------------------------------------------------------- SVG


def build_svg(events: List[Event]) -> str:
    """Render a standalone, print-friendly SVG sequence diagram."""
    d = _assemble(events) if events else _assemble([])
    if d.get("empty"):
        return _empty_svg()

    rows = _rows(events)
    # geometry pass
    laid: List[Tuple[Dict[str, Any], int]] = []
    y = _CONTENT_TOP
    for row in rows:
        laid.append((row, y))
        y += _STEP_H if row["kind"] == "step" else _MSG_H
    footer_y = y + 20
    footer_h = 116
    height = footer_y + footer_h + 44

    out: List[str] = []
    A = out.append
    A(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_W} {height}" '
      f'width="{_W}" height="{height}" role="img" aria-label="Agent flight path diagram">')
    # defs
    A("<defs>")
    A('<linearGradient id="accent" x1="0" x2="1"><stop offset="0" stop-color="#3b82f6"/>'
      '<stop offset="1" stop-color="#8b5cf6"/></linearGradient>')
    A('<filter id="shadow" x="-10%" y="-10%" width="120%" height="130%">'
      '<feDropShadow dx="0" dy="3" stdDeviation="6" flood-color="#0f172a" '
      'flood-opacity="0.08"/></filter>')
    for tone, color in _TONES.items():
        A(f'<marker id="arrow-{tone}" viewBox="0 0 10 10" refX="8.5" refY="5" '
          f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
          f'<path d="M 0 0 L 10 5 L 0 10 z" fill="{color}"/></marker>')
    A("</defs>")

    # background
    A(f'<rect width="{_W}" height="{height}" fill="#f8fafc"/>')
    A(f'<rect width="{_W}" height="{_HEADER_H}" fill="#0f172a"/>')
    A(f'<rect y="{_HEADER_H - 4}" width="{_W}" height="4" fill="url(#accent)"/>')
    A(f'<text x="48" y="33" font-family="Segoe UI, Arial, sans-serif" font-size="11" '
      f'font-weight="700" letter-spacing="2.2" fill="#93c5fd">TRACE-DERIVED SEQUENCE DIAGRAM</text>')
    A(f'<text x="48" y="63" font-family="Segoe UI, Arial, sans-serif" font-size="23" '
      f'font-weight="800" fill="#f8fafc">Agent Flight Recorder</text>')
    A(f'<text x="48" y="85" font-family="Consolas, Menlo, monospace" font-size="12" '
      f'fill="#94a3b8">session {_x(d.get("session", ""))}  |  {_x(_created(events))}  |  '
      f'{_x(_agent_label(d))}</text>')

    # header stat cards
    outcome_text, outcome_color = _outcome(d)
    stats = [
        ("OUTCOME", outcome_text, outcome_color),
        ("STEPS", str(len(d.get("steps", []))), "#f8fafc"),
        ("TOOL CALLS", str(d.get("tool_calls", 0)), "#f8fafc"),
        ("WALL TIME", f"{d.get('duration_s', 0.0):.2f} s", "#f8fafc"),
    ]
    cur = _W - 48
    for (label, value, color) in reversed(stats):
        bx = cur - 130
        A(f'<rect x="{bx}" y="24" width="130" height="56" rx="10" fill="#1e293b" '
          f'stroke="#334155"/>')
        A(f'<text x="{bx + 65}" y="42" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" '
          f'font-size="9.5" font-weight="700" letter-spacing="1.2" fill="#94a3b8">{_x(label)}</text>')
        A(f'<text x="{bx + 65}" y="65" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" '
          f'font-size="16" font-weight="800" fill="{color}">{_x(value)}</text>')
        cur = bx - 10

    # lanes / lifelines
    for key, lane in _LANES.items():
        cx = lane["x"]
        A(f'<line x1="{cx}" y1="{_ACTOR_Y + _ACTOR_H}" x2="{cx}" y2="{footer_y - 12}" '
          f'stroke="#cbd5e1" stroke-width="1.5" stroke-dasharray="5 6"/>')
        A(f'<rect x="{cx - 112}" y="{_ACTOR_Y}" width="224" height="{_ACTOR_H}" rx="13" '
          f'fill="{lane["color"]}" filter="url(#shadow)"/>')
        A(f'<text x="{cx}" y="{_ACTOR_Y + 24}" text-anchor="middle" '
          f'font-family="Segoe UI, Arial, sans-serif" font-size="12.5" font-weight="800" '
          f'letter-spacing="1.2" fill="#ffffff">{_x(lane["title"])}</text>')
        A(f'<text x="{cx}" y="{_ACTOR_Y + 42}" text-anchor="middle" '
          f'font-family="Segoe UI, Arial, sans-serif" font-size="10.5" '
          f'fill="#e2e8f0">{_x(lane["sub"])}</text>')

    # rows
    for row, ry in laid:
        if row["kind"] == "step":
            label = row["label"]
            pw = max(78, 26 + 8 * len(label))
            A(f'<line x1="136" y1="{ry + 19}" x2="{_W - 48}" y2="{ry + 19}" '
              f'stroke="#e2e8f0" stroke-width="1"/>')
            A(f'<rect x="48" y="{ry + 7}" width="{pw}" height="24" rx="12" fill="#e0e7ff"/>')
            A(f'<text x="{48 + pw / 2}" y="{ry + 23}" text-anchor="middle" '
              f'font-family="Segoe UI, Arial, sans-serif" font-size="11" font-weight="800" '
              f'letter-spacing="1.3" fill="#3730a3">{_x(label)}</text>')
            continue

        src = _LANES[row["src"]]["x"]
        dst = _LANES[row["dst"]]["x"]
        tone = row["tone"]
        color = _TONES.get(tone, "#475569")
        direction = 1 if dst > src else -1
        x1 = src + direction * 10
        x2 = dst - direction * 10
        ly = ry + 27
        mid = (x1 + x2) / 2.0
        span = abs(dst - src) - 34
        title_chars = max(16, int(span / 7.2))
        detail_chars = max(20, int(span / 6.0))
        title = row["title"]
        detail = row["detail"]
        if len(title) > title_chars:
            title = title[: title_chars - 3].rstrip() + "..."
        if len(detail) > detail_chars:
            detail = detail[: detail_chars - 3].rstrip() + "..."
        dash = ' stroke-dasharray="6 4"' if row.get("pose") == "return" else ""
        A(f'<circle cx="{x1}" cy="{ly}" r="3.2" fill="{color}"/>')
        A(f'<line x1="{x1}" y1="{ly}" x2="{x2}" y2="{ly}" stroke="{color}" '
          f'stroke-width="1.8"{dash} marker-end="url(#arrow-{tone})"/>')
        A(f'<text x="{mid:.1f}" y="{ry + 12}" text-anchor="middle" '
          f'font-family="Segoe UI, Arial, sans-serif" font-size="12.5" font-weight="700" '
          f'fill="#0f172a">{_x(title)}</text>')
        if detail:
            A(f'<text x="{mid:.1f}" y="{ry + 47}" text-anchor="middle" '
              f'font-family="Consolas, Menlo, monospace" font-size="10.5" '
              f'fill="#475569">{_x(detail)}</text>')

    # footer summary card
    sx = 48
    sw = _W - 96
    A(f'<rect x="{sx}" y="{footer_y}" width="{sw}" height="{footer_h}" rx="14" '
      f'fill="#ffffff" stroke="#e2e8f0" filter="url(#shadow)"/>')
    A(f'<rect x="{sx}" y="{footer_y}" width="7" height="{footer_h}" rx="3.5" '
      f'fill="{outcome_color}"/>')
    d_cards = [("OUTCOME", outcome_text), ("DURATION", f"{d.get('duration_s', 0.0):.2f} s"),
               ("TOOL TIME", f"{d.get('tool_time_ms', 0.0):.2f} ms"),
               ("EVENTS", str(d.get("n_events", 0)))]
    # footer title
    A(f'<text x="{sx + 28}" y="{footer_y + 30}" font-family="Segoe UI, Arial, sans-serif" '
      f'font-size="11" font-weight="800" letter-spacing="1.6" fill="#64748b">RUN SUMMARY</text>')
    A(f'<text x="{sx + 28}" y="{footer_y + 55}" font-family="Segoe UI, Arial, sans-serif" '
      f'font-size="16" font-weight="800" fill="#0f172a">{_x(outcome_text)} - '
      f'{_x(_one_line(d.get("reason") or "no outcome reason recorded", 90))}</text>')
    A(f'<text x="{sx + 28}" y="{footer_y + 77}" font-family="Segoe UI, Arial, sans-serif" '
      f'font-size="12" fill="#475569">Side effects: '
      f'{_x(_one_line(_side_effects_text(d), 125))}</text>')
    integrity = ("closed cleanly (run.end present)" if d.get("complete")
                 else "INCOMPLETE - no run.end recorded")
    A(f'<text x="{sx + 28}" y="{footer_y + 97}" font-family="Segoe UI, Arial, sans-serif" '
      f'font-size="11.5" fill="#64748b">Trace: {_x(integrity)}  |  Verify: '
      f'python -m afr verify {_x(d.get("session", ""))}</text>')
    # right-side compact counters
    cur = sx + sw - 24
    for label, value in reversed(d_cards[1:]):
        A(f'<text x="{cur}" y="{footer_y + 34}" text-anchor="end" '
          f'font-family="Segoe UI, Arial, sans-serif" font-size="9.5" font-weight="700" '
          f'letter-spacing="1.1" fill="#94a3b8">{_x(label)}</text>')
        A(f'<text x="{cur}" y="{footer_y + 55}" text-anchor="end" '
          f'font-family="Segoe UI, Arial, sans-serif" font-size="14" font-weight="800" '
          f'fill="#0f172a">{_x(value)}</text>')
        cur -= 118
    A("</svg>")
    return "\n".join(out)


# ---------------------------------------------------------------- Mermaid


def _mm(value: Any, n: int = 72) -> str:
    s = _one_line(value, n)
    return (s.replace(";", ",").replace("#", "no.").replace("`", "'")
             .replace("|", "/").replace("<", "‹").replace(">", "›")
             .replace('"', "'"))


def build_mermaid(events: List[Event]) -> str:
    """Render the trace as a Mermaid ``sequenceDiagram`` (for docs/PRs)."""
    d = _assemble(events) if events else _assemble([])
    if d.get("empty"):
        return "sequenceDiagram\n    Note over A,W: No events to diagram yet\n"
    outcome_text, _ = _outcome(d)
    rows = _rows(events)
    lines = [
        "sequenceDiagram",
        "    autonumber",
        "    participant A as Agent loop",
        f"    participant M as Model",
        "    participant T as Tools",
        "    participant W as Workspace",
        f"    Note over A,W: session {_mm(d.get('session'), 48)} | {outcome_text} | "
        f"{d.get('duration_s', 0.0):.2f}s",
    ]
    arrows = {
        ("llm", "call"): "->>", ("llm", "return"): "-->>",
        ("call", "call"): "->>", ("ok", "return"): "-->>",
        ("warn", "return"): "-->>", ("err", "return"): "-->>",
        ("effect", "call"): "->>",
    }
    for row in rows:
        if row["kind"] == "step":
            lines.append(f"    Note over A,W: {_mm(row['label'], 30)}")
            continue
        arrow = arrows.get((row["tone"], row.get("pose")), "->>")
        label = _mm(row["title"], 52)
        if row.get("detail"):
            label += " : " + _mm(row["detail"], 56)
        lines.append(f"    {row['src']}{arrow}{row['dst']}: {label}")
    reason = _mm(d.get("reason") or "no outcome reason recorded", 70)
    lines.append(f"    Note over A,W: Outcome {outcome_text} - {reason}")
    lines.append(f"    Note over A,W: Side effects: {_mm(_side_effects_text(d), 90)}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- HTML wrapper


def build_diagram_html(events: List[Event]) -> str:
    """Self-contained HTML page around the SVG diagram (no external assets)."""
    svg = build_svg(events)
    d = _assemble(events) if events else _assemble([])
    title = f"Flight diagram - {d.get('session', 'session')}"
    legend = [
        ("#4f46e5", "LLM turn"), ("#0369a1", "tool call"),
        ("#0e7490", "workspace effect"), ("#059669", "ok return"),
        ("#b45309", "write / shell"), ("#dc2626", "error"),
    ]
    chips = "".join(
        f'<span class="chip"><i style="background:{c}"></i>{_x(label)}</span>'
        for c, label in legend
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_x(title)}</title>
<style>
  :root {{ color-scheme: light; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:#e2e8f0; color:#0f172a;
          font: 14px/1.5 "Segoe UI", system-ui, -apple-system, sans-serif; }}
  .top {{ max-width: 1500px; margin: 22px auto 0; padding: 0 18px;
          display:flex; justify-content:space-between; gap:16px; flex-wrap:wrap; align-items:center; }}
  .brand {{ font-weight:800; letter-spacing:.02em; font-size:16px; }}
  .brand small {{ display:block; font-weight:500; color:#64748b; font-size:12px; }}
  .legend {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .chip {{ display:inline-flex; align-items:center; gap:6px; padding:5px 10px;
           border:1px solid #cbd5e1; border-radius:999px; background:#f8fafc;
           color:#334155; font-size:12px; }}
  .chip i {{ width:8px; height:8px; border-radius:50%; display:inline-block; }}
  .sheet {{ max-width: 1500px; margin: 14px auto 36px; padding: 0 18px; }}
  .canvas {{ background:#f8fafc; border:1px solid #cbd5e1; border-radius:16px;
             box-shadow: 0 16px 40px rgba(15,23,42,.12); overflow:auto; }}
  .canvas svg {{ display:block; width:100%; height:auto; min-width: 1080px; }}
  footer {{ max-width: 1500px; margin: 0 auto 28px; padding: 0 18px;
            color:#64748b; font-size:12px; }}
  @media print {{
    body {{ background:#fff; }}
    .top, footer {{ display:none; }}
    .sheet {{ margin:0; padding:0; max-width:none; }}
    .canvas {{ border:0; box-shadow:none; border-radius:0; overflow:visible; }}
    .canvas svg {{ min-width:0; }}
  }}
</style></head>
<body>
<header class="top">
  <div class="brand">Agent Flight Recorder
    <small>Trace-derived diagram &middot; {_x(d.get('session', 'session'))}</small>
  </div>
  <div class="legend">{chips}</div>
</header>
<main class="sheet"><div class="canvas">{svg}</div></main>
<footer>Generated from trace events only. No calls were executed to build this diagram.</footer>
</body></html>
"""


# ---------------------------------------------------------------- loading / writing


_EMBED_RE = re.compile(r"const\s+TRACE\s*=\s*(\{.*?\});\s*\n", re.S)


def events_from_html(path: str) -> List[Event]:
    """Recover events from a self-contained HTML flight report."""
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    m = _EMBED_RE.search(text)
    if not m:
        raise ValueError(f"{path}: no embedded TRACE payload found")
    import json
    payload = json.loads(m.group(1))
    out: List[Event] = []
    for item in payload.get("events", []):
        raw = item.get("json") if isinstance(item, dict) else None
        if isinstance(raw, dict):
            out.append(Event.from_dict(raw))
    return out


def events_from_source(source: str) -> List[Event]:
    """Load events from a trace.jsonl, a session directory, or report.html."""
    if os.path.isdir(source):
        candidate = os.path.join(source, "trace.jsonl")
        if os.path.isfile(candidate):
            return read_trace(candidate)
        raise FileNotFoundError(f"no trace.jsonl in directory: {source}")
    if not os.path.isfile(source):
        raise FileNotFoundError(f"source not found: {source}")
    lower = source.lower()
    if lower.endswith((".html", ".htm")):
        return events_from_html(source)
    return read_trace(source)


def _resolve_session_ref(store_root: str, ref: str) -> Optional[str]:
    if not os.path.isdir(store_root):
        return None
    candidates = sorted(
        d for d in os.listdir(store_root)
        if d.startswith(ref) and os.path.isdir(os.path.join(store_root, d)))
    if ref in candidates:
        return ref
    if len(candidates) == 1:
        return candidates[0]
    return None


def resolve_events(source: Optional[str] = None, report: Optional[str] = None,
                   session: Optional[str] = None,
                   store: Optional[str] = None) -> List[Event]:
    """Resolve events from --report, --source (or session ref), or --session."""
    from .store import TraceStore
    if report:
        if not os.path.isfile(report):
            raise FileNotFoundError(f"report not found: {report}")
        return events_from_html(report)
    if source:
        if os.path.exists(source):
            return events_from_source(source)
        # Not a path: treat it as a session id / unambiguous prefix.
        store_root = store or os.path.join(os.getcwd(), "trace_store")
        sid = _resolve_session_ref(store_root, source)
        if sid is None:
            raise FileNotFoundError(f"source/report or session not found: {source}")
        return TraceStore(store_root, sid, create=False).read_events()
    if session:
        store_root = store or os.path.join(os.getcwd(), "trace_store")
        sid = _resolve_session_ref(store_root, session)
        if sid is None:
            raise FileNotFoundError(
                f"no session matches {session!r} in {store_root}")
        return TraceStore(store_root, sid, create=False).read_events()
    raise ValueError("provide a trace/report path or a session id")


def default_output(events: List[Event], source: Optional[str], fmt: str) -> str:
    ext = {"svg": "svg", "mermaid": "mmd", "html": "html"}[fmt]
    if source and os.path.isfile(source):
        base = os.path.splitext(os.path.abspath(source))[0]
        return f"{base}.diagram.{ext}"
    sid = events[0].session_id if events else "empty"
    return os.path.join("results", f"diagram-{sid}.{ext}")


def infer_format(out_path: Optional[str], fmt: Optional[str]) -> str:
    if fmt:
        return fmt
    ext = os.path.splitext(out_path or "")[1].lower()
    if ext in (".mmd", ".mermaid"):
        return "mermaid"
    if ext in (".html", ".htm"):
        return "html"
    return "svg"


def write_diagram(events: List[Event], out_path: str,
                  fmt: Optional[str] = None) -> str:
    """Write svg / mermaid / html; format defaults to the output extension."""
    fmt = infer_format(out_path, fmt)
    if fmt == "mermaid":
        body = build_mermaid(events)
    elif fmt == "html":
        body = build_diagram_html(events)
    else:
        body = build_svg(events)
    out = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)
    return out
