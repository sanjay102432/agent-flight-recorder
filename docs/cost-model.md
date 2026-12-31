# The cost model

Prefetch is a bet: spend some compute *now* on a guess, in exchange for
skipping latency *later* if the guess was right. This document gives the
accounting in full, so the ledger can be audited without reading a line
of code.

## The three quantities

For each predicted call, live mode measures three things:

* **saved_ms** *(on a HIT only)* — the *actual* duration of the real tool
  call, as recorded by the trace (`tool.result.duration_ns`). It is what
  the call cost in reality, so the claimed saving has provenance rather
  than a model estimate.
* **overhead_ms** *(on a HIT, live mode only)* — the *actual* cost of
  producing the speculative result: copying the workspace into a shadow
  sandbox, building the shadow registry, and executing the predicted tool.
  The timer starts before the copy and stops after the tool returns, so
  the copy is never hidden from the ledger.
* **wasted_ms** *(on a MISS, live mode only)* — the *actual* duration of
  the shadow execution of a wrong prediction, timed the same way.

A **hit** in live mode requires all three of:

1. the predicted tool equals the tool actually called;
2. the predicted args equal the actual args (canonical JSON equality);
3. the shadow execution succeeded (`ok is True`).

Anything else — wrong tool, wrong args, failed shadow run — is a miss and
its full speculation cost is charged to `wasted_ms`. A hit is *not*
assumed to be free.

## The formulas

```
hit_rate = hits / (hits + misses)

live      net_ms = saved_ms − wasted_ms − overhead_ms
offline   net_ms = saved_ms − wasted_ms        (wasted_ms = 0, overhead_ms = 0)
```

**Offline mode is a forecast, not a measurement.** It compares predicted
tool *names* to the recorded sequence, counts the recorded latency of
matching calls as `saved_ms`, and does not run anything. It therefore
cannot know speculative overhead: `overhead_ms` is 0, `wasted_ms` is 0,
and the ledger carries
`"accounting": "forecast only: overhead not measured; net = saved - wasted"`.
Do not quote offline numbers as measured savings.

**Live mode is the measured ledger.** It carries
`"accounting": "measured: net = saved - wasted - overhead"`.

## The ledger files

`results/ledger-offline.json` and `results/ledger-live.json` (both
produced by `scripts/demo.py`).

Offline (planner trace, self-trained predictor):

```json
{
  "accounting": "forecast only: overhead not measured; net = saved - wasted",
  "mode": "offline", "predictor": "ngram-2", "p_min": 0.5,
  "predicted_chance": 3, "n": 1, "skipped": 2,
  "hits": 1, "misses": 0, "hit_rate": 1.0,
  "saved_ms": 3.89, "wasted_ms": 0.0, "overhead_ms": 0.0, "net_ms": 3.89,
  "per_tool": {
    "fs.read": {"hit": 1.0, "miss": 0.0, "saved_ms": 3.89,
                "wasted_ms": 0.0, "overhead_ms": 0.0}
  }
}
```

Live (planner-trained predictor evaluated on the auditor trace):

```json
{
  "accounting": "measured: net = saved - wasted - overhead",
  "mode": "live", "predictor": "ngram-2", "p_min": 0.5,
  "predicted_chance": 2, "n": 1, "skipped": 1,
  "hits": 1, "misses": 0, "hit_rate": 1.0,
  "saved_ms": 3.01, "wasted_ms": 0.0, "overhead_ms": 11.05, "net_ms": -8.04,
  "per_tool": {
    "fs.read": {"hit": 1.0, "miss": 0.0, "saved_ms": 3.01,
                "wasted_ms": 0.0, "overhead_ms": 11.05}
  },
  "refusals": [], "unmeasured_misses": 0
}
```

Field notes:

* `n` — number of predictions that were actually evaluated
  (`hits + misses`); `predicted_chance` is every recorded tool call the
  predictor could have tried to front-run;
* `skipped` — steps where the predictor made no confident-enough *legal*
  guess (below `p_min`, or top guess was an unsafe class);
* `refusals` — names of unsafe tools the predictor top-ranked, recorded
  so the safety gate's relevance is measurable, not anecdotal;
* `unmeasured_misses` — live-mode misses where no plausible args were
  known for the predicted tool, so no shadow run was attempted and no
  `wasted_ms` was invented. Counted as a miss, flagged in the ledger;
