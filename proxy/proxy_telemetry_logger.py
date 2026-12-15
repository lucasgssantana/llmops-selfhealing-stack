"""Callback de telemetria LiteLLM orientado a privacidade (LGPD-safe).

Registra apenas metadados tecnicos de proveniencia (ts, alias_req, model_req,
model_served, run_tag sanitizado, fallback, status, ttft_ms e dur_ms) em JSONL
com rotacao por tamanho. Nunca persiste prompts, respostas, headers ou PII.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

try:
    from litellm.integrations.custom_logger import CustomLogger as _BaseCustomLogger
except ImportError:
    class _BaseCustomLogger:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

logger = logging.getLogger(__name__)

LOG_DIR = Path(os.environ.get("PROXY_TELEMETRY_LOG_DIR", "./logs"))
LOG_FILE = LOG_DIR / "proxy_telemetry.jsonl"
MAX_LOG_BYTES = 10 * 1024 * 1024
MAX_ROTATED = 5
_SAFE_TAG_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def _rotate_if_needed(log_file: Path) -> None:
    """Executa rotacao simples por tamanho sem interromper o fluxo de inferencia."""
    try:
        if not log_file.is_file() or log_file.stat().st_size < MAX_LOG_BYTES:
            return
        for idx in range(MAX_ROTATED, 0, -1):
            src = log_file.with_name(f"{log_file.name}.{idx}")
            if not src.is_file():
                continue
            if idx == MAX_ROTATED:
                src.unlink(missing_ok=True)
            else:
                src.replace(log_file.with_name(f"{log_file.name}.{idx + 1}"))
        log_file.replace(log_file.with_name(f"{log_file.name}.1"))
    except OSError:
        return


class ProxyTelemetryLogger(_BaseCustomLogger):
    """Registra proveniencia de roteamento e latencia em modo fail-open."""

    def __init__(self, log_file: Path | None = None) -> None:
        super().__init__(turn_off_message_logging=True, message_logging=False)
        self._log_file = log_file or LOG_FILE
        self._seen_calls: deque[tuple[str, str]] = deque(maxlen=512)
        self._log_file.parent.mkdir(parents=True, exist_ok=True)

    def log_success_event(
        self, kwargs: dict[str, Any], response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._write(kwargs, response_obj, start_time, end_time, status="ok")

    def log_failure_event(
        self, kwargs: dict[str, Any], response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._write(kwargs, response_obj, start_time, end_time, status="fail")

    async def async_log_success_event(
        self, kwargs: dict[str, Any], response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._write(kwargs, response_obj, start_time, end_time, status="ok")

    async def async_log_failure_event(
        self, kwargs: dict[str, Any], response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._write(kwargs, response_obj, start_time, end_time, status="fail")

    @staticmethod
    def _extract_safe_run_tag(
        kwargs: dict[str, Any] | None, litellm_params: dict[str, Any], meta: dict[str, Any]
    ) -> str | None:
        """Valida run_tag contra regex restrita para impedir entrada de PII em logs."""
        candidates: list[Any] = []
        if meta.get("run_tag") is not None:
            candidates.append(meta.get("run_tag"))
        for container in (
            litellm_params.get("extra_headers"),
            litellm_params.get("headers"),
            (kwargs or {}).get("extra_headers"),
            (kwargs or {}).get("headers"),
            meta.get("headers"),
        ):
            if not isinstance(container, dict):
                continue
            for key, value in container.items():
                if str(key).strip().lower() == "x-sciresearch-run-tag":
                    candidates.append(value)
        for cand in candidates:
            text = str(cand).strip()
            if text and _SAFE_TAG_RE.fullmatch(text):
                return text
        return None

    def _write(
        self,
        kwargs: dict[str, Any] | None,
        response_obj: Any,
        start_time: Any,
        end_time: Any,
        status: str = "ok",
    ) -> None:
        try:
            call_id = str((kwargs or {}).get("litellm_call_id") or "").strip()
            if call_id:
                dedup_key = (call_id, status)
                if dedup_key in self._seen_calls:
                    return
                self._seen_calls.append(dedup_key)

            litellm_params = (kwargs or {}).get("litellm_params") or {}
            meta = litellm_params.get("metadata") or (kwargs or {}).get("metadata") or {}
            if not isinstance(meta, dict):
                meta = {}

            model_req = str(litellm_params.get("model") or (kwargs or {}).get("model") or "")
            alias_req = str(meta.get("model_group") or (kwargs or {}).get("model") or "")
            run_tag = self._extract_safe_run_tag(kwargs, litellm_params, meta)

            served = getattr(response_obj, "model", None) or (
                (response_obj or {}).get("model") if isinstance(response_obj, dict) else None
            )
            model_served = str(served or "")
            fallback = bool(
                meta.get("fallback")
                or litellm_params.get("fallback")
                or (
                    model_served
                    and model_req
                    and model_served.split("/")[-1] != model_req.split("/")[-1]
                )
            )
            dur_ms = (
                int((end_time - start_time).total_seconds() * 1000)
                if start_time and end_time
                else None
            )

            ttft_ms = None
            completion_start = (kwargs or {}).get("completion_start_time")
            if start_time and completion_start is not None:
                try:
                    ttft_ms = int((completion_start - start_time).total_seconds() * 1000)
                except TypeError:
                    raw_ttft = getattr(response_obj, "_time_to_first_token", None)
                    if raw_ttft is not None:
                        ttft_ms = int(raw_ttft * 1000)

            event = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "alias_req": alias_req,
                "model_req": model_req,
                "model_served": model_served,
                "run_tag": run_tag,
                "fallback": fallback,
                "status": status,
                "ttft_ms": ttft_ms,
                "dur_ms": dur_ms,
            }
            _rotate_if_needed(self._log_file)
            with self._log_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        except Exception:
            return


proxy_handler_instance = ProxyTelemetryLogger()


def _run_selftest() -> None:
    """Executa verificacao local sem rede para contrato de privacidade do run_tag."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    test_log = LOG_DIR / "proxy_telemetry_selftest.jsonl"
    telemetry = ProxyTelemetryLogger(log_file=test_log)

    class _MockResponse:
        model = "anthropic/z-ai/glm-5.3[1m]"

    t0 = datetime(2026, 1, 1, 12, 0, 0)
    telemetry._write(
        {
            "model": "closed-research",
            "litellm_params": {
                "model": "anthropic/claude-fable-5.2",
                "extra_headers": {"X-SciResearch-Run-Tag": "selftest-tag_01"},
            },
        },
        _MockResponse(),
        t0,
        t0 + timedelta(seconds=1.5),
        status="ok",
    )
    telemetry._write(
        {
            "model": "closed-research",
            "litellm_params": {
                "model": "anthropic/claude-fable-5.2",
                "extra_headers": {"x-sciresearch-run-tag": "INVALID TAG WITH SPACES"},
            },
        },
        _MockResponse(),
        t0,
        t0 + timedelta(seconds=0.5),
        status="ok",
    )

    records = [json.loads(line) for line in test_log.read_text(encoding="utf-8").splitlines()[-2:]]
    assert records[0]["alias_req"] == "closed-research"
    assert records[0]["run_tag"] == "selftest-tag_01"
    assert records[0]["fallback"] is True
    assert records[1]["run_tag"] is None
    test_log.unlink(missing_ok=True)
    logger.info("Selftest concluido: 2 eventos validados (PII/tag invalida descartada).")


if __name__ == "__main__":
    _run_selftest()
