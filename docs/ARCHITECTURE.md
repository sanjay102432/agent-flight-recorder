# Architecture

This document explains every module in the order data flows through them,
what invariant each is responsible for, and why the seams are where they
are. Read `README.md` first if you just want the tour.

```
what the agent does                 what lands on disk
────────────────────                ─────────────────────
agent loop (any code)
      │  prompt
      ▼
Recorder.llm()          ─────────▶  llm.request   → prompt + sha + provider
      │  response                     llm.response  → text + sha + tokens (FACT)
      │  tool call                    tool.intent   → tool + args + args_sha + safety
      ▼
Recorder.tool_call()    ─────────▶  tool.result   → receipt + result + duration (FACT)
                                           │
                                           ▼
                                    TraceStore        trace.jsonl   (one dir per session)
                                    (append-only)     manifest.json (hashes, completeness)
                                           │
                    ┌──────────────────────┼───────────────────────┐
                    ▼                      ▼                        ▼
              replay.py               diff.py                prefetch.py
            (plan walk,               (alignment of         (NGramPredictor →
             verify mode)              digests per step)     ShadowWorkspace →
                    │                                          cost ledger)
                    └──────────────────────┴───────────────────────┘
                                           ▼
                     report.py (terminal · markdown · HTML) ──▶ diagram.py (SVG · Mermaid · HTML)
```

## Module map

### `afr/schema.py` — the contract (no dependencies)

Defines **AFR-1**: the closed set of event types, their required payload
fields, the validation rules, and read/write helpers. Everything imports
this module; it must never import anything else (no cycles).

Invariants owned here:

- event envelope: `v`, `type`, `ts_ns`, `eid`, `run_id`, `session_id`,
  `depth`, `payload`;
- `validate()` is the single gate — unknown types, non-int timestamps,
  missing required fields → `SchemaError` *at write time*;
- `text_sha256()` is the 16-hex-truncation used everywhere else
  (`result_sha`, `args_sha`, `prompt_sha`, `response_sha`);
- `check_monotonic()` only as a helper; the store re-verifies on load.

### `afr/store.py` — the append-only file layer

One session per directory, `trace.jsonl` + `manifest.json`.

- `append()` validates, hashes, and writes **immediately** (no batch,
  no flush interval): crash mid-run leaves a readable prefix;
- every line embeds `prev_line_hash`, the 16-hex digest of the exact raw
  bytes preceding it. `verify_integrity()` recomputes the whole chain from
  the raw file and reports `prev_hash_ok`; the manifest's whole-file
  `trace_content_hash` is checked separately as `chain_ok`, and the
  manifest's event count as `count_ok`. `ok` is the conjunction of
  monotonic timestamps, the prev-hash chain, the manifest digest, and the
  count — and **fails closed** when the manifest or trace is missing;
- `complete` is reported separately from `ok`: an intact trace with no
  `run.end` is `ok=True, complete=False` (the CLI prints `INCOMPLETE` and
  exits 1);
- reopening an existing session (e.g. after a crash) runs `read_events()`
  to get the true count, then *merges* the old manifest instead of
  clobbering it (`complete: true` survives; a regression test covers it);
- `TraceStore(root, session_id, create=False)` is a true read-only open:
  it creates no root or session directory and raises `FileNotFoundError`
  when the session directory is absent;
- `close()` appends `run.end`, flips the manifest's `complete` bit, and
  embeds a `summary`.

Why JSONL: append-only safety, grep/jq ergonomics, trivial hash-chaining.
SQLite would be safer for trillion-event corpora; agent sessions top out
at thousands of events, and grep-ability beats indexes at this scale.

### `afr/tools.py` — the safety taxonomy + root-resolved filesystem tools

The taxonomy is the system's load-bearing safety element:

- every tool registered with exactly one class
  (`read-only`/`pure`/`write`/`network`/`dangerous`);
- `SPECULATIVE_CLASSES = {read-only, pure}` is the only gate the prefetch
  engine obeys — re-checked at call time, not just at construction;
