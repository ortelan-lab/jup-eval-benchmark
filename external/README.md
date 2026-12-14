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
    python3 -m external run --dry-run --concurrency 6 --plan "$plan"
    python3 -m external judge --dry-run --plan "$plan"
    python3 -m external score --dry-run --plan "$plan"
done
python3 scripts/build_wave1_chart.py
python3 -m unittest discover -s tests -v
python3 scripts/replay_results.py
```

Keep every created directory. The workflow never overwrites a plan or retries
a dispatched stage. Failed, partial and stopped stages exit with status 2.
Graceful shutdown publishes coverage automatically. After a hard kill,
use the original checkout's local scoring command to publish coverage. Do not restart the paid stage. Treat unmatched journal
reservations as spent until independently reconciled. Save the checkout
and ignored private directory securely, separately from public artifacts.

## Parallel runs and slot failures

Use `python3 -m external run --dry-run --plan "$plan" --concurrency 8` to
exercise the scheduler. The default is one worker. The CLI accepts 1–8 for
`run` only. Use the same flag for authorized live runs. The plan's concurrency
is a ceiling. The run records its actual worker setting before dispatch and
in `scores.json`. Keep one host, checkout, ledger and private directory.
Each worker runs one sample's tool loop serially. Slots are assigned in
the frozen order and written immediately in completion order. Join on
`slot`, never line number. Grading checks the slot, sample, item and hashes
and processes saved answers in slot order.

A 64-step exhaustion writes `status: failed` and `reason: step_limit`.
Other item errors also score zero. Dispatch continues until a stop condition.
See `scores.json` under `item_failures` and the run README for details.
The answered count includes failed attempts with a published outcome.
A refused reservation, ledger failure or unusable grant closes dispatch.
Already admitted calls finish accounting. Partial runs may have gaps in
their slot numbers. Keep them as recorded. Use a new plan for new code,
since existing plans pin the harness hash. Never resume a stopped run.

## Circuit breaker and graceful shutdown

The plan pins both rules. The runner and judge each track slot failures in
frozen slot order, even if tasks finish out of order. The first rule trips
on any five adjacent failed slots, regardless of reason. The second trips
as soon as six slots among 0–9 have the same failure code. A pending slot
is a gap. A completed answer graded incorrect does not count as a failure.
Individual tool calls and transport retries do not count as separate slots.

Send Ctrl-C (SIGINT) or SIGTERM to the harness process to stop gracefully.
Both close admission. Let already dispatched calls finish or time out so
their receipts can settle. A reservation caught before dispatch releases
at zero. The stop may take up to the remaining call timeout. SIGKILL
cannot run this cleanup. For either signal or breaker, expect `stopped`
in the index and `stop_reason` in the summary. The run README also records
the reason. The summary reports the triggering slot range or repeated code
under `breaker` where applicable. Completed ZeroBench slots are graded locally.
No stopped run is eligible for the comparison chart.

## Reconciling an inactive run

Use the checkout that contains the original shared ledger, receipts and
private locks. Recovery works across harness revisions, without loading
a live plan, grant or API key. The default is an offline preview.

```sh
python3 -m external reconcile --run-id zb-main-20261213c
```

Match each call ID to the operator's billing records. New reservations
also record the logical event ID. Retries can share an event ID, so verify
each attempt separately. The command reads known local receipt costs
automatically. For missing receipts, put independently verified charges
in an ignored JSON file. Replace the illustrative values below with actual
records. A zero requires affirmative proof the attempt was unbilled.

```json
{
  "run_id": "zb-main-20261213c",
  "calls": [
    {"call_id": "<ID from preview>", "cost_micro_usd": 125000, "reference": "<billing record ID>"}
  ]
}
```

```sh
python3 -m external reconcile --run-id zb-main-20261213c --evidence private/confirmed.json
python3 -m external reconcile --run-id zb-main-20261213c --evidence private/confirmed.json --apply
```

Review `released_micro_usd` and `unresolved_micro_usd` before applying.
The operator authenticates the evidence. The command validates IDs, amounts
and consistency, then appends ledger events under both locks. Only a digest
of the evidence row goes into the ledger. It refuses active runs, conflicts
and duplicate confirmations. Repeating a successful application is a no-op.
It never edits original run artifacts, restarts a run or clears a server stop.

With `--apply` and no evidence file, known receipts still settle. Unknown
attempts close at full exposure with null cost and can be reconciled later.
Five unverified $6.50 reservations therefore keep $32.50 against the cap.
The ledger is authoritative for current exposure. Published summaries remain
snapshots taken at the end of each run.

## Environment

| Variable | Scope |
|---|---|
| `PRAUS_BENCH_URL` | Optional origin, fixed to `https://praus-bench-aligned-ai1.vercel.app` for live plans. The client adds `/api/chat/compound-pipeline-sync`. |
| `PRAUS_BENCH_KEY` | Bearer credential for the bench endpoint. |
| `PRAUS_BENCH_BYPASS` | Value for `x-vercel-protection-bypass`. |
| `PRAUS_BENCH_GATE` | Deployment source commit, set by Ortelan COO only after the deployment gate passes. |
| `WAVE1_JUDGE_KEY` | Bearer credential for the configured judge gateway. Required before starting either judged suite. |
| `WAVE1_SEARCH_KEY` | Firecrawl bearer credential for Finance search. Unused by dry runs. |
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
reported cache usage. Every handled attempt gets a terminal settlement, including
transport failures and retries. A confirmed zero releases the full reservation.
Unknown costs retain the maximum exposure against the cap in a settlement
with null `cost_micro_usd`. The summary includes this amount in
`held_micro_usd`. A process crash can still leave an open reservation.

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
* For Finance, copy [the config template](config/frontier-finance.json) to
  the ignored `private/` directory. Fill in the grant, route, system, step
  reserve and judge settings there. Pass the judge rates with `--rates`.
  Review the search price and exact hosts before freezing the plan.

