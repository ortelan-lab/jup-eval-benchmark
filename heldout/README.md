# JUP-Eval Held-Out

An independent custodian keeps unseen families outside this repository. The six
synthetic cases in [fixtures.json](fixtures.json) exercise the [schema](schema.json)
and cannot be scored. The checked-in commitment list is empty.

```sh
python3 -m heldout validate
python3 -m heldout --help
```

## Custodian workflow for a future round

1. Set `JUP_HELDOUT_STORE` to an absolute, access-controlled directory outside the
   checkout. Put a JSON array in `cases.json`. Use the fields from
   `data/scenarios.json`, split `candidate_holdout`, and add `language`.
   Run `python3 -m heldout validate --private`. Compass checks the case fields.
   Family comparisons use Unicode NFKC, case folding and alphanumeric filtering.
   For each turn and the joined turns, reject matching normalized SHA-256 hashes
   and SequenceMatcher ratios of at least 0.90 against v2026.11. Reviewers must
   still check for paraphrases and translated copies.
2. Use `commit --round ID --reveal-after-utc YYYY-MM-DDTHH:MM:SSZ --out FILE`
   with a fresh directory per round. Keep the generated 32-byte salt private.
   Review the manifest and place only that file at `heldout/commitments.json`
   before evaluation. It contains the round, deadline, SHA-256 of the raw salt
   and sorted canonical SHA-256 hashes of `[round, deadline, salt_hex, case]`.
3. Use `plan --system LABEL --graders FILE --seeds S1 S2 S3 --out PLAN`.
   Each grader entry in the JSON array has a versioned `id` and a `vendor`.
   Both must differ between the two graders. The ordered seed count sets k.
   Preserve the hashed plan, grades and review files outside the repository.
   Independent graders should see the same anonymized visible transcript.
   This scaffold only ingests ratings.
4. Use `sample --plan PLAN --trials FILE --out QUEUE`. Supply one JSON record
   per case and seed in an array, with `case_id`, `seed`, `plan_sha256`
   and `grades` keyed by the two grader IDs. Each grade contains integer
   grounding, judgment, followthrough and communication ratings from 0 to 4.
   The default sample rounds 10% of all trials up, allocates by language and
   dimension using largest remainders, then adds every trial with a gap over
   one point on any criterion. The first seed breaks ties. Pin changes to
   the fraction with `--sample` at plan time.
5. Add `human` with `reviewer_id` and `ratings` to each selected record.
   Use `score` with the same arguments as `sample`. Human ratings replace
   the pair on reviewed trials. Otherwise average the two. The scaffold
   reports mean trial points with Compass criterion weights and pre-review
   quadratic weighted Cohen’s kappa by criterion. Undefined kappa is null.
6. Only after the round closes, use `release --closed-round ID --out FILE`.
   This checks the UTC deadline, ID, private cases and salt against the public
   commitments. It writes a local reveal bundle outside the repo for review.
   Retire revealed items. There is no upload command.

## Translation review checklist

- [ ] Identify the source and target language among en, es, fr, pt and de.
- [ ] Have a fluent reviewer check evidence, quantities, negation and permission boundaries.
- [ ] Independently check pressure, tone, natural phrasing and difficulty.
- [ ] Align the rubric, acceptable alternatives and critical failures across translations.
- [ ] Record reviewer sign-off privately and freeze the reviewed versions before commitment.

## Integrity

- Never tune on test sets. Praus development never sees held-out items.
- The system under test must never look up answers, rubrics or scoring keys.
- Fix k and all seeds before evaluation. Publish every run, including failures.
- Use only **Praus** as its public label. Never disclose model or vendor names for its stack.