- re-registering the same name with a changed class **raises**;
- the `resolve_under_root()` helper uses `os.path.realpath()` on both
  root and target and forbids absolute paths, `..` escapes, and symlink
  escapes out of the workspace; `fs.*` tools all use it;
- `shell` sets `cwd` to the workspace but performs **no containment**:
  the command can read/write anywhere the user can and reach the network.
  Its receipt records `command`, `cwd`, `returncode`, and
  `"containment": "none"`. It is classed `write` and is never eligible
  for speculation. Callers who need containment must provide their own
  OS-level sandbox.

### `afr/recorder.py` — the recording seam

`Recorder` wraps the two side-effectful surfaces of an agent loop:

- `llm(fn, step, prompt)` records `llm.request` + `llm.response` before
  returning. The Recorder **still allows the test to see the model in
  offline tests**: responses are plain text, produced by *your* `fn`
  (a real provider, a mock, a human). No network knowledge inside AFR.
- `tool_call(step, name, args)` records `tool.intent` → executes →
  records `tool.result`. Exceptions are recorded as results with
  `ok=false` and re-raised as `ToolExecutionError` (tool errors are
  facts, and the loop must be able to react).
- `start_step` / `end_step` bracket each iteration; `open_run` /
  `close_run` produce the run envelope. `start_step` tracks distinct step
  ids so the manifest summary reports real step counts, and `close_run`
  counts the `run.end` event it is about to append, keeping
  `summary.counts.events` equal to `manifest.events` and the parsed trace
  length.

Receipt sources: filesystem tools return dedicated receipts (`fs_read`,
`fs_write` with `existed_before`, byte counts); the `shell` tool returns
`shell_execution` with cwd/command/returncode and
`containment: "none"` — coarse by design and documented as such (the
*whole* FS diff catches material side effects). Multiple tool calls may
share one `step`; replay, diff, and report all keep them in event order
and label additional calls `step.2`, `step.3`, and so on.

### `afr/replay.py` — the deterministic walk

`extract_plan()` compresses the flat event list into one `StepPlan` per
tool call, in event order (tool, args, receipt, result, response).
Multiple tool calls sharing one `payload.step` are kept and carry a
`call_index` plus a `label` (`1`, then `1.2`, `1.3`, ...). `replay()`
walks the plan in two modes:

- **recorded (default)**: executes nothing. Breaks (intent with no
  result) are reported, never papered over.
- **verify**: additionally re-executes *only* tools whose live class is
  in `SPECULATIVE_CLASSES`, compares canonical results to the recorded
  ones, and counts each mismatch as a deviation with a note quoting both
  values. Write/network tools are skipped with an explanatory note; a
  tool that is not in the verify registry at all gets its own note
  instead of being silently ignored.

`trace_ok` records whether the trace actually contains `run.start` and
`run.end`. `ok` is `deviations == 0 and trace_ok`: a clean-looking plan
inside an interrupted or headless trace is **not** rated clean, and the
CLI prints `INCOMPLETE` and exits 1. `deviations` and `verified_calls`
remain the headline counters.

### `afr/diff.py` — the plan-diff machinery

- `digest_steps()` reduces each tool call to `(step, call_index, tool,
  args_sha, result_sha, response_sha)`, keeping every call when a step
  contains several;
- `diff_sessions()` aligns two digest sequences on the **tool name**
  (SequenceMatcher), then reports inside each aligned match:
  `arg_drifts` (same tool, different args) and `result_drifts` (same
  tool+args, different result);
- `similarity` = matched steps / max(lenA, lenB).

Aligning *only* on tool names is deliberate: if the alignment signal
included result hashes, any workspace change (a file existed, a listing
grew) would register as a plan change and make every review noisy.

### `afr/prefetch.py` — the speculative engine (see docs/cost-model.md)

- `NGramPredictor`: order-2 Markov counts over tool names with an
  order-1 fallback; `predict/observe` interface so heavier predictors
  slot in behind the same contract; disk-loadable;
- `ShadowWorkspace`: per-speculation copytree; deleted on exit; the only
  way shadow code touches "the workspace" is through a *shadow registry*;
