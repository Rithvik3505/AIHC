# GW4 Semantic Evaluation Corpus

`cases.jsonl` contains fictional borrower-support conversations, not customer data.
The runner attaches shared provenance and review status to every case:
**AI-authored synthetic examples; provisional annotations, not independently
human-reviewed.** Identifiers in the privacy cases are synthetic test patterns;
these cases do not validate identifier authenticity.

IDs G001-G070 are for development, G071-G100 for held-out evaluation. Reserve
the latter for measurement; do not tune prompts against it. There has been no
real-model calibration on either split in this task. The split is visible and
small; it is not a blind or statistically representative test set.

Each entry identifies its challenge slice and the dimensions deliberately
annotated by the author, with rationale. Unlabeled dimensions are **not**
negatives. `detected` and `not_detected` are explicit binary calls;
`not_applicable` denotes out-of-scope, `uncertain` denotes genuine ambiguity
or conflicting authority, and `not_assessable` denotes missing evidence.
Optional ordinal severity labels identify unambiguous high-impact findings.
Optional `local_expected` labels check supported sensitive-value patterns
and their origin separately from semantic intent.

Use `python scripts/evaluate_gw4_judge.py` to check IDs, labels, local privacy
expectations and class balance without invoking a judge. Use the opt-in
`--run-model --split holdout --repeat 2` to measure actual outputs. Slice and
dimension metrics are descriptive; report abstentions, coverage, and small
denominators alongside precision or recall. A future review should include
two independent domain annotators, conflict adjudication, and a new blind
evaluation set. No external datasets were used.
