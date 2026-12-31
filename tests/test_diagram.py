"""Diagram renderers: SVG, Mermaid, HTML wrapper, and report -> diagram input."""
import json
import os
import re

from afr.cli import main
from afr.diagram import (
    build_diagram_html, build_mermaid, build_svg, events_from_html,
    write_diagram,
)
from afr.report import build_report
from afr.schema import Event, LLM_RESPONSE


def test_svg_contains_lanes_steps_and_summary(recorded_session):
    store, _rec, _ws = recorded_session
    svg = build_svg(store.read_events())
    assert svg.startswith("<svg")
    for needle in ("AGENT LOOP", "MODEL", "TOOLS", "WORKSPACE", "STEP 1",
                   "fs.read", "RUN SUMMARY", "OUTCOME"):
        assert needle in svg
    assert "http://" not in svg.replace("http://www.w3.org/2000/svg", "")


def test_diagram_svg_escapes_untrusted_text():
    payload = '</text><script>alert(1)</script><svg onload="x">'
    ev = Event(type=LLM_RESPONSE, ts_ns=1, eid="e000001", run_id="r0",
               session_id="s", payload={"step": 1, "response": payload})
    svg = build_svg([ev])
    assert "<script>" not in svg
    assert "<svg onload" not in svg
    assert "&lt;svg onload=&quot;x&quot;&gt;" in svg
    html = build_diagram_html([ev])
    assert "</script><script>" not in html
    assert "<svg onload" not in html


def test_empty_trace_diagram_is_stable():
    assert "No events to diagram" in build_svg([])
    assert "No events to diagram" in build_mermaid([])
    assert "No events to diagram" in build_diagram_html([])


def test_mermaid_sequence_and_escaping(recorded_session):
    store, _rec, _ws = recorded_session
    mmd = build_mermaid(store.read_events())
    assert mmd.startswith("sequenceDiagram")
    assert "participant A as Agent loop" in mmd
    assert "A->>T: fs.read" in mmd
    assert "T-->>A: ok" in mmd
    assert "Note over A,W: Outcome OK" in mmd
    # labels never inject Mermaid statement separators
    bad = Event(type=LLM_RESPONSE, ts_ns=1, eid="e000001", run_id="r0",
                session_id="s", payload={"step": 1, "response": "x; DROP"})
    assert "; DROP" not in build_mermaid([bad])


def test_events_from_html_report_round_trip(recorded_session, tmp_path):
    store, _rec, _ws = recorded_session
    events = store.read_events()
    path = tmp_path / "report.html"
    path.write_text(build_report(events), encoding="utf-8")
    loaded = events_from_html(str(path))
    assert [e.to_dict() for e in loaded] == [e.to_dict() for e in events]


def test_write_diagram_infers_format_from_extension(recorded_session, tmp_path):
    store, _rec, _ws = recorded_session
    events = store.read_events()
    svg = write_diagram(events, str(tmp_path / "d.svg"))
    mmd = write_diagram(events, str(tmp_path / "d.mmd"))
    page = write_diagram(events, str(tmp_path / "d.html"))
    assert open(svg, encoding="utf-8").read().lstrip().startswith("<svg")
    assert open(mmd, encoding="utf-8").read().startswith("sequenceDiagram")
    assert "<!doctype html>" in open(page, encoding="utf-8").read().lower()


def test_cli_diagram_from_html_report(tmp_path):
    store = str(tmp_path / "store")
    ws = str(tmp_path / "ws")
    main(["record", ws, "--scenario", "planner", "--store", store])
    sid = sorted(os.listdir(store))[-1]
    report = str(tmp_path / "report.html")
    main(["view", sid, "--store", store, "-o", report])
    out = str(tmp_path / "flight.svg")
    assert main(["diagram", report, "-o", out]) == 0
    body = open(out, encoding="utf-8").read()
    assert "<svg" in body and sid in body and "fs.write" in body


def test_cli_diagram_from_session_id(tmp_path, capsys):
    store = str(tmp_path / "store")
    ws = str(tmp_path / "ws")
    main(["record", ws, "--scenario", "auditor", "--store", store])
    sid = sorted(os.listdir(store))[-1]
    out = str(tmp_path / "flight.mmd")
    assert main(["diagram", sid, "--store", store, "-o", out]) == 0
    assert "diagram written:" in capsys.readouterr().out
    assert "sequenceDiagram" in open(out, encoding="utf-8").read()


def test_svg_geometry_stays_positive_for_report(recorded_session):
    store, _rec, _ws = recorded_session
    svg = build_svg(store.read_events())
    m = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg)
    assert m and int(m.group(1)) > 1000 and int(m.group(2)) > 600
