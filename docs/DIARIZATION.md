# Offline speaker diarization (development pack)

Speech Studio now has a Rust diarization module for sherpa-onnx 2.0.3. It
combines pyannote segmentation, 3D-Speaker ERes2Net embeddings,
and sherpa-onnx clustering. The operation accepts only bounded 16 kHz mono
PCM16 WAV input (up to ten minutes), runs locally, checks cancellation before
and after the native inference call, and validates all installed model hashes
before loading native inference. Native inference itself is currently not
interruptible.

The model files are not checked into Git. To assemble an unsigned local
development bundle, download the pinned upstream assets and run:

```sh
curl -fL --retry 3 \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2 \
  -o /tmp/speaker-segmentation.tar.bz2
curl -fL --retry 3 \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx \
  -o /tmp/speaker-embedding.onnx
python3 packaging/diarization_pack.py \
  /tmp/speaker-segmentation.tar.bz2 /tmp/speaker-embedding.onnx /tmp/speaker-pack
```

The packager checks the exact source archive/model hashes, extracts only the
required model and notices, verifies each emitted asset, and produces
`speaker-diarization-pyannote3-3dspeaker-v1.zip`. Install the extracted
`engines/speaker-diarization-pyannote3-3dspeaker-v1` directory alongside the
application executable. Inference does not access the network. This does not
yet mean that the standard studio installers include the pack.

## Provenance and model licenses

The segmentation model is the int8 ONNX conversion of
[`pyannote/segmentation-3.0`](https://huggingface.co/pyannote/segmentation-3.0)
from the sherpa-onnx speaker-segmentation release. The upstream model declares
MIT. The embedding model is the 3D-Speaker ERes2Net-Base model from Alibaba
DAMO Academy, distributed by the sherpa-onnx speaker-recognition release; its
upstream [3D-Speaker project](https://github.com/modelscope/3D-Speaker)
declares Apache-2.0. Each license notice and the model card are included in the
pack. Engine licensing and notices are handled as
part of the sherpa-onnx dependency/package notices. The Revai/Reverb model is
excluded because its model agreement limits it to non-production use.

`packaging/diarization/manifest.json` records model identities, source URLs,
SHA-256, byte lengths and separate licenses. The hashes were checked against
the downloaded upstream artifacts during implementation. The embedding model
card identifies 3D-Speaker training data; no training dataset files are in the
pack, and dataset terms are separate from the model's stated license.

## Output meaning and verification status

Inference outputs time spans with recording-local speaker indices and backend
confidence scores. These indices only distinguish clusters within a recording;
they are not identity recognition. Output can be mapped to transcript cues by
maximum interval overlap and serialized as a versioned transcript with editable
labels. Uncovered cues remain unlabeled. Overlapping turns are simplified to
one label per transcript cue. Short turns, overlapping voices, noise, similar
voices and language coverage can affect quality. The confidence score is not a
calibrated probability.

Packaging tests cover deterministic asset allowlisting, model hash rejection,
license inclusion and archive-link rejection. The actual upstream model files
were downloaded and assembled on 2026-11-28; an approximately 41 MB ZIP passed
the packager and contained both model files and both license notices.

With a build that enables the existing `tts`/sherpa feature,
`verify-diarization-pack` checks the app-relative pack; `diarize-speakers`
writes a bounded turns report; and `diarize-transcript` accepts the WAV as
Input, an SRT path as Parameter, and a new JSON output. The native audio
workspace exposes diarization for the loaded WAV and transcript, shows
recording-local labels on cue rows, supports manual cue reassignment and speaker
renaming, and saves recording-local labels in normal audio-workspace schema v4;
readers remain compatible with project schemas v1–v3. Check run 46327401077
passed for commit `8177848582e3849d37267e1095c4e68c8f42a611`; offline installed
pack inference passed on Linux x64 in workflow
[46327395784](https://github.com/ahmad-v/speech-studio/actions/runs/46327395784).

That run evaluated a deterministic six-utterance, two-narrator sequence
derived from LibriSpeech test-clean (OpenSLR SLR12, CC BY 4.0), with 600 ms
silence between read-audiobook turns. The downloaded 346,663,984-byte source
archive passed its published MD5 and pinned SHA-256
`39fde525e59672dc6d1551919b1478f724438a95aa55f874b576be21967e6c23`; the
assembled 40,345 ms mono fixture SHA-256 is
`230e4f03ea9fdab597c82e731561cc4f0f8d9d530440c1d9201b77ad1167afc5`. The
offline pack uses sherpa-onnx 2.0.3, segmentation model SHA-256
`d582f4b4c6b48205de7e0643c57df0df5615a3c176189be3fc461e9d18827b5d`, and
speaker embedding model SHA-256
`f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498`.

Using 10 ms frames, a 250 ms half-window collar around reference boundaries,
and excluding overlapping reference frames, the observed DER was 28.15%:
3,440 ms missed speech, 0 ms false alarm, 6,240 ms speaker confusion, and
34,390 ms scored reference speaker time. Inference took 8.381 seconds (RTF
0.208) and sampled peak process-tree RSS was 221,856 KiB at 50 ms intervals.
The trace found no IPv4/IPv6 network calls. RSS sampling may miss brief peaks
and tracing adds overhead. This controlled read-speech turn test is limited
evidence, not spontaneous conversation, overlap/noise, broad speaker coverage,
or a population-level accuracy claim. Speaker mapping differentiates speakers
within this recording and does not identify people. Synthetic sequential-turn
DER was 3.41%; it is a regression check, not accuracy evidence. The PR does not
verify physical audio devices or installed desktop package lifecycle.
