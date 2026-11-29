# ASR reference evaluation

`evaluate_asr_reference.py` scores one pinned English Tiny inference against the reference transcript for the 11-second `jfk.wav` sample already used by this project. It writes the audio/model SHA-256, model revision, normalized WER and CER, wall time, real-time factor, and Linux child peak RSS into a JSON record. Scoring is case-insensitive and removes punctuation; CER also ignores whitespace. The workflow observes IP network syscalls during inference and uploads the raw output and trace.

The fixture URL is pinned to `ggml-org/whisper.cpp` commit `79b11911d9d38c4be2fc7dc8b4efeff3324c090f`; its expected SHA-256 is `59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e`. The media is fetched only for evaluation, is not copied into the workflow artifact, and is not included in packages. The upstream repository license is not assumed to cover the audio media itself. This single sample is a reproducibility and metric smoke check, not a representative accuracy claim. It does not measure multilingual quality, timestamp alignment, noise robustness, silence classification, or device behavior.

Run the evaluation from a directory with the pinned English model installed beside an ASR-enabled `speech-studio` binary:

```sh
python3 benchmarks/evaluate_asr_reference.py \
  target/release/speech-studio /path/to/jfk.wav dist/asr-reference/metrics.json
```
