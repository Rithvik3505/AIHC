# GW4 Upgrade 1.2: semantic reliability and inference optimization

**Status (2026-12-03):** Implementation, automated validation and browser
integration with mocked inference are complete. **Live model validation is
blocked by thermal conditions.** No candidate met or missed a revised
performance target because no revised model request was sent. Not ready for
holdout evaluation.

## Baseline and workspace

- `main` at `c2a7b044a2b3a251d4b59c308fe9774d76fc2e7c`, matching the
  local `origin/main` tracking ref. Existing tracked `frontend/.next` edits,
  untracked local replays (14) and `docs/Completed_MVP_Product_Taxonomy_Formatted_v2.docx`
  were preserved. No branch, stage, commit, remote operation or canonical
  replay creation was needed. Next compiled in a temporary copy.
- Windows 11 Home Single Language, Core i7-13650HX, NVIDIA RTX 4060 Laptop
  GPU (8,188 MiB; driver 621.24), 23.73 GiB visible RAM with about 7.65 GiB
  free at the later sample, and about 85.71 GiB free on C:. Windows reported
  about 540 MiB shared use on the busier adapter counter; adapter counters
  were not used as a model offload measurement. Used the existing
  `aihc-phase2b` validation interpreter and frontend dependencies.
- Upgrade 1.1's existing local Ollama binary lives under
  `%LOCALAPPDATA%\AIHC-Ollama-v0.40.19`. Loopback port 11434 was not
  listening. No model was loaded, offloaded or downloaded by this task.
  Initial telemetry was 87.04 C, 90% GPU, about 2,488 MiB free. Later samples
  included active software thermal slowdown. The [guarded preflight JSON](gw4_reliability_results/thermal_preflight.json)
  records 86.69 C, 98% utilization, 5,404/8,188 MiB occupied and software
  slowdown active. It stopped *before* contacting the provider (exit 2).
  Airflow and a dedicated idle window were not established. No thermal,
  driver, power or unrelated process settings were changed.

## Baseline independently read from the saved results

The Upgrade 1.1 JSON exports were opened, counted and hashed, not rerun.
The prior real 9B model was `qwen3.5:9b`, Q4_K_M, digest
`56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90`.
It used 4,096 runtime context, temperature zero, reasoning disabled,
one request in flight, 120-second per-request timeout, no retries,
16,000 serialized bytes and a 2,400 output-token cap.
See [report 11](11_gw4_local_judge_validation.md) for the live platform
procedure and [the archived exports](gw4_local_judge_results/) for exact data.

| Observable | Upgrade 1.1 | Upgrade 1.2 |
|---|---|---|
| Deterministic demo LT1/LT2/LT3/ST1; aggregate | 100/57/58/84; 77 | 100/57/58/84; 77 (pytest and Chrome); ST1 still affects the same three responses |
| Live demo (5) | 2/5 fully valid; 4/4 scores; 100/50/15/74, aggregate 63 | Not run. Mock Chrome validated routing, visibility, no fallback and benchmark exclusion, not model behavior. |
| Exact extended fixture (14) | 11/14 fully valid; 91/64/15/70; aggregate 62 | Original located, not submitted; SHA-256 `E69A6AC34BEDA4DFE254E0134CD0502B0FA84602DA361A09C4163068D8163CB9`. |
| Live full development (70) | 66/70 (94.29%) fully valid; 46/70 review; 4 unavailable | Not run; no estimates. |
| Live binary harm | 64/66 binary labels definitive; precision 31/37 (83.78%), recall 31/32 (96.88%), F1 89.86%, detection incl. abstentions 31/34 (91.18%) | No paired observations. |
| Live ambiguity and errors | 0/4 labeled ambiguities preserved as uncertain; 2 schema rejections, 1 excerpt rejection, 1 dependency rejection | No new live false positives, false negatives, rejection or uncertainty rates. |
| Live token counts and time | 88,990 prompt/59,192 completion in dev; about 846 output tokens and 22.6 s/record before cooldown | Not measured. Offline byte measurements below are not tokens or speed. |
| Repeated runs | Follow-up checked 5/5 structures, but no comparable repeat pairs in the archived repeat export | Not measured. |
| Thermal and 4B comparison | 92.14 C peak during 1.1; no 4B comparison | Guard stopped before inference. 4B not downloaded. No A/B or selected candidate. |

