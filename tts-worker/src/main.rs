#![forbid(unsafe_code)]

#[path = "../../src/tts_engine.rs"]
mod engine;

use localwright_core::Job;
use serde::Serialize;
use std::{
    io::{self, Read},
    path::Path,
};

const MAX_REQUEST: usize = 8 * 1024 + 512;

#[derive(Serialize)]
struct WorkerResponse {
    schema_version: u32,
    sample_count: Option<usize>,
    preview: String,
    diarization: Option<speech_studio::diarization::DiarizationResult>,
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let command = args.next().ok_or("missing worker command")?;
    let job = Job::new();
    let response = match command.as_str() {
        "health" => WorkerResponse {
            schema_version: 1,
            sample_count: None,
            preview: "speech-studio-tts-worker/1".into(),
            diarization: None,
        },
        "verify" => WorkerResponse {
            schema_version: 1,
            sample_count: None,
            preview: engine::verify_private_tts_pack(&job)?,
            diarization: None,
        },
        "verify-diarization" => {
            let paths = speech_studio::diarization::verify_installed_pack(&job)?;
            WorkerResponse {
                schema_version: 1,
                sample_count: None,
                preview: format!("Verified speaker pack at {}", paths.root.display()),
                diarization: None,
            }
        }
        "diarize" => {
            let input = args.next().ok_or("missing WAV input path")?;
            let settings = args.next().ok_or("missing diarization settings")?;
            if args.next().is_some() || settings.len() > 4096 {
                return Err("unexpected arguments or oversized diarization settings".into());
            }
            let result = speech_studio::diarization::diarize_installed_wav(
                Path::new(&input),
                &settings,
                &job,
            )?;
            WorkerResponse {
                schema_version: 1,
                sample_count: None,
                preview: format!(
                    "Detected {} speakers across {} turns",
                    result.speaker_count,
                    result.turns.len()
                ),
                diarization: Some(result),
            }
        }
        "synthesize" => {
            let output = args.next().ok_or("missing WAV output path")?;
            if args.next().is_some() {
                return Err("unexpected worker arguments".into());
            }
            let mut request = Vec::new();
            io::stdin()
                .take((MAX_REQUEST + 1) as u64)
                .read_to_end(&mut request)?;
            if request.len() > MAX_REQUEST {
                return Err("TTS request exceeds worker input limit".into());
            }
            let parameter = std::str::from_utf8(&request)?;
            let samples = engine::synthesize_file(parameter, Path::new(&output), &job, None)?;
            WorkerResponse {
                schema_version: 1,
                sample_count: Some(samples),
                preview: "synthesis complete".into(),
                diarization: None,
            }
        }
        _ => return Err("unsupported worker command".into()),
    };
    let response = serde_json::to_vec(&response)?;
    if response.len() > 16 * 1024 * 1024 {
        return Err("worker response exceeds 16 MiB".into());
    }
    use io::Write as _;
    io::stdout().lock().write_all(&response)?;
    println!();
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