* `per_tool` — hits stored under the *actual* tool name; misses stored
  under `(predicted) <tool>` to make the distinction grep-visible; every
  bucket has `saved_ms`, `wasted_ms`, and `overhead_ms`.

## Measured demo numbers (their honest scale)

From the demo run (2026-12-31, this repo, fresh workspaces):

| Mode | hit_rate | saved_ms | wasted_ms | overhead_ms | net_ms |
| --- | --- | --- | --- | --- | --- |
| offline forecast (planner trace) | 1.00 | 3.89 | 0.0 | 0.0 (not measured) | +3.89 |
| live measured (planner-trained, auditor trace) | 1.00 | 3.01 | 0.0 | 11.05 | **−8.04** |

A separate post-fix live agent test (single planner session
`20261231-075147-4aa8`) measured `saved 3.00`, `overhead 8.60`,
`net −5.60 ms`; its offline forecast was `+3.00 ms`. Wall-clock numbers
vary per run, so always quote the ledger from the run you are citing.

Read these as *plumbing validation*, not as a headline. The demo agent
makes 2–3 tool calls per run, so at most one prediction is possible, and
the fixed cost of copying a workspace dominates a 3–4 ms read. The live
ledger says so instead of hiding it: the same hit that the old accounting
scored as `+3.01 ms` is actually `−8.04 ms` once the copy and shadow run
are timed. The interesting regimes are real agents with 20–200 tool calls
and slower reads (network stores, large files), where the same accounting
produces the workloads the pitch is about. The engine is unchanged; only
the workload scale differs.

## The governing formula

A prefetched call is *cheap* when the shadow cost is low and the real
call is slow. For a tool mix `m`, with `η_i = 1` on hits and `0` on
misses, `c_spec` = cost of one speculation (copy + shadow run), and
`avg_spec` = average cost of a speculation that returned a usable result:

```
net(m) = Σ η_i · (real_i − spec_i)  −  Σ (1−η_i) · spec_i

per-call average:
net/call = hit_rate · avg_real − hit_rate · avg_overhead − miss_rate · avg_wasted
```

So prefetch pays when:

```
hit_rate · (avg_real − avg_overhead) > miss_rate · avg_wasted
```

The ledger exposes every variable of that inequality per workload —
that's the artifact. Defaults stay OFF until a workload's own **live**
ledger says its ratio clears the bar; the `p_min` threshold is the main
dial (lower = more speculative works, more waste).

## Using the engine in an agent loop

`PrefetchEngine` is not only an evaluator; it exposes the real integration
seam:

```python
sr = engine.prefetch_next(history, args_by_tool={"fs.read": {"rel_path": "notes.txt"}})
# ... later, when the model has chosen its call:
cached = engine.consume("fs.read", {"rel_path": "notes.txt"})
if cached is not None and cached.ok:
    result = cached.result          # safe reuse; exact tool + exact args
else:
    result, raw, ok, receipt = rec.tool_call(step, "fs.read", {"rel_path": "notes.txt"})
```

`consume()` pops the cached `ShadowResult` only if the tool **and** the
canonical args match exactly; any non-matching call clears the cache.
Without that rule a stale result for different inputs could be silently
reused.

## Safety taxonomy pricing note

Because only `read-only`/`pure` tools can be speculated:

* **a write-tool top-guess costs zero compute and zero risk** — it is a
  refusal recorded in `refusals`;
* shadow writes (in the copy) always vanish with the sandbox. There is
  no merge step, so a stale-shadow-state answer is avoided by
  construction: shadow state is a snapshot taken *at prediction time*,
  and only a result for the exact predicted args is consumable.

## Tuning knobs, in order of influence

1. **overhead** — workspace copy is the first-order term for tiny tools.
   If your `ShadowWorkspace` costs more than the call saves, no predictor
   can make prefetch profitable; use reflinks/overlay mounts or only
   speculate on tools slower than the snapshot.
2. **p_min** (0.5 default) — lower invites more speculations at more waste.
3. **workload shape** — read-heavy loops with slow reads (search,
   comprehension, network-backed fetches) benefit most; write-heavy loops
   mostly produce refusals.
4. **predictor quality** — swapped via the `predict/observe` interface;
   every candidate is graded by the same ledger, so comparisons are
   apples-to-apples.
