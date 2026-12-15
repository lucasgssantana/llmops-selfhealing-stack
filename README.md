<h1><img src="./docs/assets/watchdog.png" width="100%" alt="llmops-selfhealing-stack — Just a flesh wound."></h1>

<p align="center">
  <strong>English</strong> · <a href="./README.pt-BR.md">PT-BR</a> &nbsp; | &nbsp;
  <a href="#architecture">Architecture</a> · <a href="#quickstart">Quickstart</a>
</p>

**llmops-selfhealing-stack** routes requests across models, separates the LGPD Closed Zone from the Open Zone and records performance metrics without logging prompts or personal data.

## Proxy recovery

Every ten minutes, the n8n watchdog checks the LiteLLM proxy. If the proxy is unhealthy, the watchdog requests recovery through the authenticated host bridge.

![CHECK → DETECT → RECOVER](./docs/assets/en.svg)

## Architecture

The stack decouples scheduled orchestration (sandboxed n8n Docker container) from privileged host execution through an authenticated HTTP bridge (`host-bridge`), paired with a hardened LiteLLM proxy providing multi-key load balancing, deterministic fallbacks, and fail-open telemetry.

```mermaid
flowchart LR
    N8N["n8n Orchestrator (Docker Sandbox)"]
    BRIDGE["Authenticated Host Bridge (:8787)"]
    PROXY["LiteLLM Multi-Model Proxy (:4000)"]
    TELEM["Telemetry Logger (JSONL, Zero PII)"]
    ROUTER["Open-Zone Router (:4100)"]
    SEARX["Private SearXNG (:8085)"]
    CI["Nightly CI & Adversarial Evals"]
    EXT["OpenAlex / CrossRef APIs"]

    N8N -- "X-SciResearch-Token" --> BRIDGE
    BRIDGE -- "Health & Auto-Recover" --> PROXY
    PROXY -- "Provenance & TTFT" --> TELEM
    PROXY -- "Open Zone" --> ROUTER
    BRIDGE -- "Health & PII-Filtered Search" --> SEARX
    BRIDGE -- "0-Token Checks & Promptfoo" --> CI
    BRIDGE -- "Retraction Audit" --> EXT
```

### Directory Structure

```text
llmops-selfhealing-stack/
├── proxy/
│   ├── config.hardened.template.yaml       # Closed-Zone (LGPD) vs. Open-Zone routing & fallbacks
│   ├── proxy_telemetry_logger.py           # Fail-open LiteLLM callback with 10 MB rotation & zero PII
│   └── healthcheck_proxy.py                # Liveliness, latency, and active-alias verification CLI
├── workflows/
│   ├── 01_post_hpc_pipeline.json           # Post-HPC webhook for formatting and parity checks
│   ├── 04_proxy_watchdog.json              # 10-minute health check and proxy auto-recovery
│   ├── 05_nightly_ci_adversarial_evals.json # Daily 0-token CI (03:30) and weekly adversarial evals
│   └── 06_retraction_watch.json            # Weekly citation retraction audit via OpenAlex & CrossRef
├── .env.example                            # Environment variable contract (no credentials)
├── .gitignore                              # Blocks secrets, volumes, databases, and local logs
├── README.md                               # English documentation
└── README.pt-BR.md                         # Portuguese documentation
```

## Core Components

| Layer / File | Trigger / Role | Operational Function |
| :--- | :--- | :--- |
| `proxy/config.hardened.template.yaml` | Gateway `:4000` | Isolates Closed-Zone (LGPD) aliases from Open-Zone (`:4100`) with `least-busy` routing and fallbacks |
| `proxy/proxy_telemetry_logger.py` | LiteLLM Callback | Logs model provenance, fallback flag, TTFT, and duration to JSONL with zero prompts or PII |
| `proxy/healthcheck_proxy.py` | On-demand CLI | Verifies `/health/liveliness` and active alias inventory without printing credentials |
| `workflows/01_post_hpc_pipeline.json` | Webhook `POST /sciresearch-hpc-done` | Triggers post-processing and parity verification after HPC runs |
| `workflows/04_proxy_watchdog.json` | 10-minute interval | Polls `/v1/health-stack` and invokes `/v1/recover-proxy` on degradation |
| `workflows/05_nightly_ci_adversarial_evals.json` | Cron `30 3 * * 1-6`, `0 4 * * 0` & Webhook | Runs daily zero-token integrity checks and Sunday adversarial eval suites |
| `workflows/06_retraction_watch.json` | Cron `0 9 * * 1` & Webhook | Audits cited references against retraction registries (OpenAlex and CrossRef) |

## Quickstart

```bash
cp .env.example .env
python proxy/proxy_telemetry_logger.py
python proxy/healthcheck_proxy.py --base-url http://127.0.0.1:4000
```

After populating your local `.env` (never committed), launch LiteLLM with `proxy/config.hardened.template.yaml`, import the workflows from `workflows/` into n8n (`http://localhost:5678`), and expose `SCIRESEARCH_BRIDGE_TOKEN` to the container to authenticate `X-SciResearch-Token` headers.

## Governance and Security

- **Zero versioned secrets:** all workflows resolve `={{ $env.SCIRESEARCH_BRIDGE_TOKEN }}` at runtime; no literal tokens, API keys, or `instanceId` fields are stored in JSON or YAML.
- **LGPD-safe telemetry:** `proxy_telemetry_logger.py` enforces a strict regex (`^[A-Za-z0-9_.:-]{1,64}$`) on `run_tag`, discards non-conforming identifiers, and never logs message payloads.
- **Privilege separation:** the n8n container interacts only with explicit endpoints on the authenticated host bridge (`:8787`), with no direct host filesystem exposure.
