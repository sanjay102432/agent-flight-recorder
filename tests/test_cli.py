import json
import os

from afr.cli import main


def _first_dir(root: str) -> str:
    return sorted(os.listdir(root))[-1]


# -- record ----------------------------------------------------------------

def test_record_creates_complete_session(tmp_path):
    rc = main(["record", str(tmp_path / "ws"), "--scenario", "planner",
               "--store", str(tmp_path / "store")])
    assert rc == 0
    store_root = str(tmp_path / "store")
    sid = _first_dir(store_root)
    assert os.path.exists(os.path.join(store_root, sid, "trace.jsonl"))
    assert os.path.exists(os.path.join(store_root, sid, "manifest.json"))


def test_record_failing_scenario_exits_nonzero(tmp_path):
    rc = main(["record", str(tmp_path / "ws"), "--scenario", "failing",
               "--store", str(tmp_path / "store")])
    assert rc == 1   # tool error inside the recorded run -- CLI reflects it


# -- replay / verify ---------------------------------------------------------

def test_replay_recorded_mode(tmp_path):
    store = str(tmp_path / "store")
    main(["record", str(tmp_path / "ws"), "--scenario", "planner", "--store", store])
    rc = main(["replay", _first_dir(store), "--store", store])
    assert rc == 0


def test_replay_verify_detects_drift(tmp_path, capsys):
    store = str(tmp_path / "store")
    ws = str(tmp_path / "ws")
    main(["record", ws, "--scenario", "planner", "--store", store])
    with open(os.path.join(ws, "notes.txt"), "a", encoding="utf-8") as f:
        f.write("changed later\n")
    rc = main(["replay", _first_dir(store), "--verify", "--store", store, "--workspace", ws])
    assert rc == 1
    out = capsys.readouterr().out
    report = json.loads(out[out.index("{"): out.rindex("}") + 1])
    assert report["deviations"] >= 1


def test_verify_report_tamper(tmp_path, monkeypatch):
    store = str(tmp_path / "store")
    main(["record", str(tmp_path / "ws"), "--scenario", "auditor", "--store", store])
    sid = _first_dir(store)
    assert main(["verify", sid, "--store", store]) == 0
    path = os.path.join(store, sid, "trace.jsonl")
    with open(path, "a", encoding="utf-8") as f:          # roll-on tamper: add to manifest hash source
        f.write('{"junk": 1}\n')
    # ...which breaks chain because content hash != manifest's recorded one
    assert main(["verify", sid, "--store", store]) == 1


def test_verify_incomplete_is_nonzero(tmp_path):
    from afr.store import TraceStore
    store_root = str(tmp_path / "store")
    st = TraceStore(store_root, "incomplete-1")
    st.append("run.start", {"agent": {"name": "x"}, "mode": "record"})
    assert main(["verify", "incomplete-1", "--store", store_root]) == 1


def test_verify_reports_bad_prev_hash_and_missing_manifest(tmp_path, capsys):
    store = str(tmp_path / "store")
    main(["record", str(tmp_path / "ws"), "--scenario", "planner", "--store", store])
    sid = _first_dir(store)
    path = os.path.join(store, sid, "manifest.json")
    os.remove(path)
    assert main(["verify", sid, "--store", store]) == 1
    out = capsys.readouterr().out
    assert "manifest digest: False" in out


def test_list(tmp_path, capsys):
    store = str(tmp_path / "store")
    main(["record", str(tmp_path / "ws"), "--scenario", "auditor", "--store", store])
    assert main(["list", "--store", store]) == 0
    out = capsys.readouterr().out
    assert "complete" in out


# -- prefetch ----------------------------------------------------------------

def test_prefetch_ledger_written(tmp_path):
    store = str(tmp_path / "store")
    main(["record", str(tmp_path / "ws"), "--scenario", "planner", "--store", store])
    out = str(tmp_path / "ledger.json")
    rc = main(["prefetch", _first_dir(store), "--store", store,
               "--workspace", str(tmp_path / "ws"), "--out", out,
               "--train", str(tmp_path / "model.json")])
    assert rc == 0
    ledger = json.load(open(out, encoding="utf-8"))
    assert "hit_rate" in ledger and ledger["mode"] == "offline"


def test_prefetch_refuses_missing_session(tmp_path, capsys):
    rc = main(["prefetch", "ghost", "--store", str(tmp_path / "store"),
               "--workspace", str(tmp_path / "ws")])
    assert rc == 2
    err = capsys.readouterr().err
    assert "no session matches" in err


# -- diff ---------------------------------------------------------------------

