# ASR reference evaluation

`evaluate_asr_reference.py` runs the installed English Whisper Tiny model against one reproducible English speech excerpt. It records model and fixture hashes, normalized WER/CER, wall time, real-time factor, and child peak RSS. It also records exactly what was not measured. Scoring case-folds Unicode, removes punctuation and whitespace boundaries for word tokenization, and computes CER over alphanumeric characters without spaces.

## Reference media and rights

The checked-in 141-second mono PCM fixture is derived from the opening of the John F. Kennedy inaugural address recording held by the [John F. Kennedy Presidential Library and Museum](https://commons.wikimedia.org/wiki/File:JFK_inaugural_address.ogg?oldid=1302604457). Wikimedia Commons identifies the source recording as a U.S. government work, states that it is public domain, and applies the Public Domain Mark 1.0. The fixture manifest records the source Ogg SHA-256, derived WAV SHA-256, conversion parameters, duration, transcript source, and limitations. The short excerpt is retained in the repository so evaluation does not depend on a mutable external sample URL.

The reference text is taken from the speech transcript associated with that same archival recording. This is one English speaker and one historical recording condition; it is a reproducibility and quality measurement, not a multilingual, noise-robustness, or population-level accuracy claim. There are no independently aligned word boundaries, so timestamp accuracy is not measured. Silence/noise robustness and physical audio devices are not assessed.

## Workflow

Run the manually dispatched **Offline ASR reference evaluation** workflow on Linux x64. It builds the locked ASR CLI and pinned Tiny English model, verifies the fixture SHA-256, measures actual inference under network syscall tracing, and uploads metrics plus model/reference manifests. The audio fixture is not copied into the workflow artifact. The workflow’s no-IP-network check is separate from recognition quality.

The first 11-second `whisper.cpp` sample was used for the initial runner smoke. Its rights lineage was not documented by that repository, so those historical metrics are not treated as v1.3 scientific acceptance evidence. The reproducible fixture now uses the archival public-domain source above.

Run locally in a directory with the pinned English model installed beside an ASR-enabled binary:

```sh
python3 benchmarks/evaluate_asr_reference.py \
  target/release/speech-studio \
  benchmarks/fixtures/jfk-inaugural-first-141s.wav \
  dist/asr-reference/metrics.json
```

## Recorded reproducibility result

The first pinned model inference against the documented 141-second public-domain JFK fixture is recorded in [`results/asr-whisper-tiny-en-jfk-141s-2026-11-29.json`](results/asr-whisper-tiny-en-jfk-141s-2026-11-29.json), from [hosted run 46259404165](https://github.com/ahmad-v/speech-studio/actions/runs/46259404165). On `ubuntu-24.04` x86_64, release CPU inference with two threads measured WER 0.0348 (8/230 words), CER 0.0173 (18/1039 non-space characters), 5.50 seconds, 0.039 real-time factor, and 400,328 KiB peak child RSS. The trace check found no IPv4/IPv6 socket events during inference. This is a single English reproducibility point; it does not establish multilingual, timestamp, noise-robustness or device performance.


A second independent run on merged commit `73e686e` is recorded in [`results/asr-whisper-tiny-en-jfk-141s-2026-11-29-run46262921545.json`](results/asr-whisper-tiny-en-jfk-141s-2026-11-29-run46262921545.json). It reproduced WER 8/230 and CER 18/1039; runtime was 9.44 seconds (0.067 RTF) with 400,228 KiB peak child RSS. The first run was 5.50 seconds (0.039 RTF) with 400,328 KiB RSS. Both are the same single-fixture result under hosted Ubuntu x86_64, not independent language or speaker samples.

A third repeat on source commit `3bc6ae2`, [workflow 46274040056](https://github.com/ahmad-v/speech-studio/actions/runs/46274040056), is preserved in [`results/asr-whisper-tiny-en-jfk-141s-2026-11-29-run46274040056.json`](results/asr-whisper-tiny-en-jfk-141s-2026-11-29-run46274040056.json). It used the same pinned Tiny English model (SHA-256 `921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f`), same public-domain fixture (SHA-256 `a9ac5238ded52f67ce9233db976e3a8ecaf479f9ec3352fed281eb2d66cda37c`), and two CPU inference threads. It again measured 8/230 word errors (WER 3.4783%) and 18/1,039 non-space character errors (CER 1.7324%); runtime was 9.5479 seconds (RTF 0.06772) and peak child RSS 400,076 KiB. Network tracing observed no IPv4/IPv6 calls. This is another repeat of the same English case, not added multilingual coverage.
## Multilingual reference evaluation

`asr-multilingual-reference.yml` runs a separate, pinned multilingual Whisper Tiny evaluation on Linux x64. It uses the multilingual model manifest and SHA-256, not the English-only Tiny weights. The reference manifest pins the immutable `google/fleurs` dataset revision `70bb2e84b976b7e960aa89f1c648e09c59f894dd`, identifies its CC BY 4.0 license and paper citation, and records hashes and exact byte counts for each locale's development transcript and audio archive. Before inference, the workflow downloads those assets, verifies every hash, and extracts the first three valid TSV records for German, French, Italian and Latin American Spanish. The WAV reader accepts validated PCM16 or IEEE float32 RIFF data and converts it to canonical 16 kHz mono PCM16; both original archive-member and normalized inference-file sizes and hashes are recorded. Audio and archives are not checked into the repository or uploaded as artifacts; result JSON contains attributed reference text, hypotheses, per-sample source and normalized audio hashes, and per-language metrics.

The selection is deterministic (first three valid records in the pinned TSV order), not a randomized or population-representative sample. The pinned FLEURS schema defines `id` as an audio-sample ID and provides a gender class, but does not identify individual speakers; speaker diversity therefore remains unknown. See the pinned [FLEURS schema](https://huggingface.co/datasets/google/fleurs/blob/70bb2e84b976b7e960aa89f1c648e09c59f894dd/README.md) (`id` and `gender` fields). The inference step is separately checked for IP network calls. Per-language WER, CER, runtime/real-time factor and sampled process RSS are reported independently. The 50 ms `/proc` RSS sampling may miss short peaks. The CLI does not expose detected-language codes, and FLEURS has no independently aligned word boundaries; language-identification accuracy and timestamp accuracy therefore remain unmeasured. FLEURS is read speech in a comparatively controlled condition, so this workflow does not measure noise or silence robustness. A successful workflow would provide exploratory quality evidence for these 12 utterances only, not broad accuracy claims. Scorer unit tests are distinct from actual inference results; results are not available until the workflow has run and completed successfully.


The expanded 80-record run on source commit `1af25793d791908c31fa8ac53c387f5d91af7278` is recorded in [`results/asr-whisper-tiny-multilingual-fleurs-dev-80-2026-11-29-run46289941079.json`](results/asr-whisper-tiny-multilingual-fleurs-dev-80-2026-11-29-run46289941079.json). It evaluated 20 deterministic FLEURS dev records for each of German, Latin American Spanish, French and Italian using Whisper Tiny multilingual (SHA-256 `be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21`) on Linux x86_64 CPU with two threads. Per-language WER was 23.72%, 17.31%, 43.58%, and 33.59%, respectively; CER was 8.00%, 5.39%, 16.30%, and 10.61%. Per-language runtime factors ranged from 0.134 to 0.222; sampled peak RSS ranged from 296,820 to 297,888 KiB. Inference made no IPv4/IPv6 network calls. This deterministic controlled read-speech sample is not a population-level or broad multilingual accuracy claim; speaker identity, language-identification accuracy, timestamp accuracy, and noise/silence robustness remain unmeasured.
