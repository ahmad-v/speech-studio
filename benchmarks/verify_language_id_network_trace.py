#!/usr/bin/env python3
"""Attach verified network-namespace trace evidence to a language-ID result."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

IP_NETWORK_PATTERN = re.compile(rb"AF_INET6?|sin6?_port")


def attach_trace(metrics_path: Path, trace_path: Path) -> dict:
    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    trace = trace_path.read_bytes()
    if IP_NETWORK_PATTERN.search(trace):
        raise ValueError("IP network syscalls were observed during ASR language-identification inference")
    metrics["network_isolation"] = {
        "method": "Linux network namespace via sudo unshare --net; inference ran as unprivileged runner user",
        "trace": "strace -f -e trace=network",
        "ip_network_syscalls_observed": False,
        "trace_sha256": hashlib.sha256(trace).hexdigest(),
    }
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return metrics["network_isolation"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metrics", type=Path)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    try:
        evidence = attach_trace(args.metrics, args.trace)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Network trace verification failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(evidence, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
