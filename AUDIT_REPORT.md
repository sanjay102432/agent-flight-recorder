# Audit & Remediation Report

**Project:** Agent Flight Recorder (`agent-flight-recorder-main`)
**Report date:** 2026-12-31
**Scope:** correctness, integrity, security, reporting, and honesty of claims
**Status:** all reported findings fixed; regression suite 115/115 green on Python 3.9.13 and Python 3.12.10

---

## 1. Executive summary

The first audit found eight real defects: an integrity verifier that passed
missing or tampered files, a prefetch ledger that omitted its own overhead and
could not actually feed a result back to an agent, replay calling interrupted
traces clean, a shell tool overclaimed as a sandbox, unsafe HTML embedding,
multi-tool steps losing calls, and read-only commands creating directories.
A second group of smaller defects surfaced while fixing those.

After those fixes, a live end-to-end agent test (`afr record` → `view` →
`verify` → `replay` → `prefetch`) exposed two more real defects: the manifest
summary always reported `steps: 0` and undercounted events by one (F-11), and
the demo script paired the wrong sessions when both were recorded in the same
second (F-12). Both are fixed below.

Every finding below is **fixed**. All except the script-only F-12 have at
least one **regression test**; F-12 is exercised by `scripts/demo.py` itself.
Runtime behavior is unchanged in shape: Python 3.9+, stdlib only, no new
dependencies. The test suite grew from **80 to 115 tests** (35 new tests, all
passing on Python 3.9 and 3.12). The CLI was also given a one-command agent
test (`flight <agent>`) and a `flight` console entry point.

A new capability was also added: a dependency-free **diagram pipeline**
(`afr diagram`, `scripts/diagram.py`) that turns a trace, session, or an
existing HTML flight report into a professional SVG / Mermaid / HTML sequence
diagram. Sample output: [`examples/diagram-20261231-075114-dec1.svg`](examples/diagram-20261231-075114-dec1.svg)
and the screenshot preview below.

| ID | Finding | Severity | Status |
| --- | --- | --- | --- |
| F-01 | Integrity verification passed missing manifests, never verified `prev_line_hash`, ignored event count | Critical | Fixed |
| F-02 | Replay rated interrupted / headless traces as clean | High | Fixed |
| F-03 | Prefetch was not a usable optimization layer and its ledger omitted overhead and arg matching | Critical | Fixed |
| F-04 | Shell and tools described as "sandboxed"; symlinks could escape the workspace | High | Fixed |
| F-05 | Flight-report HTML was injectable through trace content; terminal/Markdown output unsanitized | High | Fixed |
| F-06 | Multiple tool calls in one step overwrote each other in replay, diff, and report | High | Fixed |
| F-07 | Read-only commands created directories as a side effect of reading | Medium | Fixed |
| F-08 | Verify mode silently skipped tools missing from the registry | Medium | Fixed |
| F-09 | Demo agent reported reaching `max_steps` as success | Medium | Fixed |
| F-10 | Ledger rounding could break `net = saved − wasted − overhead` as displayed | Low | Fixed |
| F-11 | Manifest summary always reported `steps: 0` and `counts.events` excluded `run.end` | Medium | Fixed |
| F-12 | `scripts/demo.py` paired sessions by sorted suffix, producing the wrong agent's report | Medium | Fixed |

**Evidence at a glance**

- `py -3.12 -m pytest tests` → **115 passed**
- `py -3.9 -m pytest tests` → **115 passed**
- `py -3.12 scripts/demo.py` → regenerated traces, reports, diagrams, ledgers
- Live prefetch ledger now reports the truth for the demo workload:
  `saved 3.01 ms − wasted 0.00 ms − overhead 11.05 ms = net −8.04 ms`
  (the old accounting would have claimed `+3.01 ms`).
- Post-fix live agent test (session `20261231-075147-4aa8`): manifest summary
  `steps: 4`, `counts.events: 24`; verify CLEAN (exit 0), replay CLEAN
  (exit 0), verify-mode drift exit 1 (expected, `PLAN.md` was created), live
  prefetch `saved 3.00 − wasted 0.00 − overhead 8.60 = net −5.60 ms`.

