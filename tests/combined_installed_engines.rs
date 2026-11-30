#![cfg(all(
    feature = "asr",
    feature = "tts",
    feature = "translation",
    feature = "diarization"
))]

use localwright_core::{Job, Request};
use std::{fs, path::PathBuf};

fn request(operation: &str, input: PathBuf, output: PathBuf, parameter: &str) -> Request {
    Request {
        operation: operation.to_owned(),
        input,
        output,
        parameter: parameter.to_owned(),
        ..Request::default()
    }
}

#[test]
#[ignore = "requires a complete app-relative offline engine edition; invoked by the focused CI workflow"]
fn sequential_engines_share_one_application_process_without_native_heap_corruption() {
    let app_root = std::env::current_exe()
        .expect("test executable path")
        .parent()
        .expect("test executable parent")
        .to_path_buf();
    let asr_fixture = PathBuf::from(
        std::env::var_os("SPEECH_COMBINED_ASR_FIXTURE")
            .expect("network-isolated workflow sets the licensed ASR fixture"),
    );
    let diarization_fixture = PathBuf::from(
        std::env::var_os("SPEECH_COMBINED_DIARIZATION_FIXTURE")
            .expect("network-isolated workflow sets the generated speaker fixture"),
    );
    let temporary = tempfile::tempdir().expect("temporary output directory");

    for operation in [
        "verify-tts-pack",
        "verify-translation-pack",
        "verify-diarization-pack",
    ] {
        speech_studio::handle(
            request(operation, PathBuf::new(), PathBuf::new(), ""),
            Job::new(),
        )
        .unwrap_or_else(|error| {
            panic!("{operation} failed beside {}: {error}", app_root.display())
        });
    }

    let asr = speech_studio::handle(
        request("transcribe", asr_fixture.clone(), PathBuf::new(), ""),
        Job::new(),
    )
    .expect("ASR should work in the long-lived host process");
    assert!(asr
        .draft
        .as_deref()
        .is_some_and(|text| !text.trim().is_empty()));

    let first_wav = temporary.path().join("tts-first.wav");
    speech_studio::handle(
        request(
            "synthesize-speech",
            PathBuf::new(),
            first_wav.clone(),
            r#"{"text":"Repeated worker requests stay isolated.","voice":"Jasper","speed":1.0}"#,
        ),
        Job::new(),
    )
    .expect("TTS should work after ASR in the same host process");
    assert!(
        hound::WavReader::open(&first_wav)
            .expect("generated WAV")
            .duration()
            > 0
    );

    let source_text = temporary.path().join("translation-source.txt");
    fs::write(&source_text, "Good morning.").expect("write translation input");
    let translated_text = temporary.path().join("translation-output.txt");
    speech_studio::handle(
        request(
            "translate-text-en-fr",
            source_text,
            translated_text.clone(),
            "",
        ),
        Job::new(),
    )
    .expect("translation should work after native ASR and worker TTS");
    assert!(fs::read_to_string(translated_text)
        .expect("translation output")
        .to_lowercase()
        .contains("bonjour"));

    for pass in 0..2 {
        let output = temporary.path().join(format!("diarization-{pass}.json"));
        speech_studio::handle(
            request(
                "diarize-speakers",
                diarization_fixture.clone(),
                output.clone(),
                "",
            ),
            Job::new(),
        )
        .unwrap_or_else(|error| panic!("diarization pass {pass} failed: {error}"));
        let report: serde_json::Value =
            serde_json::from_slice(&fs::read(output).expect("diarization result exists"))
                .expect("valid diarization JSON");
        assert_eq!(report["schema_version"], 1);
        assert!(report["turns"]
            .as_array()
            .is_some_and(|turns| !turns.is_empty()));
    }

    let asr_again = speech_studio::handle(
        request("transcribe", asr_fixture, PathBuf::new(), ""),
        Job::new(),
    )
    .expect("ASR should still work after repeated Sherpa worker teardown");
    assert!(asr_again
        .draft
        .as_deref()
        .is_some_and(|text| !text.trim().is_empty()));
}
