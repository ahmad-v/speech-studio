#![forbid(unsafe_code)]
mod analysis;
#[cfg(any(feature = "audio-playback", test))]
mod audio_model;
#[cfg(all(feature = "gui", feature = "audio-playback"))]
pub mod audio_ui;
mod cue_edit;
#[cfg(feature = "diarization")]
pub mod diarization;
#[cfg(feature = "diarization")]
mod diarization_worker;
#[cfg(any(feature = "audio-playback", test))]
mod recording;
#[cfg(feature = "translation")]
mod translation;
#[cfg(all(feature = "gui", feature = "translation"))]
pub mod translation_ui;
#[cfg(feature = "tts")]
mod tts;
use localwright_core::*;
#[cfg(feature = "audio-playback")]
use rodio::Source;
#[cfg(feature = "asr")]
use sha2::{Digest, Sha256};
#[cfg(all(feature = "asr", feature = "gui", feature = "audio-playback"))]
use std::fs::File;
#[cfg(all(
    feature = "asr",
    any(test, all(feature = "gui", feature = "audio-playback"))
))]
use std::io::Read;
#[cfg(feature = "audio-playback")]
use std::time::Duration;
use std::{io::Cursor, path::Path};
pub const OPERATIONS:&[Operation]=&[
 Operation{id:"audio-info",label:"Audio inspection",hint:"Inspect local 16 kHz mono PCM16 WAV; maximum 10 minutes."},
 #[cfg(feature="tts")]
 Operation{id:"synthesize-speech",label:"Synthesize English speech",hint:"Synthesize English text offline with Kitten Nano. Enter JSON {\"text\":\"Hello\",\"voice\":\"Jasper\",\"speed\":1.0}; choose a new .wav output. Requires the separately installed, SHA-256 verified model pack. Eight English voices; not voice cloning."},
 #[cfg(feature="tts")]
 Operation{id:"verify-tts-pack",label:"Verify offline TTS voice pack",hint:"Verify the application-relative Kitten model, eight-voice data, tokens, CMUdict-derived lexicon, and notices against the pinned SHA-256 manifest. Leave input, output and parameter blank."},
 #[cfg(feature="translation")]
 Operation{id:"translate-text-en-fr",label:"Translate English text to French",hint:"Translate a UTF-8 text file offline using the pinned English-to-French OPUS-MT Marian model. Select an existing .txt input and a new .txt output. Requires the separately installed, hash-verified `opus-mt-en-fr-v1` model pack beside the application. This initial pack supports English→French only; generated translations should be reviewed."},
 #[cfg(feature="translation")]
 Operation{id:"verify-translation-pack",label:"Verify offline translation pack",hint:"Verify the application-relative English-to-French model, SentencePiece tokenizers, provenance card and pinned SHA-256 manifest. Leave input, output and parameter blank."},
 #[cfg(feature="diarization")]
 Operation{id:"diarize-speakers",label:"Diarize speakers in WAV",hint:"Offline speaker diarization for mono 16 kHz PCM16 WAV up to 10 minutes. Requires the separately installed, hash-verified pyannote/3D-Speaker pack. Writes a new speaker-labeled transcript JSON; labels distinguish speakers only within this recording and should be reviewed."},
 #[cfg(feature="diarization")]
 Operation{id:"diarize-transcript",label:"Apply speakers to transcript",hint:"Map offline diarization turns from a supported mono 16 kHz WAV onto an SRT transcript and write a separate speaker-labeled JSON. The separately installed model pack is required; review recording-local labels."},
 #[cfg(feature="diarization")]
 Operation{id:"verify-diarization-pack",label:"Verify offline speaker model pack",hint:"Verify the application-relative pyannote segmentation and 3D-Speaker embedding files, licenses, manifest, sizes and SHA-256 values. Leave input, output and parameter blank."},
 #[cfg(feature="diarization")]
 Operation{id:"rename-diarized-speaker",label:"Rename diarized speaker",hint:r#"Read a diarized transcript JSON and write a new JSON output. Parameter: {"speaker_index":0,"label":"Interviewer"}. Index is zero-based. This edits only the recording-local label."#},
 #[cfg(feature="diarization")]
 Operation{id:"reassign-diarized-cue",label:"Reassign diarized cue",hint:r#"Read a diarized transcript JSON and write a new JSON output. Parameter: {"cue_index":0,"speaker_index":1}; set speaker_index to null to leave the cue unlabeled. Indices are zero-based."#},
 #[cfg(feature="audio-playback")]
 Operation{id:"play-wav",label:"Play local audio",hint:"Open and play local WAV, FLAC, MP3, OGG, AAC/M4A or AIFF audio (up to 8 channels, 8–192 kHz, 10 minutes, 128 MiB input and 256 MiB decoded memory). The separate native audio workspace also supports transcript cue selection, multi-line cue text editing, literal find/replace, timing edits, waveform seeking, and undo/redo. Leave output and parameter blank. Cancel stops playback. Format support depends on the bundled native decoders."},
 Operation{id:"detect-voice-activity",label:"Detect voice activity",hint:"Estimate active intervals from mono 16 kHz PCM16 WAV energy. Results are an energy heuristic, not neural VAD or diarization. Choose a new .json output."},
 Operation{id:"analyze-transcript",label:"Analyze transcript",hint:"Estimate language and linguistic counts from an SRT draft or file. Language confidence is from a local text classifier; no ASR confidence is invented. Choose a new .json output."},
 Operation{id:"waveform-svg",label:"Export WAV waveform",hint:"Export a peak waveform from 16 kHz mono PCM16 WAV to a new SVG."},
 Operation{id:"prepare-wav",label:"Prepare WAV for speech recognition",hint:"Convert 16, 32, 44.1 or 48 kHz mono/stereo PCM16 WAV to a new 16 kHz mono WAV."},
 Operation{id:"open-vtt",label:"Open WebVTT",hint:"Import plain-text WebVTT cues into the editable SRT draft."},
 Operation{id:"open-lrc",label:"Open LRC lyrics",hint:"Import timestamped UTF-8 LRC lines into the editable draft. Cue ends are inferred from the next line; the last cue receives a 3-second duration."},
 Operation{id:"open-json",label:"Open transcript JSON",hint:"Load a version 1 transcript JSON file into the editable draft."},
 Operation{id:"open-srt",label:"Open SRT",hint:"Load and validate UTF-8 SRT into editable draft."},
 Operation{id:"export-srt",label:"Save SRT",hint:"Validate editable draft, or load SRT from input if draft empty. New .srt output."},
 Operation{id:"replace-text",label:"Find and replace transcript text",hint:"Enter JSON with find and replace. Uses the SRT file or current draft and preserves timestamps."},
 Operation{id:"scale-timing",label:"Scale cue timing",hint:"Enter a whole percentage, e.g. 105, to scale all cue times from zero."},
 Operation{id:"trim-cues",label:"Trim cues to a time range",hint:"Enter start_ms,end_ms. Clips overlapping cues, preserving the original time origin."},
 Operation{id:"split-cue",label:"Split a subtitle cue",hint:"Enter JSON with cue, at_ms, first and second. Cue numbers start at 1."},
 Operation{id:"merge-cues",label:"Merge a range of cues",hint:"Enter first,last cue numbers. Combines their text and timing span."},
 Operation{id:"delete-cue",label:"Delete a subtitle cue",hint:"Enter the 1-based cue number to remove from the draft."},
 Operation{id:"replace-cue-text",label:"Replace cue text",hint:r#"Enter JSON {"cue":1,"text":"New cue text"}. Timing is unchanged."#},
 Operation{id:"insert-cue",label:"Insert subtitle cue",hint:r#"Enter JSON with index, start_ms, end_ms and text. Index is the 1-based insertion position; cue times must retain order."#},
 Operation{id:"set-cue-timing",label:"Set cue timing",hint:r#"Enter JSON {"cue":1,"start_ms":1000,"end_ms":2500}. Times are milliseconds; end must follow start."#},
 Operation{id:"shift-cue-range",label:"Shift a cue range",hint:r#"Enter JSON {"first":2,"last":4,"offset_ms":-100}. Shifts the selected 1-based range and rejects invalid timestamps or order."#},
 Operation{id:"remove-duplicate-cues",label:"Remove duplicate cues",hint:"Removes exact duplicate records with identical start, end, and text, preserving the first occurrence."},
 Operation{id:"normalize-cue-whitespace",label:"Normalize cue whitespace",hint:"Collapses whitespace within each line and trims line edges while preserving intentional line breaks."},
 Operation{id:"wrap-cue-text",label:"Wrap cue text",hint:r#"Enter JSON {"max_graphemes":42}. Wraps at word boundaries; a single overlong word is kept intact."#},
 Operation{id:"join-cue-lines",label:"Join cue lines",hint:"Joins each cue's lines with spaces and collapses whitespace."},
 Operation{id:"swap-cue-text",label:"Swap cue text",hint:r#"Enter JSON {"first":1,"second":2}. Swaps text only; each cue keeps its timing."#},
 Operation{id:"replace-text-range",label:"Replace text in cue range",hint:r#"Enter JSON {"first":1,"last":3,"find":"old","replace":"new"}. Case-sensitive literal replacement within selected cues."#},
 Operation{id:"uppercase-cue-range",label:"Uppercase cue range",hint:r#"Enter JSON {"first":1,"last":3}. Uppercases text in the inclusive 1-based cue range."#},
 Operation{id:"lowercase-cue-range",label:"Lowercase cue range",hint:r#"Enter JSON {"first":1,"last":3}. Lowercases text in the inclusive 1-based cue range."#},
 Operation{id:"title-case-cue-range",label:"Title case cue range",hint:r#"Enter JSON {"first":1,"last":3}. Capitalizes each word and normalizes spaces within each line."#},
 Operation{id:"sentence-case-cue-range",label:"Sentence case cue range",hint:r#"Enter JSON {"first":1,"last":3}. Lowercases text then capitalizes sentence starts and line starts."#},
 Operation{id:"trim-cue-range",label:"Trim cue range",hint:r#"Enter JSON {"first":1,"last":3}. Removes leading and trailing Unicode whitespace from selected cues."#},
 Operation{id:"prefix-cue-range",label:"Prefix cue range",hint:r#"Enter JSON {"first":1,"last":3,"text":"[SPEAKER] "}. Adds a prefix to each selected cue."#},
 Operation{id:"suffix-cue-range",label:"Suffix cue range",hint:r#"Enter JSON {"first":1,"last":3,"text":" (verified)"}. Adds a suffix to each selected cue."#},
 Operation{id:"reverse-cue-lines-range",label:"Reverse cue line order",hint:r#"Enter JSON {"first":1,"last":3}. Reverses lines within each selected cue."#},
 Operation{id:"sort-cue-lines-range",label:"Sort cue lines",hint:r#"Enter JSON {"first":1,"last":3}. Sorts each selected cue's lines in Unicode lexical order."#},
 Operation{id:"deduplicate-cue-lines-range",label:"Remove duplicate cue lines",hint:r#"Enter JSON {"first":1,"last":3}. Keeps the first exact occurrence of each line per cue."#},
 Operation{id:"shift-timing",label:"Shift subtitle timing",hint:"Enter a signed offset in milliseconds. Uses the current draft or SRT input and returns a new draft."},
 Operation{id:"export-json",label:"Save transcript JSON",hint:"Export an SRT file or the edited draft with millisecond timestamps. Choose a new .json file."},
 Operation{id:"export-txt",label:"Save text",hint:"Extract text from editable SRT draft or input SRT. New .txt output."},
 Operation{id:"export-vtt",label:"Save WebVTT",hint:"Export an SRT file or edited SRT draft as plain-text WebVTT cues. Choose a new .vtt output."},
 Operation{id:"export-lrc",label:"Save LRC lyrics",hint:"Export cue start times and text to LRC. LRC has no cue end times; multiline text is joined with spaces."},
 #[cfg(feature="asr")]
 Operation{id:"transcribe",label:"Transcribe (experimental)",hint:"With audio-playback enabled, transcribe supported local audio after bounded mono conversion and resampling; ASR-only builds accept 16 kHz mono PCM16 WAV. Leave the parameter blank for private English Tiny or enter multilingual for private multilingual Tiny. CPU inference; review the transcript."},
 #[cfg(feature="asr")]
 Operation{id:"detect-language",label:"Detect spoken language (experimental)",hint:"Run Whisper's native language-identification stage without transcribing. Use the verified multilingual Tiny model by entering multilingual. With audio-playback enabled, supported local audio is decoded and resampled; ASR-only builds accept 16 kHz mono PCM16 WAV. Choose a new .json output. The model score is not calibrated confidence."},
 #[cfg(feature="asr")]
 Operation{id:"translate-to-english",label:"Translate speech to English (experimental)",hint:"Translate speech audio into English text with the verified offline multilingual Whisper Tiny pack. This does not translate arbitrary text or provide general language-to-language translation. With audio-playback enabled, supported audio is decoded and resampled; ASR-only builds accept 16 kHz mono PCM16 WAV. Enter multilingual as the parameter. Review the translated transcript; accuracy and language coverage are not validated."}];
fn err(e: impl std::fmt::Display) -> Error {
    Error::input(e.to_string())
}
#[cfg(feature = "diarization")]
fn require_json_output(path: &Path) -> Result<()> {
    if !path
        .extension()
        .and_then(|extension| extension.to_str())
        .is_some_and(|extension| extension.eq_ignore_ascii_case("json"))
    {
        return Err(Error::input("Expected a new .json output path"));
    }
    Ok(())
}
fn wav(p: &Path, j: &Job) -> Result<Vec<f32>> {
    let bytes = read_bounded(p, 20 * 1024 * 1024)?;
    let mut reader = hound::WavReader::new(Cursor::new(bytes)).map_err(err)?;
    let s = reader.spec();
    if s.channels != 1
        || s.sample_rate != 16000
        || s.bits_per_sample != 16
        || s.sample_format != hound::SampleFormat::Int
    {
        return Err(Error::input("Expected mono 16000 Hz signed PCM16 WAV"));
    }
    if reader.duration() > 9_600_000 {
        return Err(Error::input("Audio duration exceeds 10 minutes"));
    }
    let mut samples = Vec::with_capacity(reader.duration() as usize);
    for (i, v) in reader.samples::<i16>().enumerate() {
        if i % 4096 == 0 {
            j.check()?;
        }
        samples.push(v.map_err(err)? as f32 / 32768.0);
    }
    if samples.is_empty() {
        return Err(Error::input("Empty audio"));
    }
    Ok(samples)
}
#[cfg(feature = "audio-playback")]
#[derive(Clone)]
pub(crate) struct PlaybackClip {
    pub(crate) bytes: std::sync::Arc<[u8]>,
    pub(crate) sample_rate: u32,
    pub(crate) duration_ms: u64,
    pub(crate) waveform: Vec<f32>,
}

#[cfg(feature = "audio-playback")]
fn rebin_waveform(waveform: &mut [f32], old_frames: u64, new_frames: u64) {
    if waveform.is_empty() || old_frames == 0 || new_frames == 0 || old_frames == new_frames {
        return;
    }
    let bins = waveform.len() as u128;
    let old_frames = u128::from(old_frames);
    let new_frames = u128::from(new_frames);
    let mut rebinned = vec![0.0f32; waveform.len()];
    for (old_bin, peak) in waveform.iter().copied().enumerate() {
        let old_start = (old_bin as u128 * old_frames) / bins;
        let old_end = ((old_bin as u128 + 1) * old_frames).div_ceil(bins);
        if peak == 0.0 {
            continue;
        }
        for (new_bin, new_peak) in rebinned.iter_mut().enumerate() {
            let new_start = (new_bin as u128 * new_frames) / bins;
            let new_end = ((new_bin as u128 + 1) * new_frames).div_ceil(bins);
            if old_start < new_end && new_start < old_end {
                *new_peak = new_peak.max(peak);
            }
        }
    }
    waveform.copy_from_slice(&rebinned);
}

#[cfg(feature = "audio-playback")]
fn validate_playback_audio(bytes: std::sync::Arc<[u8]>, job: &Job) -> Result<(u64, u32, Vec<f32>)> {
    if bytes.is_empty() || bytes.len() > 128 * 1024 * 1024 {
        return Err(Error::input(
            "Audio must be nonempty and no larger than 128 MiB",
        ));
    }
    let decoder = open_audio_decoder(bytes, job)?;
    let channels = decoder.channels();
    let sample_rate = decoder.sample_rate();
    let declared_duration = decoder.total_duration();
    if !(1..=8).contains(&channels) || !(8_000..=192_000).contains(&sample_rate) {
        return Err(Error::input("Audio must contain 1–8 channels at 8–192 kHz"));
    }
    if declared_duration
        .is_some_and(|duration| duration.is_zero() || duration > Duration::from_secs(600))
    {
        return Err(Error::input(
            "Audio must be nonempty and no longer than 10 minutes",
        ));
    }
    let maximum_frames = 600u64
        .checked_mul(u64::from(sample_rate))
        .ok_or_else(|| Error::input("Audio sample count overflow"))?;
    let mut estimated_frames = declared_duration.map_or(u64::from(sample_rate), |duration| {
        (duration.as_secs_f64() * f64::from(sample_rate)).ceil() as u64
    });
    estimated_frames = estimated_frames.clamp(1, maximum_frames);
    let max_samples = maximum_frames
        .checked_mul(u64::from(channels))
        .ok_or_else(|| Error::input("Audio sample count overflow"))?;
    const WAVEFORM_BINS: usize = 240;
    let mut waveform = vec![0.0f32; WAVEFORM_BINS];
    let mut count = 0u64;
    for sample in decoder {
        if count % 4096 == 0 {
            job.check()?;
        }
        if count >= max_samples {
            return Err(Error::input("Decoded audio exceeds the 10-minute limit"));
        }
        let frame = count / u64::from(channels);
        if frame >= estimated_frames {
            let new_estimate = estimated_frames
                .saturating_mul(2)
                .max(frame.saturating_add(1))
                .min(maximum_frames);
            rebin_waveform(&mut waveform, estimated_frames, new_estimate);
            estimated_frames = new_estimate;
        }
        let bin = ((frame * WAVEFORM_BINS as u64) / estimated_frames)
            .min((WAVEFORM_BINS - 1) as u64) as usize;
        waveform[bin] = waveform[bin].max(f32::from(sample).abs() / 32768.0);
        count += 1;
    }
    if count == 0 || count % u64::from(channels) != 0 {
        return Err(Error::input("Decoded audio has incomplete sample frames"));
    }
    let decoded_frames = count / u64::from(channels);
    rebin_waveform(&mut waveform, estimated_frames, decoded_frames);
    Ok((decoded_frames, sample_rate, waveform))
}

/// Construct Rodio's Symphonia decoder without allowing a parser panic to unwind through
/// the application. Some malformed container metadata can currently make Rodio's
/// initialization path panic on an internal seek error instead of returning `Err`.
/// Keep that failure local to the untrusted input and report it as a normal decode error.
#[cfg(feature = "audio-playback")]
pub(crate) fn open_audio_decoder(bytes: std::sync::Arc<[u8]>, job: &Job) -> Result<AudioDecoder> {
    // Rodio's ReadSeekSource reports `byte_len() == None`. Symphonia's ISO BMFF
    // demuxer requires a known length for a seekable MP4 and returns SeekError;
    // Rodio 0.20.1 treats that initialization error as unreachable. Decode MP4
    // containers directly through Symphonia and buffer within a strict limit.
    if bytes.get(4..8) == Some(b"ftyp") {
        return decode_mp4_audio(bytes, job).map(AudioDecoder::Buffered);
    }
    let decoder = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        rodio::Decoder::new(Cursor::new(bytes))
    }))
    .map_err(|_| Error::input("Audio decoder rejected malformed container metadata"))?
    .map_err(|error| Error::input(format!("Unsupported or invalid audio: {error}")))?;
    Ok(AudioDecoder::Rodio(decoder))
}

#[cfg(feature = "audio-playback")]
enum AudioDecoder {
    Rodio(rodio::Decoder<Cursor<std::sync::Arc<[u8]>>>),
    Buffered(rodio::buffer::SamplesBuffer<i16>),
}

#[cfg(feature = "audio-playback")]
impl Iterator for AudioDecoder {
    type Item = i16;

    fn next(&mut self) -> Option<Self::Item> {
        match self {
            Self::Rodio(decoder) => decoder.next(),
            Self::Buffered(decoder) => decoder.next(),
        }
    }

    fn size_hint(&self) -> (usize, Option<usize>) {
        match self {
            Self::Rodio(decoder) => decoder.size_hint(),
            Self::Buffered(decoder) => decoder.size_hint(),
        }
    }
}

#[cfg(feature = "audio-playback")]
impl rodio::Source for AudioDecoder {
    fn current_frame_len(&self) -> Option<usize> {
        match self {
            Self::Rodio(decoder) => decoder.current_frame_len(),
            Self::Buffered(decoder) => decoder.current_frame_len(),
        }
    }

    fn channels(&self) -> u16 {
        match self {
            Self::Rodio(decoder) => decoder.channels(),
            Self::Buffered(decoder) => decoder.channels(),
        }
    }

    fn sample_rate(&self) -> u32 {
        match self {
            Self::Rodio(decoder) => decoder.sample_rate(),
            Self::Buffered(decoder) => decoder.sample_rate(),
        }
    }

    fn total_duration(&self) -> Option<Duration> {
        match self {
            Self::Rodio(decoder) => decoder.total_duration(),
            Self::Buffered(decoder) => decoder.total_duration(),
        }
    }

    fn try_seek(
        &mut self,
        position: Duration,
    ) -> std::result::Result<(), rodio::source::SeekError> {
        match self {
            Self::Rodio(decoder) => decoder.try_seek(position),
            Self::Buffered(decoder) => decoder.try_seek(position),
        }
    }
}

#[cfg(feature = "audio-playback")]
fn decode_mp4_audio(
    bytes: std::sync::Arc<[u8]>,
    job: &Job,
) -> Result<rodio::buffer::SamplesBuffer<i16>> {
    use symphonia::core::{
        audio::SampleBuffer, codecs::DecoderOptions, errors::Error as SymphoniaError,
        formats::FormatOptions, io::MediaSourceStream, meta::MetadataOptions, probe::Hint,
    };
    let media = MediaSourceStream::new(
        Box::new(Cursor::new(bytes)) as Box<dyn symphonia::core::io::MediaSource>,
        Default::default(),
    );
    let mut probed = symphonia::default::get_probe()
        .format(
            &Hint::new(),
            media,
            &FormatOptions {
                enable_gapless: true,
                ..Default::default()
            },
            &MetadataOptions::default(),
        )
        .map_err(|error| Error::input(format!("Invalid MP4 audio: {error}")))?;
    let (track_id, params) = probed
        .format
        .tracks()
        .iter()
        .find(|track| {
            track.codec_params.codec != symphonia::core::codecs::CODEC_TYPE_NULL
                && track.codec_params.sample_rate.is_some()
        })
        .map(|track| (track.id, track.codec_params.clone()))
        .ok_or_else(|| Error::input("MP4 contains no supported audio stream"))?;
    let declared_sample_rate = params
        .sample_rate
        .ok_or_else(|| Error::input("MP4 audio sample rate is unavailable"))?;
    if !(8_000..=192_000).contains(&declared_sample_rate) {
        return Err(Error::input("Audio must contain 1–8 channels at 8–192 kHz"));
    }
    const MAX_DECODED_BYTES: usize = 256 * 1024 * 1024;
    let buffer_limit = MAX_DECODED_BYTES / std::mem::size_of::<i16>();
    let mut decoder = symphonia::default::get_codecs()
        .make(&params, &DecoderOptions::default())
        .map_err(|error| Error::input(format!("MP4 audio decoder unavailable: {error}")))?;
    let mut samples = Vec::new();
    let mut consecutive_errors = 0usize;
    let mut channels = None;
    let mut sample_rate = None;
    loop {
        job.check()?;
        let packet = match probed.format.next_packet() {
            Ok(packet) => packet,
            Err(SymphoniaError::IoError(error))
                if error.kind() == std::io::ErrorKind::UnexpectedEof =>
            {
                break
            }
            Err(SymphoniaError::IoError(error)) => {
                return Err(Error::input(format!("Could not read MP4 audio: {error}")))
            }
            Err(error) => return Err(Error::input(format!("Could not read MP4 packet: {error}"))),
        };
        if packet.track_id() != track_id {
            continue;
        }
        match decoder.decode(&packet) {
            Ok(decoded) => {
                consecutive_errors = 0;
                let decoded_channels = u16::try_from(decoded.spec().channels.count())
                    .map_err(|_| Error::input("MP4 audio channel count overflow"))?;
                let decoded_rate = decoded.spec().rate;
                if !(1..=8).contains(&decoded_channels)
                    || !(8_000..=192_000).contains(&decoded_rate)
                    || decoded_rate != declared_sample_rate
                    || channels.is_some_and(|channels| channels != decoded_channels)
                    || sample_rate.is_some_and(|rate| rate != decoded_rate)
                {
                    return Err(Error::input(
                        "MP4 audio changed channel count or sample rate while decoding",
                    ));
                }
                channels = Some(decoded_channels);
                sample_rate = Some(decoded_rate);
                let samples_capacity = decoded
                    .capacity()
                    .checked_mul(usize::from(decoded_channels))
                    .ok_or_else(|| Error::input("MP4 decoded sample count overflow"))?;
                if samples_capacity > buffer_limit {
                    return Err(Error::input("MP4 packet exceeds the 256 MiB decode limit"));
                }
                let mut buffer =
                    SampleBuffer::<i16>::new(decoded.capacity() as u64, *decoded.spec());
                buffer.copy_interleaved_ref(decoded);
                let sample_limit = 600u64
                    .checked_mul(u64::from(decoded_rate))
                    .and_then(|frames| frames.checked_mul(u64::from(decoded_channels)))
                    .ok_or_else(|| Error::input("MP4 sample limit overflow"))?;
                let declared_sample_limit = params
                    .n_frames
                    .map(|frames| frames.saturating_mul(u64::from(decoded_channels)))
                    .filter(|frames| *frames > 0 && *frames <= sample_limit);
                if samples.len().saturating_add(buffer.samples().len()) > sample_limit as usize
                    || samples.len().saturating_add(buffer.samples().len()) > buffer_limit
                {
                    return Err(Error::input(
                        "MP4 audio exceeds the 10-minute or 256 MiB playback limit",
                    ));
                }
                let remaining_declared = declared_sample_limit
                    .map(|limit| limit.saturating_sub(samples.len() as u64) as usize)
                    .unwrap_or(usize::MAX);
                let keep_samples = buffer.samples().len().min(remaining_declared);
                samples.extend_from_slice(&buffer.samples()[..keep_samples]);
                if declared_sample_limit.is_some_and(|limit| samples.len() as u64 >= limit) {
                    break;
                }
            }
            Err(SymphoniaError::DecodeError(_)) => {
                consecutive_errors += 1;
                if consecutive_errors > 3 {
                    return Err(Error::input("MP4 audio has too many decode errors"));
                }
            }
            Err(error) => return Err(Error::input(format!("Could not decode MP4 audio: {error}"))),
        }
    }
    let channels = channels.ok_or_else(|| Error::input("MP4 audio stream is empty"))?;
    let sample_rate = sample_rate.ok_or_else(|| Error::input("MP4 audio stream is empty"))?;
    if samples.is_empty() || samples.len() % usize::from(channels) != 0 {
        return Err(Error::input(
            "MP4 audio is empty or has incomplete sample frames",
        ));
    }
    Ok(rodio::buffer::SamplesBuffer::new(
        channels,
        sample_rate,
        samples,
    ))
}

#[cfg(feature = "audio-playback")]
pub(crate) fn load_playback_clip(path: &Path, job: &Job) -> Result<PlaybackClip> {
    let bytes: std::sync::Arc<[u8]> = read_bounded(path, 128 * 1024 * 1024)?.into();
    let (frames, sample_rate, waveform) = validate_playback_audio(bytes.clone(), job)?;
    let waveform = audio_model::bound_waveform(&waveform, 240);
    Ok(PlaybackClip {
        bytes,
        sample_rate,
        duration_ms: frames.saturating_mul(1000) / u64::from(sample_rate),
        waveform,
    })
}

#[cfg(feature = "audio-playback")]
fn play_wav(input: &Path, job: &Job) -> Result<Outcome> {
    use rodio::{OutputStream, Sink};
    use std::time::Duration;

    let clip = load_playback_clip(input, job)?;
    let bytes = std::sync::Arc::clone(&clip.bytes);
    let duration_ms = clip.duration_ms;
    job.check()?;
    let (stream, stream_handle) = OutputStream::try_default()
        .map_err(|error| Error::engine(format!("Could not open audio output: {error}")))?;
    let sink = Sink::try_new(&stream_handle)
        .map_err(|error| Error::engine(format!("Could not start audio playback: {error}")))?;
    let decoder = open_audio_decoder(bytes, job)?;
    if decoder.sample_rate() != clip.sample_rate {
        return Err(Error::input("Audio sample rate changed during decode"));
    }
    sink.append(decoder);
    while !sink.empty() {
        if let Err(error) = job.check() {
            sink.stop();
            return Err(error);
        }
        std::thread::sleep(Duration::from_millis(25));
    }
    drop(stream);
    Ok(Outcome {
        preview: format!(
            "Played {:.3} seconds of local audio",
            duration_ms as f64 / 1000.0,
        ),
        ..Outcome::default()
    })
}
fn prepare_wav(input: &Path, output: &Path, job: &Job) -> Result<u32> {
    if output.extension().and_then(|ext| ext.to_str()) != Some("wav") {
        return Err(Error::input("Expected .wav output"));
    }
    let bytes = read_bounded(input, 128 * 1024 * 1024)?;
    let mut reader = hound::WavReader::new(Cursor::new(bytes)).map_err(err)?;
    let spec = reader.spec();
    if !matches!(spec.channels, 1 | 2)
        || !matches!(spec.sample_rate, 16_000 | 32_000 | 44_100 | 48_000)
        || spec.bits_per_sample != 16
        || spec.sample_format != hound::SampleFormat::Int
    {
        return Err(Error::input(
            "Expected mono or stereo PCM16 WAV at 16, 32, 44.1 or 48 kHz",
        ));
    }
    let frames = reader.duration();
    if frames == 0 || frames > 600 * spec.sample_rate {
        return Err(Error::input(
            "Audio must be nonempty and no longer than 10 minutes",
        ));
    }
    const TARGET_RATE: u32 = 16_000;
    let channel_count = i64::from(spec.channels);
    let output_frames =
        (u64::from(frames) * u64::from(TARGET_RATE)).div_ceil(u64::from(spec.sample_rate)) as u32;
    write_new(output, |file| {
        let mut writer = hound::WavWriter::new(
            file,
            hound::WavSpec {
                channels: 1,
                sample_rate: 16_000,
                bits_per_sample: 16,
                sample_format: hound::SampleFormat::Int,
            },
        )
        .map_err(err)?;
        let mut samples = reader.samples::<i16>();
        // A source frame spans TARGET_RATE ticks and an output frame spans sample_rate ticks.
        // Weight each sample by its overlap with the output frame before averaging.
        let mut filled = 0u32;
        let mut weighted_sum = 0i64;
        for frame in 0..frames {
            if frame % 1024 == 0 {
                job.check()?;
            }
            let mut channel_sum = 0i64;
            for _ in 0..spec.channels {
                channel_sum += i64::from(
                    samples
                        .next()
                        .ok_or_else(|| Error::input("Incomplete PCM frame"))?
                        .map_err(err)?,
                );
            }
            let overlap = TARGET_RATE.min(spec.sample_rate - filled);
            weighted_sum += channel_sum * i64::from(overlap);
            filled += overlap;
            if filled == spec.sample_rate {
                writer
                    .write_sample((weighted_sum / (i64::from(filled) * channel_count)) as i16)
                    .map_err(err)?;
                filled = TARGET_RATE - overlap;
                weighted_sum = channel_sum * i64::from(filled);
            }
        }
        if filled > 0 {
            writer
                .write_sample((weighted_sum / (i64::from(filled) * channel_count)) as i16)
                .map_err(err)?;
        }
        if samples.next().is_some() {
            return Err(Error::input("WAV contains an incomplete channel frame"));
        }
        job.check()?;
        writer.finalize().map_err(err)?;
        Ok(())
    })?;
    Ok(output_frames)
}
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Segment {
    #[serde(rename = "start_ms")]
    pub(crate) start: u64,
    #[serde(rename = "end_ms")]
    pub(crate) end: u64,
    pub(crate) text: String,
}
#[derive(serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Transcript {
    pub(crate) schema_version: u32,
    pub(crate) segments: Vec<Segment>,
}

fn open_transcript(path: &Path, job: &Job) -> Result<(String, usize)> {
    let bytes = read_bounded(path, 16 * 1024 * 1024)?;
    let Transcript {
        schema_version,
        segments,
    } = serde_json::from_slice(&bytes)?;
    if schema_version != 1 {
        return Err(Error::input("Unsupported transcript JSON version"));
    }
    job.check()?;
    let draft = render(&segments);
    if parse(&draft)? != segments {
        return Err(Error::input(
            "Transcript must round trip through the SRT draft without loss",
        ));
    }
    job.check()?;
    Ok((draft, segments.len()))
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Replacement {
    find: String,
    replace: String,
}

fn replace_text(mut segments: Vec<Segment>, parameter: &str, job: &Job) -> Result<(String, usize)> {
    if parameter.len() > 64 * 1024 {
        return Err(Error::input("Replacement settings exceed the limit"));
    }
    let rule: Replacement = serde_json::from_str(parameter)?;
    if rule.find.is_empty() {
        return Err(Error::input("Find text must not be empty"));
    }
    let mut count = 0usize;
    let mut remaining = 2 * 1024 * 1024usize;
    for segment in &mut segments {
        job.check()?;
        let matches = segment.text.matches(&rule.find).count();
        let bytes = (segment.text.len() - matches * rule.find.len())
            .saturating_add(matches.saturating_mul(rule.replace.len()));
        remaining = remaining
            .checked_sub(bytes)
            .ok_or_else(|| Error::input("Replacement exceeds the transcript size limit"))?;
        if matches > 0 {
            segment.text = segment.text.replace(&rule.find, &rule.replace);
            count += matches;
        }
    }
    let draft = render(&segments);
    if parse(&draft)? != segments {
        return Err(Error::input(
            "Replacement produces text outside the supported subtitle format",
        ));
    }
    job.check()?;
    Ok((draft, count))
}

fn shift_timing(mut segments: Vec<Segment>, parameter: &str, job: &Job) -> Result<String> {
    const MAX_TIMESTAMP: u64 = 100 * 60 * 60 * 1000 - 1;
    let offset = parameter
        .trim()
        .parse::<i64>()
        .map_err(|_| Error::input("Enter a signed whole number of milliseconds"))?;
    for segment in &mut segments {
        job.check()?;
        let shift = |time: u64| {
            time.checked_add_signed(offset)
                .filter(|&value| value <= MAX_TIMESTAMP)
                .ok_or_else(|| {
                    Error::input("Shift would place a cue outside the SRT timestamp range")
                })
        };
        segment.start = shift(segment.start)?;
        segment.end = shift(segment.end)?;
    }
    let draft = render(&segments);
    parse(&draft)?;
    Ok(draft)
}

fn waveform_svg(samples: &[f32], job: &Job) -> Result<String> {
    use std::fmt::Write as _;
    const WIDTH: usize = 960;
    let width = samples.len().min(WIDTH);
    let mut svg = String::from(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 220" role="img"><title>Audio peak waveform</title><rect width="960" height="220" fill="white"/><path d="M0 100H960" stroke="#bbb"/>"##,
    );
    for column in 0..width {
        job.check()?;
        let start = column * samples.len() / width;
        let end = (column + 1) * samples.len() / width;
        let (low, high) = samples[start..end]
            .iter()
            .fold((0.0_f32, 0.0_f32), |(low, high), &sample| {
                (low.min(sample), high.max(sample))
            });
        let x = (column as f64 + 0.5) * WIDTH as f64 / width as f64;
        let top = 100.0 - high * 90.0;
        let bottom = 100.0 - low * 90.0;
        let _ = write!(
            svg,
            r##"<path d="M{x:.3} {top:.3}V{bottom:.3}" stroke="#182850"/>"##
        );
    }
    let duration = samples.len() as f64 / 16_000.0;
    let _ = write!(
        svg,
        r#"<text x="10" y="207" font-family="sans-serif" font-size="12">0 s</text><text x="950" y="207" text-anchor="end" font-family="sans-serif" font-size="12">{duration:.3} s</text></svg>"#
    );
    Ok(svg)
}

pub(crate) fn stamp(ms: u64) -> String {
    format!(
        "{:02}:{:02}:{:02},{:03}",
        ms / 3600000,
        (ms / 60000) % 60,
        (ms / 1000) % 60,
        ms % 1000
    )
}
pub(crate) fn parse_stamp(s: &str) -> Result<u64> {
    let v = s.split([':', ',']).collect::<Vec<_>>();
    if v.len() != 4
        || v.iter()
            .zip([2, 2, 2, 3])
            .any(|(a, n)| a.len() != n || !a.bytes().all(|b| b.is_ascii_digit()))
    {
        return Err(Error::input("Invalid SRT timestamp"));
    }
    let n = v
        .iter()
        .map(|x| x.parse::<u64>().map_err(err))
        .collect::<Result<Vec<_>>>()?;
    if n[1] >= 60 || n[2] >= 60 {
        return Err(Error::input("Invalid minute or second"));
    }
    Ok(n[0] * 3600000 + n[1] * 60000 + n[2] * 1000 + n[3])
}
pub(crate) fn parse(s: &str) -> Result<Vec<Segment>> {
    if s.len() > 2 * 1024 * 1024 {
        return Err(Error::input("Subtitle exceeds limit"));
    }
    let s = s.trim_start_matches('\u{feff}').replace("\r\n", "\n");
    let mut segments = vec![];
    for block in s.trim().split("\n\n") {
        if block.trim().is_empty() {
            continue;
        }
        let mut lines = block.lines();
        let index = lines
            .next()
            .ok_or_else(|| Error::input("Missing index"))?
            .trim()
            .parse::<usize>()
            .map_err(err)?;
        if index != segments.len() + 1 {
            return Err(Error::input("Expected sequential SRT indices"));
        }
        let (start, end) = lines
            .next()
            .and_then(|x| x.split_once(" --> "))
            .ok_or_else(|| Error::input("Invalid SRT timing"))?;
        let (start, end) = (parse_stamp(start)?, parse_stamp(end)?);
        let text = lines.collect::<Vec<_>>().join("\n");
        if end <= start
            || text.trim().is_empty()
            || segments.last().is_some_and(|p: &Segment| p.start > start)
        {
            return Err(Error::input("Invalid segment duration, text or order"));
        }
        segments.push(Segment { start, end, text });
    }
    if segments.is_empty() {
        return Err(Error::input("No subtitle segments"));
    }
    Ok(segments)
}
fn vtt_stamp(value: &str) -> Result<u64> {
    let (clock, milliseconds) = value
        .split_once('.')
        .ok_or_else(|| Error::input("Invalid WebVTT timestamp"))?;
    let clock = match clock.matches(':').count() {
        1 => format!("00:{clock}"),
        2 => clock.to_owned(),
        _ => return Err(Error::input("Invalid WebVTT timestamp")),
    };
    parse_stamp(&format!("{clock},{milliseconds}"))
}

fn parse_vtt(source: &str, job: &Job) -> Result<Vec<Segment>> {
    if source.len() > 2 * 1024 * 1024 {
        return Err(Error::input("Subtitle exceeds limit"));
    }
    let source = source
        .trim_start_matches('\u{feff}')
        .replace("\r\n", "\n")
        .replace('\r', "\n");
    let mut blocks = source.trim_end().split("\n\n");
    let header = blocks
        .next()
        .ok_or_else(|| Error::input("Missing WebVTT header"))?;
    if header.contains('\n')
        || !header
            .strip_prefix("WEBVTT")
            .is_some_and(|suffix| suffix.is_empty() || suffix.starts_with([' ', '\t']))
    {
        return Err(Error::input("Expected a WEBVTT header"));
    }

    let mut segments = Vec::<Segment>::new();
    for block in blocks.filter(|block| !block.trim().is_empty()) {
        job.check()?;
        let mut lines = block.lines();
        let first = lines.next().expect("nonempty cue block");
        if first == "NOTE"
            || first
                .strip_prefix("NOTE")
                .is_some_and(|suffix| suffix.starts_with([' ', '\t']))
        {
            continue;
        }
        let timing = if first.contains(" --> ") {
            first
        } else {
            lines
                .next()
                .ok_or_else(|| Error::input("Missing WebVTT cue timing"))?
        };
        let (start, end) = timing
            .split_once(" --> ")
            .ok_or_else(|| Error::input("Invalid WebVTT cue timing"))?;
        let (start, end) = (vtt_stamp(start.trim())?, vtt_stamp(end.trim())?);
        let text = lines.collect::<Vec<_>>().join("\n");
        if text.contains('<') {
            return Err(Error::input(
                "WebVTT cue markup is outside the supported subset",
            ));
        }
        let text = text
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&amp;", "&");
        if end <= start
            || text.trim().is_empty()
            || segments.last().is_some_and(|p| p.start > start)
        {
            return Err(Error::input("Invalid WebVTT cue duration, text or order"));
        }
        segments.push(Segment { start, end, text });
    }
    if segments.is_empty() {
        return Err(Error::input("No WebVTT cues"));
    }
    Ok(segments)
}

fn parse_lrc(source: &str, job: &Job) -> Result<Vec<Segment>> {
    if source.len() > 2 * 1024 * 1024 {
        return Err(Error::input("Lyrics exceed limit"));
    }
    let source = source
        .trim_start_matches('\u{feff}')
        .replace("\r\n", "\n")
        .replace('\r', "\n");
    let offset = source
        .lines()
        .rev()
        .find_map(|line| {
            line.trim()
                .strip_prefix("[offset:")
                .and_then(|v| v.strip_suffix(']'))
        })
        .map(str::parse::<i64>)
        .transpose()
        .map_err(err)?
        .unwrap_or(0);
    let mut timed = Vec::<(u64, String)>::new();
    let mut draft_budget = 0usize;
    for line in source.lines() {
        job.check()?;
        if line.len() > 16 * 1024 {
            return Err(Error::input("LRC line exceeds limit"));
        }
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        if line
            .strip_prefix("[offset:")
            .and_then(|v| v.strip_suffix(']'))
            .is_some()
        {
            continue;
        }
        if ["ar:", "al:", "ti:", "au:", "re:", "ve:", "by:"]
            .iter()
            .any(|tag| line.starts_with(&format!("[{tag}")) && line.ends_with(']'))
        {
            continue;
        }
        let mut rest = line;
        let mut stamps = Vec::new();
        while let Some(tagged) = rest.strip_prefix('[') {
            let Some((tag, suffix)) = tagged.split_once(']') else {
                break;
            };
            if tag.contains(':') {
                let (clock, fraction) = tag.split_once('.').unwrap_or((tag, ""));
                let (minutes, seconds) = clock
                    .split_once(':')
                    .ok_or_else(|| Error::input("Invalid LRC timestamp"))?;
                if minutes.is_empty()
                    || !minutes.bytes().all(|b| b.is_ascii_digit())
                    || seconds.len() != 2
                    || !seconds.bytes().all(|b| b.is_ascii_digit())
                {
                    return Err(Error::input("Invalid LRC timestamp"));
                }
                let minutes = minutes.parse::<u64>().map_err(err)?;
                let seconds = seconds.parse::<u64>().map_err(err)?;
                if seconds >= 60
                    || !matches!(fraction.len(), 0..=3)
                    || !fraction.bytes().all(|b| b.is_ascii_digit())
                {
                    return Err(Error::input("Invalid LRC timestamp"));
                }
                let millis = match fraction.len() {
                    0 => 0,
                    1 => fraction.parse::<u64>().map_err(err)? * 100,
                    2 => fraction.parse::<u64>().map_err(err)? * 10,
                    _ => fraction.parse::<u64>().map_err(err)?,
                };
                let base = minutes
                    .checked_mul(60_000)
                    .and_then(|v| v.checked_add(seconds * 1000 + millis))
                    .ok_or_else(|| Error::input("LRC timestamp overflow"))?;
                let adjusted = i128::from(base) + i128::from(offset);
                if !(0..=100 * 60 * 60 * 1000 - 1).contains(&adjusted) {
                    return Err(Error::input(
                        "LRC offset is outside the supported time range",
                    ));
                }
                stamps.push(adjusted as u64);
                rest = suffix;
            } else {
                break;
            }
        }
        if stamps.is_empty() {
            return Err(Error::input("Expected timestamped LRC lyric line"));
        }
        if rest.trim().is_empty() {
            return Err(Error::input("LRC lyric text is empty"));
        }
        if timed.len().saturating_add(stamps.len()) > 20_000 {
            return Err(Error::input("LRC cue count exceeds 20,000"));
        }
        draft_budget = draft_budget
            .checked_add(rest.len().saturating_mul(stamps.len()))
            .and_then(|bytes| bytes.checked_add(64 * stamps.len()))
            .filter(|&bytes| bytes <= 2 * 1024 * 1024)
            .ok_or_else(|| Error::input("Expanded LRC draft exceeds 2 MiB"))?;
        timed.extend(stamps.into_iter().map(|time| (time, rest.to_owned())));
    }
    timed.sort_by_key(|(time, _)| *time);
    if timed.is_empty() || timed.windows(2).any(|pair| pair[0].0 >= pair[1].0) {
        return Err(Error::input("LRC timestamps must be unique and increasing"));
    }
    let mut segments = Vec::with_capacity(timed.len());
    for index in 0..timed.len() {
        let (start, text) = &timed[index];
        let end = timed
            .get(index + 1)
            .map(|pair| pair.0)
            .unwrap_or_else(|| start.saturating_add(3000));
        if end > 100 * 60 * 60 * 1000 - 1 {
            return Err(Error::input("Final LRC cue exceeds supported duration"));
        }
        segments.push(Segment {
            start: *start,
            end,
            text: text.clone(),
        });
    }
    let rendered = render(&segments);
    parse(&rendered)?;
    Ok(segments)
}

fn render_lrc(segments: &[Segment], job: &Job) -> Result<String> {
    use std::fmt::Write as _;
    let mut out = String::new();
    for segment in segments {
        job.check()?;
        let centiseconds = segment.start / 10;
        let minutes = centiseconds / 6000;
        let seconds = centiseconds / 100 % 60;
        let fraction = centiseconds % 100;
        let text = segment.text.replace(['\n', '\r'], " ");
        writeln!(out, "[{minutes:02}:{seconds:02}.{fraction:02}]{text}")
            .expect("String writes cannot fail");
    }
    Ok(out)
}

pub(crate) fn render(segments: &[Segment]) -> String {
    segments
        .iter()
        .enumerate()
        .map(|(i, s)| {
            format!(
                "{}\n{} --> {}\n{}\n\n",
                i + 1,
                stamp(s.start),
                stamp(s.end),
                s.text
            )
        })
        .collect()
}
fn render_vtt(segments: &[Segment], job: &Job) -> Result<String> {
    use std::fmt::Write as _;
    let mut content = String::from("WEBVTT\n\n");
    for segment in segments {
        job.check()?;
        let start = stamp(segment.start).replace(',', ".");
        let end = stamp(segment.end).replace(',', ".");
        let text = segment
            .text
            .replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;");
        writeln!(content, "{start} --> {end}\n{text}\n").expect("writing to a String cannot fail");
    }
    Ok(content)
}

#[cfg(feature = "asr")]
fn private_model_manifest(parameter: &str) -> Option<&'static str> {
    match parameter.trim() {
        "" => Some(include_str!("../packaging/whisper-model/manifest.json")),
        "multilingual" | "whisper-tiny-multilingual" => Some(include_str!(
            "../packaging/whisper-model/manifest-multilingual.json"
        )),
        _ => None,
    }
}

#[cfg(feature = "asr")]
fn app_relative_model_path(executable: &Path, id: &str, file: &str) -> Result<std::path::PathBuf> {
    let executable = executable.canonicalize()?;
    let app_dir = executable
        .parent()
        .ok_or_else(|| Error::engine("Application directory unavailable"))?;
    Ok(app_dir.join("engines").join(id).join(file))
}

#[cfg(feature = "asr")]
fn model_path_stays_in_expected_directory(path: &Path, canonical: &Path) -> Result<bool> {
    let parent = path
        .parent()
        .ok_or_else(|| Error::input("Private model path has no parent directory"))?
        .canonicalize()?;
    Ok(canonical.parent() == Some(parent.as_path()) && canonical.file_name() == path.file_name())
}

#[cfg(all(
    feature = "asr",
    any(test, all(feature = "gui", feature = "audio-playback"))
))]
fn verify_model_reader(reader: &mut impl Read, expected_bytes: u64, job: &Job) -> Result<String> {
    let mut digest = Sha256::new();
    let mut buffer = [0u8; 64 * 1024];
    let mut total = 0u64;
    loop {
        job.check()?;
        let read = reader.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        total = total
            .checked_add(read as u64)
            .filter(|bytes| *bytes <= expected_bytes)
            .ok_or_else(|| Error::input("Model pack exceeds the manifest byte count"))?;
        digest.update(&buffer[..read]);
    }
    if total != expected_bytes {
        return Err(Error::input("Model pack size does not match its manifest"));
    }
    Ok(format!("{:x}", digest.finalize()))
}

/// Verify a bundled private model pack without loading the complete weights into RAM.
#[cfg(all(feature = "asr", feature = "gui", feature = "audio-playback"))]
pub(crate) fn verify_private_model_pack(parameter: &str, job: &Job) -> Result<String> {
    let manifest_text = private_model_manifest(parameter)
        .ok_or_else(|| Error::input("Unknown private Whisper model selection"))?;
    let manifest: serde_json::Value = serde_json::from_str(manifest_text)?;
    let id = manifest["id"]
        .as_str()
        .ok_or_else(|| Error::input("Private model manifest has no ID"))?;
    let file = manifest["file"]
        .as_str()
        .ok_or_else(|| Error::input("Private model manifest has no filename"))?;
    let expected_bytes = manifest["bytes"]
        .as_u64()
        .ok_or_else(|| Error::input("Private model manifest has no byte count"))?;
    let expected_hash = manifest["sha256"]
        .as_str()
        .filter(|hash| hash.len() == 64 && hash.bytes().all(|byte| byte.is_ascii_hexdigit()))
        .ok_or_else(|| Error::input("Private model manifest has an invalid SHA-256"))?;
    let executable = std::env::current_exe()?;
    let path = app_relative_model_path(&executable, id, file)?;
    let canonical = path
        .canonicalize()
        .map_err(|_| Error::input("Private Whisper model pack is missing"))?;
    if !model_path_stays_in_expected_directory(&path, &canonical)? {
        return Err(Error::input("Private Whisper model path must not redirect"));
    }
    let metadata = std::fs::metadata(&path)
        .map_err(|_| Error::input("Private Whisper model pack is missing"))?;
    if !metadata.is_file() || metadata.len() != expected_bytes {
        return Err(Error::input("Private Whisper model pack size is invalid"));
    }
    let mut model = File::open(path)?;
    let actual_hash = verify_model_reader(&mut model, expected_bytes, job)?;
    if !actual_hash.eq_ignore_ascii_case(expected_hash) {
        return Err(Error::input("Private Whisper model SHA-256 does not match"));
    }
    let mib = expected_bytes.div_ceil(1024 * 1024);
    Ok(format!("Verified offline model pack ({mib} MiB)"))
}

#[cfg(feature = "asr")]
fn model_bytes(parameter: &str) -> Result<(Vec<u8>, String)> {
    let manifest_text = private_model_manifest(parameter);
    let (path, expected, limit, language_mode) = if let Some(manifest_text) = manifest_text {
        let manifest: serde_json::Value = serde_json::from_str(manifest_text)?;
        let id = manifest["id"].as_str().expect("model manifest has an ID");
        let file = manifest["file"]
            .as_str()
            .expect("model manifest has a filename");
        let executable = std::env::current_exe()?;
        let path = app_relative_model_path(&executable, id, file)?;
        let canonical = path
            .canonicalize()
            .map_err(|_| Error::input("Private Whisper model pack is missing"))?;
        if !model_path_stays_in_expected_directory(&path, &canonical)? {
            return Err(Error::input("Private Whisper model path must not redirect"));
        }
        let language_mode = manifest["language_mode"]
            .as_str()
            .filter(|mode| matches!(*mode, "en" | "auto"))
            .ok_or_else(|| Error::input("Invalid language mode in private Whisper manifest"))?;
        (
            path,
            manifest["sha256"]
                .as_str()
                .expect("model manifest has a SHA-256")
                .to_owned(),
            manifest["bytes"]
                .as_u64()
                .expect("model manifest has a length"),
            language_mode.to_owned(),
        )
    } else {
        let (path, expected) = parameter
            .rsplit_once('|')
            .ok_or_else(|| Error::input("Expected model path | SHA256"))?;
        let path = Path::new(path.trim());
        if !path.is_absolute() {
            return Err(Error::input("Model path must be absolute"));
        }
        (
            path.to_path_buf(),
            expected.trim().to_owned(),
            512 * 1024 * 1024,
            "auto".to_owned(),
        )
    };
    if expected.len() != 64 || !expected.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err(Error::input("Expected a 64-digit model SHA-256"));
    }
    let bytes = read_bounded(&path, limit)?;
    let actual = format!("{:x}", Sha256::digest(&bytes));
    if !actual.eq_ignore_ascii_case(&expected) {
        return Err(Error::input("Model SHA256 mismatch"));
    }
    Ok((bytes, language_mode))
}

#[cfg(feature = "asr")]
fn transcribe(samples: &[f32], parameter: &str, j: &Job) -> Result<Vec<Segment>> {
    transcribe_mode(samples, parameter, false, j)
}

#[cfg(feature = "asr")]
fn transcribe_mode(
    samples: &[f32],
    parameter: &str,
    translate_to_english: bool,
    j: &Job,
) -> Result<Vec<Segment>> {
    use whisper_rs::{FullParams, SamplingStrategy, WhisperContext, WhisperContextParameters};
    j.check()?;
    if samples.iter().all(|s| s.abs() < 0.0001) {
        return Err(Error::input("Audio is silent; no transcription attempted"));
    }
    let (bytes, language_mode) = model_bytes(parameter)?;
    j.check()?;
    // Keep native decoder output out of the console and application logs.
    whisper_rs::install_logging_hooks();
    let mut cp = WhisperContextParameters::default();
    cp.use_gpu(false);
    let ctx = WhisperContext::new_from_buffer_with_params(&bytes, cp)
        .map_err(|e| Error::engine(e.to_string()))?;
    let mut state = ctx
        .create_state()
        .map_err(|e| Error::engine(e.to_string()))?;
    let mut params = FullParams::new(SamplingStrategy::Greedy { best_of: 1 });
    params.set_n_threads(2);
    params.set_language(Some(&language_mode));
    params.set_print_progress(false);
    params.set_print_realtime(false);
    params.set_print_timestamps(false);
    params.set_print_special(false);
    params.set_translate(translate_to_english);
    state
        .full(params, samples)
        .map_err(|e| Error::engine(e.to_string()))?;
    j.check()?;
    let mut out = vec![];
    let count = state
        .full_n_segments()
        .map_err(|e| Error::engine(e.to_string()))?;
    for i in 0..count {
        j.check()?;
        let start = state
            .full_get_segment_t0(i)
            .map_err(|e| Error::engine(e.to_string()))?;
        let end = state
            .full_get_segment_t1(i)
            .map_err(|e| Error::engine(e.to_string()))?;
        let text = state
            .full_get_segment_text(i)
            .map_err(|e| Error::engine(e.to_string()))?
            .trim()
            .to_owned();
        if start >= 0 && end > start && !text.is_empty() {
            out.push(Segment {
                start: start as u64 * 10,
                end: end as u64 * 10,
                text,
            });
        }
    }
    if out.is_empty() {
        return Err(Error::engine("No speech segments returned"));
    }
    Ok(out)
}

#[cfg(feature = "asr")]
fn detect_language(samples: &[f32], parameter: &str, j: &Job) -> Result<(String, f32)> {
    use whisper_rs::{WhisperContext, WhisperContextParameters};
    j.check()?;
    if samples.len() < 16_000 || samples.iter().all(|sample| sample.abs() < 0.0001) {
        return Err(Error::input(
            "Language identification requires at least one second of non-silent audio",
        ));
    }
    if !matches!(
        parameter.trim(),
        "multilingual" | "whisper-tiny-multilingual"
    ) {
        return Err(Error::input(
            "Language identification requires the verified multilingual Whisper Tiny model",
        ));
    }
    let (bytes, language_mode) = model_bytes(parameter)?;
    if language_mode != "auto" {
        return Err(Error::input(
            "Language identification requires an automatic-language Whisper model",
        ));
    }
    j.check()?;
    whisper_rs::install_logging_hooks();
    let mut context_parameters = WhisperContextParameters::default();
    context_parameters.use_gpu(false);
    let context = WhisperContext::new_from_buffer_with_params(&bytes, context_parameters)
        .map_err(|error| Error::engine(error.to_string()))?;
    let mut state = context
        .create_state()
        .map_err(|error| Error::engine(error.to_string()))?;
    state
        .pcm_to_mel(samples, 2)
        .map_err(|error| Error::engine(error.to_string()))?;
    j.check()?;
    let (language_id, probabilities) = state
        .lang_detect(0, 2)
        .map_err(|error| Error::engine(error.to_string()))?;
    j.check()?;
    let language_code = whisper_rs::get_lang_str(language_id)
        .ok_or_else(|| Error::engine("Whisper returned an unknown language identifier"))?;
    let language_index = usize::try_from(language_id)
        .map_err(|_| Error::engine("Whisper returned a negative language identifier"))?;
    let probability = probabilities
        .get(language_index)
        .copied()
        .filter(|value| value.is_finite() && (0.0..=1.0).contains(value))
        .ok_or_else(|| Error::engine("Whisper returned an invalid language score"))?;
    Ok((language_code.to_owned(), probability))
}

#[cfg(all(feature = "asr", feature = "audio-playback"))]
fn decode_whisper_samples(bytes: std::sync::Arc<[u8]>, job: &Job) -> Result<Vec<f32>> {
    const TARGET_RATE: u32 = 16_000;
    const MAX_OUTPUT_FRAMES: u64 = 600 * TARGET_RATE as u64;
    let mut decoder = open_audio_decoder(bytes, job)?;
    let channels = decoder.channels();
    let sample_rate = decoder.sample_rate();
    if !(1..=8).contains(&channels) || !(8_000..=192_000).contains(&sample_rate) {
        return Err(Error::input(
            "Offline transcription requires 1–8 channels at 8–192 kHz",
        ));
    }
    let maximum_input_samples = 600u64
        .checked_mul(u64::from(sample_rate))
        .and_then(|frames| frames.checked_mul(u64::from(channels)))
        .ok_or_else(|| Error::input("Decoded audio sample count overflow"))?;
    let mut output = Vec::with_capacity(16_000);
    let mut samples_read = 0u64;
    let mut frames_read = 0u64;
    let mut channel_sum = 0f64;
    let mut channels_read = 0u16;

    // For downsampling, integrate the source frames over each target interval. This
    // avoids simply dropping high-frequency samples and limits output to ten minutes.
    let mut filled = 0u64;
    let mut weighted_sum = 0f64;
    let mut previous = None;
    let mut next_output = 1u64;
    for sample in &mut decoder {
        if samples_read % 4096 == 0 {
            job.check()?;
        }
        samples_read = samples_read
            .checked_add(1)
            .filter(|count| *count <= maximum_input_samples)
            .ok_or_else(|| Error::input("Decoded audio exceeds the 10-minute limit"))?;
        channel_sum += f64::from(sample) / 32768.0;
        channels_read += 1;
        if channels_read != channels {
            continue;
        }
        channels_read = 0;
        let mono = (channel_sum / f64::from(channels)) as f32;
        channel_sum = 0.0;

        if sample_rate >= TARGET_RATE {
            let overlap = u64::from(TARGET_RATE).min(u64::from(sample_rate) - filled);
            weighted_sum += f64::from(mono) * overlap as f64;
            filled += overlap;
            if filled == u64::from(sample_rate) {
                if output.len() as u64 >= MAX_OUTPUT_FRAMES {
                    return Err(Error::input("Transcription exceeds the 10-minute limit"));
                }
                output.push((weighted_sum / f64::from(sample_rate)) as f32);
                filled = u64::from(TARGET_RATE) - overlap;
                weighted_sum = f64::from(mono) * filled as f64;
            }
        } else if frames_read == 0 {
            output.push(mono);
        } else if let Some(previous_sample) = previous {
            let left = frames_read - 1;
            loop {
                let numerator = next_output
                    .checked_mul(u64::from(sample_rate))
                    .ok_or_else(|| Error::input("Resampled audio index overflow"))?;
                let right_edge = frames_read
                    .checked_mul(u64::from(TARGET_RATE))
                    .ok_or_else(|| Error::input("Resampled audio index overflow"))?;
                if numerator > right_edge {
                    break;
                }
                let left_edge = left
                    .checked_mul(u64::from(TARGET_RATE))
                    .ok_or_else(|| Error::input("Resampled audio index overflow"))?;
                if numerator < left_edge {
                    break;
                }
                if output.len() as u64 >= MAX_OUTPUT_FRAMES {
                    return Err(Error::input("Transcription exceeds the 10-minute limit"));
                }
                let fraction = (numerator - left_edge) as f64 / f64::from(TARGET_RATE);
                output.push(
                    (f64::from(previous_sample)
                        + (f64::from(mono) - f64::from(previous_sample)) * fraction)
                        as f32,
                );
                next_output += 1;
            }
        }
        previous = Some(mono);
        frames_read += 1;
    }
    if channels_read != 0 || frames_read == 0 {
        return Err(Error::input(
            "Decoded audio is empty or has an incomplete frame",
        ));
    }
    if sample_rate >= TARGET_RATE {
        if filled > 0 {
            output.push((weighted_sum / filled as f64) as f32);
        }
    } else {
        let expected = frames_read
            .checked_mul(u64::from(TARGET_RATE))
            .and_then(|count| count.checked_add(u64::from(sample_rate) - 1))
            .map(|count| count / u64::from(sample_rate))
            .filter(|count| *count <= MAX_OUTPUT_FRAMES)
            .ok_or_else(|| Error::input("Transcription exceeds the 10-minute limit"))?;
        if let Some(last) = previous {
            while (output.len() as u64) < expected {
                output.push(last);
            }
        }
    }
    if output.is_empty() || output.len() as u64 > MAX_OUTPUT_FRAMES {
        return Err(Error::input(
            "Audio could not be resampled for transcription",
        ));
    }
    job.check()?;
    Ok(output)
}

#[cfg(feature = "asr")]
pub(crate) fn transcribe_file(input: &Path, parameter: &str, job: &Job) -> Result<Vec<Segment>> {
    #[cfg(feature = "audio-playback")]
    let samples = decode_whisper_samples(read_bounded(input, 128 * 1024 * 1024)?.into(), job)?;
    #[cfg(not(feature = "audio-playback"))]
    let samples = wav(input, job)?;
    transcribe(&samples, parameter, job)
}

#[cfg(feature = "asr")]
pub(crate) fn detect_language_file(
    input: &Path,
    parameter: &str,
    job: &Job,
) -> Result<(String, f32)> {
    if !matches!(
        parameter.trim(),
        "multilingual" | "whisper-tiny-multilingual"
    ) {
        return Err(Error::input(
            "Language identification requires the verified multilingual Whisper Tiny model",
        ));
    }
    #[cfg(feature = "audio-playback")]
    let samples = decode_whisper_samples(read_bounded(input, 128 * 1024 * 1024)?.into(), job)?;
    #[cfg(not(feature = "audio-playback"))]
    let samples = wav(input, job)?;
    detect_language(&samples, parameter, job)
}

#[cfg(feature = "asr")]
pub(crate) fn translate_speech_to_english_file(
    input: &Path,
    parameter: &str,
    job: &Job,
) -> Result<Vec<Segment>> {
    if parameter.trim() != "multilingual" {
        return Err(Error::input(
            "Speech-to-English translation requires the verified multilingual Whisper Tiny model; enter multilingual",
        ));
    }
    #[cfg(feature = "audio-playback")]
    let samples = decode_whisper_samples(read_bounded(input, 128 * 1024 * 1024)?.into(), job)?;
    #[cfg(not(feature = "audio-playback"))]
    let samples = wav(input, job)?;
    transcribe_mode(&samples, parameter, true, job)
}
pub fn handle(r: Request, j: Job) -> Result<Outcome> {
    j.check()?;
    let mut out = Outcome::default();
    match r.operation.as_str() {
        #[cfg(feature = "tts")]
        "synthesize-speech" => {
            let sample_count = tts::handle_request(&r.parameter, &r.output, &j)?;
            out.preview = format!(
                "Generated {sample_count} mono audio samples with the offline English voice"
            );
            out.written = Some(r.output);
            out.warnings.push("Single-speaker English synthesis; pronunciation and naturalness have not been independently evaluated.".into());
        }
        #[cfg(feature = "tts")]
        "verify-tts-pack" => {
            out.preview = tts::verify_private_tts_pack(&j)?;
        }
        #[cfg(feature = "translation")]
        "verify-translation-pack" => {
            out.preview = translation::verify_private_pack(&j)?;
        }
        #[cfg(feature = "translation")]
        "translate-text-en-fr" => {
            if !r.parameter.trim().is_empty() {
                return Err(Error::input("This model currently supports fixed English-to-French translation; parameters are not accepted"));
            }
            if r.input.extension().and_then(|value| value.to_str()) != Some("txt")
                || r.output.extension().and_then(|value| value.to_str()) != Some("txt")
            {
                return Err(Error::input(
                    "Choose a UTF-8 .txt input and a new .txt output",
                ));
            }
            let input = String::from_utf8(read_bounded(&r.input, 8 * 1024)?)
                .map_err(|_| Error::input("Translation input must be UTF-8"))?;
            let translated = translation::translate_english_to_french(&input, &j)?;
            j.check()?;
            let mut output = std::fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&r.output)
                .map_err(|error| {
                    if error.kind() == std::io::ErrorKind::AlreadyExists {
                        Error::input("Translation output already exists; choose a new path")
                    } else {
                        err(error)
                    }
                })?;
            use std::io::Write as _;
            if let Err(error) = output.write_all(translated.as_bytes()) {
                drop(output);
                let _ = std::fs::remove_file(&r.output);
                return Err(err(error));
            }
            out.preview = format!(
                "Translated English text to French ({} characters)",
                translated.chars().count()
            );
            out.warnings.push("Translation uses one pinned English-to-French model with greedy decoding. Review names, numbers, idioms and technical terminology; broad translation quality has not been independently validated.".into());
            out.written = Some(r.output);
        }
        #[cfg(feature = "diarization")]
        "verify-diarization-pack" => {
            out.preview = diarization_worker::verify_pack(&j)?;
        }
        #[cfg(feature = "diarization")]
        "diarize-speakers" => {
            require_json_output(&r.output)?;
            let result = diarization_worker::diarize(&r.input, &r.parameter, &j)?;
            let bytes = serde_json::to_vec_pretty(&result)?;
            write_bytes(&r.output, &bytes)?;
            out.preview = format!(
                "Detected {} recording-local speaker(s) across {} turns",
                result.speaker_count,
                result.turns.len()
            );
            out.warnings.push(result.limitations);
            out.written = Some(r.output);
        }
        #[cfg(feature = "diarization")]
        "diarize-transcript" => {
            require_json_output(&r.output)?;
            if r.parameter.trim().is_empty() {
                return Err(Error::input("Parameter must name an SRT transcript"));
            }
            let transcript = Path::new(r.parameter.trim());
            let result = diarization_worker::diarize(&r.input, "", &j)?;
            let source = String::from_utf8(read_bounded(transcript, 2 * 1024 * 1024)?)
                .map_err(|_| Error::input("Transcript must be UTF-8 SRT"))?;
            let cues = parse(&source)?;
            let segments = diarization::label_cues(&cues, &result.turns)?;
            let document = diarization::transcript_document(result.speaker_count, segments)?;
            let labeled = document
                .segments
                .iter()
                .filter(|segment| segment.speaker_index.is_some())
                .count();
            let bytes = serde_json::to_vec_pretty(&document)?;
            write_bytes(&r.output, &bytes)?;
            out.preview = format!(
                "Labeled {labeled} of {} transcript cues across {} speaker(s)",
                document.segments.len(),
                document.speaker_labels.len()
            );
            out.warnings.push(document.limitations);
            out.written = Some(r.output);
        }
        #[cfg(feature = "diarization")]
        "rename-diarized-speaker" | "reassign-diarized-cue" => {
            require_json_output(&r.output)?;
            let mut document: diarization::DiarizedTranscript =
                serde_json::from_slice(&read_bounded(&r.input, 16 * 1024 * 1024)?)?;
            diarization::validate_document(&document)?;
            if r.operation == "rename-diarized-speaker" {
                #[derive(serde::Deserialize)]
                #[serde(deny_unknown_fields)]
                struct Rename {
                    speaker_index: u32,
                    label: String,
                }
                let edit: Rename = serde_json::from_str(&r.parameter)
                    .map_err(|_| Error::input("Expected speaker_index and label JSON"))?;
                diarization::rename_speaker(&mut document, edit.speaker_index, &edit.label)?;
            } else {
                #[derive(serde::Deserialize)]
                #[serde(deny_unknown_fields)]
                struct Reassign {
                    cue_index: usize,
                    speaker_index: Option<u32>,
                }
                let edit: Reassign = serde_json::from_str(&r.parameter)
                    .map_err(|_| Error::input("Expected cue_index and speaker_index JSON"))?;
                diarization::reassign_cue_speaker(
                    &mut document,
                    edit.cue_index,
                    edit.speaker_index,
                )?;
            }
            diarization::validate_document(&document)?;
            let bytes = serde_json::to_vec_pretty(&document)?;
            if bytes.len() > 16 * 1024 * 1024 {
                return Err(Error::input(
                    "Edited diarized transcript exceeds the 16 MiB output limit",
                ));
            }
            write_bytes(&r.output, &bytes)?;
            out.preview = format!(
                "Saved speaker labels for {} transcript cues",
                document.segments.len()
            );
            out.written = Some(r.output);
        }
        #[cfg(feature = "audio-playback")]
        "play-wav" => return play_wav(&r.input, &j),
        "prepare-wav" => {
            let frames = prepare_wav(&r.input, &r.output, &j)?;
            out.preview = format!("Prepared {frames} mono samples at 16,000 Hz");
            out.warnings.push("WAV preparation uses weighted averaging for downsampling. High-frequency content can alias.".into());
            out.written = Some(r.output);
        }
        "waveform-svg" => {
            if r.output.extension().and_then(|ext| ext.to_str()) != Some("svg") {
                return Err(Error::input("Expected .svg output"));
            }
            let samples = wav(&r.input, &j)?;
            let svg = waveform_svg(&samples, &j)?;
            j.check()?;
            write_bytes(&r.output, svg.as_bytes())?;
            out.preview = format!(
                "Exported peak waveform for {:.3} seconds",
                samples.len() as f64 / 16_000.0
            );
            out.written = Some(r.output);
        }
        "audio-info" => {
            let s = wav(&r.input, &j)?;
            out.preview = format!(
                "PCM16 mono, 16000 Hz, {} samples, {:.3} seconds",
                s.len(),
                s.len() as f64 / 16000.0
            );
        }
        "detect-voice-activity" => {
            if r.output.extension().and_then(|ext| ext.to_str()) != Some("json") {
                return Err(Error::input("Expected .json output"));
            }
            let samples = wav(&r.input, &j)?;
            let report = analysis::detect_voice_activity(&samples, &j)?;
            j.check()?;
            let json = serde_json::to_vec_pretty(&report)?;
            write_bytes(&r.output, &json)?;
            out.preview = format!(
                "Estimated {} activity intervals across {} ms",
                report.intervals.len(),
                report.duration_ms
            );
            out.warnings.push(report.limitations.into());
            out.written = Some(r.output);
        }
        "analyze-transcript" => {
            if r.output.extension().and_then(|ext| ext.to_str()) != Some("json") {
                return Err(Error::input("Expected .json output"));
            }
            let source = if r.draft.trim().is_empty() {
                String::from_utf8(read_bounded(&r.input, 2 * 1024 * 1024)?).map_err(err)?
            } else {
                r.draft
            };
            let segments = parse(&source)?;
            let report = analysis::analyze_transcript(&segments, &j)?;
            j.check()?;
            let json = serde_json::to_vec_pretty(&report)?;
            write_bytes(&r.output, &json)?;
            out.preview = format!(
                "Analyzed {} words in {} transcript cues",
                report.words, report.cue_count
            );
            out.warnings
                .extend(report.notes.iter().map(|note| (*note).into()));
            out.written = Some(r.output);
        }
        "open-vtt" => {
            let source =
                String::from_utf8(read_bounded(&r.input, 2 * 1024 * 1024)?).map_err(err)?;
            let segments = parse_vtt(&source, &j)?;
            let draft = render(&segments);
            parse(&draft)?;
            out.preview = format!("{} WebVTT cues imported into the SRT draft", segments.len());
            out.draft = Some(draft);
            out.warnings
                .push("Cue identifiers and NOTE blocks are omitted.".into());
        }
        "open-lrc" => {
            let source =
                String::from_utf8(read_bounded(&r.input, 2 * 1024 * 1024)?).map_err(err)?;
            let segments = parse_lrc(&source, &j)?;
            let draft = render(&segments);
            parse(&draft)?;
            out.preview = format!(
                "{} LRC lyric lines imported into the editable draft",
                segments.len()
            );
            out.draft = Some(draft);
            out.warnings.push("LRC has no cue end times; each cue ends at the next timestamp and the final cue is assigned a 3-second duration.".into());
        }
        "replace-text"
        | "shift-timing"
        | "scale-timing"
        | "trim-cues"
        | "split-cue"
        | "merge-cues"
        | "delete-cue"
        | "replace-cue-text"
        | "insert-cue"
        | "set-cue-timing"
        | "shift-cue-range"
        | "remove-duplicate-cues"
        | "normalize-cue-whitespace"
        | "wrap-cue-text"
        | "join-cue-lines"
        | "swap-cue-text"
        | "replace-text-range"
        | "uppercase-cue-range"
        | "lowercase-cue-range"
        | "title-case-cue-range"
        | "sentence-case-cue-range"
        | "trim-cue-range"
        | "prefix-cue-range"
        | "suffix-cue-range"
        | "reverse-cue-lines-range"
        | "sort-cue-lines-range"
        | "deduplicate-cue-lines-range" => {
            let source = if r.draft.trim().is_empty() {
                String::from_utf8(read_bounded(&r.input, 2 * 1024 * 1024)?).map_err(err)?
            } else {
                r.draft
            };
            let segments = parse(&source)?;
            if r.operation == "shift-timing" {
                out.preview = format!("Shifted {} cue timings", segments.len());
                out.draft = Some(shift_timing(segments, &r.parameter, &j)?);
            } else if r.operation == "replace-text" {
                let (draft, count) = replace_text(segments, &r.parameter, &j)?;
                out.preview = format!("Replaced {count} occurrences in the draft");
                out.draft = Some(draft);
            } else {
                let draft = cue_edit::edit(&r.operation, segments, &r.parameter, &j)?;
                if !r.output.as_os_str().is_empty() {
                    if r.output
                        .extension()
                        .and_then(|extension| extension.to_str())
                        != Some("srt")
                    {
                        return Err(Error::input("Expected .srt output"));
                    }
                    j.check()?;
                    write_bytes(&r.output, draft.as_bytes())?;
                    out.written = Some(r.output);
                }
                out.preview = "Updated subtitle cues".into();
                out.draft = Some(draft);
            }
        }
        "open-json" => {
            let (draft, count) = open_transcript(&r.input, &j)?;
            out.preview = format!("{count} transcript segments imported");
            out.draft = Some(draft);
        }
        "open-srt" | "export-srt" | "export-txt" | "export-vtt" | "export-lrc" | "export-json" => {
            let source = if r.operation == "open-srt" || r.draft.trim().is_empty() {
                String::from_utf8(read_bounded(&r.input, 2 * 1024 * 1024)?).map_err(err)?
            } else {
                r.draft
            };
            let segments = parse(&source)?;
            let count = segments.len();
            if r.operation == "open-srt" {
                out.draft = Some(render(&segments));
            } else {
                let (ext, content) = match r.operation.as_str() {
                    "export-srt" => ("srt", render(&segments)),
                    "export-json" => (
                        "json",
                        serde_json::to_string_pretty(&Transcript {
                            schema_version: 1,
                            segments,
                        })?,
                    ),
                    "export-vtt" => ("vtt", render_vtt(&segments, &j)?),
                    "export-lrc" => ("lrc", render_lrc(&segments, &j)?),
                    _ => (
                        "txt",
                        segments
                            .iter()
                            .map(|s| s.text.as_str())
                            .collect::<Vec<_>>()
                            .join("\n"),
                    ),
                };
                if r.output.extension().and_then(|x| x.to_str()) != Some(ext) {
                    return Err(Error::input(format!("Expected .{ext} output")));
                }
                j.check()?;
                write_bytes(&r.output, content.as_bytes())?;
                if r.operation == "export-lrc" {
                    out.warnings.push("LRC stores cue starts only; cue end times are omitted and multiline text is flattened.".into());
                }
                out.written = Some(r.output);
            }
            out.preview = format!("{count} subtitle segments");
        }
        #[cfg(feature = "asr")]
        "transcribe" => {
            let segments = transcribe_file(&r.input, &r.parameter, &j)?;
            let s = render(&segments);
            parse(&s)?;
            out.preview = format!(
                "{} experimental segments; review before export",
                segments.len()
            );
            out.draft = Some(s);
            out.warnings.push(
                "WER/CER, silence robustness, and per-language recognition quality have not been measured. Cancellation is cooperative before/after native inference, not during it."
                    .into(),
            );
        }
        #[cfg(feature = "asr")]
        "detect-language" => {
            if r.output
                .extension()
                .and_then(|extension| extension.to_str())
                != Some("json")
            {
                return Err(Error::input("Choose a new .json output path"));
            }
            let (language_code, probability) = detect_language_file(&r.input, &r.parameter, &j)?;
            let result = serde_json::json!({
                "language_code": language_code,
                "probability": probability,
                "model": "whisper-tiny-multilingual",
                "method": "whisper-rs WhisperState::pcm_to_mel + lang_detect; no transcription",
            });
            write_bytes(&r.output, &serde_json::to_vec_pretty(&result)?)?;
            out.preview = format!(
                "Whisper identified language {language_code} (model score {probability:.4})"
            );
            out.warnings.push("Language identification uses the first audio context and Whisper's uncalibrated model score. Review the result; quality across languages and recording conditions remains unverified.".into());
            out.written = Some(r.output);
        }
        #[cfg(feature = "asr")]
        "translate-to-english" => {
            let segments = translate_speech_to_english_file(&r.input, &r.parameter, &j)?;
            let s = render(&segments);
            parse(&s)?;
            out.preview = format!(
                "{} experimental translated segments; review before export",
                segments.len()
            );
            out.draft = Some(s);
            out.warnings.push(
                "This Whisper mode translates speech audio to English only; it is not general text or language-to-language translation. Translation quality, silence robustness, and per-language accuracy have not been measured. Cancellation is cooperative before/after native inference, not during it.".into(),
            );
        }
        _ => return Err(Error::input("Unknown or unavailable operation")),
    };
    Ok(out)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(feature = "diarization")]
    #[test]
    fn diarization_operations_are_registered_for_shared_workbench() {
        for id in [
            "verify-diarization-pack",
            "diarize-speakers",
            "diarize-transcript",
            "rename-diarized-speaker",
            "reassign-diarized-cue",
        ] {
            assert!(
                OPERATIONS.iter().any(|operation| operation.id == id),
                "missing {id}"
            );
        }
    }

    #[cfg(all(feature = "asr", feature = "audio-playback"))]
    #[test]
    fn whisper_audio_decoder_downmixes_and_resamples_supported_wav_files() {
        let dir = tempfile::tempdir().unwrap();
        let stereo = dir.path().join("stereo.wav");
        let mut writer = hound::WavWriter::create(
            &stereo,
            hound::WavSpec {
                channels: 2,
                sample_rate: 48_000,
                bits_per_sample: 16,
                sample_format: hound::SampleFormat::Int,
            },
        )
        .unwrap();
        for _ in 0..48_000 {
            writer.write_sample(16_384i16).unwrap();
            writer.write_sample(0i16).unwrap();
        }
        writer.finalize().unwrap();
        let stereo_samples =
            decode_whisper_samples(std::fs::read(&stereo).unwrap().into(), &Job::new()).unwrap();
        assert_eq!(stereo_samples.len(), 16_000);
        assert!(stereo_samples
            .iter()
            .all(|sample| (*sample - 0.25).abs() < 0.001));

        let mono = dir.path().join("mono.wav");
        let mut writer = hound::WavWriter::create(
            &mono,
            hound::WavSpec {
                channels: 1,
                sample_rate: 8_000,
                bits_per_sample: 16,
                sample_format: hound::SampleFormat::Int,
            },
        )
        .unwrap();
        for _ in 0..8_000 {
            writer.write_sample(8_192i16).unwrap();
        }
        writer.finalize().unwrap();
        let mono_samples =
            decode_whisper_samples(std::fs::read(mono).unwrap().into(), &Job::new()).unwrap();
        assert_eq!(mono_samples.len(), 16_000);
        assert!(mono_samples
            .iter()
            .all(|sample| (*sample - 0.25).abs() < 0.001));
    }

    #[cfg(feature = "audio-playback")]
    #[test]
    fn waveform_rebinning_preserves_peaks_when_duration_estimates_change() {
        let mut waveform = vec![0.0; 4];
        waveform[0] = 0.25;
        waveform[2] = 0.75;
        rebin_waveform(&mut waveform, 4, 8);
        assert_eq!(waveform, [0.25, 0.75, 0.0, 0.0]);
        rebin_waveform(&mut waveform, 8, 4);
        assert_eq!(waveform, [0.25, 0.25, 0.75, 0.75]);
    }

    #[test]
    fn shifts_overlapping_cues_without_changing_text_or_duration() {
        let input =
            "1\n00:00:00,120 --> 00:00:01,250\nCafé\n\n2\n00:00:01,000 --> 00:00:03,000\nTea\n";
        let segments = parse(input).unwrap();
        let shifted = shift_timing(segments.clone(), "-120", &Job::new()).unwrap();
        let actual = parse(&shifted).unwrap();
        assert_eq!((actual[0].start, actual[0].end), (0, 1130));
        assert_eq!((actual[1].start, actual[1].end), (880, 2880));
        assert_eq!(actual[0].text, "Café");
        assert!(shift_timing(segments.clone(), "-121", &Job::new()).is_err());
        assert!(shift_timing(segments, "360000000", &Job::new()).is_err());
    }

    #[test]
    fn waveform_preserves_peaks_and_caps_horizontal_resolution() {
        let mut samples = vec![0.0; 1920];
        samples[0] = 1.0;
        samples[1] = -1.0;
        let svg = waveform_svg(&samples, &Job::new()).unwrap();
        assert!(svg.contains("M0.500 10.000V190.000"));
        assert_eq!(svg.matches("<path ").count(), 961);
        assert!(svg.contains("0.120 s"));
    }

    #[test]
    fn replace_text_preserves_timing_and_rejects_empty_cues() {
        let original = "1\n00:00:00,120 --> 00:00:01,250\nCafé Café\n\n2\n00:00:02,000 --> 00:00:03,000\nTea\n";
        let segments = parse(original).unwrap();
        let (draft, changed) = replace_text(
            segments.clone(),
            r#"{"find":"Café","replace":"Coffee"}"#,
            &Job::new(),
        )
        .unwrap();
        assert_eq!(changed, 2);
        let edited = parse(&draft).unwrap();
        assert_eq!(edited[0].text, "Coffee Coffee");
        assert_eq!((edited[0].start, edited[0].end), (120, 1250));
        assert_eq!(edited[1], segments[1]);
        assert!(replace_text(segments, r#"{"find":"Tea","replace":""}"#, &Job::new()).is_err());
    }

    #[test]
    fn transcript_json_round_trips_draft_text_and_timing() {
        let dir = tempfile::tempdir().unwrap();
        let output = dir.path().join("transcript.json");
        let source = "1\n00:00:00,250 --> 00:00:01,500\nCafé\nα & β\n";
        handle(
            Request {
                operation: "export-json".into(),
                output: output.clone(),
                draft: source.into(),
                ..Request::default()
            },
            Job::new(),
        )
        .unwrap();
        let json: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&output).unwrap()).unwrap();
        assert_eq!(json["schema_version"], 1);
        assert_eq!(json["segments"][0]["start_ms"], 250);
        assert_eq!(json["segments"][0]["end_ms"], 1500);
        let (draft, count) = open_transcript(&output, &Job::new()).unwrap();
        assert_eq!(count, 1);
        assert_eq!(parse(&draft).unwrap(), parse(source).unwrap());
        let wrong_version = dir.path().join("unsupported.json");
        std::fs::write(&wrong_version, r#"{"schema_version":2,"segments":[]}"#).unwrap();
        assert!(open_transcript(&wrong_version, &Job::new()).is_err());
    }

    #[test]
    fn transcript_analysis_operation_reports_language_and_truthful_estimates() {
        let dir = tempfile::tempdir().unwrap();
        let output = dir.path().join("analysis.json");
        let draft = "1\n00:00:00,000 --> 00:00:02,000\nThis is a small English transcript. It includes useful words!\n\n2\n00:00:01,500 --> 00:00:03,000\nUseful words appear again.\n";
        let outcome = handle(
            Request {
                operation: "analyze-transcript".into(),
                output: output.clone(),
                draft: draft.into(),
                ..Request::default()
            },
            Job::new(),
        )
        .unwrap();
        assert_eq!(outcome.written, Some(output.clone()));
        let json: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&output).unwrap()).unwrap();
        assert_eq!(json["schema_version"], 1);
        assert_eq!(json["words"], 14);
        assert_eq!(json["cue_count"], 2);
        assert_eq!(json["cue_covered_ms"], 3000);
        assert_eq!(json["language"]["iso_639_3"], "eng");
        assert!(json["asr_confidence"].is_null());
        assert!(handle(
            Request {
                operation: "analyze-transcript".into(),
                output,
                draft: draft.into(),
                ..Request::default()
            },
            Job::new(),
        )
        .is_err());
    }

    #[test]
    fn voice_activity_operation_writes_bounded_energy_report() {
        let dir = tempfile::tempdir().unwrap();
        let input = dir.path().join("fixture.wav");
        let output = dir.path().join("activity.json");
        let spec = hound::WavSpec {
            channels: 1,
            sample_rate: 16_000,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        };
        let mut writer = hound::WavWriter::create(&input, spec).unwrap();
        for _ in 0..8_000 {
            writer.write_sample(0i16).unwrap();
        }
        for index in 0..16_000 {
            let sample = (0.2
                * (std::f64::consts::TAU * 220.0 * index as f64 / 16_000.0).sin()
                * f64::from(i16::MAX)) as i16;
            writer.write_sample(sample).unwrap();
        }
        for _ in 0..8_000 {
            writer.write_sample(0i16).unwrap();
        }
        writer.finalize().unwrap();

        let outcome = handle(
            Request {
                operation: "detect-voice-activity".into(),
                input,
                output: output.clone(),
                ..Request::default()
            },
            Job::new(),
        )
        .unwrap();
        assert_eq!(outcome.written, Some(output.clone()));
        let json: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&output).unwrap()).unwrap();
        assert_eq!(json["method"], "adaptive-rms-energy-hysteresis");
        assert_eq!(json["duration_ms"], 2000);
        assert_eq!(json["intervals"].as_array().unwrap().len(), 1);
        assert!((json["speech_active_ms"].as_u64().unwrap() as i64 - 1000).abs() <= 20);
        assert!(json["limitations"]
            .as_str()
            .unwrap()
            .contains("not neural VAD"));
    }

    #[test]
    fn roundtrip() {
        let s =
            "1\n00:00:00,000 --> 00:00:01,500\nCafé\n\n2\n00:00:01,500 --> 00:00:02,000\nWorld\n";
        let a = parse(s).unwrap();
        assert_eq!(parse(&render(&a)).unwrap(), a);
        assert!(parse("1\n00:00:02,000 --> 00:00:01,000\nx").is_err());
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("out.txt");
        handle(
            Request {
                operation: "export-txt".into(),
                draft: s.into(),
                output: p.clone(),
                ..Request::default()
            },
            Job::new(),
        )
        .unwrap();
        assert_eq!(std::fs::read_to_string(p).unwrap(), "Café\nWorld");
    }
    #[test]
    fn imports_plain_webvtt_with_identifiers_and_escaped_text() {
        let source = "WEBVTT\r\n\r\nNOTE comment\r\n\r\ncue-id\r\n00:00.500 --> 00:02.100\r\nCafé &amp; &lt;test&gt;\r\n";
        let cues = parse_vtt(source, &Job::new()).unwrap();
        assert_eq!(
            cues,
            [Segment {
                start: 500,
                end: 2100,
                text: "Café & <test>".into()
            }]
        );
        assert!(parse_vtt(
            "WEBVTT\n\n00:00.000 --> 00:01.000 line:0\nCaption",
            &Job::new()
        )
        .is_err());
    }

    #[test]
    fn webvtt_export_preserves_plain_text_and_timing() {
        let directory = tempfile::tempdir().unwrap();
        let output = directory.path().join("out.vtt");
        handle(
            Request {
                operation: "export-vtt".into(),
                output: output.clone(),
                draft: "1\n00:00:00,500 --> 00:00:02,100\nCafé & <text> --> here".into(),
                ..Request::default()
            },
            Job::new(),
        )
        .unwrap();
        assert_eq!(
            std::fs::read_to_string(output).unwrap(),
            "WEBVTT\n\n00:00:00.500 --> 00:00:02.100\nCafé &amp; &lt;text&gt; --&gt; here\n\n"
        );
    }

    #[test]
    fn lrc_roundtrip_uses_explicit_inferred_duration_and_reports_loss() {
        let source = "[ti:Example]\n[offset:100]\n[00:01.23]First line\n[00:03.00][00:04.00]Repeated lyric\n";
        let segments = parse_lrc(source, &Job::new()).unwrap();
        assert_eq!(
            segments,
            [
                Segment {
                    start: 1330,
                    end: 3100,
                    text: "First line".into()
                },
                Segment {
                    start: 3100,
                    end: 4100,
                    text: "Repeated lyric".into()
                },
                Segment {
                    start: 4100,
                    end: 7100,
                    text: "Repeated lyric".into()
                },
            ]
        );
        let rendered = render_lrc(&segments, &Job::new()).unwrap();
        assert_eq!(
            rendered,
            "[00:01.33]First line\n[00:03.10]Repeated lyric\n[00:04.10]Repeated lyric\n"
        );
        assert!(parse_lrc("[00:01.00]one\n[00:01.00]two", &Job::new()).is_err());
        assert!(parse_lrc("[00:60.00]bad", &Job::new()).is_err());
        let excessive = format!("{}lyrics", "[00:01.00]".repeat(20_001));
        assert!(parse_lrc(&excessive, &Job::new()).is_err());
    }

    #[test]
    fn lrc_export_operation_is_no_overwrite_and_flattens_multiline_text() {
        let directory = tempfile::tempdir().unwrap();
        let output = directory.path().join("out.lrc");
        handle(
            Request {
                operation: "export-lrc".into(),
                output: output.clone(),
                draft: "1\n00:00:01,230 --> 00:00:03,000\nFirst\nsecond".into(),
                ..Request::default()
            },
            Job::new(),
        )
        .unwrap();
        assert_eq!(
            std::fs::read_to_string(&output).unwrap(),
            "[00:01.23]First second\n"
        );
        assert!(handle(
            Request {
                operation: "export-lrc".into(),
                output,
                draft: "1\n00:00:01,230 --> 00:00:03,000\nFirst".into(),
                ..Request::default()
            },
            Job::new()
        )
        .is_err());
    }
    #[test]
    fn prepares_stereo_wav_with_a_partial_final_group() {
        let dir = tempfile::tempdir().unwrap();
        let input = dir.path().join("input.wav");
        let output = dir.path().join("output.wav");
        let mut writer = hound::WavWriter::create(
            &input,
            hound::WavSpec {
                channels: 2,
                sample_rate: 32_000,
                bits_per_sample: 16,
                sample_format: hound::SampleFormat::Int,
            },
        )
        .unwrap();
        for sample in [1000i16, 3000, -1000, 1000, 2000, 4000] {
            writer.write_sample(sample).unwrap();
        }
        writer.finalize().unwrap();
        assert_eq!(prepare_wav(&input, &output, &Job::new()).unwrap(), 2);
        let mut result = hound::WavReader::open(output).unwrap();
        assert_eq!(result.spec().channels, 1);
        assert_eq!(result.spec().sample_rate, 16_000);
        assert_eq!(
            result
                .samples::<i16>()
                .collect::<std::result::Result<Vec<_>, _>>()
                .unwrap(),
            vec![1000, 3000]
        );
    }

    #[test]
    fn prepares_44_1_khz_using_fractional_frame_overlap() {
        let dir = tempfile::tempdir().unwrap();
        let input = dir.path().join("in.wav");
        let output = dir.path().join("out.wav");
        let mut writer = hound::WavWriter::create(
            &input,
            hound::WavSpec {
                channels: 1,
                sample_rate: 44_100,
                bits_per_sample: 16,
                sample_format: hound::SampleFormat::Int,
            },
        )
        .unwrap();
        for sample in [0i16, 0, 4410] {
            writer.write_sample(sample).unwrap();
        }
        writer.finalize().unwrap();
        assert_eq!(prepare_wav(&input, &output, &Job::new()).unwrap(), 2);
        let mut result = hound::WavReader::open(output).unwrap();
        let samples = result
            .samples::<i16>()
            .collect::<std::result::Result<Vec<_>, _>>()
            .unwrap();
        assert_eq!(samples, [1210, 4410]);
    }

    #[test]
    fn audio() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("x.wav");
        let spec = hound::WavSpec {
            channels: 1,
            sample_rate: 16000,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        };
        let mut w = hound::WavWriter::create(&p, spec).unwrap();
        w.write_sample(16384i16).unwrap();
        w.finalize().unwrap();
        assert_eq!(wav(&p, &Job::new()).unwrap(), vec![0.5]);
    }

    #[cfg(feature = "audio-playback")]
    #[test]
    fn playback_validation_and_decoder_cover_stereo_pcm16_wav() {
        use rodio::Decoder;

        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("stereo.wav");
        let mut writer = hound::WavWriter::create(
            &path,
            hound::WavSpec {
                channels: 2,
                sample_rate: 32_000,
                bits_per_sample: 16,
                sample_format: hound::SampleFormat::Int,
            },
        )
        .unwrap();
        for sample in [16384i16, -16384, 8192, -8192] {
            writer.write_sample(sample).unwrap();
        }
        writer.finalize().unwrap();

        let bytes = std::fs::read(path).unwrap();
        let (frames, rate, waveform) =
            validate_playback_audio(bytes.clone().into(), &Job::new()).unwrap();
        assert_eq!((frames, rate), (2, 32_000));
        assert_eq!(waveform.len(), 240);
        assert_eq!(waveform.iter().copied().fold(0.0f32, f32::max), 0.5);
        let decoder = Decoder::new(std::io::Cursor::new(bytes)).unwrap();
        let decoded = decoder.collect::<Vec<_>>();
        assert_eq!(decoded, [16384, -16384, 8192, -8192]);
    }

    #[cfg(feature = "audio-playback")]
    #[test]
    fn bundled_decoder_accepts_supported_offline_audio_formats() {
        let fixtures: &[(&str, &[u8])] = &[
            ("WAV", include_bytes!("../tests/fixtures/tone.wav")),
            ("FLAC", include_bytes!("../tests/fixtures/tone.flac")),
            ("MP3", include_bytes!("../tests/fixtures/tone.mp3")),
            ("OGG", include_bytes!("../tests/fixtures/tone.ogg")),
            ("M4A", include_bytes!("../tests/fixtures/tone.m4a")),
            ("AIFF", include_bytes!("../tests/fixtures/tone.aiff")),
        ];

        for (format, bytes) in fixtures {
            let (frames, sample_rate, waveform) =
                validate_playback_audio(std::sync::Arc::from(*bytes), &Job::new()).unwrap_or_else(
                    |error| panic!("bundled {format} decoder failed: {}", error.message),
                );
            assert!((8_000..=192_000).contains(&sample_rate), "{format}");
            assert!(frames > 0, "{format}");
            assert_eq!(waveform.len(), 240, "{format}");
            assert!(waveform.iter().any(|peak| *peak > 0.0), "{format}");
        }
    }

    #[cfg(feature = "audio-playback")]
    #[test]
    fn mp4_audio_uses_bounded_buffered_decoder_and_supports_seek() {
        let bytes = std::sync::Arc::from(include_bytes!("../tests/fixtures/tone.m4a").as_slice());
        let mut decoder = open_audio_decoder(bytes, &Job::new()).unwrap();
        assert!(matches!(&decoder, AudioDecoder::Buffered(_)));
        decoder
            .try_seek(Duration::from_millis(100))
            .expect("buffered MP4 audio should seek");
        assert!(decoder.next().is_some());
    }

    #[cfg(feature = "asr")]
    #[test]
    fn multilingual_private_model_manifest_selects_auto_detection_and_declares_resources() {
        let english: serde_json::Value = serde_json::from_str(
            private_model_manifest("").expect("blank parameter keeps the English model"),
        )
        .unwrap();
        let multilingual: serde_json::Value = serde_json::from_str(
            private_model_manifest("multilingual").expect("multilingual model is selectable"),
        )
        .unwrap();

        assert_eq!(english["id"], "whisper-tiny-en");
        assert_eq!(english["language_mode"], "en");
        assert_eq!(multilingual["id"], "whisper-tiny-multilingual");
        assert_eq!(multilingual["language_mode"], "auto");
        assert_eq!(multilingual["bytes"], 77_691_713);
        assert_eq!(
            multilingual["sha256"],
            "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21"
        );
        assert_eq!(multilingual["cpu_threads"], 2);
        assert!(!multilingual["gpu_required"].as_bool().unwrap());
        assert_eq!(multilingual["runtime_ram_bytes"], serde_json::Value::Null);
    }

    #[cfg(feature = "asr")]
    #[test]
    fn native_language_identification_operation_is_registered() {
        let operation = OPERATIONS
            .iter()
            .find(|operation| operation.id == "detect-language")
            .expect("language identification must be registered with ASR enabled");
        assert!(operation.hint.contains("without transcribing"));
        assert!(operation.hint.contains("multilingual Tiny"));
    }

    #[cfg(feature = "asr")]
    #[test]
    fn speech_translation_requires_the_private_multilingual_model() {
        let error = translate_speech_to_english_file(
            Path::new("audio-that-must-not-be-opened.wav"),
            "",
            &Job::new(),
        )
        .unwrap_err();
        assert!(error.message.contains("multilingual Whisper Tiny"));
    }

    #[cfg(feature = "asr")]
    #[test]
    fn language_detection_requires_multilingual_model_before_opening_audio() {
        let error = detect_language_file(
            Path::new("audio-that-must-not-be-opened.wav"),
            "",
            &Job::new(),
        )
        .unwrap_err();
        assert!(error.message.contains("multilingual Whisper Tiny"));
    }

    #[cfg(feature = "asr")]
    #[test]
    fn language_detection_rejects_silent_input_without_loading_model() {
        let samples = vec![0.0f32; 16_000];
        let error = detect_language(&samples, "multilingual", &Job::new()).unwrap_err();
        assert!(error.message.contains("non-silent audio"));
    }

    #[cfg(feature = "asr")]
    #[test]
    fn private_model_path_resolves_beside_the_executable_not_the_working_directory() {
        let directory = tempfile::tempdir().unwrap();
        let executable = directory.path().join("speech-studio");
        std::fs::write(&executable, b"test executable path").unwrap();
        let resolved =
            app_relative_model_path(&executable, "whisper-tiny-multilingual", "ggml-tiny.bin")
                .unwrap();
        let canonical_directory = directory.path().canonicalize().unwrap();
        assert_eq!(
            resolved,
            canonical_directory.join("engines/whisper-tiny-multilingual/ggml-tiny.bin")
        );
    }

    #[cfg(feature = "asr")]
    #[test]
    fn model_path_verification_accepts_local_files_and_rejects_redirected_files() {
        let directory = tempfile::tempdir().unwrap();
        let engines = directory.path().join("engines/whisper-tiny-en");
        std::fs::create_dir_all(&engines).unwrap();
        let expected_path = engines.join("ggml-tiny.en.bin");
        std::fs::write(&expected_path, b"model").unwrap();
        let resolved = expected_path.canonicalize().unwrap();
        assert!(model_path_stays_in_expected_directory(&expected_path, &resolved).unwrap());

        let other_path = directory.path().join("other.bin");
        std::fs::write(&other_path, b"other").unwrap();
        assert!(!model_path_stays_in_expected_directory(
            &expected_path,
            &other_path.canonicalize().unwrap()
        )
        .unwrap());
    }

    #[cfg(feature = "asr")]
    #[test]
    fn model_pack_verification_streams_bytes_and_checks_the_declared_size() {
        let bytes = b"small model fixture";
        let expected = format!("{:x}", Sha256::digest(bytes));
        let digest =
            verify_model_reader(&mut Cursor::new(bytes), bytes.len() as u64, &Job::new()).unwrap();
        assert_eq!(digest, expected);
        assert!(
            verify_model_reader(&mut Cursor::new(bytes), bytes.len() as u64 + 1, &Job::new())
                .is_err()
        );
        let cancelled = Job::new();
        cancelled.cancel();
        assert!(
            verify_model_reader(&mut Cursor::new(bytes), bytes.len() as u64, &cancelled).is_err()
        );
    }

    #[cfg(feature = "asr")]
    #[test]
    fn explicit_local_models_keep_automatic_language_detection_and_hash_validation() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("external-model.bin");
        let model = b"synthetic model bytes";
        std::fs::write(&path, model).unwrap();
        let digest = format!("{:x}", Sha256::digest(model));
        let parameter = format!("{} | {digest}", path.display());

        let (loaded, language_mode) = model_bytes(&parameter).unwrap();
        assert_eq!(loaded.as_slice(), model);
        assert_eq!(language_mode, "auto");
    }
}