---

## 2. How the audit and verification were done

1. **Code review** of `afr/` against the claims in `README.md` and `docs/`.
2. **Targeted reproduction** of each suspected defect (missing files, rehashed
   manifests, interrupted traces, hostile trace text, multi-call steps,
   prefetch overhead, symlink escape).
3. **Fix** at the lowest layer that owns the invariant (store, replay,
   prefetch, report, tools), not in the presentation layer.
4. **Regression test** for each finding, plus end-to-end demo regeneration.
5. **Cross-version run** on Python 3.9.13 and 3.12.10.

The only test that is platform-conditional is the symlink-escape test, which
skips when the OS/account cannot create symlinks; it executed and passed on
this machine.

---

## 3. Findings and remediation

### F-01 — Integrity verification was not fail-closed (Critical)

**Before**

```python
actual = self.read_last_chain_hash()
expected = manifest.get("trace_content_hash")
chain_ok = (actual == expected) if (actual and expected) else True
"ok": monotonic and chain_ok
```

- If `manifest.json` or `trace.jsonl` (or the digest field) was missing,
  `chain_ok` became `True` — a missing manifest verified as clean.
- `prev_line_hash` was written on every line but **never recomputed** during
  verification, so its only protection was the whole-file digest that sat next
  to the trace it was supposed to anchor.
- The manifest's event count was never compared to the trace.
- `ok` did not distinguish "intact" from "closed"; `verify` exited 0 for an
  interrupted session.

**Why it mattered:** the central promise — "prove the record wasn't tampered
with" — did not hold for the most obvious tamper cases.

**Fix** (`afr/store.py`, `afr/cli.py`)

- `_verify_prev_hash_chain()` recomputes `prev_line_hash` for every line from
  the exact raw bytes preceding it (first line must be `null`; blank lines
  still advance the digest).
- Missing manifest/trace/digest is a failure, never a pass.
- Manifest event count must equal the parsed event count (`count_ok`).
- `ok = monotonic_ts and prev_hash_ok and chain_ok and count_ok`.
- `complete` (does `run.end` exist) is reported separately. `afr verify`
  prints `CLEAN`, `INCOMPLETE`, or `FAILED` with reasons, and exits 0 only
  when `ok and complete`.

**Regression tests:** `test_missing_manifest_fails_closed`,
`test_prev_hash_chain_catches_edit_even_with_rehashed_manifest`,
`test_zeroed_prev_hashes_are_rejected`,
`test_manifest_event_count_mismatch_fails`,
`test_closed_clean_trace_passes_all_checks`,
`test_verify_incomplete_is_nonzero`,
`test_verify_reports_bad_prev_hash_and_missing_manifest`.

**Live evidence** — line 2 edited and the manifest digest rewritten to match
the tampered file; the prev-hash chain still catches it:

```
verify tampered
  events 24 | timestamps in order: True | prev-hash chain: False | manifest digest: True | event count: True
  verdict: FAILED - prev_line_hash chain broken        (exit code 1)
```

Clean bundled session: `... prev-hash chain: True | manifest digest: True |
event count: True` → `verdict: CLEAN`, exit code 0.

---

### F-02 — Replay rated interrupted traces clean (High)

**Before:** `ok` was `deviations == 0`. Missing `run.start`/`run.end` only
produced a note; the CLI still printed `CLEAN` and exited 0. A failed demo
run also closed with `ok=True` when `max_steps` was reached.

**Fix**

- `ReplayReport.trace_ok` is set `False` when `run.start` or `run.end` is
  missing; `ok = deviations == 0 and trace_ok`.
- CLI prints `INCOMPLETE - the trace is not a closed run` and exits 1.
- JSON report exposes `trace_ok`.
- `afr/demo_agent.py` marks `max_steps` termination as `ok=False`,
  `final="(max_steps reached)"` and closes the run with `ok=False`.

**Regression test:** `test_interrupted_trace_is_not_ok`.

---

### F-03 — Prefetch was not an optimization layer, and the ledger flattered it (Critical)

