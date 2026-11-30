#!/usr/bin/env python3
"""Run offline diarization under network tracing and sample process-tree RSS."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


def _children(pid: int) -> list[int]:
    path = Path(f"/proc/{pid}/task/{pid}/children")
    try:
        return [int(value) for value in path.read_text(encoding="ascii").split()]
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError):
        return []


def _rss_kib(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines():
            if line.startswith("VmRSS:"):
                fields = line.split()
                return int(fields[1]) if len(fields) >= 3 and fields[2] == "kB" else 0
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError):
        return 0
    return 0


def process_tree_rss_kib(root_pid: int) -> int:
    """Sum resident memory of the current process tree, avoiding repeat PIDs."""
    pending = [root_pid]
    visited: set[int] = set()
    total = 0
    while pending:
        pid = pending.pop()
        if pid in visited:
            continue
        visited.add(pid)
        total += _rss_kib(pid)
        pending.extend(child for child in _children(pid) if child not in visited)
    return total


def run_inference(
    binary: Path,
    audio: Path,
    output: Path,
    network_trace: Path,
    resource_report: Path,
    *,
    timeout_seconds: int = 180,
    sample_interval_ms: int = 50,
) -> dict:
    for path in (output, network_trace, resource_report):
        if path.exists():
            raise FileExistsError(f"Refusing to overwrite inference output: {path}")
    if timeout_seconds < 1 or not 10 <= sample_interval_ms <= 1000:
        raise ValueError("Timeout or RSS sampling interval is outside its safe range")
    network_trace.parent.mkdir(parents=True, exist_ok=True)
    resource_report.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "strace", "-f", "-qq", "-e", "trace=network", "-o", str(network_trace),
        str(binary), "--cli", "diarize-speakers", str(audio), str(output), "",
    ]
    started = time.monotonic()
    samples = 0
    peak_rss = 0
    with tempfile.TemporaryFile(mode="w+b") as stderr_file:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr_file,
            start_new_session=True,
            close_fds=True,
        )
        timed_out = False
        try:
            while True:
                peak_rss = max(peak_rss, process_tree_rss_kib(process.pid))
                samples += 1
                return_code = process.poll()
                if return_code is not None:
                    break
                if time.monotonic() - started >= timeout_seconds:
                    timed_out = True
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait()
                    break
                time.sleep(sample_interval_ms / 1000)
            return_code = process.wait()
            wall_seconds = time.monotonic() - started
            if timed_out or return_code != 0:
                stderr_file.seek(0)
                message = stderr_file.read()[-4000:].decode("utf-8", "replace")
                if timed_out:
                    raise TimeoutError(
                        f"Diarization exceeded {timeout_seconds}s; process group stopped. {message}"
                    )
                raise RuntimeError(f"Diarization exited {return_code}: {message}")
        except BaseException:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
            if output.exists():
                output.unlink()
            raise

    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError("Diarization completed without a nonempty result file")
    report = {
        "wall_seconds": wall_seconds,
        "peak_sampled_process_tree_rss_kib": peak_rss,
        "rss_sampling_interval_ms": sample_interval_ms,
        "rss_samples": samples,
        "measurement": "sum of VmRSS for strace and its live descendants sampled from /proc; peaks shorter than the interval may be missed",
        "network_trace_file": network_trace.name,
    }
    with resource_report.open("x", encoding="utf-8") as destination:
        destination.write(json.dumps(report, indent=2) + "\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--network-trace", type=Path, required=True)
    parser.add_argument("--resource-report", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=180)
    parser.add_argument("--sample-interval-ms", type=int, default=50)
    args = parser.parse_args()
    try:
        result = run_inference(
            args.binary,
            args.audio,
            args.output,
            args.network_trace,
            args.resource_report,
            timeout_seconds=args.timeout_seconds,
            sample_interval_ms=args.sample_interval_ms,
        )
    except (OSError, ValueError, RuntimeError, TimeoutError) as error:
        print(f"Diarization inference failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