def test_diff_pairs(tmp_path, capsys):
    store = str(tmp_path / "store")
    main(["record", str(tmp_path / "ws"), "--scenario", "planner", "--store", store])
    main(["record", str(tmp_path / "ws"), "--scenario", "auditor", "--store", store])
    dirs = sorted(os.listdir(store))
    rc = main(["diff", dirs[0], dirs[1], "--store", store, "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    parsed = json.loads(out[out.index("{"):])
    assert "similarity" in parsed


# -- view ---------------------------------------------------------------------

def test_view_writes_report(tmp_path):
    store = str(tmp_path / "store")
    main(["record", str(tmp_path / "ws"), "--scenario", "planner", "--store", store])
    out = str(tmp_path / "report.html")
    rc = main(["view", _first_dir(store), "--store", store, "-o", out])
    assert rc == 0 and os.path.exists(out)


def test_view_writes_markdown_and_prints_terminal(tmp_path, capsys):
    store = str(tmp_path / "store")
    ws = str(tmp_path / "ws")
    main(["record", ws, "--scenario", "planner", "--store", store])
    sid = _first_dir(store)
    out_md = str(tmp_path / "out" / "report.md")
    rc = main(["view", sid, "--store", store, "-o", out_md])
    assert rc == 0
    term = capsys.readouterr().out
    assert "AGENT FLIGHT REPORT" in term            # terminal form on stdout
    body = open(out_md, encoding="utf-8").read()    # markdown file on disk
    assert "## At a glance" in body
    assert sid in body


def test_view_writes_html_alongside_markdown(tmp_path):
    store = str(tmp_path / "store")
    main(["record", str(tmp_path / "ws"), "--scenario", "planner", "--store", store])
    out_md = str(tmp_path / "report.md")
    rc = main(["view", _first_dir(store), "--store", store, "-o", out_md, "--html"])
    assert rc == 0
    assert os.path.exists(out_md)
    assert os.path.exists(str(tmp_path / "report.html"))


# -- flight <agent>: one-command agent test ----------------------------------

def test_agent_shorthand_writes_report_bundle(tmp_path, capsys):
    run = tmp_path / "run"
    rc = main(["planner", "-o", str(run)])
    assert rc == 0
    for rel in ("report.md", "report.html", "diagram.svg",
                os.path.join("workspace", "PLAN.md")):
        assert (run / rel).exists(), rel
    md = (run / "report.md").read_text(encoding="utf-8")
    assert "scenario `planner`" in md and "**created** `PLAN.md`" in md
    out = capsys.readouterr().out
    assert "flight test  agent=planner" in out
    assert "integrity: CLEAN" in out
    # Trace lives inside the run folder; the manifest summary counts real work.
    sessions = os.listdir(run / "trace_store")
    assert len(sessions) == 1
    manifest = json.loads(
        (run / "trace_store" / sessions[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["summary"]["steps"] == 4
    assert manifest["summary"]["counts"]["steps"] == 4
    assert manifest["summary"]["counts"]["events"] == manifest["events"] == 24


def test_agent_explicit_test_subcommand_auditor(tmp_path):
    run = tmp_path / "aud"
    rc = main(["test", "auditor", "--out", str(run)])
    assert rc == 0
    md = (run / "report.md").read_text(encoding="utf-8")
    assert "scenario `auditor`" in md
    assert (run / "report.html").exists() and (run / "diagram.svg").exists()


def test_agent_failing_writes_report_and_exits_nonzero(tmp_path):
    run = tmp_path / "fail"
    rc = main(["failing", "-o", str(run)])
    assert rc == 1
    assert (run / "report.md").exists() and (run / "report.html").exists()
    md = (run / "report.md").read_text(encoding="utf-8")
    assert "**FAILED**" in md


def test_agent_default_folder_is_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rc = main(["builder"])
    assert rc == 0
    runs = list((tmp_path / "workspace").iterdir())
    assert len(runs) == 1
    assert runs[0].name.startswith("builder-")
    assert (runs[0] / "report.md").exists()
    assert (runs[0] / "workspace" / "digest" / "report.md").exists()
    assert (runs[0] / "trace_store").is_dir()


def test_test_unknown_agent_is_bad_input(tmp_path, capsys):
    rc = main(["test", "ghost", "-o", str(tmp_path / "x")])
    assert rc == 2
    assert "unknown agent" in capsys.readouterr().err


def test_help_lists_quickstart_and_agents():
    from afr.cli import build_parser
    text = build_parser(prog="flight").format_help()
    assert "flight planner" in text
    assert "planner, auditor, builder, failing" in text
    assert "test" in text and "diagram" in text
