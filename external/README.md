# Wave 1 operator guide

[Protocol, source pins and cost scenarios](../docs/external/WAVE1.md) ·
[Run index](../results/wave1/INDEX.md)

Python 3.9+ on a POSIX host. The Python core and tests use only the standard
library. No benchmark suite, service credentials or network connection are
needed to run fixtures. Keep the working tree, all local bundles and the
shared ledger together on one host. Never run two independent copies.

## Offline checks

From the repo root, choose a fresh ID. A plan without an ID prints projections
only. With no benchmark selected the CLI plans all three active benchmarks.
A fixture has one synthetic item per benchmark with the real repeat count.

```sh
python3 -m external validate --dry-run
python3 -m external plan --dry-run
python3 -m external plan --dry-run --run-id example
for bench in frontier-finance zerobench chartography; do
    plan="results/wave1/$bench/example-$bench/plan.json"
    python3 -m external run --dry-run --plan "$plan"
    python3 -m external judge --dry-run --plan "$plan"
    python3 -m external score --dry-run --plan "$plan"
done
python3 scripts/build_wave1_chart.py
python3 -m unittest discover -s tests -v
python3 scripts/replay_results.py
```

Keep every created directory. The workflow never overwrites a plan or retries
a dispatched stage. The exit status for a failed or partial stage is 2.
After interruption, use the read-only scoring operation on that plan to
publish coverage. Do not restart the paid stage. Treat unmatched journal
reservations as spent until independently reconciled. Save the checkout
and ignored private directory securely, separately from public artifacts.

## Environment

| Variable | Scope |
|---|---|
| `PRAUS_BENCH_URL` | Optional origin, fixed to `https://praus-bench-aligned-ai1.vercel.app` for live plans. The client adds `/api/chat/compound-pipeline-sync`. |
| `PRAUS_BENCH_KEY` | Bearer credential for the bench endpoint. |
| `PRAUS_BENCH_BYPASS` | Value for `x-vercel-protection-bypass`. |
| `PRAUS_BENCH_GATE` | Deployment source commit, set by Ortelan COO only after the deployment gate passes. |
| `WAVE1_JUDGE_KEY` | Bearer credential for the configured judge gateway. Required before starting either judged suite. |
| `WAVE1_SEARCH_KEY` | Bearer credential for the reviewed Finance Agent v2 search gateway only. |
| `PATH` | Local binary lookup for Docker. Install ImageMagick 7 in a standard system binary directory for oversized images. |

Do not put secrets in CLI arguments, config files, logs, URLs or commits.
No API key goes into the Python sandbox. The ignored `private/<run_id>.json`
keeps the declared deployed route, effort, grant, private settings, file hashes
and stage. The route is operator-supplied. The v1 response does not attest the
underlying route. Private answer copies preserve exact inputs to grading.
Only the redacted representation and its raw hash are published. Run
`validate` and inspect public files before publication, including index,
ledger and URL records. A denylist cannot identify every possible alias.

## Judge and price register

Prices are USD per million tokens in input, cached-input and output order.
No live prices have been supplied. A TODO blocks readiness. Never substitute
the illustrative projection for a list price.

| Benchmark | Judge | Pinned prices | Required action |
|---|---|---|---|
| Frontier Finance | TODO — choose a specific official rubric judge | TODO / TODO / TODO | Confirm endpoint, revision, pricing source and hard input/output maxima. |
| ChartoGraphy | Official default `google/gemini-3.5-flash` in pinned `task.py` | TODO / TODO / TODO | Confirm exact deployed revision, endpoint and list rates. Record any departure from the default. |
| ZeroBench main | Local official parser | $0 / $0 / $0 | No judge call. |
| OfficeQA Pro v2 | Local official scorer, inactive | $0 / $0 / $0 | Wave 1b only. |
| GDP.pdf | TODO pending variant confirmation | TODO / TODO / TODO | Disabled. |

Freeze `--rates INPUT CACHED OUTPUT` with the plan for judged benchmarks.
The private run README records the chosen judge, price source and rates.
Receipts use decimal arithmetic rounded up to one micro-dollar per call.
A missing cache count is recorded as null. Different judge cache rates require
reported cache usage. Missing costs or ambiguous responses retain their holds.

## Preparing a live plan after approval

