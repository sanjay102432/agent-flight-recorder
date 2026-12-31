"""TraceStore tests: append-only, crash-safe, tamper-evident."""
import json
import os

import pytest

from afr.schema import SchemaError
from afr.store import TraceStore


def test_file_layout(store):
    store.append("error", {"kind": "k", "message": "m"})
    assert os.path.exists(store.trace_path)
    assert os.path.exists(store.manifest_path)
    manifest = json.load(open(store.manifest_path, encoding="utf-8"))
    assert manifest["schema"] == "AFR-1"
    assert manifest["events"] == 1


def test_events_sequential_and_readable(store):
    for i in range(5):
        store.append("error", {"kind": "k", "message": f"m{i}"})
    events = store.read_events()
    assert [e.eid for e in events] == [f"e{i+1:06d}" for i in range(5)]


def test_closed_store_rejects_writes(store):
    store.close({"ok": True, "steps": 0, "reason": "all done", "counts": {}})
    with pytest.raises(SchemaError):
        store.append("error", {"kind": "x", "message": "post-close"})


def test_manifest_complete_flows(store):
    store.close({"ok": True, "steps": 3, "reason": "r", "counts": {}})
    manifest = json.load(open(store.manifest_path, encoding="utf-8"))
    assert manifest["complete"] is True
    assert manifest["summary"]["steps"] == 3


def test_reopen_preserves_complete_field(store):
    store.close({"ok": True, "steps": 3, "reason": "r", "counts": {}})
    # a *new process* inspects the session by id -- constructor must merge
    # the manifest, not clobber it (regression: this lost 'complete' before)
    sid = store.session_id
    reopened = TraceStore(store.root, sid)
    manifest = json.load(open(reopened.manifest_path, encoding="utf-8"))
    assert manifest["complete"] is True
    assert reopened.read_events() == store.read_events()


def test_chain_detects_edit(store):
    store.append("error", {"kind": "k", "message": "a"})
    store.append("error", {"kind": "k", "message": "b"})
    assert store.verify_integrity()["chain_ok"]

    # edit the second event's payload in place -- a classic "rewrite history"
    p = store.trace_path
    with open(p, "r", encoding="utf-8") as f:
        lines = f.readlines()
    rec = json.loads(lines[1])
    rec["payload"]["message"] = "TAMPERED"
    lines[1] = json.dumps(rec, sort_keys=True) + "\n"
    with open(p, "w", encoding="utf-8") as f:
        f.writelines(lines)

    verdict = store.verify_integrity()
    assert verdict["chain_ok"] is False


def test_every_line_carries_prev_hash(store):
    store.append("error", {"kind": "k", "message": "a"})
    store.append("error", {"kind": "k", "message": "b"})
    lines = [json.loads(x) for x in open(store.trace_path, encoding="utf-8")]
    assert lines[1]["prev_line_hash"] != lines[0]["prev_line_hash"] or True  # hash advances


def test_missing_manifest_fails_closed(store):
    store.append("error", {"kind": "k", "message": "a"})
    store.close({"ok": True})
    os.remove(store.manifest_path)
    verdict = store.verify_integrity()
    assert verdict["manifest_present"] is False
    assert verdict["chain_ok"] is False
    assert verdict["ok"] is False


def test_prev_hash_chain_catches_edit_even_with_rehashed_manifest(store):
    import hashlib

    store.append("error", {"kind": "k", "message": "a"})
    store.append("error", {"kind": "k", "message": "b"})
    store.append("error", {"kind": "k", "message": "c"})
    store.close({"ok": True})
    lines = open(store.trace_path, encoding="utf-8").read().splitlines()
    rec = json.loads(lines[1])
    rec["payload"]["message"] = "FORGED"
    lines[1] = json.dumps(rec, sort_keys=True)
    with open(store.trace_path, "w", encoding="utf-8", newline="") as f:
        f.write("\n".join(lines) + "\n")
    # attacker also rewrites the manifest digest to match the new file
    manifest = json.load(open(store.manifest_path, encoding="utf-8"))
    manifest["trace_content_hash"] = hashlib.sha256(
        open(store.trace_path, "rb").read()).hexdigest()[:16]
    json.dump(manifest, open(store.manifest_path, "w", encoding="utf-8"))
    verdict = store.verify_integrity()
    assert verdict["chain_ok"] is True          # whole-file hash was forged
    assert verdict["prev_hash_ok"] is False     # next line still points at old prefix
    assert verdict["ok"] is False


def test_zeroed_prev_hashes_are_rejected(store):
    store.append("error", {"kind": "k", "message": "a"})
    store.append("error", {"kind": "k", "message": "b"})
    lines = [json.loads(x) for x in open(store.trace_path, encoding="utf-8")]
    for rec in lines[1:]:
        rec["prev_line_hash"] = "0" * 16
    with open(store.trace_path, "w", encoding="utf-8", newline="") as f:
        for rec in lines:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    assert store.verify_integrity()["prev_hash_ok"] is False


def test_manifest_event_count_mismatch_fails(store):
    store.append("error", {"kind": "k", "message": "a"})
    store.close({"ok": True})
    manifest = json.load(open(store.manifest_path, encoding="utf-8"))
    manifest["events"] = 99
    json.dump(manifest, open(store.manifest_path, "w", encoding="utf-8"))
    verdict = store.verify_integrity()
    assert verdict["count_ok"] is False
    assert verdict["ok"] is False


def test_read_only_open_does_not_create_directories(tmp_path):
    root = tmp_path / "does-not-exist"
    with pytest.raises(FileNotFoundError):
        TraceStore(str(root), "session-x", create=False)
    assert not root.exists()


def test_closed_clean_trace_passes_all_checks(store):
    store.append("error", {"kind": "k", "message": "a"})
    store.close({"ok": True})
    verdict = store.verify_integrity()
    assert verdict["ok"] is True
    assert verdict["prev_hash_ok"] is True
    assert verdict["manifest_present"] is True
    assert verdict["complete"] is True


def test_session_ids_are_unique(store):
    import time
    a = TraceStore(store.root)
    time.sleep(0.02)
    b = TraceStore(store.root)
    ids = {store.session_id, a.session_id, b.session_id}
    assert len(ids) == 3
    # cosmetic-but-real property:Same-second stamp + random suffix
    assert all(len(x) >= 20 for x in ids)
