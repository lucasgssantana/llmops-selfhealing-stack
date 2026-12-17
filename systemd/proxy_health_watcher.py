#!/usr/bin/env python3
"""Deterministic 60-second proxy health watcher for systemd user timers.

Checks LiteLLM liveliness and scans the tail of the zero-PII JSONL telemetry log
within a sliding time window for failure bursts or timeout spikes.
Never reads or logs prompt payloads or credentials.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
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


def _parse_iso_utc(raw_ts: Any) -> datetime | None:
    if not raw_ts or not isinstance(raw_ts, str):
        return None
    s = raw_ts.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_model_name(rec: dict[str, Any]) -> str:
    for key in ("alias_req", "model_req", "model_served", "model", "model_group"):
        val = rec.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return "unknown"


def parse_telemetry_tail(
    log_path: Path,
    tail_lines: int = 100,
    timeout_threshold_ms: float = 240000.0,
    window_minutes: float = 15.0,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=window_minutes) if window_minutes > 0 else None

    summary: dict[str, Any] = {
        "log_exists": log_path.exists(),
        "window_minutes": window_minutes,
        "scanned": 0,
        "skipped_stale": 0,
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

        if cutoff is not None:
            rec_ts = _parse_iso_utc(rec.get("ts") or rec.get("ts_utc") or rec.get("timestamp"))
            if rec_ts is not None and rec_ts < cutoff:
                summary["skipped_stale"] += 1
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

        model = _extract_model_name(rec)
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
    parser.add_argument(
        "--window-minutes",
        type=float,
        default=float(os.environ.get("PROXY_WATCHER_WINDOW_MINUTES", "15")),
    )
    args = parser.parse_args()

    alive, http_status, reason = check_liveliness(args.base_url)
    telem = parse_telemetry_tail(
        Path(args.telemetry_log),
        timeout_threshold_ms=args.timeout_threshold_ms,
        window_minutes=args.window_minutes,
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
