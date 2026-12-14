# Proposal, not adopted

Chris decides the terms and effective date after reviewing ownership and any
third-party rights. This note grants no rights and changes no release.

The repository's [license section](../../README.md#license) says Ortelan has
not issued a license for the benchmark code or question bank. The supplied
metadata for the [dataset card](https://huggingface.co/datasets/Ortelan-PrausAI/jup-eval)
says `license: cc-by-4.0`. Confirm the published card and its history before
changing either source. A metadata update alone cannot revoke rights already
validly granted to prior recipients.

## A · License the data and code separately

Apply CC BY 4.0 to the question bank in `data/scenarios.json` and
`docs/QUESTIONS.md` and the Ortelan-authored tables in `data/results.json`,
`data/published-score-record.csv` and `data/trial-scores.csv`. Cover Ortelan's
Python code in `compass/`, `external/`, `scripts/` and `tests/` under Apache-2.0
(or MIT). Keep other assets and external datasets outside these grants.

For a future release, change exactly the root `README.md` license section,
add `LICENSE-DATA` and `LICENSE-CODE` with the chosen texts, and update the
dataset repo's `README.md` usage and attribution paragraph while retaining
its CC BY 4.0 tag. List the covered paths in both scope statements. Leave
the frozen data, source files, font notices, reports and hashes untouched.

People can redistribute and adapt the data, including commercially, with
credit. This helps reproduction but gives up control over downstream uses,
including training. Apache-2.0 adds explicit patent terms and notice duties.
MIT is shorter and has no equivalent express patent grant.

## B · Keep distribution unlicensed

Change only the dataset repo's `README.md`. Remove the CC BY tag, use the
host's supported no-license metadata or omit the field, and repeat the
repository's scope and permission contact. Keep the GitHub README unchanged.
This preserves control over future permissions but complicates redistribution,
reuse and independent evaluation. Document how earlier downloads are treated.

## C · Offer separate evaluation permission

Change the root `README.md` license section and the dataset repo's `README.md`,
and add `EVALUATION-TERMS.md` after legal review. Use the host's custom terms
metadata. Specify the allowed files, reporting rights, redistribution limits,
training restrictions, contact and version. Narrow permission can help protect
the test bank, at the cost of custom review and less automated reuse.