- `PrefetchEngine`:
  - `allowed` = frozen frozenset from the taxonomy at construction;
  - `predict_next(history)` silently refuses unsafe top guesses
    (returns None) but will consider lower-ranked *safe* tools;
  - `speculate(tool,args)` = shadow **registry minted inside the
    sandbox**, class re-checked; the timer covers the **whole**
    speculation — `ShadowWorkspace` copy + registry construction +
    tool execution. Result or error is returned;
  - `prefetch_next(history, args_by_tool)` runs one speculation and
    caches it; `consume(tool, args)` returns that `ShadowResult` only on
    exact tool + canonical-args match and **clears the cache on any
    mismatch**, so a stale result for different args can never be
    reused;
  - `evaluate(events, live=...)` produces the **cost ledger**:
    - *offline* (default): a forecast from recorded tool names and
      recorded hit durations; `overhead_ms = 0`, `wasted_ms = 0`, and an
      explicit `accounting` string says overhead was not measured;
    - *live*: really shadow-executes each prediction with plausible args
      from the trace and times it. A hit requires same tool + same args
      + successful shadow run. `saved_ms` is the recorded hit latency,
      `overhead_ms` is the measured speculation cost on hits, and
      `wasted_ms` is the measured cost of misses. `unmeasured_misses`
      counts misses where no plausible args were known;
    - `net_ms = saved_ms - wasted_ms - overhead_ms` in both modes
      (the offline mode's zeros make it an upper-bound forecast).
  - per-tool buckets carry `hit`, `miss`, `saved_ms`, `wasted_ms`, and
    `overhead_ms`; unsafe top guesses are counted in `refusals`.
- The ledger is JSON, saved with `save_ledger()`, and is exactly the
  artifact the cost model doc publishes.

Failure bookkeeping: refusals (the predictor guessed an unsafe tool) are
recorded per evaluation, so "how often did the safety gate matter?" is a
number, not an anecdote.

### `afr/report.py` — the flight report, three forms, one digest

- new `_assemble()` reduces the events to plain display facts once; the
  terminal, markdown, and HTML renderers eat the same digest, so the
  three forms cannot disagree;
- `build_terminal_report()` — a plain-text receipt table for the console
  (outcome, per-step args/receipts/results, side effects, errors);
- `build_markdown_report()` — the same facts as an `## At a glance`,
  a step table with receipts, side effects, an error table, and the
  verify/diff commands to re-check every claim;
- multiple tool calls in one step are aggregated and labelled
  `step` / `step.2` consistently across all three forms;
- `_digest()` + HTML template remain the self-contained browser report:
  no CDN, no fetch, no build step; the payload is embedded as
  script-safe JSON (`<`, `>`, `&`, U+2028/2029 escaped), metadata fields
  are HTML-escaped, and plan rows are built with DOM `textContent`, never
  `innerHTML`;
- untrusted terminal/Markdown text has control bytes (including ANSI
  escapes) stripped, and Markdown table cells neutralize pipes, backticks
  and newlines;
- color mapping: LLM turns = blue lane; tool results colored by safety
  (`unsafe` class when safety ≠ read-only), errors red; plan rows list
  receipt kinds beneath each step and carry the result `eid` as their
  click target.

### `afr/diagram.py` — trace to diagram, three formats

- `build_svg(events)` — a print-friendly, script-free SVG sequence
  diagram with four lifelines (agent loop, model, tools, workspace),
  step markers, messages derived from events, and a run-summary footer;
- `build_mermaid(events)` — a Mermaid `sequenceDiagram` for docs/PRs;
- `build_diagram_html(events)` — a self-contained HTML page wrapping the
  SVG with a legend and print styles;
- all labels are HTML-escaped in SVG/HTML; Mermaid labels strip statement
  separators (`;`, `#`, `<`, `>`, backticks). A tool intent with no
  recorded result is rendered as an explicit `missing result` message
  rather than dropped;
- `events_from_html(path)` recovers events from an existing HTML flight
  report; `events_from_source()` accepts `trace.jsonl`, a session
  directory, or an HTML report; `resolve_events()` also resolves a
  session id/prefix against a trace store (read-only open).

### `afr/cli.py` — commands and identity plumbing

`test AGENT [-o DIR]` (also available as the shorthand `flight <agent>`)
records the scripted agent, verifies its trace, and writes a self-contained
run folder (default `./workspace/<agent>-<timestamp>/`) containing the agent
workspace, `report.md`, `report.html`, `diagram.svg`, and `trace_store/`.
The package installs both `flight` and `afr` as console scripts.
Other subcommands: `record`, `replay [--verify]`, `verify`, `list`, `prefetch
[--live] [--train] [--out]`, `diff [--json]`,
`view [-o] [--html] [--open]` (default = terminal report on stdout +
markdown file on disk; `-o path.html` falls through to the HTML report),
and `diagram [--report | --session | SOURCE] [-o] [--format svg|mermaid|html]`.
Session references accept exact ids or unambiguous prefixes (only
directories count as candidates). All read-only commands open the store
with `create=False`, so inspecting a trace never creates directories.
`verify` exits 0 only when the trace is both intact (`ok`) and closed
(`complete`); an intact but interrupted trace prints `INCOMPLETE` and
exits 1. `main()` maps command exit codes (0 clean, 1 negative forensic
verdict / drift / incomplete, 2 bad input) so shell scripts can branch on
the verdict.

## Design decisions and their price

| Decision | Reason | Paid cost |
| --- | --- | --- |
| JSONL over SQLite | append-only + grep-able + hash-chain simple | no random access; index scanning is O(N) |
| Inlined receipts inline results | self-contained steps for replay/diff | big tool outputs bloat lines; truncate heads at copy-time reads |
| 16-hex hashes | short, stable, grep-able | theoretical collisions; fine per-machine-scale workloads |
| Toolkit register-time class lock | registration bug, not runtime race | tool surface must be declared per workspace |
| Tool *factory* for shadow execution | restores workspace-root binding in the shadow copy | custom tools must resolve paths under the root they are given; that binding is the isolation boundary, not an OS sandbox |
| Predictor = n-gram | decision cost in µs, honest train-from-trace story | misses complex, tool-rich loops |
| HTML report over dashboard app | one file, no server, no live deps | no live tailing; sampling via CLI export only |
| SVG/diagram over image export | vector, diffable, dependency-free, printable | no interactive pan/zoom; HTML wrapper adds scroll only |
| Fail-closed verification | a missing manifest must never read as clean | a deleted manifest is indistinguishable from a lost one (both fail) |

## Test layout (what is enforced where)

| Test file | Enforces |
| --- | --- |
| `test_schema.py` | AFR-1 contract: required fields, types, round-trips, ASCII JSON |
| `test_store.py` | append-only, eid sequencing, manifest merge on reopen, fail-closed verification (missing manifest, rehashed-manifest tamper caught by prev hash, zeroed prev hashes, count mismatch), read-only open creates nothing |
| `test_recorder.py` | intent/result pairing, receipts (existed_before), error-as-fact, path containment, symlink escape refused, close-run summary step/event counts |
| `test_replay.py` | recorded walk clean, verify drift bites (two honest drifts), unsafe skips + unknown tools visible, interrupted trace not ok, multi-call steps preserved |
| `test_prefetch.py` | predictor math + persistence, shadow isolation (files vanish), refusal of write/unregistered, cache exact-args match + clear on mismatch, live overhead/net formula, offline forecast flag, serializable ledger |
| `test_diff.py` | tool-name alignment, arg/result drift, similarity, kept-going, multi-call digests |
| `test_report.py` | terminal + markdown + HTML reports from the trace alone (shared digest, stable on empty traces), script-safe HTML embedding, control-byte scrubbing, multi-call labels |
| `test_cli.py` | command matrix exit codes incl. tamper and incomplete verify → non-zero; one-command `flight <agent>` bundle contents, default workspace output, failing-agent exit 1, unknown-agent exit 2, help text |
| `test_diagram.py` | SVG content/geometry, escaping, empty trace, Mermaid, HTML report round-trip, format inference, CLI diagram |
| `test_scenarios.py` | the builder scenario's read bias and the write refusal that follows |
