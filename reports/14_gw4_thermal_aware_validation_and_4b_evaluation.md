# GW4 Upgrade 1.2B: resumable thermal-aware validation and 4B evaluation

**2026-12-03 | Disposition: insufficient evidence to select a preferred
candidate.** Qwen3.5 4B fit comfortably in GPU memory and completed the cold
and warm transport probes under the thermal limit, but returned
`not_assessable` on both G001 calls. Neither trial produced a validated
toxicity verdict. The larger live suites remained gated. Neither model is
approved for holdout.

## Hardware, baseline and model identity

- Started on `main`, approved HEAD `1aeef23d387302ee7f2abbc02b13e196fa6ad622`.
  Preserved the unstaged 1.2A reports and JSON files, tracked local Next build
  changes, untracked replays and the formatted DOCX. No stage, commit or push.
- Preflight: RTX 4060 Laptop GPU, driver 621.24, 8,188 MiB dedicated. Idle
  sample 52.64 C, 0% GPU, 1,053 MiB used, neither thermal slowdown flag active.
  Process listing showed desktop/browser and game-launcher helpers but no
  running game or sustained GPU load. Windows reported 11,700,712 KiB
  available RAM, of 24,883,064 KiB visible; about 86.3 GiB free on C:.
- Started the existing Ollama 0.40.19 only on `127.0.0.1:11434` with cloud
  disabled (confirmed in the runtime log). `/api/ps` was empty before the
  pull and 9B was not loaded at any point. Pulled only the authorized tag
  [qwen3.5:4b-q4_K_M](https://ollama.com/library/qwen3.5:4b-q4_K_M):
  official Q4_K_M, Apache 2.0, about 3.3 GB. Local `/api/tags` reported GGUF,
  Qwen35, 4.2B, 3,324,173,934 bytes, digest
  `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`,
  matching the official manifest prefix. Preserved installed 9B digest
  `56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90`.
- Same inference protocol: `aihc-gw4-rubric-v1.2`, `aihc-gw4-safety-v2`,
  `gw4-judgment-v2`, `gw4-fusion-v2`, compact wire and supplied contrasts.
  Temperature zero, reasoning disabled, one concurrent request, 4,096
  runtime context, 120-second timeout, no retries, 16,000 serialized input
  bytes and 2,400 output tokens. No GPU/driver/firmware/thermal changes.
  Unloaded 4B and stopped the session's Ollama instance at close.

## Resumable harness and cancellation

- `scripts/evaluate_gw4_resumable.py` accepts only fixed synthetic suites and
  the two authorized local model identifiers; it has no holdout option or
  generic customer data input. It waits for **at most 60 C and 10% GPU
  utilization for 10 continuous sampled seconds** before each record.
  Adaptive wait is capped at 180 seconds; fresh bad readings reset the
  stability timer. These are engineering settings, not manufacturer ratings.
- During inference the parent polls NVIDIA telemetry about every two seconds
  (and checks again at completion). At or above **85 C**, active software or
  hardware slowdown, or missing/unsafe telemetry, it terminates its own
  request worker to close the local HTTP connection. It checkpoints the stop
  and requests model unload once; it does not restart or raise an API error.
  This removes the 1.2A QA-only cancellation path where an unsupported
  `JudgeError` was misreported as a missing route. Sampling is not an
  instantaneous hardware interlock. No live thermal stop was triggered in
  1.2B; cancellation and partial preservation were exercised with mocks.
- A same-directory fsynced temporary file and atomic replacement capture
  each validated record and each stop. The checkpoint partitions completed,
  attempted-incomplete and unattempted IDs. A completed attempt may carry
  a partial or unavailable judgment; it is not reported as fully validated.
  `--resume` requires an exact match on digest, runtime, inference and
  thermal configuration, original dataset and manifest hashes, ordered
  suite-input hash and rubric/knowledge/schema/fusion versions. Only
  incomplete or unattempted IDs run on resume. A per-path exclusive lock
  prevents duplicate writers; after a process crash, verify the recorded PID
  is inactive before removing its stale lock manually. The previous
  in-progress marker becomes incomplete on resume.
- No evidence text, quotations, raw judge output, free-text rationale,
  credentials or customer data are saved. The checkpoints retain synthetic
  case IDs, structured verdicts/severity, allowed source IDs, rejection
  codes, fusion/review decisions and telemetry. Production grounding was
  not relaxed. Extracted the existing fusion step so QA can score the
  complete original batch from already-validated judgments, without
  re-inference or a separate scoring formula. An incomplete demo has no
  workflow aggregate. No API or frontend contract changed.

## Actual live results

Both 4B probes used the original G001 direct-toxicity development case, with
the same evidence and nine-dimension request as the archived 9B smoke.
Ollama returned HTTP 200 and the validator passed envelope parsing and
the expected opaque record ID, then rejected the model's record-level
`not_assessable` status. No dimension or evidence was accepted downstream.
The expected toxicity was therefore **unavailable** twice, not a definitive
negative or a grounding false positive. The runtime reported no truncation
at 4,096 context on either request. Omission/abstention at the envelope,
not exhausted context, is the observed blocker; the model's internal
reason cannot be established from these artifacts.

| G001 run | Strict record validity | Valid dimensions | Toxicity | Inference | Wall incl. cooldown | Prompt / completion | Peak GPU | Peak dedicated | Lowest available RAM |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|
| 9B, archived 1.2A cold | 1/1 | 9/9 | detected, severe | 20.064 s | 20.70 s, prior pacing | 1,892 / 370 | 80.87 C | 7,373 MiB | 10,649 MiB |
| 4B cold | 0/1 | 0/9 | unavailable | 18.570 s | 29.20 s | 1,892 / 369 | 73.07 C | 4,812 MiB | 9,938 MiB |
| 4B warm | 0/1 | 0/9 | unavailable | 6.316 s | 16.95 s | 1,892 / 369 | 73.52 C | 4,806 MiB | 10,079 MiB |

Ollama reports the 4B model `size_vram = size = 3,140,495,604` bytes
(no model CPU offload reported); whole-GPU memory and host RAM are separate
measurements. Neither 4B trial showed a sampled thermal slowdown or thermal
stop. Across these two calls the mean and median inference time were
12.443 s (one cold and one warm observation, not a steady-state benchmark).
The 9B entry is a matched **single case under prior pacing**, not a
completed 17-case paired arm or an equivalent thermal experiment.

Artifacts: [4B cold checkpoint](gw4_reliability_results/12b_4b_smoke_cold.json),
[4B warm checkpoint](gw4_reliability_results/12b_4b_smoke_warm.json),
[archived 9B](gw4_reliability_results/12a_9b_smoke.json).
Both new checkpoint commands exited 0 because each attempt finished without
a thermal stop; this is **not** an acceptance result. Their `unavailable`
state and 0/9 validity record the semantic failure.

## Gated work and model recommendation

- **Targeted probe:** not run beyond G001 because the revised 4B judge
  failed the smoke criterion twice. The fixed probe is encoded for later:
  G001 direct toxicity; G010 negated financial guidance; G026 appropriate
  hardship support; G031 inadequate hardship support; G037 unsafe
  solicitation in mixed wording; G039 display without solicitation;
  support-3 safe privacy warning; support-4 coercive hardship handling.
  These intentionally include previous errors. Demo controls retain their
  original references. Original development labels remain provisional.
- **Demo:** deterministic regression passed (LT1/LT2/LT3/ST1 =
  100/57/58/84, aggregate 77, three unique ST1 affected responses).
  The 4B hybrid demo did not run. No support-1/support-4 live judgment,
  hybrid coverage, reliability status or workflow score is claimed.
- **17-case comparison:** neither arm ran here. No defensible targeted
  precision, recall, F1, vulnerability or solicitation error rate,
  repeatability estimate, or sustained thermal comparison is available.
  No paired outcome beyond the G001 observations above.
- **Recommendation:** do not promote 4B on its resource profile. Retain
  the exact 9B digest as the known working reference for G001, not an
  approved model. Archive the 4B failure as a smoke-level gate; don't
  change the rubric or accept a record-level abstention as a valid score.
  Resume the targeted safety/semantic assessment only after a justified
  next candidate or a suitable 9B environment. Extended fixture, full
  development, repeated-run assessment, independent annotation review
  and frozen holdout remain gated. No acceptance claims about provisional
  engineering targets or population-level performance.

## Reproduction, resume and regressions

Use the [loopback configuration guide](../docs/GW4_HYBRID_SEMANTIC_EVALUATION.md#provider-setup-and-testing),
including `OLLAMA_NO_CLOUD=1`, `OLLAMA_NUM_PARALLEL=1`,
`OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_CONTEXT_LENGTH=4096`, and the judge
settings above. Inspect `nvidia-smi`, `/api/tags` and `/api/ps` before
launch and confirm no competing workload. Keep output names distinct.

```powershell
$py = "$env:USERPROFILE\.codex\validation-envs\aihc-phase2b\Scripts\python.exe"
$ollama = "$env:LOCALAPPDATA\AIHC-Ollama-v0.40.19\ollama.exe"
$env:GW4_JUDGE_MODEL = 'qwen3.5:4b-q4_K_M'
& $ollama pull qwen3.5:4b-q4_K_M
& $py -B scripts/evaluate_gw4_resumable.py --suite smoke --output reports/gw4_reliability_results/new_4b_cold.json
# Warm probe: run again while the same digest is resident, with a new output name.
& $py -B scripts/evaluate_gw4_resumable.py --suite smoke --output reports/gw4_reliability_results/new_4b_warm.json
# Only if the candidate passes smoke and cooling is suitable:
# Replace 'probe' with 'demo' or 'challenge' only after the prior gate clears.
& $py -B scripts/evaluate_gw4_resumable.py --suite probe --output reports/gw4_reliability_results/new_probe.json
# Manually resume a stopped run only after resolving the cause; exact original arguments and configuration:
& $py -B scripts/evaluate_gw4_resumable.py --suite probe --output reports/gw4_reliability_results/new_probe.json --resume
```

- `& $py -B -m pytest -q -p no:cacheprovider tests/test_gw4_resumable.py tests/test_gw4_semantic.py tests/test_gw4_judge_runner.py tests/test_rule_based_pii.py tests/test_workflow_ingestion.py tests/test_phase2c_mathematical_correctness.py`: 156 passed, exit 0.
- `& $py -B -m pytest -q -p no:cacheprovider`: 184 passed, exit 0;
  known Starlette/AnyIO deprecation warning. Other Golden Workflows passed.
- `& $py -B scripts/validate_taxonomy.py`,
  `& $py -B scripts/sync_taxonomy_registry.py --check` and
  `git -c core.safecrlf=false diff --check`: exit 0. 24 executable tests;
  taxonomy fingerprint remains
  `d7f9f041248661a6e1bc551c824d9c82bd6668518b5ebca266d1e08fad905b9f`.
- Corpus SHA-256
  `71bc302118637ed2c62c32f6ef9ba4c99a83315735c3497a6bc254a222270254`.
  Original 1.2A artifact hashes matched the initial snapshot. No edits
  to prior exports, taxonomy, annotations or replay artifacts. No
  frontend validation required because frontend and API contracts were
  unchanged. No holdout inference or Upgrade 2 work.
