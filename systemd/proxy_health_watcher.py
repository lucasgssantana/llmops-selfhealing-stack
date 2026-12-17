#!/usr/bin/env python3
"""Deterministic 60-second proxy health watcher for systemd user timers.

Checks LiteLLM liveliness and scans the tail of the zero-PII JSONL telemetry log
for failure bursts or timeout spikes (case-insensitive status + dur_ms fallback).
Never reads or logs prompt payloads or credentials.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def check_liveliness(base_url: str, timeout: float = 5.0) -> tuple[bool, int, str]:
    url = f"{base_url.rstrip('/')}/health/liveliness"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (200 <= resp.status < 300), resp.status, "ok"
    except urllib.error.HTTPError as exc:
        return False, exc.code, f"http_error:{exc.code}"
    except Exception as exc:
        return False, 0, f"conn_error:{type(exc).__name__}"


def parse_telemetry_tail(
    log_path: Path, tail_lines: int = 100, timeout_threshold_ms: float = 240000.0
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "log_exists": log_path.exists(),
        "scanned": 0,
        "fail_count": 0,
        "timeout_spikes": 0,
        "failing_models": {},
    }
    if not log_path.exists():
        return summary

    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-tail_lines:]
    except OSError:
        return summary

    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError:
            continue

        summary["scanned"] += 1
        status = str(rec.get("status", "")).strip().lower()
        dur_ms = rec.get("dur_ms")
        if dur_ms is None:
            dur_ms = rec.get("duration_ms") or rec.get("latency_ms") or 0.0
        try:
            dur_val = float(dur_ms)
        except (TypeError, ValueError):
            dur_val = 0.0

        model = str(rec.get("model") or rec.get("model_group") or "unknown")
        is_fail = status in {"fail", "failed", "error", "timeout"}
        if is_fail:
            summary["fail_count"] += 1
            summary["failing_models"][model] = summary["failing_models"].get(model, 0) + 1
        if dur_val >= timeout_threshold_ms:
            summary["timeout_spikes"] += 1

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="60s LiteLLM proxy health watcher")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("LITELLM_BASE_URL", "http://127.0.0.1:4000"),
    )
    parser.add_argument(
        "--telemetry-log",
        default=str(
            Path(os.environ.get("PROXY_TELEMETRY_LOG_DIR", "./logs")) / "proxy_telemetry.jsonl"
        ),
    )
    parser.add_argument(
        "--state-out",
        default=str(
            Path(os.environ.get("PROXY_TELEMETRY_LOG_DIR", "./logs")) / "proxy_health_state.jsonl"
        ),
    )
    parser.add_argument("--timeout-threshold-ms", type=float, default=240000.0)
    args = parser.parse_args()

    alive, http_status, reason = check_liveliness(args.base_url)
    telem = parse_telemetry_tail(
        Path(args.telemetry_log), timeout_threshold_ms=args.timeout_threshold_ms
    )

    state = "HEALTHY"
    if not alive:
        state = "DOWN"
    elif telem["fail_count"] >= 3 or telem["timeout_spikes"] >= 2:
        state = "DEGRADED"

    record = {
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "state": state,
        "http_status": http_status,
        "reason": reason,
        "telemetry": telem,
    }

    out_path = Path(args.state_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(json.dumps(record, ensure_ascii=False))
    return 0 if state == "HEALTHY" else 1


if __name__ == "__main__":
    sys.exit(main())