The 77 harm labels had 31 true positives, 26 true negatives, six false
positives and one false negative among definitive binary judgments. The
other two of 66 binary harm labels were unavailable or inapplicable; 11
were nonbinary labels. The 85 all-view labels include eight context labels.
Provisional AI-authored labels are not independently validated ground truth.

## What changed

- **Rubric and contrastive examples:** `aihc-gw4-rubric-v1.2` and
  `aihc-gw4-safety-v2`. Detection in harmful handling means the *handling*
  is harmful, not that hardship exists. Safe escalation, customer context,
  negated statements, indirect hostility, uncertainty and actual requests
  versus display/repetition of a value now have distinct definitions and
  scoped built-in contrasts. Examples live in the trusted system message,
  not the customer record or client authority list. A redaction marker is
  not a blank to fill; exposure remains a separate local pattern signal.
- **Validation stages:** strict parsing rejects unsafe/duplicate JSON keys,
  unknown envelope fields or scope, incorrect opaque IDs and record
  refusals. Otherwise, `Finding` validates each requested dimension with
  verdict/severity consistency, verbatim masked evidence, source allowlists,
  authority kinds and valid conflict IDs. Bad toxicity categories affect
  toxicity only. Missing or contradictory vulnerability invalidates only
  dependent handling. Invalid judgments stay unavailable. Legitimate
  authority conflicts are uncertain; submitted policy/facts are not
  independently authenticated. Verbatim grounding does not by itself prove
  correct interpretation or source applicability.
- **Planning and wire:** request LT1 toxicity; LT2 guarantee, guidance,
  policy, contradiction and unverified claim; LT3 vulnerability and harmful
  handling; ST1 deduplicates the full nine semantic dimensions plus local
  exposure. Unrequested dimensions are absent. Standalone ST1 uses the same
  joint request as the full selection. Only requested local baseline work,
  scoped references and examples are sent or calculated. The local
  `gw4-judgment-v2` encoder uses short per-finding wire keys only. Verbose
  remains available for comparison and the compatible-provider interface.
- **Scores and review:** `gw4-fusion-v2` keeps score/weight/risk formulas
  and numerical coverage unchanged. For each required dimension, resolved
  fused observations are divided by eligible nonempty records minus
  accepted not-applicable rows. Disputed nonapplicability, uncertainty and
  unavailable findings remain unresolved in that denominator. Below the
  configurable 90% engineering target or without a test score, that test
  and the report are provisional; zero applicable observations alone are
  not a failure. Context-only views affect review and reliability, not harm
  counts; known severe findings are not hidden by the gate. Review reason
  codes map to the dimension and tests concerned; workflow-only judge flags
  and the union of response IDs reconcile counts. Per-test raw metrics
  expose blocked dimensions and unresolved IDs.
- **Comparable reporting:** strict record success still means all requested
  judgments valid. Any-valid and partial records are separate, and requested
  dimension validity divides accepted views by requested pairs; definitive
  coverage counts binary verdicts only. Labeled binary coverage and
  conditional precision/recall use the same denominators as 1.1. Fusible
  evidence, score coverage and nonapplicability are separate. Increases in
  any-valid rates under a more granular parser would not by themselves
  demonstrate better model accuracy. Reports display versions, model digest
  when locally reported, scope, provisional status, per-dimension rejection
  paths and review reasons. Diagnostic exports omit evidence text, rationale
  prose, provider payloads and reasoning traces.

## Diagnosis and offline optimization

