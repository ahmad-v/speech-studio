//! Bounded Localwright client for Sherpa diarization in the private worker.
//!
//! Whisper and Sherpa have shown an invalid-free failure when both inference
//! runtimes are initialized in one process. Keeping all Sherpa operations in
//! the same verified worker process leaves the Iced host free of Sherpa.

use crate::{diarization, Segment};
use localwright_core::{
    engine::{EngineInvocation, EngineRunOptions, EngineRuntime},
    Error, Job, Result,
};
use serde::Deserialize;
use std::path::Path;

const WORKER_ID: &str = "speech-studio-sherpa-worker";
const MAX_RESPONSE_BYTES: usize = 16 * 1024 * 1024;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Response {
    schema_version: u32,
    preview: String,
    sample_count: Option<u64>,
    #[serde(default)]
    diarization: Option<diarization::DiarizationResult>,
}

fn run(args: Vec<String>, job: &Job) -> Result<Response> {
    let runtime = EngineRuntime::discover_current_executable()?;
    let output = runtime.run_with_options(
        WORKER_ID,
        EngineInvocation {
            args,
            ..Default::default()
        },
        EngineRunOptions {
            hide_console: cfg!(windows),
        },
        job,
    )?;
    if output.exit_code != 0 {
        return Err(Error::engine(format!(
            "Private Sherpa worker failed: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        )));
    }
    if output.stdout.len() > MAX_RESPONSE_BYTES {
        return Err(Error::engine("Diarization worker response exceeds 16 MiB"));
    }
    let response: Response = serde_json::from_slice(&output.stdout)
        .map_err(|error| Error::engine(format!("Invalid diarization worker response: {error}")))?;
    if response.schema_version != 1 {
        return Err(Error::engine(
            "Unsupported diarization worker response version",
        ));
    }
    if response.sample_count.is_some() {
        return Err(Error::engine(
            "Sherpa worker returned an unexpected audio sample count",
        ));
    }
    Ok(response)
}

pub(crate) fn verify_pack(job: &Job) -> Result<String> {
    Ok(run(vec!["verify-diarization".into()], job)?.preview)
}

pub(crate) fn diarize(
    input: &Path,
    settings: &str,
    job: &Job,
) -> Result<diarization::DiarizationResult> {
    if settings.len() > 4096 {
        return Err(Error::input("Diarization settings are limited to 4 KiB"));
    }
    let input = input
        .to_str()
        .ok_or_else(|| Error::input("Diarization input path is not valid UTF-8"))?;
    let response = run(vec!["diarize".into(), input.into(), settings.into()], job)?;
    response
        .diarization
        .ok_or_else(|| Error::engine("Diarization worker omitted its result"))
}

pub(crate) fn diarize_cues(
    input: &Path,
    cues: &[Segment],
    job: &Job,
) -> Result<diarization::DiarizedTranscript> {
    let result = diarize(input, "", job)?;
    let labeled = diarization::label_cues(cues, &result.turns)?;
    diarization::transcript_document(result.speaker_count, labeled)
}