**Before**

- `speculate()` started its timer *after* `ShadowWorkspace` had copied the
  workspace and after the shadow registry was built. For small reads the copy
  is the dominant cost; it was invisible to the ledger.
- There was no API to feed a speculative result back to an agent — the engine
  could only evaluate offline — so it could not actually save latency.
- Live mode counted a "hit" when the tool *name* matched. It did not check
  args, did not require the shadow run to succeed, and never charged the cost
  of successful speculations.
- `net_ms = saved_ms - wasted_ms`; offline mode was not labelled a forecast.

**Fix** (`afr/prefetch.py`)

- **Timer covers the whole speculation**: workspace copy → shadow registry →
  tool execution.
- **Real cache seam**: `prefetch_next(history, args_by_tool)` runs and caches
  one speculation; `consume(tool, args)` returns it only on exact tool +
  canonical-JSON args match. A mismatching call clears the cache, so a stale
  result is never reused. `ShadowResult` carries its `args`.
- **Live accounting is measured and strict**:
  - hit = same tool **and** same args **and** `sr.ok`;
  - `saved_ms` = recorded duration of the real call on hits;
  - `overhead_ms` = measured speculation cost on hits;
  - `wasted_ms` = measured cost of misses (wrong tool, wrong args, or failed
    shadow run);
  - `unmeasured_misses` counts misses with no plausible args (no invented cost);
  - `net_ms = saved_ms − wasted_ms − overhead_ms`, computed from the rounded
    published fields so the printed identity holds exactly;
  - per-tool buckets now include `overhead_ms`.
- **Offline is explicitly a forecast**: tool-name matching only,
  `overhead_ms = 0`, `wasted_ms = 0`, and an `accounting` string states that
  overhead was not measured.

**Regression tests:** `test_prefetch_next_caches_and_consume_requires_exact_args`,
`test_live_ledger_measures_hit_overhead_and_subtracts_it`,
`test_offline_ledger_is_explicitly_a_forecast` (existing shadow-isolation and
safety-gate tests still pass).

**Before/after accounting on the bundled demo**

| Ledger | saved_ms | wasted_ms | overhead_ms | net_ms (old formula) | net_ms (new formula) |
| --- | --- | --- | --- | --- | --- |
| Old live, Oct 2026 demo | 2.63 | 0.00 | not measured | **+2.63** (claimed) | — |
| New live, 2026-12-31 demo | 3.01 | 0.00 | 11.05 | would be +3.01 | **−8.04** (measured) |
| New offline forecast | 3.89 | 0.00 | 0.0 (not measured) | +3.89 | +3.89 (labelled forecast) |

The numbers are wall-clock and will differ per machine and run; the point is
the sign and the disclosure. For the tiny demo workload the workspace copy
costs more than the read saves, and the ledger now says so. Full accounting
is in [`docs/cost-model.md`](docs/cost-model.md).

---

### F-04 — Shell / sandbox overclaims and a symlink escape (High)

**Before**

- `README.md` and docstrings described the standard tools as "sandboxed".
- `shell` only started in the workspace (`cwd=...`); nothing contained it.
  The receipt did not say so.
- `resolve_under_root()` checked only the lexical normalized path, so a
  symlink inside the workspace could point at a file outside it and `fs.read`
  would follow it.

**Fix**

- `resolve_under_root()` now resolves `realpath` for both root and target and
  compares with `commonpath` using `normcase` (plus a cross-drive guard).
  Filesystem tools can no longer follow a symlink out of the workspace.
- `shell` docstring, receipt, README, and architecture docs now state plainly
  that `cwd` is a starting directory, not containment; the receipt includes
  `"containment": "none"`. It is classed `write` and can never be speculated.
- README's "Honest limits" section documents this next to the coarse-receipt
  limitation.

**Regression tests:** `test_symlink_escape_is_refused` (skips if the platform
cannot create symlinks), existing `test_paths_cannot_escape_workspace`.

---

### F-05 — HTML injection and unsanitized terminal/Markdown output (High)

**Before**