Only the COO starts live work. The operator must verify the server is using
the signed grant supplied here. The harness checks the local payload and
window. The server verifies the signature. No local flag proves a deployment
passed its gate. Require an isolated server ledger capped at $2,150 and a
grant with `limits.outputTokens` at most 32,768 including reasoning. The
server owns effort and output limits. Bench v1 accepts no caller-side seed.
Seeds 1729 onward fix local sample ordering using one shuffle per epoch.
The plan hashes the manifest order, assets, Python sources and private config.
Archive the exact files unchanged and pin the host Python and image tools.

Use `plan --live --benchmark NAME --run-id ID --bundle PATH --config PATH`
with the applicable rates. Use the same inputs with `validate --live` first.
The optional `--cap-micro-usd` may only lower a sub-cap. To dispatch a stage
the operator must also select `--live --plan PATH` on that stage. The
`score` operation always computes locally. The CLI rejects a mode mismatch.
OfficeQA additionally needs `--wave1b` when planning. GDP.pdf remains closed.

### Private configuration JSON

* `system` contains the one approved system message. `route` records the
  actual server configuration confirmed at deployment. `grant` contains the
  exact signed `payload` string and `signature`. `praus_reserve` is the
  verified worst-case integer micro-USD per step including safety calls.
  **TODO** obtain this upper bound from the approved deployment.
* For vision tasks, `sandbox` is a preloaded Docker image ID of the form
  `sha256:<64 hex digits>`. Pin an audited image with sh, timeout, head,
  Python and the approved image-analysis libraries. It must work as UID
  65534. The runner disables pulls, network, privileges and writes outside
  ephemeral scratch space. It mounts only the current task's images as
  `/input/image0` onward. No host Python fallback.
* For judged suites, `judge` has `model`, `price_source`, `url` (full HTTPS
  chat-completions endpoint), `input_limit` (guaranteed maximum billable
  input tokens) and `max_tokens` (at most 32768). The endpoint must enforce
  these bounds and support structured responses. Pin an immutable model
  revision. Confirm the service returns prompt, cached and completion usage.
* **TODO** choose and verify the Finance search API. `search` has a full
  HTTPS `url`, explicit `domains` of approved public filings/news hosts and
  `reserve` in micro-USD. The required gateway contract is a JSON POST with
  `event`, `tool`, `arguments` and `allowed_domains`. It must run only the
  pinned official searches, enforce the time and source restrictions before
  fetching, reject redirects, and return `cost_micro_usd` and `results` with
  `url`, ISO `date`, `text` and a verified `contaminated` boolean per result.
  Require complete URL accounting. This harness only contacts that endpoint,
  audits its URL and returned candidates, and never follows arbitrary links.
  A raw unfiltered search API is incompatible. Confirm the gateway exposes
  all upstream fetches, blocks benchmark content and makes no additional
  unmetered calls before enabling Finance.

### Local bundle JSON

Stage the exact official release privately. Each manifest has `dataset`
(the identifier below), `revision` (full 40-hex HF commit) and `items`
in frozen order. Each item has a unique `id` and `question`. Map official
fields without rewriting content. Verify provenance, access rights and
completeness independently. The harness hashes local exports and checks
counts, but has no way to authenticate an asserted HF revision offline.

| Dataset | Additional fields and adjacent pinned source files |
|---|---|
| `samaya-ai/FrontierFinance` | 220 items with ISO `date` and ordered `rubrics` strings. Copy `frontier_finance/prompts.py` and `finance_agent/tools.py` to the manifest directory by basename. |
| `jonathan-roberts1/zerobench` | `split` equals `zerobench` and `canary` matches the protocol. 100 items with exact string `answer` and ordered relative `images` paths. |
| `surgeai/chartography` | 100 items with golden `answer` text and a single chart in `images`. Copy `src/chartography/scorer.py` beside the manifest. |
| `databricks/officeqa-pro-v2` | 90 items with `answer`. Pin `corpus_revision` and provide `pages` keyed by page ID with relative `image` and optional parsed `text`. Copy `reward.py` beside the manifest. |

Use PNG, JPEG or WebP files under the bundle directory. The loader verifies
exact upstream file digests before compiling the dependency-free scoring or
schema definitions. No third-party Python package or full upstream runner
is imported. Live tools and graders need a separate deployment check.
The single-step timeout is 780 seconds. At most eight simultaneous requests
and 120 attempts per rolling minute share the same local locks. The CLI
runs sequentially within each job. It drops the oldest complete tool
exchanges before reducing image size, preserves the current continuation
and refuses any remaining body over 4,000,000 bytes. The 64-step limit,
single Finance judge, no parse retries and tool restrictions are deliberate
protocol settings. Do not compare these results as identical service runs.