### Frontier Finance search

The local gateway in `external/search_gateway.py` uses
[`external/firecrawl.py`](firecrawl.py) for the HTTP adapter. It reads
`WAVE1_SEARCH_KEY` at dispatch and sends bearer-authenticated POSTs to
`https://api.firecrawl.dev/v2/search`. Redirects are disabled. Only HTTP
404, 405, 410 or 501 can select `/v1/search` for the same query. That
dispatch requires its own reservation and receipt. An empty or filtered
result never triggers a second search. HTTP 402 stops the run for search
budget exhaustion. HTTP 401 and 403 stop it for authorization failure.

The template allows exact hosts for SEC filings, Reuters, AP and three
press-release wires. Each request includes the bounded date window in
`tbs`. V2 also sends `includeDomains` and searches web and news for
`web_search`. V1 uses site operators generated from the approved list.
The harness never requests scraping or follows links. The EDGAR tool
uses SEC-only web search with CIKs and form types as quoted search terms.
This cannot guarantee native EDGAR metadata filtering. Only the first
page is available. Later pages are blocked before billing.

Both versions pass through the same local checks. The gateway checks
the exact host and both inclusive date bounds on each result. It accepts
explicit publication dates (ISO dates or timestamps, or dates like
`Jan 2, 2025`). It rejects missing, relative and invalid dates, even if
the provider applied a date filter. Web hits often omit dates, so SEC
searches may return no usable results. The gateway never guesses a date
from a snippet. Site/date operators from the agent, unknown arguments,
invalid ranges and known leak queries are blocked before dispatch.
Eligible titles and snippets still pass through the contamination screen.
A suspect hit ends the item at zero. Only URL, date and snippet are
returned. These content checks are conservative heuristics.

#### Search price and reserve

Firecrawl [charges two credits per ten search results](https://docs.firecrawl.dev/features/search),
rounded up. `search.unit_cost_usd` is the USD price of one such two-credit
request unit. The template uses **$0.01** from the published
[Hobby add-on rate](https://docs.firecrawl.dev/billing) of $5 per 1,000
credits. Confirm the account rate before planning. The plan pins the
unit price and `search.reserve` in integer micro-USD per HTTP attempt.
The example reserves 100,000 micro-USD ($0.10) for up to 100 filing
results. Web and news each allow at most 20. Increase the reserve if
necessary when changing the price. Validation requires at least ten units.

When present, `creditsUsed` determines the charge at the frozen unit rate,
rounded up to a micro-dollar. Without it, successful calls use the raw
result count before filtering, at least one unit, with `estimated` set
on the receipt. A missing route without a reported charge is estimated
at zero. Other unpriced failures retain the full reservation. Receipts
include API version, HTTP status and credits when a response arrives.

The ignored `private/<run_id>/queries.jsonl` records scrubbed query text
before dispatch. Join by `event` to the public `queries.jsonl` for the query
hash, question cutoff, effective dates, outcome, attempts, costs and holds.
`urls.jsonl` logs endpoint requests and every candidate, stripping credentials,
query strings and fragments. `receipts.jsonl` gives per-attempt charges.
A blocked query costs zero. An unknown charge leaves the total null and
reports the known subtotal and outstanding hold separately. Never add query
totals to receipts a second time.

For a $0 gateway check, run the offline workflow above with
`plan --dry-run --benchmark frontier-finance --run-id <fresh-id>` and the
corresponding plan path. The fixture exercises both tools, a pre-dispatch
block, a late result, a forbidden path and an off-list source. The two mock
receipts do not reserve funds or contact an API.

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
drops the oldest complete tool
exchanges before reducing image size, preserves the current continuation
and refuses any remaining body over 4,000,000 bytes. The 64-step limit,
single Finance judge, no parse retries and tool restrictions are deliberate
protocol settings. Do not compare these results as identical service runs.