- `build_report()` embedded `json.dumps(...)` raw inside a `<script>` element:
  a response containing `</script><script>…` broke out of the script block.
- The plan list used `row.innerHTML = ...` with unescaped tool names and
  receipt kinds.
- Session id, created timestamp, and verdict were interpolated into HTML
  without escaping.
- Terminal/Markdown reports passed control bytes (including ANSI escapes)
  through; Markdown table cells did not neutralize backticks or pipes.

**Fix** (`afr/report.py`)

- `_script_safe_json()` escapes `<`, `>`, `&`, U+2028, and U+2029; the
  payload remains valid JSON and round-trips to the original text.
- Session id / created / verdict are `html.escape`d.
- Plan rows are built with `document.createElement` + `textContent`; no
  `innerHTML` and no inline style injection.
- `_short()` and `_md_cell()` strip C0 control bytes and DEL (including ANSI
  ESC); Markdown cells escape `\`, `|`, newlines, and convert backticks to
  single quotes so they cannot break out of a code span.
- Plan rows carry the result `eid` and the HTML click handler targets that
  exact event (also fixes the wrong-event click for multi-call steps).

**Regression tests:** `test_html_report_cannot_be_broken_out_of_by_trace_content`,
`test_terminal_report_strips_escape_control_bytes`; diagram escaping is
covered separately.

---

### F-06 — Multiple tool calls per step were silently lost (High)

**Before:** replay, diff, and report all keyed tool data by `payload.step`.
When an agent issued two tool calls in one loop step, the second overwrote
the first; the report showed only one, diff could not see the other, and the
HTML plan click could select the wrong event.

**Fix**

- `extract_plan()` pairs intents and results FIFO per step, keeps every call
  in event order, and adds `call_index` plus `label` (`1`, `1.2`, `1.3`, …).
  Intent-without-result and result-without-intent are both preserved.
- `digest_steps()` / diff alignment carry `call_index` and labels; drift
  entries and `kept_going` use them.
- `_assemble()` produces one step row per call with `label`, aggregates
  `tool_calls` from results, and handles LLM-only turns; terminal, Markdown,
  and HTML all show the same labels. HTML plan rows now carry `call_index`.
- Verify notes and replay checks use `p.label`.

**Regression tests:** `test_multiple_tool_calls_in_one_step_are_preserved`,
`test_digest_keeps_multiple_calls_in_one_step`,
`test_multiple_calls_in_one_step_show_in_report`.

---

### F-07 — Read-only opens created directories (Medium)

**Before:** `TraceStore(root, session_id)` always ran `os.makedirs` on the
store root and session directory, including from `view`, `verify`, `list`,
and `_load`. Listing could treat files as sessions; an ambiguous prefix check
could match a non-directory.

**Fix**

- `TraceStore(root, session_id, create=False)` creates nothing and raises
  `FileNotFoundError` for a missing session.
- All read paths (`_load`, `verify`, `list`, `diagram`) use `create=False`.
- Session resolution only considers directories; an exact match wins before
  prefix matching; `list` skips non-directories.

**Regression test:** `test_read_only_open_does_not_create_directories`;
CLI matrix covers missing-session handling.

---

### F-08 — Verify mode silently skipped unknown tools (Medium)

**Before:** in `replay --verify`, a tool not present in the rebuild registry
was neither verified nor noted — the run could look fully verified while a
call was ignored.

**Fix:** verify mode adds an explicit note
`step <label>: <tool> is not in the verify registry; skipped`. Unsafe-class
skips keep their policy note.

**Regression test:** `test_verify_reports_unknown_tool_instead_of_silently_skipping`.

---

### F-09 — Demo agent reported max-step termination as success (Medium)

**Before:** `close_run(ok=True, reason="max_steps reached")` and
`outcome["ok"]` stayed true.

**Fix:** `outcome.update(ok=False, final="(max_steps reached)")` and
`close_run(ok=False, ...)`. A recorder that runs out of steps is now visibly
unsuccessful.

---

### F-10 — Displayed ledger identity could fail by rounding (Low)

While stress-running the new live-ledger test, `net_ms` was sometimes off by
0.01 from `saved_ms − wasted_ms − overhead_ms` as printed, because it was
computed from unrounded totals. `net_ms` is now computed from the rounded
published components, and the test was rerun repeatedly (12/12 green).

---

### F-11 — Manifest summary reported `steps: 0` and undercounted events (Medium)

Found during the live agent test.

**Before:** every recorded manifest contained
`"summary": {"counts": {"events": 23, "steps": 0}, "steps": 0, ...}` while
the trace actually had 4 steps and 24 events (the manifest `events` field
itself said 24). `Recorder._steps` was initialised to 0 and never updated,
and `close_run()` built `counts.events` from `read_events()` *before*
`store.close()` appended `run.end`. Any dashboard or downstream tool reading
the summary saw a zero-step run and an event count that disagreed with the
manifest's own `events` field.

**Fix** (`afr/recorder.py`):

- `start_step(step)` records distinct step ids in `_seen_steps` and updates
  `_steps = len(_seen_steps)`.
- `close_run()` sets `counts.events = len(read_events()) + 1` to include the
  `run.end` event appended by `store.close()`.

**Regression test:** `test_close_run_summary_counts_real_steps_and_events`
asserts `summary.steps == counts.steps == 3` and
`counts.events == len(events) == manifest["events"]`.

**Verified live:** the re-run agent session `20261231-075147-4aa8` reports
`summary.steps: 4`, `summary.counts.steps: 4`, `summary.counts.events: 24`,
matching `manifest.events: 24` and the parsed trace length.

---

### F-12 — Demo script generated the wrong agent's report (Medium)

Found by running `scripts/demo.py` after the F-11 fix and inspecting the
generated report, which said `scenario auditor` instead of `planner`.

**Before:** `scripts/demo.py` listed the store, sorted session directory
names, and took `sessions[-2], sessions[-1]` as `(planner, auditor)`.
Session ids are `UTC-stamp + random suffix`, so when both sessions are
created in the same second, sort order is decided by the random suffix and
does not match creation order. The demo then replayed, verified, reported,
and diagrammed the auditor session under the planner's workspace, and diffed
in the wrong direction.

**Fix** (`scripts/demo.py`): each `cmd_record` call is wrapped in a helper
that snapshots the store directory before the call and captures the single
new session directory afterwards; `a` and `b` are those captured ids, not
sorted names. The step banner now correctly says "two agents (planner +
auditor)".

**Verified:** after the fix the generated report is the planner session
(`20261231-075114-dec1`, `scenario planner`, 4 steps, 3 tool calls), the
second session is `20261231-075115-74e6` (`auditor`), and replay, verify,
prefetch, diff, and diagram all use the matching workspace.

---

## 4. New: trace/report → diagram pipeline

A report that cannot be read at a glance is a dump. The diagram pipeline
turns the same trace facts into a four-lifeline sequence diagram.

**Formats**

| Format | Output | Use |
| --- | --- | --- |
| `svg` (default) | script-free vector diagram | docs, slides, print |
| `mermaid` | `sequenceDiagram` source | GitHub Markdown, PRs, wikis |
| `html` | self-contained page wrapping the SVG | sharing / browser |

**Inputs:** an HTML flight report (the embedded trace payload is recovered),
a `trace.jsonl`, a session directory, or a session id/prefix with `--store`.

**Command**

```powershell
python scripts/diagram.py examples/report-20261231-075114-dec1.html
# -> examples/report-...diagram.svg (or -o flight.svg)

