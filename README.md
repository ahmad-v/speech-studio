# Speech Studio

Offline speech and transcript workbench. This is a development snapshot (0.1.0-alpha.1), not a verified release or installer.

This independent studio uses Localwright at source level. There is no separate mandatory Localwright installation.

## Current functionality

- Local PCM16 WAV inspection, preparation, peak waveform export, and an energy-based activity estimate.
- Bounded native playback and waveform navigation for WAV, FLAC, MP3, OGG, AAC/M4A and AIFF decoders. MP4 audio is decoded through a bounded in-memory Symphonia route so malformed or incomplete container length metadata cannot reach Rodio's panicking MP4 initialization path.
- A separate Iced audio workspace (`speech-studio --audio`) provides bounded offline multi-format playback, selectable local input devices, native PCM16 WAV recording with explicit stop and live elapsed status, a clickable waveform/playhead, synchronized transcript cue seeking, multiline cue text and timing edits, literal find/replace, filtered cue navigation and shared undo/redo.
- Optional TTS builds use the Sherpa worker for Kitten Nano English synthesis. Diarization packs are hash-pinned and separately licensed; the workspace integrates cue labeling, manual correction and schema-v4 persistence. After an earlier combined in-process invalid-pointer failure, the focused installed Linux x64 run 46403953887 successfully exercised Whisper ASR, Kitten synthesis, English-to-French translation and repeated diarization through a Localwright-managed worker, with network access denied. This verifies one combined Linux edition, not native-device behavior or broad inference quality. The earlier controlled DER was 28.15% on six utterances and remains limited evidence. See [diarization provenance](docs/DIARIZATION.md) and [TTS provenance and verification status](docs/OFFLINE_TTS.md).
- The audio workspace can open a native, editable English-to-French text-translation window backed by a separately installed, hash-verified offline Marian model pack. This is distinct from Whisper speech-to-English. Its hosted inference step compiled and translated “Good morning.” as “Bonjour.” with network syscalls absent; an exact-head hosted workflow passed the offline inference and network-blocked smoke. Broad translation quality and native target coverage remain unmeasured. See [offline translation](docs/OFFLINE_TRANSLATION.md).
- An optional `tts` feature adds experimental offline English synthesis for the pinned Kitten Nano model, with eight voices and a hash-verified private pack. Hosted integration and five-target builds, offline inference, and WAV validation passed; voice quality, pronunciation, performance, device behavior, and installation lifecycle remain unverified. See [TTS provenance and verification status](docs/OFFLINE_TTS.md).
- UTF-8 SRT, WebVTT, LRC, JSON, and plain-text exchange, with bounded transcript and cue-range editing.
- Unicode-aware transcript summaries and local language estimates.
- Optional CPU Whisper integration. Model weights are not included in the baseline application or repository; the app never downloads models. A separate manual workflow can build short-lived, hash-verified English and multilingual expansion-pack artifacts.
- The optional ASR build also exposes `detect-language`, which calls Whisper's native language-identification API without transcription. Its pinned Linux x64 FLEURS run scored 78/80 across four locales (20 controlled read-speech utterances each); this sample is not a broad accuracy claim. See [the measured result and limits](docs/VERIFICATION.md#direct-whisper-language-identification-evaluation).

The project is intended to remain free, local and offline, without tracking, advertising, subscriptions or premium features. See [the manifesto](MANIFESTO.md) for the motivation behind it.

## Development and verification

The Linux x64 source suite has fixture coverage. Recording buffer, WAV finalization and non-overwrite behavior have hardware-independent tests. Device enumeration, physical playback and recording are not hardware-verified. Five-target checks for the current feature head, engine-enabled target coverage, multilingual accuracy, packaging, and installer lifecycle are still incomplete. The energy-based activity estimate is not neural VAD. See the [build notes](docs/BUILD.md), [CI workflow roles](docs/CI.md), [status](docs/STATUS.md), [architecture](docs/ARCHITECTURE.md), and [manual](docs/MANUAL.md). The [master specification](MASTER_SPECIFICATION.md) is authoritative for remaining work.

## Citation and contributions

If the software is useful in your research, please consider citing its version once a verified release and actual repository URL exist. See `CITATION.cff`. No DOI has been assigned. Code, testing, translations and documentation are welcome. No donation account has been configured.

Original code candidate license: MIT OR Apache-2.0, pending maintainer approval and dependency review. AI-assisted source requires human review before publication.
