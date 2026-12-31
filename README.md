# ⛵ Agent Flight Recorder

**Record your agent as facts, not logs — then replay it, diff it, verify it, and speed it up.**

Receipt-level tracing for AI agents. One append-only file per session.
Zero dependencies. No server. No SDK lock-in. Runs on a plain laptop —
because that's who needed it first.

> Your agent ran for 40 minutes while you were away. It says it finished.
> Someone asks: *which files did it touch, what did the model say at step 12,
> and did the plan change after the model update?*
>
> Logs answer approximately. **A flight recorder answers with receipts.**

---

## What's in the box

| Capability | Command | What you get |
| --- | --- | --- |
| Test an agent | `flight <agent>` | record + verify + report + diagram in one folder (`./workspace/<agent>-<timestamp>/`) |
| Record | `afr record` | a replayable, hash-chained trace of one agent run |
| Report | `afr view` | a human-readable flight report — **on the terminal + as a `.md` file** (+ optional HTML) |
| Diagram | `afr diagram` | turn a trace, session, or HTML report into an SVG / Mermaid / HTML sequence diagram |
| Replay | `afr replay` | re-walk the recorded plan with zero tool or model calls |
| Verify | `afr verify` | fail unless the per-line hash chain, whole-file digest, event count, and manifest all agree |
| Drift-check | `afr replay --verify` | re-run read-only steps against the live workspace; fail if results differ |
| Diff | `afr diff` | align two runs and show exactly where the plan changed |
| Prefetch | `afr prefetch` | an honest cost ledger: saved vs wasted vs measured overhead for anticipatory pre-reading |

---

## Install from GitHub (CLI: `flight`)

```powershell
pip install git+https://github.com/sanjay102432/agent-flight-recorder.git
flight -h              # help + quick start
flight planner         # test the planner agent end-to-end
```

`pip` installs a **`flight`** command (and keeps `afr` as an alias). One
command runs an agent, verifies its trace, and writes everything into a
fresh timestamped folder:

```powershell
flight planner         # or: flight auditor | flight builder | flight failing
# -> workspace/planner-20261231-081500/
#      workspace/          the agent's files (notes.txt, PLAN.md, ...)
#      report.md           readable flight report
#      report.html         self-contained web report
#      diagram.svg         sequence diagram
#      trace_store/<id>/   trace.jsonl + manifest.json
```

`flight failing` still writes the full report, and exits 1 because the agent
run failed. Use `flight test -h` for options: `-o DIR` (explicit output
folder), `-w DIR` (agent workspace), `--store DIR` (trace store). Without
`-o`, every invocation gets its own `workspace/<agent>-<timestamp>/` folder,
so repeat runs never overwrite each other.

Everything runs **fully offline**: the bundled agents use a scripted mock
model, so no API keys and no network are needed.

---

## How to use it — from zero to a full flight report

The steps below work from a source checkout (`git clone ...; cd
agent-flight-recorder`) with `python -m afr ...`; after
`pip install -e .` (or the GitHub install above) the same commands work as
`flight ...`. It takes about two minutes.

### Step 0 — one-time setup

Requirements: **Python 3.9+** and nothing else (stdlib only — no pip install needed).

```powershell
git clone <this-repo>
cd agent-flight-recorder
python -m pytest tests          # sanity check: 115 tests should pass (about 10-30 s)
```

All commands work either as `python -m afr ...` (no install) or as
`afr ...` (after `pip install -e .` if you installed the package).

### Step 1 — Record an agent (one command)

```powershell
python -m afr record my_ws --scenario planner
```

`my_ws` is a tiny workspace directory the recorder seeds with two files
(`notes.txt`, `changelog.md`); the demo agent then *works in it*. The
`planner` scenario is a scripted "model" that behaves like a real
agent: it lists the folder, reads the notes, writes a `PLAN.md`, and
says DONE. Real output:

```
recorded session 20261231-075147-4aa8
  scenario planner  ok=True  steps=4
  agent said: DONE
  trace: D:\...\agent-flight-recorder-main\trace_store\20261231-075147-4aa8\trace.jsonl
  next steps:
    python -m afr view    20261231-075147-4aa8    # flight report on the terminal + a .md file
    python -m afr replay  20261231-075147-4aa8    # re-walk the plan without re-running it
    python -m afr verify  20261231-075147-4aa8    # tamper-evidence check
```