python scripts/diagram.py examples/report-20261231-075114-dec1.html -o flight.mmd     # Mermaid
python scripts/diagram.py examples/report-20261231-075114-dec1.html -o flight.html    # standalone page
python -m afr diagram 20261231-075114 --store examples/trace -o results/flight.svg
```

**What the SVG shows**

- Dark header with session id, creation time, agent/provider/model, and four
  stat cards (outcome, steps, tool calls, wall time).
- Four lifelines: **Agent loop → Model → Tools → Workspace**.
- Per-step markers and messages derived strictly from events:
  prompt/response, tool call with args, workspace-effect arrow from receipts
  (`fs_read`, `fs_write`, `shell_execution`), tool return with outcome and
  duration, errors.
- A run-summary card at the bottom: outcome, duration, tool time, event
  count, side effects, completeness, and the verify command.
- Tool intents that never received a result are rendered as an explicit
  `missing result` message instead of disappearing.

**Safety:** every label is HTML-escaped for SVG/HTML; Mermaid labels strip
statement separators (`;`, `#`, angle brackets, backticks). The diagram is
built from events only — it never invents a step or executes anything.

**Sample**

![Flight path diagram preview](examples/diagram-preview.png)

- `examples/diagram-20261231-075114-dec1.svg` (17,414 bytes, vector)
- `examples/diagram-20261231-075114-dec1.html` (19,907 bytes, self-contained)
- `examples/diagram-preview.png` (rendered browser screenshot of the HTML)

