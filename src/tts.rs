//! Host-side IPC client for the separately linked Sherpa TTS process.

use localwright_core::{
    engine::{EngineInvocation, EngineRunOptions, EngineRuntime},
    Error, Job, Result,
};
use serde::Deserialize;
use std::{
    fs,
    io::copy,
    path::Path,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Arc,
    },
};

const WORKER_ID: &str = "speech-studio-sherpa-worker";
const MAX_SAMPLES: u64 = 48_000 * 180;
const MAX_WAV_BYTES: u64 = MAX_SAMPLES * 2 + 128;
const MAX_REQUEST_BYTES: usize = 8 * 1024 + 512;
static TEMP_SEQUENCE: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

struct ScratchDirectory(std::path::PathBuf);

impl Drop for ScratchDirectory {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct WorkerResponse {
    #[serde(default)]
    schema_version: Option<u32>,
    sample_count: Option<u64>,
    preview: String,
    #[serde(default)]
    diarization: Option<serde_json::Value>,
}

fn run_worker(
    command: &str,
    args: Vec<String>,
    stdin: Vec<u8>,
    job: &Job,
) -> Result<WorkerResponse> {
    let runtime = EngineRuntime::discover_current_executable()?;
    let output = runtime.run_with_options(
        WORKER_ID,
        EngineInvocation {
            args: std::iter::once(command.to_owned()).chain(args).collect(),
            stdin,
            ..Default::default()
        },
        EngineRunOptions {
            hide_console: cfg!(windows),
        },
        job,
    )?;
    if output.exit_code != 0 {
        return Err(Error::engine(format!(
            "Private TTS worker failed: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        )));
    }
    if output.stdout.len() > 4096 {
        return Err(Error::engine(
            "Private TTS worker returned an oversized response",
        ));
    }
    let response: WorkerResponse = serde_json::from_slice(&output.stdout)
        .map_err(|error| Error::engine(format!("Invalid private TTS worker response: {error}")))?;
    if response.schema_version != Some(1) || response.diarization.is_some() {
        return Err(Error::engine(
            "Private Sherpa worker returned an incompatible TTS response",
        ));
    }
    Ok(response)
}

pub(crate) fn verify_private_tts_pack(job: &Job) -> Result<String> {
    Ok(run_worker("verify", vec![], vec![], job)?.preview)
}

pub(crate) fn handle_request(parameter: &str, output: &Path, job: &Job) -> Result<usize> {
    synthesize_file(parameter, output, job, None)
}

pub(crate) fn synthesize_file(
    parameter: &str,
    output: &Path,
    job: &Job,
    progress: Option<Arc<AtomicUsize>>,
) -> Result<usize> {
    if parameter.len() > MAX_REQUEST_BYTES
        || output.extension().and_then(|ext| ext.to_str()) != Some("wav")
    {
        return Err(Error::input(
            "TTS request is too large or output is not a .wav path",
        ));
    }
    if fs::symlink_metadata(output).is_ok() {
        return Err(Error::input("Output already exists; choose a new WAV path"));
    }
    job.check()?;
    let parent = output
        .parent()
        .filter(|path| !path.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent)?;
    let scratch = create_scratch_directory(parent)?;
    let staged_output = scratch.0.join("synthesized.wav");
    let staged_output_argument = staged_output
        .to_str()
        .ok_or_else(|| Error::input("TTS temporary output path is not valid UTF-8"))?
        .to_owned();
    if let Some(value) = &progress {
        value.store(1, Ordering::Relaxed);
    }
    let response = run_worker(
        "synthesize",
        vec![staged_output_argument],
        parameter.as_bytes().to_vec(),
        job,
    );
    let response = response?;
    job.check()?;
    let count = response
        .sample_count
        .ok_or_else(|| Error::engine("TTS worker omitted the generated sample count"))?;
    let validation = (|| -> Result<()> {
        let metadata = fs::symlink_metadata(&staged_output)?;
        if !metadata.is_file()
            || metadata.file_type().is_symlink()
            || metadata.len() > MAX_WAV_BYTES
        {
            return Err(Error::engine(
                "TTS worker produced an invalid or oversized WAV",
            ));
        }
        let reader = hound::WavReader::open(&staged_output).map_err(|error| {
            Error::engine(format!("TTS worker output is not a valid WAV: {error}"))
        })?;
        let spec = reader.spec();
        if spec.channels != 1
            || spec.bits_per_sample != 16
            || spec.sample_format != hound::SampleFormat::Int
            || !(1..=48_000).contains(&spec.sample_rate)
            || u64::from(reader.duration()) != count
            || count > MAX_SAMPLES
        {
            return Err(Error::engine(
                "TTS worker output failed WAV bounds validation",
            ));
        }
        Ok(())
    })();
    validation?;
    job.check()?;
    publish_without_overwrite(&staged_output, output)?;
    if let Some(value) = progress {
        value.store(100, Ordering::Relaxed);
    }
    usize::try_from(count).map_err(|_| Error::input("TTS output sample count overflow"))
}

fn create_scratch_directory(parent: &Path) -> Result<ScratchDirectory> {
    for _ in 0..32 {
        let sequence = TEMP_SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let path = parent.join(format!(
            ".speech-studio-tts-{}-{sequence}.tmp",
            std::process::id()
        ));
        match create_private_directory(&path) {
            Ok(()) => return Ok(ScratchDirectory(path)),
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error.into()),
        }
    }
    Err(Error::engine(
        "Could not allocate a private temporary directory for TTS output",
    ))
}

fn create_private_directory(path: &Path) -> std::io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        let mut builder = fs::DirBuilder::new();
        builder.mode(0o700).create(path)
    }
    #[cfg(not(unix))]
    {
        fs::create_dir(path)
    }
}

fn publish_without_overwrite(staged: &Path, output: &Path) -> Result<()> {
    match fs::hard_link(staged, output) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
            Err(Error::input("Output already exists; choose a new WAV path"))
        }
        Err(_) => {
            let mut source = fs::File::open(staged)?;
            let mut destination = fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(output)
                .map_err(|error| {
                    if error.kind() == std::io::ErrorKind::AlreadyExists {
                        Error::input("Output already exists; choose a new WAV path")
                    } else {
                        error.into()
                    }
                })?;
            if let Err(error) =
                copy(&mut source, &mut destination).and_then(|_| destination.sync_all())
            {
                let _ = fs::remove_file(output);
                return Err(error.into());
            }
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn publication_preserves_existing_output() {
        let directory = tempfile::tempdir().unwrap();
        let staged = directory.path().join("staged.wav");
        let output = directory.path().join("result.wav");
        fs::write(&staged, b"new audio").unwrap();
        fs::write(&output, b"original output").unwrap();

        let result = publish_without_overwrite(&staged, &output);
        assert!(result.is_err());
        assert_eq!(fs::read(&output).unwrap(), b"original output");
    }

    #[test]
    fn scratch_directory_is_removed_on_drop() {
        let directory = tempfile::tempdir().unwrap();
        let scratch = create_scratch_directory(directory.path()).unwrap();
        let path = scratch.0.clone();
        assert!(path.is_dir());
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(
                fs::metadata(&path).unwrap().permissions().mode() & 0o777,
                0o700
            );
        }
        drop(scratch);
        assert!(!path.exists());
    }
}
