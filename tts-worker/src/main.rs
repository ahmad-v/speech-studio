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
    sample_count: Option<usize>,
    preview: String,
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let command = args.next().ok_or("missing worker command")?;
    let job = Job::new();
    let response = match command.as_str() {
        "health" => WorkerResponse {
            sample_count: None,
            preview: "speech-studio-tts-worker/1".into(),
        },
        "verify" => WorkerResponse {
            sample_count: None,
            preview: engine::verify_private_tts_pack(&job)?,
        },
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
                sample_count: Some(samples),
                preview: "synthesis complete".into(),
            }
        }
        _ => return Err("unsupported worker command".into()),
    };
    println!("{}", serde_json::to_string(&response)?);
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