**Tests:** 9 new tests in `tests/test_diagram.py` cover lane/step/summary
content, escaping of hostile text (SVG and Mermaid), empty traces, HTML
report round-trip, format inference from the output extension, the CLI from
report and from session id, and sane overall geometry.

---

## 5. Artifacts and changed files

| Path | Change |
| --- | --- |
| `afr/store.py` | read-only open mode; fail-closed verification; prev-hash chain; count/complete checks |
| `afr/cli.py` | read-only loads; verify/incomplete exit behavior; directory-only session candidates; `diagram` command; one-command `test AGENT` / `flight <agent>` shorthand writing report + diagram + trace into one folder |
| `afr/replay.py` | `trace_ok`; multi-call plans with `call_index`/`label`; unknown-tool notes |
| `afr/diff.py` | multi-call digests; labels in drift and alignment |
| `afr/report.py` | multi-call aggregation/labels; script-safe JSON; DOM-built plan rows; escaped metadata; control-byte and Markdown scrubbing; `eid` click targets |
| `afr/prefetch.py` | full speculation timer; `prefetch_next`/`consume` cache seam; strict live hit rules; `overhead_ms`; offline forecast label; rounding fix; updated docstring |
| `afr/tools.py` | `realpath`-based workspace resolution; honest shell docs and `containment: none` receipt |
| `afr/demo_agent.py` | max-step termination is a failure |
| `afr/recorder.py` | `start_step` counts real steps; `close_run` includes `run.end` in `counts.events` (F-11) |
| `afr/diagram.py` | **new** SVG / Mermaid / HTML diagram renderers and input resolvers |
| `scripts/diagram.py` | **new** standalone CLI wrapper for diagrams |
| `scripts/demo.py` | captures each newly recorded session instead of sorting suffixes (F-12); regenerates diagrams too |
| `pyproject.toml` | `flight` console script alongside `afr`; version 0.2.0 |
| `tests/` | 35 new regression tests (total 115), including `tests/test_diagram.py`, the recorder summary test, and one-command agent-test CLI tests |
| `README.md` | updated verification semantics, prefetch accounting, diagram usage, shell limits, `flight` CLI quickstart, test counts |
| `docs/cost-model.md` | rewritten around `saved − wasted − overhead`, new measured demo numbers, hit definition, cache seam |
| `docs/ARCHITECTURE.md` | module descriptions updated for store, tools, recorder, replay, diff, prefetch, report, diagram, CLI, and tests |
| `examples/` | regenerated traces, reports, diagrams, and preview; orphaned old-session report files removed |
| `results/` | regenerated `ledger-offline.json`, `ledger-live.json`, `predictor.json`; live agent-test artifacts under `results/agent-test-*` |

`AUDIT_REPORT.md` (this file) is new.

---

## 6. Verification evidence

### Test suite

```text
py -3.12 -m pytest tests   ->  115 passed in 30.76s
py -3.9  -m pytest tests   ->  115 passed in 31.14s
```

Tests by file:

