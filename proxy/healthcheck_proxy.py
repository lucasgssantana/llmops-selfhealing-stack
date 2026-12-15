"""Healthcheck deterministico do LiteLLM Proxy local.

Verifica liveliness, latencia e disponibilidade dos aliases de Zona Fechada
(LGPD) versus Zona Aberta sem expor credenciais na saida do terminal.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time

import httpx

logger = logging.getLogger(__name__)

CLOSED_ALIASES: tuple[str, ...] = (
    "closed-research",
    "closed-redteam-alt",
    "closed-extract-json",
    "agent-tools",
    "agent-native",
    "agent-sonnet",
    "agent-tools-backup",
    "agent-fast",
)
OPEN_ALIASES: tuple[str, ...] = (
    "open-web",
    "open-extract-json",
    "open-write-ptbr",
    "free-auto",
    "free-fast",
)


def check_proxy(base_url: str, master_key: str) -> int:
    """Valida endpoints /health/liveliness e /v1/models do proxy local."""
    base = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {master_key}"} if master_key else {}

    # trust_env=False garante que loopback nao passe por proxies corporativos
    with httpx.Client(timeout=5.0, trust_env=False) as client:
        try:
            t0 = time.perf_counter()
            r_live = client.get(f"{base}/health/liveliness")
            lat_ms = (time.perf_counter() - t0) * 1000.0
            logger.info("Liveliness %s -> HTTP %d (%.1f ms)", base, r_live.status_code, lat_ms)
            if r_live.status_code >= 400:
                return 1
        except httpx.HTTPError as exc:
            logger.error("Proxy offline em %s: %s", base, exc)
            return 1

        try:
            t0 = time.perf_counter()
            r_models = client.get(f"{base}/v1/models", headers=headers)
            lat_mod = (time.perf_counter() - t0) * 1000.0
            if r_models.status_code != 200:
                logger.error(
                    "Falha em /v1/models -> HTTP %d (%.1f ms). Verifique LITELLM_MASTER_KEY.",
                    r_models.status_code,
                    lat_mod,
                )
                return 1

            active_ids = {str(item.get("id")) for item in r_models.json().get("data", [])}
            closed_ok = [alias for alias in CLOSED_ALIASES if alias in active_ids]
            open_ok = [alias for alias in OPEN_ALIASES if alias in active_ids]
            logger.info("Modelos ativos: %d (%.1f ms)", len(active_ids), lat_mod)
            logger.info("Zona Fechada (%d/%d): %s", len(closed_ok), len(CLOSED_ALIASES), closed_ok)
            logger.info("Zona Aberta  (%d/%d): %s", len(open_ok), len(OPEN_ALIASES), open_ok)
        except httpx.HTTPError as exc:
            logger.warning("Erro ao consultar /v1/models: %s", exc)
            return 1

    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    parser = argparse.ArgumentParser(description="Verifica saude e aliases do LiteLLM Proxy local.")
    parser.add_argument("--base-url", default="http://127.0.0.1:4000", help="URL base do proxy")
    args = parser.parse_args()
    return check_proxy(args.base_url, os.environ.get("LITELLM_MASTER_KEY", ""))


if __name__ == "__main__":
    sys.exit(main())