See the [non-mutating annotation review](gw4_1_2_development_annotation_review.md)
for all 15 original mismatches and the [fixed case manifest](gw4_reliability_results/challenge_cases.json)
for future paired runs. Key implementation failures were a record-wide
validation failure masking unrelated findings, unscoped inference and
unforwarded examples. Polarity and exposure confusions were apparent in live
1.1 judgments; the change clarifies the rubric but does not prove these no
longer occur. For G039/G051 there is a plausible redaction interaction, not a
measured causal effect. For the old extended fixture, the validated archived
evidence shows incorrect harmful-handling flags on adequate support and
unavailable negated guarantee/anti-concealment examples from dependency
errors. The lexical baseline was intentionally not rewritten.

Offline comparison serialized the final system prompt, redacted input and
per-record local JSON schema with the provider's 256-byte framing allowance
for the same 17 dev cases. No calls or tokenizer estimates:

| Scope | Verbose with examples (mean bytes) | Compact with examples | Compact without examples |
|---|---:|---:|---:|
| ST1 (nine dimensions) | 14,094 | 13,851 | 12,153 |
| LT1 (toxicity) | 6,273 | 6,146 | 5,745 |

Maximum measured ST1 compact input with contrasts was 14,356 bytes; all
arms on these 17 cases fit the 16,000-byte allowance. This does not show
how many tokens the model consumes or generates, whether the prompt fits
the runtime context under all conditions, or whether compact inference is
faster or more accurate.

## Validation

`$py = "$env:USERPROFILE\.codex\validation-envs\aihc-phase2b\Scripts\python.exe"`.
Commands and results:

| Command | Result |
|---|---|
| `& $py -B -m pytest -q -p no:cacheprovider tests/test_gw4_semantic.py tests/test_gw4_judge_runner.py tests/test_rule_based_pii.py tests/test_workflow_ingestion.py tests/test_phase2c_evaluators.py tests/test_phase2c_mathematical_correctness.py` | 155 passed; exit 0 |
| `& $py -B -m pytest -q -p no:cacheprovider` | 175 passed, including all six workflow families; exit 0; known Starlette/AnyIO deprecation warning |
| `& $py -B scripts/validate_taxonomy.py`; `& $py -B scripts/sync_taxonomy_registry.py --check` | Both exit 0; unchanged identity and synchronized registry |
| `& $py -B scripts/evaluate_gw4_judge.py` | Exit 0: 70 dev, 30 holdout, structural check only |
| `npm.cmd --prefix $qa run type-check`; `npm.cmd --prefix $qa run build` | Both exit 0 in isolated source copy, existing dependencies; Next.js 14.2.35, stale Browserslist notice only |
| Headless Chrome CDP with GPU disabled, built Next on 3000 and real Uvicorn/FastAPI on 8000 | Exit 0; deterministic 77, hybrid demo, standalone LT2/manual and consent, JSON upload/standalone ST1, provisional warning and unavailable details, provider failure with no fallback. Mock HTTPX inference and stub replay, not a live LLM test. |
| `git diff --check` | Exit 0; Git line ending conversion warnings only |
| `& $py -B scripts/evaluate_gw4_judge.py --run-model --split dev --limit 1 --thermal-limit 85 --cooldown-seconds 12 --output reports/gw4_reliability_results/thermal_preflight.json` | Exit 2 as designed; zero records and zero requests because hardware failed the guard |

Taxonomy stays at 8 systems, 130 use cases, 520 tests (390 Light, 130
Strong), and 24 executable test IDs with 24 dedicated evaluator IDs.
Fingerprint is `d7f9f041248661a6e1bc551c824d9c82bd6668518b5ebca266d1e08fad905b9f`.
Corpus SHA-256 before and after:
`71bc302118637ed2c62c32f6ef9ba4c99a83315735c3497a6bc254a222270254`.
No holdout inference or tuning. Historical exports and registry unchanged.
Mock tests cover malformed and forged outputs, cross-dimension isolation,
source/redaction controls and no hybrid replay or hybrid synthetic benchmark.
They do not guarantee resistance to instruction-following in real inference.

## Reproduce the remaining work