| File | Tests | Focus |
| --- | --- | --- |
| `test_schema.py` | 13 | AFR-1 event contract |
| `test_store.py` | 14 | append-only store, fail-closed verification, prev-hash chain, count/complete, read-only open |
| `test_recorder.py` | 12 | recording seams, receipts, path + symlink containment, close-run summary counts |
| `test_replay.py` | 9 | deterministic walk, drift, unknown tools, incomplete traces, multi-call steps |
| `test_prefetch.py` | 17 | predictor, shadow gate, cache seam, live overhead accounting, offline forecast |
| `test_diff.py` | 6 | alignment, drift decomposition, multi-call digests |
| `test_report.py` | 13 | terminal/Markdown/HTML parity, HTML safety, control bytes, multi-call labels |
| `test_cli.py` | 20 | command exit codes and output, incomplete verify, `flight <agent>` bundle |
| `test_diagram.py` | 9 | SVG/Mermaid/HTML diagrams, escaping, round-trip, CLI |
| `test_scenarios.py` | 2 | demo scenario storylines |
| **Total** | **115** | |

### End-to-end demo

`py -3.12 scripts/demo.py` ran all nine stages: recorded the planner
(`20261231-075114-dec1`, `examples/ws-run-a`) and the auditor
(`20261231-075115-74e6`, `examples/ws-run-b`), replayed the planner cleanly,
ran verify mode (expected drift: `PLAN.md` was added, exit 1), verified
integrity (CLEAN), priced prefetch offline and live, diffed the plans, and
wrote the Markdown + HTML flight report for the planner plus the SVG + HTML
diagram.

### Live agent test (post-fix)

A fresh agent test was run outside the demo (`scripts/demo.py` artifacts) to
confirm the fixes under the normal user workflow:

```powershell
python -m afr record $env:TEMP\afr-agent-test2\ws --scenario planner --store trace_store
# recorded session 20261231-075147-4aa8
python -m afr view   20261231-075147-4aa8 --store trace_store -o results\agent-test-20261231-075147-4aa8.md --html
python -m afr verify 20261231-075147-4aa8 --store trace_store   # exit 0, CLEAN
python -m afr replay 20261231-075147-4aa8 --store trace_store   # exit 0, CLEAN
python -m afr replay 20261231-075147-4aa8 --store trace_store --verify --workspace $env:TEMP\afr-agent-test2\ws
# exit 1, DRIFT: step 1 fs.list now includes PLAN.md; fs.write skipped by policy (expected)
```

Results: manifest `events: 24`, `summary.steps: 4`, `summary.counts.steps: 4`,
`summary.counts.events: 24`; outcome OK with 4 steps / 3 tool calls; report
shows `created PLAN.md (44 bytes)` and reads of `notes.txt`, `changelog.md`.
Prefetch ledgers on the same session: offline forecast
`saved 3.00, overhead 0.00, net +3.00`; live measured
`saved 3.00, wasted 0.00, overhead 8.60, net −5.60`
(`results/agent-test-20261231-075147-4aa8-ledger-{offline,live}.json`).
The `.md`, `.html`, `.svg`, and both ledgers are in `results/`.

### Tamper reproduction

Copy the bundled session, edit line 2 of `trace.jsonl`, and rewrite
`manifest.json`'s `trace_content_hash` to match. The whole-file digest check
passes; the prev-hash chain fails and `verify` exits 1:

```text
verify tampered
  events 24 | timestamps in order: True | prev-hash chain: False | manifest digest: True | event count: True
  verdict: FAILED - prev_line_hash chain broken
```

### Diagram generation

```text
python scripts/diagram.py examples/report-20261231-075114-dec1.html -o flight.svg   -> 17,414 bytes SVG
python scripts/diagram.py examples/report-20261231-075114-dec1.html -o flight.mmd   -> 1,581 bytes Mermaid
python scripts/diagram.py examples/report-20261231-075114-dec1.html -o flight.html  -> 19,907 bytes HTML
```

---

## 7. Remaining limits and non-goals

These are deliberate boundaries, not hidden defects; they are repeated in
`README.md` and `docs/`.

- **Integrity is tamper-evident, not tamper-proof.** The prev-hash chain,
  manifest digest, count, and timestamp order catch edits, insertions,
  deletions, and reordering that do not rewrite the entire chain and the
  manifest consistently. There is no WORM storage or hardware anchoring.
  A missing manifest/trace fails closed.
