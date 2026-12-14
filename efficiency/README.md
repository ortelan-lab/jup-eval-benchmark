# Cost and latency board

[Ten placeholders](prompts.json) exercise the [prompt schema](schema.json).
Measurement and export reject placeholders. No endpoint, price sheet,
receipts, scores or Space deployment are included.

```sh
python3 -m efficiency validate
python3 -m efficiency --help
```

## Future measurement protocol

1. Publish and freeze a reviewed prompt array. Use `--prompts FILE` before
   each subcommand. Use `plan --prices FILE --region REGION --grader ID
   --seeds S1 S2 S3 --out PLAN` to bind the set, k, ordered seeds, client
   region, fixed quality grader revision, rubric and price pins.
2. Key the price JSON object by public system label. Each entry requires
   `input_per_million_usd`, `output_per_million_usd`, a public `source`
   and ISO date `as_of`. Use a stack-neutral public price reference for Praus.
   Keep original provider evidence privately for audit.
3. The Python hook `measure(plan, prompts, stream, grade)` yields one receipt
   envelope per system, prompt and seed. The stream callback receives only
   the label, prompt and seed. It yields token events and ends with a `usage`
   event containing request ID, input and output token counts and, only when
   exposed by Praus, `server_total_ms`. Client time starts before the request.
   TTFT stops at the first nonempty token. Total time ends after the stream.
   Grading happens afterward on the prompt and answer, on a 0–4 scale.
4. Save the envelopes in a JSON array. Each contains `receipt` and its
   canonical `receipt_sha256`. Never enter measurements by hand. Hashes
   detect changes but cannot authenticate a provider. Retain raw usage
   receipts and audit them before publication. Missing, reused or mismatched
   evidence blocks export. Report incomplete runs separately.
5. Use `export --plan PLAN --receipts FILE` to create new local
   `efficiency/scores.json` and `efficiency/scores.csv`. The exporter
   calculates mean USD per response from token totals at pinned rates,
   median client total time and median client TTFT. Each board sorts ascending
   with `higherIsBetter: false`. Each row carries dates, region, price source,
   token totals and mean quality. Optional server medians have their own
   sample count and never replace client measurements.

The proposed data.js mapping uses `boards[]` with `id`, `title`,
`higherIsBetter` and `rows[]` containing `model`, `score` and provenance.
The CSV flattens the same rows. Check the mapping against the Space's disabled
block before integration. No command writes to Hugging Face.

## Integrity

- Never tune on test sets. Praus development never sees held-out items.
- The system under test must never look up answers, rubrics or scoring keys.
- Fix k and all seeds before evaluation. Publish every run, including failures.
- Use only **Praus** as its public label. Never disclose model or vendor names for its stack.