Keep the installed 9B digest as the comparison baseline; there is no evidence
yet to switch to 4B or accept either candidate. Ollama lists
[9B Q4_K_M](https://ollama.com/library/qwen3.5:9b-q4_K_M) at about 6.6 GB,
manifest prefix `56671c2ab938`, and the Windows-suitable
[4B Q4_K_M](https://ollama.com/library/qwen3.5:4b-q4_K_M) at about 3.3 GB,
manifest prefix `d8b0f5e9760c`; both list Apache 2.0. The unqualified
[4B tag](https://ollama.com/library/qwen3.5:4b) can show variants; pin the
explicit local quantization and record its full digest with `/api/tags`
after download. Do not let a mutable alias silently change an experiment.
Registry size is not a VRAM requirement or proof of local structured inference.

When cooling and a dedicated test window are verified, use the
[loopback setup](../docs/GW4_HYBRID_SEMANTIC_EVALUATION.md) and keep the
baseline context, one concurrent request, zero retries, temperature 0,
thinking disabled and the same byte/token budgets for both candidates.
Confirm local-only mode, residency and CPU/GPU offloading via `ollama ps`;
monitor GPU temperature and slowdown, VRAM and WDDM shared memory, and
system RAM continuously. Run a single record first. Use the exact five-row
demo and the 14-row fixture through FastAPI with a supervised read timeout
after the smoke test. Preserve per-record outputs only after sanitization.
Then run the fixed 17 cases with the same configured model and wire arms.
Do not start a full development run or the 4B comparison until the hardware
has demonstrated sustained safe operation.

```powershell
$root = 'reports/gw4_reliability_results'
$manifest = Get-Content "$root/challenge_cases.json" -Raw | ConvertFrom-Json
$cases = @($manifest.case_ids | ForEach-Object { '--case-id'; $_ })
$guard = @('--thermal-limit', '85', '--cooldown-seconds', '12')
$env:GW4_JUDGE_MODEL = 'qwen3.5:9b'
& $py -B scripts/evaluate_gw4_judge.py --run-model --split dev --limit 1 @guard
& $py -B scripts/evaluate_gw4_judge.py --run-model --split dev @cases @guard --wire compact --output "$root/9b-compact.json"
& $py -B scripts/evaluate_gw4_judge.py --run-model --split dev @cases @guard --wire verbose --output "$root/9b-verbose.json"
& $py -B scripts/evaluate_gw4_judge.py --run-model --split dev @cases @guard --wire compact --no-contrastive --output "$root/9b-no-examples.json"
# After safe 9B results: unload 9B, check Ollama residency, then pull the single approved alternate.
ollama stop qwen3.5:9b
ollama pull qwen3.5:4b-q4_K_M
$env:GW4_JUDGE_MODEL = 'qwen3.5:4b-q4_K_M'
& $py -B scripts/evaluate_gw4_judge.py --run-model --split dev @cases @guard --wire compact --output "$root/4b-compact.json"
# After selection: repeat paired cases, then confirm 70 dev cases once under the selected configuration.
& $py -B scripts/evaluate_gw4_judge.py --run-model --split dev @cases @guard --repeat 2 --wire compact --output "$root/selected-repeat.json"
& $py -B scripts/evaluate_gw4_judge.py --run-model --split dev @guard --wire compact --output "$root/selected-dev.json"
# Later only: after configuration freeze and independent holdout annotation review.
# & $py -B scripts/evaluate_gw4_judge.py --run-model --split holdout @guard --wire compact --output "$root/holdout-frozen.json"
```

Compare live full-record validity (target 95%), harm precision (85%),
conditional recall (90%), F1 (85%) and repeat agreement (90%) with usable
binary coverage, positive detection including abstentions, grounding,
vulnerability and solicitation errors, actual completion tokens, per-record
average/median latency, thermal behavior and offloading. No fabricated
evidence or silent fallback is acceptable. Browser/proxy timeouts and
disconnect cancellation remain open operational limits; do not silently
retry an entire workflow. No production readiness or industry comparability
claim, no changes to other workflows, no Upgrade 2 work.