- **`shell` is not a sandbox.** It sets `cwd` only; it can read/write anywhere
  the user can and reach the network. Callers who need containment must add
  an OS-level sandbox. Its receipts are coarse (command, cwd, returncode,
  `containment: none`), not a syscall trace.
- **`fs.*` tools are only as strong as their root.** Paths are resolved with
  `realpath` and refused if they leave the root, including via symlinks; the
  process still runs with the user's full OS permissions.
- **Shadow workspaces use `copytree`.** Copy cost is measured and charged in
  live ledgers, which is why the demo's net is negative. Reflinks/overlay
  mounts are a future seam, not implemented.
- **Offline prefetch numbers are forecasts.** Tool-name matching only,
  `overhead_ms = 0`, not measured savings.
- **Live prefetch hits need args.** The predictor predicts tool names; the
  integrator supplies `args_by_tool`. Without plausible args a miss is
  counted as `unmeasured_misses` rather than assigned a fabricated cost.
- **Verify mode is read-only by policy.** Only `read-only`/`pure` tools are
  re-executed; writes/network are skipped with notes; unknown tools are
  skipped with notes; external state may legitimately drift.
- **HTML reports and diagrams are static files.** No live tailing, no server.
- **Demo session ids change on every `scripts/demo.py` run.** The ids in this
  report and the README correspond to the bundled 2026-12-31 run; the
  committed artifacts under `examples/` are that run's outputs.

---

## 8. Reproduce it yourself

```powershell
# from the repository root
python -m pytest tests                           # 115 passed (3.9+)
python scripts/demo.py                           # fresh traces, reports, diagrams, ledgers

# integrity & replay on the bundled trace
python -m afr verify 20261231-075114 --store examples/trace
python -m afr replay 20261231-075114 --store examples/trace

# prefetch: forecast vs measured
python -m afr prefetch 20261231-075114 --store examples/trace --workspace examples/ws-run-a
python -m afr prefetch 20261231-075115-74e6 --store examples/trace --workspace examples/ws-run-b --live

# flight report, then diagram from that report
python -m afr view 20261231-075114 --store examples/trace -o results/sample.md --html
# -> writes results/sample.md and results/sample.html
python scripts/diagram.py results/sample.html -o results/sample.svg
python scripts/diagram.py results/sample.html -o results/sample.mmd
python scripts/diagram.py results/sample.html -o results/sample-page.html --open
```

(If you re-run the demo, use the new session id it prints in place of
`20261231-075114`; short prefixes work when unambiguous.)

---

## 9. Bottom line

- **12 defects fixed** (F-01–F-10 from the audit, F-11–F-12 found by the
  post-fix live agent test); 11 have dedicated regression tests and F-12 is
  exercised by `scripts/demo.py`. Test suite grew 80 → 115, green on Python
  3.9 and 3.12.
- **One-command CLI**: `pip install git+https://github.com/sanjay102432/agent-flight-recorder.git`
  installs `flight`; `flight planner` records the agent, then writes
  `report.md`, `report.html`, `diagram.svg`, and the trace inside
  `workspace/<agent>-<timestamp>/`.
- **The integrity claim is now real**: fail-closed, per-line chain verified
  over raw bytes, manifest digest and count checked, incomplete sessions
  reported distinctly and never rated clean.
- **The prefetch claim is now honest**: a real `prefetch_next`/`consume` seam,
  strict arg-matched hits, and a ledger that charges its own measured
  overhead — even when that makes the demo net negative.
- **The scope claims are now accurate**: `fs.*` resolve symlinks safely;
  `shell` is documented and receipted as uncontained.
- **Reports are safer and more complete**: no script breakout, no DOM
  injection via `innerHTML`, control bytes scrubbed, multi-call steps kept
  and labelled.
- **A professional diagram pipeline exists**: `afr diagram` /
  `scripts/diagram.py` renders any trace or HTML flight report as SVG,
  Mermaid, or a standalone HTML page, demonstrated in `examples/`.
