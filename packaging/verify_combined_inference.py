#!/usr/bin/env python3
"""Exercise one installed Speech Studio edition under OS-level network denial."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import tempfile
import time
import uuid


def powershell(script: str, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        check=check,
        text=True,
        capture_output=True,
        timeout=60,
    )


class OfflineRunner:
    def __init__(self, target: str, evidence_dir: Path, tmp: Path) -> None:
        self.target = target
        self.system = platform.system()
        self.evidence_dir = evidence_dir
        self.tmp = tmp
        self.rules: list[str] = []
        self.profile: Path | None = None
        self.traces: list[Path] = []
        self.isolation = ""

    def __enter__(self) -> "OfflineRunner":
        if self.system == "Linux":
            for tool in ("sudo", "unshare", "setpriv", "strace", "timeout"):
                if not shutil.which(tool):
                    raise RuntimeError(f"required offline verification tool is missing: {tool}")
            probe = subprocess.run(
                ["sudo", "-n", "unshare", "--net", "true"],
                text=True,
                capture_output=True,
                timeout=20,
            )
            if probe.returncode:
                raise RuntimeError(f"network namespace setup failed: {probe.stderr.strip()}")
            self.isolation = "Linux network namespace plus syscall trace"
        elif self.system == "Darwin":
            sandbox = shutil.which("sandbox-exec")
            if not sandbox:
                raise RuntimeError("sandbox-exec is unavailable; network-denied execution cannot be claimed")
            self.profile = self.tmp / "deny-network.sb"
            escaped = str(self.tmp.resolve()).replace('"', '\\"')
            self.profile.write_text(
                '(version 1)\n'
                '(deny default)\n'
                '(allow process*)\n'
                '(allow sysctl-read)\n'
                '(allow file-read*)\n'
                f'(allow file-write* (subpath "{escaped}"))\n'
                '(deny network*)\n',
                encoding="utf-8",
            )
            self.isolation = "macOS sandbox profile denying network operations"
        elif self.system == "Windows":
            identity = "CodexOfflineSpeech" + uuid.uuid4().hex[:12]
            script = (
                "$id=[Security.Principal.WindowsIdentity]::GetCurrent();"
                "$p=New-Object Security.Principal.WindowsPrincipal($id);"
                "if(-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)){throw 'Runner is not elevated; cannot enforce application firewall rules'};"
                "if(@(Get-NetFirewallProfile | Where-Object { -not $_.Enabled }).Count -gt 0){throw 'Windows Firewall is disabled; outbound isolation cannot be established'};"
                f"$global:CodexOfflinePrefix='{identity}';"
            )
            powershell(script)
            self.rules = [identity]
            self.isolation = "Windows Defender Firewall per-executable outbound block"
        else:
            raise RuntimeError(f"unsupported verification host: {self.system}")
        return self

    def allow_process_only(self, executable: Path) -> None:
        if self.system != "Windows":
            return
        name = f"{self.rules[0]}-{len(self.rules)}"
        path = str(executable.resolve()).replace("'", "''")
        script = (
            f"New-NetFirewallRule -Name '{name}' -DisplayName '{name}' "
            f"-Direction Outbound -Action Block -Program '{path}' -Profile Any | Out-Null;"
            f"$r=Get-NetFirewallRule -Name '{name}';"
            "if(-not $r -or $r.Direction -ne 'Outbound' -or $r.Action -ne 'Block'){throw 'Outbound firewall block was not installed'};"
            f"$f=Get-NetFirewallApplicationFilter -AssociatedNetFirewallRule $r;"
            f"if([IO.Path]::GetFullPath($f.Program) -ne [IO.Path]::GetFullPath('{path}')){{throw 'Firewall executable path mismatch'}}"
        )
        powershell(script)
        self.rules.append(name)

    def run(
        self,
        executable: Path,
        args: list[str],
        env: dict[str, str],
        *,
        label: str,
        timeout_seconds: int = 600,
        expect_failure: bool = False,
    ) -> dict[str, object]:
        executable = executable.resolve(strict=True)
        if self.system == "Windows":
            self.allow_process_only(executable)
        trace = self.evidence_dir / f"{label}-network.trace"
        command = [str(executable), *args]
        run_env = os.environ.copy()
        run_env.update(env)
        run_env.update({"TMPDIR": str(self.tmp), "TEMP": str(self.tmp), "TMP": str(self.tmp)})

        if self.system == "Linux":
            self.traces.append(trace)
            passed_env = [f"{key}={value}" for key, value in run_env.items() if key in {
                "PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL",
                "SPEECH_COMBINED_ASR_FIXTURE", "SPEECH_COMBINED_DIARIZATION_FIXTURE",
            }]
            command = [
                "sudo", "-n", "unshare", "--net", "--",
                "setpriv", "--reuid", str(os.getuid()), "--regid", str(os.getgid()), "--clear-groups",
                "env", *passed_env, "strace", "-f", "-qq", "-e", "trace=network", "-o", str(trace),
                "timeout", "--signal=TERM", "--kill-after=5s", f"{timeout_seconds}s", *command,
            ]
        elif self.system == "Darwin":
            assert self.profile is not None
            command = [shutil.which("sandbox-exec") or "sandbox-exec", "-f", str(self.profile), *command]

        started = time.monotonic()
        process = subprocess.Popen(
            command,
            cwd=str(Path.cwd()),
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=self.system != "Windows",
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if self.system == "Windows" else 0,
        )
        try:
            output, _ = process.communicate(timeout=timeout_seconds + 30)
        except subprocess.TimeoutExpired:
            if self.system == "Windows":
                subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
            else:
                os.killpg(process.pid, signal.SIGKILL)
            output, _ = process.communicate()
            raise RuntimeError(f"{label} exceeded {timeout_seconds}s:\n{output[-12000:]}")
        elapsed = time.monotonic() - started
        if expect_failure and process.returncode == 0:
            raise RuntimeError(f"{label} unexpectedly succeeded; expected a safe no-overwrite rejection")
        if process.returncode and not expect_failure:
            raise RuntimeError(f"{label} exited {process.returncode}:\n{output[-12000:]}")
        if output.strip():
            print(output)
        if trace.is_file():
            text = trace.read_text(encoding="utf-8", errors="replace")
            if re.search(r"AF_INET6?\b|sin_port=|sin6_port=", text):
                raise RuntimeError(f"{label} attempted an internet socket; see {trace}")
        return {
            "label": label,
            "wall_seconds": round(elapsed, 3),
            "exit_code": process.returncode,
            "expected_rejection": expect_failure,
            "stdout_tail": output[-4000:],
        }

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.system == "Windows" and self.rules:
            names = ",".join(f"'{name}'" for name in self.rules)
            script = f"@({names}) | ForEach-Object {{ Remove-NetFirewallRule -Name $_ -ErrorAction SilentlyContinue }}"
            result = powershell(script, check=False)
            if result.returncode:
                raise RuntimeError(f"could not remove temporary firewall rules: {result.stderr.strip()}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--asr-fixture", type=Path, required=True)
    parser.add_argument("--diarization-fixture", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    options = parser.parse_args()

    app = options.app.resolve(strict=True)
    asr_fixture = options.asr_fixture.resolve(strict=True)
    diarization_fixture = options.diarization_fixture.resolve(strict=True)
    suffix = ".exe" if platform.system() == "Windows" else ""
    host = app / f"speech-studio{suffix}"
    worker = app / f"speech-studio-tts-worker{suffix}"
    combined_test = app / f"combined-installed-engines{suffix}"
    for executable in (host, worker, combined_test):
        if executable.is_symlink() or not executable.is_file():
            raise RuntimeError(f"installed edition executable is missing or unsafe: {executable}")

    options.evidence.parent.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="speech-offline-verify-") as temporary:
        tmp = Path(temporary)
        # Keep this directory available to the macOS sandbox while its profile is active.
        with OfflineRunner(options.target, options.evidence.parent, tmp) as offline:
            env = {
                "SPEECH_COMBINED_ASR_FIXTURE": str(asr_fixture),
                "SPEECH_COMBINED_DIARIZATION_FIXTURE": str(diarization_fixture),
            }
            results.append(offline.run(combined_test, ["--ignored", "--nocapture"], env, label="same-host-sequential-engines"))

            # Also exercise the installed command-line binary's application-relative discovery
            # and actual file outputs. Distinct destinations make all writes no-overwrite.
            for operation in ("verify-tts-pack", "verify-translation-pack", "verify-diarization-pack"):
                results.append(offline.run(host, ["--cli", operation, "", "", ""], {}, label=operation))
            asr_result = offline.run(host, ["--cli", "transcribe", str(asr_fixture), "", ""], {}, label="installed-asr-cli")
            if "experimental segments" not in str(asr_result["stdout_tail"]):
                raise RuntimeError("installed ASR did not return transcript segments")
            results.append(asr_result)
            wav = tmp / "tts.wav"
            tts = '{"text":"A repeated offline worker request.","voice":"Jasper","speed":1.0}'
            results.append(offline.run(host, ["--cli", "synthesize-speech", "", str(wav), tts], {}, label="installed-tts-cli"))
            if not wav.is_file() or wav.stat().st_size <= 44:
                raise RuntimeError("installed TTS did not publish a non-empty WAV file")
            source = tmp / "translation.txt"
            source.write_text("Good morning.", encoding="utf-8")
            translated = tmp / "translation-fr.txt"
            results.append(offline.run(host, ["--cli", "translate-text-en-fr", str(source), str(translated), ""], {}, label="installed-translation-cli"))
            if not translated.is_file() or "bonjour" not in translated.read_text(encoding="utf-8").casefold():
                raise RuntimeError("installed English-to-French translation did not produce the expected lexical smoke result")
            diarized = tmp / "diarized.json"
            results.append(offline.run(host, ["--cli", "diarize-speakers", str(diarization_fixture), str(diarized), ""], {}, label="installed-diarization-cli"))
            report = json.loads(diarized.read_text(encoding="utf-8"))
            if report.get("schema_version") != 1 or not report.get("turns"):
                raise RuntimeError("installed diarization did not produce a valid speaker-turn document")

            # Verify overwrite refusal preserves the first WAV byte-for-byte.
            wav_before = wav.read_bytes()
            offline.run(
                host,
                ["--cli", "synthesize-speech", "", str(wav), tts],
                {},
                label="no-overwrite-check",
                timeout_seconds=120,
                expect_failure=True,
            )
            if wav.read_bytes() != wav_before:
                raise RuntimeError("refused TTS overwrite modified the previously generated WAV")

            report = {
                "schema_version": 1,
                "target": options.target,
                "runner_os": platform.platform(),
                "native_architecture": platform.machine(),
                "network_isolation": offline.isolation,
                "installed_bundle_bytes": sum(path.stat().st_size for path in app.rglob("*") if path.is_file()),
                "combined_test_seconds": results[0]["wall_seconds"],
                "operations": results,
                "files": {
                    "host_sha256": __import__("hashlib").sha256(host.read_bytes()).hexdigest(),
                    "worker_sha256": __import__("hashlib").sha256(worker.read_bytes()).hexdigest(),
                    "asr_fixture_sha256": __import__("hashlib").sha256(asr_fixture.read_bytes()).hexdigest(),
                    "diarization_fixture_sha256": __import__("hashlib").sha256(diarization_fixture.read_bytes()).hexdigest(),
                },
                "limitations": [
                    "This is a self-contained extracted offline edition smoke, not MSI/EXE/DMG installation lifecycle acceptance.",
                    "English-to-French phrase check is a lexical smoke, not translation accuracy validation.",
                    "Synthetic two-speaker fixture verifies output operation, not diarization accuracy.",
                ],
            }
            options.evidence.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
