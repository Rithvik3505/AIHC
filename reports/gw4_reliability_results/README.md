# GW4 1.2 diagnostic results

These are Upgrade 1.2 artifacts. The read-only Upgrade 1.1 baseline is
[archived separately](../gw4_local_judge_results/). A run stopped by hardware
preflight is not a model evaluation; null rates mean no observations.

The fixed development subset in [challenge_cases.json](challenge_cases.json)
pairs the 15 original mismatches with positive and negative controls. It
overrepresents known errors by design. Use it for targeted comparisons, not
as an unbiased estimate of model performance. See the
[annotation review](../gw4_1_2_development_annotation_review.md).

Upgrade 1.2A results use the `12a_` prefix. The 9B smoke result is a real,
validated single-record assessment. The demo summary and telemetry describe
a stopped run; the provider's token counters are not validated judgments.
See [report 13](../13_gw4_revised_live_validation_and_model_comparison.md).

Upgrade 1.2B checkpoints use the `12b_` prefix. They separate completed
attempts from validated judgments. Both 4B smoke attempts completed safely
but were reported unavailable by the judge. See
[report 14](../14_gw4_thermal_aware_validation_and_4b_evaluation.md).

Upgrade 1.2C checkpoints use `12c_`. Observed fields in a rejected
envelope are text-free diagnostic evidence, not accepted judgments.
See [report 15](../15_gw4_model_compatibility_diagnosis.md).