> **Your session id will differ** — it looks like `20261026-103012-9c1a`.
> Copy the one *your* command prints and use it below (a short prefix,
> like `20261231-075147`, works too, as long as it's unambiguous).

On disk you now have:

```
trace_store/
└── 20261231-075147-4aa8/
    ├── trace.jsonl      24 JSON events, one per line, hash-chained
    └── manifest.json    content digest, event count, completeness, summary
```

Two more ready-made scenarios: `python -m afr record my_ws --scenario auditor`
(reads only), `--scenario failing` (intends to read a file that does not
exist — shows how errors are recorded), and `--scenario builder`
(three reads + one write).

### Step 2 — Read the flight report (the main artifact)

```powershell
python -m afr view 20261231-075147-4aa8
```

This prints the **terminal report** and writes the **markdown report**
to `results\report-20261231-075147-4aa8.md`. Real output:

```
==========================================================================
 AGENT FLIGHT REPORT   session 20261231-075147-4aa8
==========================================================================
 agent      demo   (mock-scripted / mock-mini-1)   scenario: planner
 recorded   2026-12-31T07:51:47   (wall time 0.43 s)
 workspace  C:\Users\acer\AppData\Local\Temp\afr-agent-test2\ws
 outcome    OK   --  "agent declared done"
 trace      24 events, closed cleanly (run.end present)
--------------------------------------------------------------------------
 THE PLAN (what actually happened, with the receipts)
--------------------------------------------------------------------------
 step 1  [OK      ] fs.list   (read-only, 1.0 ms)
             args     { rel_dir=. }
             touched  read 2 entries: .\changelog.md, .\notes.txt
             result   changelog.md\nnotes.txt
 step 2  [OK      ] fs.read   (read-only, 3.0 ms)
             args     { rel_path=notes.txt }
             touched  read notes.txt (111 bytes)
             result   q3 dates: release candidate on 14 Aug, retro on 21 Au...
 step 3  [WRITE   ] fs.write   (write, 2.1 ms)
             args     { rel_path=PLAN.md; text=# Plan\n- read notes\n- summarize\...
             touched  created PLAN.md (44 bytes)
             result   wrote 44 chars to PLAN.md
 step 4  [DONE]     no tool call -- model reply: 'DONE'
--------------------------------------------------------------------------
 SIDE EFFECTS
   read        .\changelog.md, .\notes.txt, notes.txt
   created     PLAN.md (44 bytes)
--------------------------------------------------------------------------
 ERRORS              none
 TOOL TIME           6.09 ms across 3 calls   |   llm turns 4
==========================================================================
 check it:  afr verify  20261231-075147-4aa8    # tamper-evidence
            afr diff <other-id> 20261231-075147-4aa8    # compare two runs
==========================================================================
markdown report written: D:\...\results\report-20261231-075147-4aa8.md
```

**How to read it — every line is a fact from the trace:**

- the **header block** is the who/when/where: agent name, model, workspace;
- `[OK]`, `[WRITE]`, `[ERROR]` are the tool's **safety class** and result,
  so unsafe traffic is visible at a glance;
- **touched** is the receipt — what the tool *physically did* (files read,
  bytes written, `created` vs `overwrote`), not just what it claimed;
- **result** is what the tool returned (truncated to one line);
- **SIDE EFFECTS** aggregates the whole run: everything read, everything
  written, shell commands fired;
- **ERRORS** and **TOOL TIME** close the report; the bottom lines hand you
  the exact commands to double-check the report's own claims.

Want the page version too?

```powershell
python -m afr view 20261231-075114-dec1 --html    # + report-....html (next to the .md)
python -m afr view 20261231-075114-dec1 --open    # ...and open it in your browser
```

### Step 3 — What the markdown report looks like

The `.md` file is the same facts, formatted for GitHub, PRs, and email.
Here is the committed example `examples/report-20261231-075114-dec1.md`
(shortened — read the file itself for the full one):

```markdown
# Agent Flight Report -- `20261231-075114-dec1`

## At a glance

| What | Value |
| --- | --- |
| Agent | `demo` -- `mock-scripted` / `mock-mini-1`, scenario `planner` |
| Recorded | 2026-12-31T07:51:14 (wall time 0.42 s) |
| Workspace | `...\examples\ws-run-a` |
| Outcome | **OK** -- "agent declared done" (4 steps, 3 tool calls) |
| Integrity | closed cleanly -- run.start + run.end present (24 events) |
| Trace file | `...\examples\trace\20261231-075114-dec1\trace.jsonl` |

## What the agent did, step by step

| Step | Tool (safety class) | Call arguments | Receipt -- what it touched | Result | Took | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `fs.list` (read-only) | { rel_dir=. } | read 2 entries: .\changelog.md, .\notes.txt | `changelog.md notes.txt` | 1.1 ms | OK |
| 2 | `fs.read` (read-only) | { rel_path=notes.txt } | read notes.txt (111 bytes) | `q3 dates: ...` | 3.9 ms | OK |
| 3 | `fs.write` (write) | { rel_path=PLAN.md; ... } | created PLAN.md (44 bytes) | `wrote 44 chars to PLAN.md` | 2.7 ms | WRITE |
| 4 | -- | -- | -- | model replied `DONE` | -- | DONE |

## Side effects on the workspace

- **created** `PLAN.md` (44 bytes)
- read: `.\changelog.md`, `.\notes.txt`, `notes.txt`

## How to check this yourself

- tamper check: `python -m afr verify 20261231-075114-dec1`
- re-walk the plan: `python -m afr replay 20261231-075114-dec1`
```

### Step 4 — Replay the run (zero I/O)

```powershell
python -m afr replay 20261231-075147
```

Rebuilds the recorded plan without calling a model or running a tool:

```
replay 20261231-075147-4aa8   (mode=recorded)
  steps 4 | tool calls 3 | re-checked 0 | deviations 0
  verdict: CLEAN - the recorded plan replays exactly

{ ...full replay report as JSON ... }
```

The human verdict line is above; the JSON below is the machine-readable
same thing (feed it to a script; its details: which step, which tool,
which args, what came back).

### Step 5 — Check the record's integrity

```powershell
python -m afr verify 20261231-075147
```

```
verify 20261231-075147-4aa8
  events 24 | timestamps in order: True | prev-hash chain: True | manifest digest: True | event count: True
  verdict: CLEAN - trace, hash chain and manifest are consistent
```

The checks are fail-closed:

- **prev-hash chain** — every line's `prev_line_hash` is recomputed from
  the exact raw bytes that precede it. Editing, inserting, deleting, or
  reordering a line breaks the chain even if someone also rewrites the
  manifest's whole-file digest to match.
- **manifest digest** — the whole-file hash must equal the manifest's
  `trace_content_hash`. A missing manifest or trace is a failure, never a
  pass.
- **event count** — the manifest's recorded event count must match the
  trace.
- **timestamps** — events must be monotonic in time.

`ok` means the file is internally consistent; `complete` separately means
`run.end` was recorded. An intact-but-interrupted session reports
`INCOMPLETE` and the CLI exits 1. To see a failure first-hand, append a junk
line to `trace.jsonl` and run it again — the verdict flips to `FAILED` and
the CLI exits 1.

> Integrity checks detect edits made after the fact; they are not a formal
> audit log (no WORM storage, no hardware anchoring). See "Honest limits".

### Step 6 — Check the old claims against your workspace *today*

Verify mode re-executes only **read-only** tools and compares the
answers to what was recorded:

```powershell
python -m afr replay 20261231-075147 --verify --workspace my_ws
```

```
replay 20261231-075147-4aa8   (mode=verify)
  steps 4 | tool calls 3 | re-checked 1 | deviations 1
  verdict: DRIFT - 1 step(s) did not replay as recorded
  note: step 1: fs.list result drifted recorded='changelog.md\nnotes.txt' now='PLAN.md\nchangelog.md\nnotes.txt'
```

That drift is *correct*: in Step 1 the agent itself created `PLAN.md`,
and now the folder listing includes it — `fs.list` returns one more entry,
so the trace's step 1 no longer holds. Writes are never re-executed
(`note: fs.write is write; skipped verification by policy`). This is the
command that answers *can I still trust that recorded result?* — and it
exits non-zero, so you can fail a CI job on any drift.

### Step 7 — Does prefetch pay for *this* trace? (the cost ledger)

The predictor learns tool habits from the trace. There are two modes, and
they answer different questions.

**Offline (default) — a forecast, not a measurement.** It matches predicted
tool names against the recorded sequence and totals the recorded latency of
hit calls. It does *not* run anything, so it cannot know speculative
overhead; `overhead_ms` is 0 and the ledger says so explicitly.

```powershell
python -m afr prefetch 20261231-075147 --workspace my_ws
```

```json
{
  "mode": "offline",
  "accounting": "forecast only: overhead not measured; net = saved - wasted",
  "hit_rate": 1.0,
  "hits": 1,
  "misses": 0,
  "saved_ms": 3.0,
  "wasted_ms": 0.0,
  "overhead_ms": 0.0,
  "net_ms": 3.0,
  "per_tool": { "fs.read": { "hit": 1.0, "miss": 0.0,
                             "saved_ms": 3.0, "wasted_ms": 0.0,
                             "overhead_ms": 0.0 } }
}
```

**Live (`--live`) — measured.** At every step the engine really copies the
workspace into a shadow sandbox, shadow-executes the predicted safe tool,
and times the *whole* speculation (copy + registry + execution). A hit
requires the same tool **and** identical args **and** a successful shadow
run. Overhead is paid on hits; wrong speculations land in `wasted_ms`.

```powershell
python -m afr prefetch 20261231-075147 --workspace my_ws --live
```

Live ledger from the bundled demo (planner-trained predictor run on the
auditor trace; see `results/ledger-live.json`):

```json
{
  "mode": "live",
  "accounting": "measured: net = saved - wasted - overhead",
  "hit_rate": 1.0, "hits": 1, "misses": 0,
  "saved_ms": 3.01, "wasted_ms": 0.0, "overhead_ms": 11.05,
  "net_ms": -8.04,
  "per_tool": { "fs.read": { "hit": 1.0, "miss": 0.0,
                             "saved_ms": 3.01, "wasted_ms": 0.0,
                             "overhead_ms": 11.05 } }
}
```

That negative `net_ms` is the honest answer for a 2–3 call demo: copying
the workspace costs more than a 3 ms read saves. The old code reported
only `saved - wasted` and looked profitable; the ledger now measures the
overhead instead of hiding it. (Numbers are wall-clock and vary per run;
the identity `3.01 − 0.00 − 11.05 = −8.04` always holds.) Full accounting:
`docs/cost-model.md`.

How to read each field:

| Field | Meaning |
| --- | --- |
| `hits` / `misses` | predictor guessed the next call correctly (offline: tool name only; live: tool + exact args + successful shadow) / not |
| `saved_ms` | recorded latency of the real call the agent made, on hits only |
| `wasted_ms` | measured cost of wrong speculations (live mode; offline is 0 by definition) |
| `overhead_ms` | measured cost of successful speculations in live mode (copy + shadow execution); 0 in offline forecasts |
| `unmeasured_misses` | live-mode misses where no plausible args were known, so no shadow run was attempted |
| `net_ms` | `saved_ms - wasted_ms - overhead_ms` — the number that decides whether prefetch pays |

**Integrating prefetch into your loop.** `PrefetchEngine` exposes the real
seam an agent uses:

```python
engine = PrefetchEngine(predictor, make_tools(ws), ws)
engine.prefetch_next(tool_history, args_by_tool={"fs.read": {"rel_path": "notes.txt"}})
# ...the model chooses its tool...
cached = engine.consume("fs.read", {"rel_path": "notes.txt"})   # hit only on exact tool + args
if cached is not None and cached.ok:
    result = cached.result
else:
    result, raw, ok, receipt = rec.tool_call(step, "fs.read", {"rel_path": "notes.txt"})
```

A non-matching `consume` discards the cached speculation; a stale result
for different args is never reused. Writes and network are structurally
refused — see the next sections.

### Step 8 — Diff two runs (what changed between them)

The bundled demo records the planner in `ws-run-a` and an auditor in
`ws-run-b`; align their plans:

```powershell
python -m afr diff 20261231-075114-dec1 20261231-075115-74e6 --store examples/trace
```

```
diff 20261231-075114-dec1  vs  20261231-075115-74e6
plan similarity 67%  (2 aligned steps)
  result drift step 1 vs 1
```

Reading it: both runs started the same (list the folder), then the
planner diverged (read more, wrote a plan). `result drift` pinpoints
the step where the *same tool with the same args returned different
data* — precisely the question "what moved under my agent?".

### Step 9 — What a failed run looks like

```powershell
python -m afr record my_ws_fail --scenario failing    # exits with code 1 on purpose
python -m afr view <that-session-id>
```

```
 outcome    FAILED  --  "tool 'fs.read' failed"
 trace      8 events, closed cleanly (run.end present)
--------------------------------------------------------------------------
 THE PLAN (what actually happened, with the receipts)
--------------------------------------------------------------------------
 step 1  [ERROR   ] fs.read   (read-only, 0.5 ms)
             args     { rel_path=ghost.txt }
             error    FileNotFoundError: no such file: ghost.txt
--------------------------------------------------------------------------
 ERRORS
   step 1  tool error (fs.read): FileNotFoundError: no such file: ghost.txt
 TOOL TIME           0.46 ms across 1 calls   |   llm turns 1
```

The failure is recorded as a fact with an exception name and the exact
args that caused it — not as a stack trace soup.

### Step 10 — Turn the report into a diagram

Any trace, session, or **existing HTML report** becomes a sequence diagram
with no extra dependencies:

```powershell
# from the HTML report (reads the embedded trace payload)
python scripts/diagram.py examples/report-20261231-075114-dec1.html

# explicit output; format is inferred from the extension
python scripts/diagram.py examples/report-20261231-075114-dec1.html -o flight.svg
python scripts/diagram.py examples/report-20261231-075114-dec1.html -o flight.mmd   # Mermaid

# from the trace directory or a session id, or a standalone HTML page
python scripts/diagram.py examples/trace/20261231-075114-dec1 -o flight.html
python -m afr diagram 20261231-075114 --store trace_store -o results/flight.svg
```

Three formats:

| Format | Output | Use |
| --- | --- | --- |
| `svg` (default) | one self-contained vector file | docs, slides, print |
| `mermaid` | `sequenceDiagram` source | GitHub Markdown, PRs, wikis |
| `html` | self-contained page wrapping the SVG | sharing / opening in a browser |

The committed demo outputs are `examples/diagram-20261231-075114-dec1.svg`
and `examples/diagram-20261231-075114-dec1.html`. Every label is
HTML-escaped; the diagram is built from trace events only and never invents
a step that is not in the trace. Unresolved tool intents are shown as
`missing result` rather than hidden.

### The two-minute cheat sheet

```powershell
flight planner                                       # one-command test: record + report + diagram in ./workspace/
python -m afr record my_ws --scenario planner        # record (planner|auditor|builder|failing)
python -m afr list                                   # all sessions: id, completeness, agent
python -m afr view    <id>                           # flight report -- terminal + .md file
python -m afr view    <id> --html                    # + self-contained .html for the browser
python -m afr diagram <id> -o flight.svg             # trace -> SVG / Mermaid / HTML diagram
python -m afr replay  <id>                           # re-walk the plan (no tool/model calls)
python -m afr replay  <id> --verify --workspace W    # re-run read-only steps, detect drift
python -m afr verify  <id>                           # integrity check (fail-closed)
python -m afr prefetch <id> --workspace W            # prefetch cost ledger (add --live)
python -m afr diff    <idA> <idB>                    # plan-diff two runs
```

Exit codes: **0** clean verdict · **1** forensic failure or incomplete
session (drift, integrity failure, incomplete trace, failed run) · **2**
bad input (unknown session, missing flag argument) — so the CLI slots
straight into CI. `verify` and `replay` exit 1 unless the trace is both
intact **and** closed with `run.end`.

---

## How to test it

The test suite needs **no pytest plugins, no network, no API keys** — every
fixture records into a disposable `tmp_path` directory. Three ways to test,
fastest first:

### 1. Run everything (about 10–30 s)

```powershell
python -m pytest tests
```

Expected last line:

```
115 passed
```

(If you haven't, install the dev extra once: `pip install -e ".[dev]"` —
it pulls in only pytest. Or run `python -m pytest` directly; same thing.)

### 2. Run one area, or one single test

```powershell
python -m pytest tests/test_report.py -q          # one file
python -m pytest tests/test_prefetch.py -q        # safety gate + ledger
python -m pytest tests/test_replay.py::test_verify_flags_workspace_drift -v   # literally one test
```

What each file pins down:

| Test file | What it proves | # tests |
| --- | --- | --- |
| `tests/test_schema.py` | event envelope validation, hash linkage AFR-1 contract | 13 |
| `tests/test_store.py` | append-only store, fail-closed verification, prev-hash chain, count mismatch, read-only open, manifest merge | 14 |
| `tests/test_recorder.py` | the two recording seams (`llm`, `tool_call`), receipts, path containment (incl. symlink escape), close-run summary step/event counts | 12 |
| `tests/test_replay.py` | deterministic walker, verify drift, unknown tools, incomplete traces, multi-tool steps | 9 |
| `tests/test_prefetch.py` | predictor, shadow-safety gate (refuses writes!), cache seam exact-args match, live overhead accounting, offline forecast flag | 17 |
| `tests/test_diff.py` | plan alignment, arg/result drift decomposition, multi-call digests | 6 |
| `tests/test_report.py` | terminal + markdown + HTML reports from trace alone, safe HTML embedding, control-byte scrubbing | 13 |
| `tests/test_cli.py` | every command's exit codes and human-readable output, incl. incomplete verify and the one-command `flight <agent>` bundle | 20 |
| `tests/test_diagram.py` | SVG / Mermaid / HTML diagrams, escaping, empty traces, report round-trip, CLI | 9 |
| `tests/test_scenarios.py` | the four demo agent storylines run and close cleanly | 2 |
| | **total** | **115** |

### 3. The 9-step guided tour (~5 s)

```powershell
python scripts/demo.py
```

Records two sessions into `examples/trace/`, replays them, verifies
integrity, prices prefetch offline and live, diffs the two plans, writes
the flight report as `examples/report-<session>.md` **and** `.html`, and
renders the sequence diagram as `examples/diagram-<session>.svg` and
`.html`. It's idempotent — it wipes and recreates its own example
outputs, so run it as often as you like. (It does not delete older
`examples/report-*.md` files, so remove those yourself if you re-run it
after a session id changes.)

Fingers-on-keyboard checklist after editing any code:

```powershell
python -m pytest tests                       # the suite
python scripts/demo.py                       # the tour, end to end
python -m afr record my_ws --scenario failing; echo $LASTEXITCODE   # must be 1
python -m afr view  <that-session-id>        # reports must render
```

---

## Recording *your* agent (the integration contract)

AFR doesn't own your loop. It sells you two recording seams, 3 lines of
integration:

```python
from afr import Recorder, TraceStore, make_tools

store = TraceStore("./trace_store")                    # one session = one directory
rec   = Recorder(store, make_tools("./my_project"),    # fs.* tools root-resolved under ./my_project
                 agent_meta={"name": "my-agent", "provider": "openai", "model": "gpt-4o"})

rec.open_run()
for step in range(1, N):
    rec.start_step(step)
    # seam 1: the model call -- fn is ANY prompt->text callable
    text = rec.llm(my_llm_function, step=step, prompt=prompt)
    # seam 2: the tool call -- intent, receipt, result, all on disk instantly
    result, raw, ok, receipt = rec.tool_call(step, "fs.read", {"rel_path": "notes.txt"})
    rec.end_step(step, status="ok")
rec.close_run(ok=True, reason="done")
```

`my_llm_function` can hit a real provider, a local llama.cpp server, or a
human. **The recorder never calls out** — that independence is what makes
every trace provider-neutral: the same file format whether the model is
GPT, GLM, or a colleague typing into a terminal.

`make_tools()` gives you the standard set (`fs.list`, `fs.read`, `fs.write`,
`shell`). The `fs.*` tools resolve paths with `realpath` and refuse both
`..`/absolute-path escapes and symlink escapes outside the workspace.
`shell` runs with `cwd` pinned to the workspace, but **cwd is not a sandbox**:
the command can read/write anywhere your user account can and can reach the
network. Its receipt records `command`, `cwd`, `returncode`, and
`"containment": "none"` — nothing more. Register your own tools the same way:

```python
reg = make_tools("./my_project")
reg.register("db.query", my_query_fn, safety="network",
             blurb="query the metrics DB", arg_hint="sql='...'")

```

To read a trace without creating any directory, construct the store with
`TraceStore(root, session_id, create=False)`; a missing session raises
`FileNotFoundError` instead of being created. The CLI's `view`, `replay`,
`verify`, `list`, and `diagram` paths all use read-only opens.

The `safety` class you declare is a *contract*: `read-only`/`pure` tools
may be speculatively pre-run by prefetch inside a throwaway copy of the
workspace; `write`/`network`/`dangerous` never are — there is no override
flag, by design.

### What every recorded event contains

| Event | Records |
| --- | --- |
| `run.start` / `run.end` | agent identity, environment snapshot, final outcome + reason |
| `llm.request` / `llm.response` | verbatim prompt and answer (hashed), provider, model, token estimate, duration |
| `tool.intent` | the tool the agent said it would call, exact args, safety class |
| `tool.result` | what actually ran: receipt (files touched, `existed_before`, byte counts), result + its hash, duration, ok |
| `error` | anything that interrupted the loop |

### On-disk format (boring on purpose — so you can `grep` it)

```json
{"type":"tool.result","ts_ns":1769138733123000000,"eid":"e000009",
 "payload":{"step":2,"tool":"fs.read","args":{"rel_path":"notes.txt"},
  "receipt":{"kind":"fs_read","read":["notes.txt"],"n_bytes":111},
  "result":"q3 dates...","result_sha":"9f8b23c91a04c7d2",
  "duration_ns":213900,"ok":true}}
```

```
Select-String '"ok": false' trace_store\*\trace.jsonl   # Windows PowerShell
grep '"ok": false' trace_store/*/trace.jsonl            # bash / git bash
```

Any reader you write is ten lines. That portability is a *feature*.

---

## The safety taxonomy (the load-bearing wall)

Prefetch is safe *by construction*, not by promise:

| Class | Meaning | Speculation |
| --- | --- | --- |
| `read-only` | reads state, returns text | **allowed** — in the shadow copy |
| `pure` | deterministic, no I/O | allowed |
| `write` | mutates the world | **refused — no override flag exists** |
| `network` | talks outside | refused |
| `dangerous` | obviously destructive | refused + recorded in ledger's `refusals` |

The gate is structural: the allowlist is frozen at engine construction
from the taxonomy; `speculate()` re-checks the class at call time; the
shadow registry is minted *inside a copied workspace* and refuses to run
if any tool's class disagrees with the live registry. Try breaking it:
`tests/test_prefetch.py::test_engine_refuses_to_speculate_writes` asserts
the file **does not exist** after the attempted speculation.

## The cost model (one formula)

```
net_ms = saved_ms − wasted_ms − overhead_ms
```

- `saved_ms` — recorded latency of real calls the predictor guessed right.
- `wasted_ms` — measured cost of wrong speculations (live mode).
- `overhead_ms` — measured cost of *successful* speculations in live mode
  (workspace copy + shadow execution). This is the term the old ledger
  omitted; without it prefetch always looked profitable.

Per workload: `net = hit_rate × avg_real_ms − miss_rate × avg_shadow_ms −
hit_rate × avg_speculation_overhead_ms`. The offline ledger is a
forecast-only estimate (`overhead_ms = 0`); only `--live` measures the
overhead. Compare predictors by the *same* math and keep speculative mode
off until a workload's own live ledger clears zero.
Full accounting: [`docs/cost-model.md`](docs/cost-model.md).

## Why "receipt" instead of "log"

| | Log output | AFR trace |
| --- | --- | --- |
| What it stores | narrative text | typed events: prompt · verbatim response · tool intent · tool receipt |
| Reproducible replay? | no | **yes** — deterministic walk, no tool or model calls |
| What a tool touched | guess from stdout | **the receipt**: paths, byte counts, `existed_before` (fs tools); shell is coarse |
| Diff two runs | eyeball both outputs | **alignment table**: same plan? which step drifted? |
| Detect a later edit of the trace | no | **prev-line hash chain** over raw bytes + manifest file digest + event count (fail-closed) |

The mental model: an airplane's flight recorder doesn't narrate the flight.
It records control inputs and sensor values at every tick — so afterwards
you can *re-fly the sequence without the sky*.

## Honest limits (writing them down before someone asks)

- **Shell is not a sandbox, and its receipts are coarse.** `shell` starts in
  the workspace (`cwd` is set) but can read/write anywhere your user can and
  can reach the network. Its receipt records command, cwd, returncode, and
  `"containment": "none"` — not every file it touched. Syscall-level
  wrappers (eBPF/ETW) are the roadmap. The `fs.*` tools are the
  root-resolved ones (symlinks included).
- **What the recorder doesn't see:** a *model* provider doing its own I/O
  inside `llm()` is visible only as the response text. Tracing belongs to
  the tools seam.
- **The workspace snapshot is `copytree`.** Demos are tiny; the copy cost is
  included in every live-mode speculation timer, which is why a 1 ms read
  loses to a 14 ms copy. Huge trees should swap in reflinks/overlay mounts
  (seam is `ShadowWorkspace`).
- **`afr verify` is tamper-evident, not tamper-proof.** It catches edits,
  insertions, deletions, and reordering that break the per-line
  `prev_line_hash` chain, the manifest digest, the event count, or timestamp
  order; it does not protect against someone who can rewrite the trace and
  the manifest consistently, and there is no WORM storage or hardware
  anchoring. A missing manifest or trace fails closed.
- **Offline prefetch ledgers are forecasts.** They match tool names only,
  assign `overhead_ms = 0`, and should not be quoted as measured savings.
  Live mode (`--live`) times the full shadow pipeline, requires exact tool +
  args + successful shadow for a hit, and reports `net_ms = saved_ms −
  wasted_ms − overhead_ms`; when plausible args for a miss are unknown it
  records `unmeasured_misses` instead of inventing a cost.
- **Read-only opens never create directories.** `TraceStore(..., create=False)`
  raises `FileNotFoundError` for a missing session, and the CLI's read-only
  commands use it.

## Report and diagram safety

- HTML reports embed trace data as script-safe JSON (`<`, `>`, `&`, and
  line separators escaped) and build all trace-derived plan rows with DOM
  `textContent`, never `innerHTML`. Metadata fields are HTML-escaped.
- Terminal and Markdown reports strip control bytes (including ANSI escapes)
  from untrusted text and neutralize Markdown table/code-span breakouts.
- Diagrams accept untrusted labels only through HTML escaping; Mermaid
  labels strip statement separators and angle brackets. No diagram renderer
  executes trace text.

## Repo tour

```
afr/                  the package (schema · store · recorder · replay · prefetch · diff · report · diagram · cli)
tests/                115 tests: schema, store, recorder, replay, prefetch, diff, report, cli, diagram, scenarios
scripts/demo.py       the 9-step offline tour (idempotent)
scripts/diagram.py    report/trace/session -> SVG, Mermaid, or HTML diagram
examples/trace/       two recorded demo sessions + manifests
examples/report-*.md  generated markdown flight report (readable in any editor / GitHub)
examples/report-*.html  generated flight report (open in any browser)
examples/diagram-*.svg / .html  generated sequence diagram from the same trace
results/              both cost ledgers + the trained predictor
AUDIT_REPORT.md       audit findings, fixes, regression evidence, and remaining limits
docs/ARCHITECTURE.md  module-by-module design, invariants, and their prices
docs/cost-model.md    the accounting, with measured demo numbers
```

> The session ids in `examples/` change every time `scripts/demo.py` runs;
> the files listed above are from the bundled run on 2026-12-31.

## FAQ for skeptical engineers

**Why not Slack it into LangSmith / AgentOps / Langfuse?**
Those are hosted *telemetry* platforms: dashboards over emitted spans. AFR
is a local-first *forensic format* — you own the file, `grep` wins,
replaying never hits the network, and 115 tests run in CI on your machine
instead of an SDK contract in a vendor changelog. (Also: it's a library,
not a purchase.)

**Why only n-gram prediction?**
Deliberate. The decision to prefetch must cost microseconds, or the
savings never clear the self-inflicted tax. Smarter heads — embeddings,
tiny LLM classifiers — slot into the same `predict/observe` interface and
get graded by the same ledger. Swap one file, run two `evaluate()` calls,
publish both numbers.

**Why Python 3.9+ and zero dependencies?**
Because recorders get vendored into fragile agent hosts. Anywhere the
agent runs, the files of `afr/` will record. (Verified on 3.9 and 3.12.)

## Roadmap

1. **Provider shims** — OpenAI-compatible + MCP tool recorder so real agent
   SDKs emit AFR-1 (schema is already reentrant).
2. **Shell receipts v2** — strace/ETW wrappers to name every file a
   command actually touched, reads included.
3. **Prediction head v2** — same interface, small learned model; ledger
   decides which wins.
4. **Trace-CI action** — GitHub Action that replays a session's plan and
   fails the PR on shape change.

## Developing

```powershell
pip install -e ".[dev]"    # only pytest; runtime stays stdlib-only
python -m pytest tests     # 115 tests
python scripts/demo.py     # fresh artifacts every run
```

## License

MIT. Built because agents deserve black boxes too.
