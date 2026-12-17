<h1><img src="./docs/assets/watchdog.png" width="100%" alt="llmops-selfhealing-stack — Just a flesh wound."></h1>

<p align="center">
  <strong>English</strong> · <a href="./README.pt-BR.md">PT-BR</a> &nbsp; | &nbsp;
  <a href="#architecture">Architecture</a> · <a href="#quickstart">Quickstart</a>
</p>

**llmops-selfhealing-stack** routes requests across models, separates the LGPD Closed Zone from the Open Zone (local router and NVIDIA NIM), monitors proxy health every 60 seconds via `systemd`, enforces deterministic JS Quality Gates in n8n 3.5+, and records performance metrics without logging prompts or personal data.

## Proxy recovery

A local `systemd` user timer inspects LiteLLM liveliness and telemetry every 60 seconds, while the n8n watchdog checks stack health every ten minutes and triggers recovery through the authenticated host bridge when degradation occurs.

![CHECK → DETECT → RECOVER](./docs/assets/en.svg)

## Architecture

The stack decouples scheduled orchestration (sandboxed n8n 3.5+ Docker Compose with local-only Dozzle log observability) from privileged host execution through an authenticated HTTP bridge (`host-bridge`), paired with a hardened LiteLLM proxy providing multi-key load balancing, strict Closed/Open Zone isolation (including direct NVIDIA NIM Open-Zone pools), fail-open telemetry, and deterministic JavaScript Diff-Guard gates.

```mermaid
flowchart LR
    N8N["n8n 3.5+ Orchestrator (Docker Compose)"]
    DOZZLE["Dozzle Log Viewer (127.0.0.1:8888)"]
    BRIDGE["Authenticated Host Bridge (:8787)"]
    PROXY["LiteLLM Multi-Model Proxy (:4000)"]
    WATCHER["systemd Health Watcher (60s)"]
    TELEM["Telemetry Logger (JSONL, Zero PII)"]
    ROUTER["Open-Zone Router (:4100)"]
    NIM["NVIDIA NIM Open Zone (Direct)"]
    QG["Quality Gate + Diff-Guard (JS / FNV-1a)"]
    SEARX["Private SearXNG (Docker Internal)"]

    N8N -- "X-SciResearch-Token" --> BRIDGE
    N8N -- "POST /webhook/quality-gate" --> QG
    DOZZLE -. "Read-only Docker Socket" .-> N8N
    BRIDGE -- "Health & Auto-Recover" --> PROXY
    WATCHER -- "60s Liveliness + Tail Scan" --> PROXY
    PROXY -- "Provenance & TTFT" --> TELEM
    PROXY -- "Open Zone A" --> ROUTER
    PROXY -- "Open Zone B (No Closed Fallback)" --> NIM
    N8N -- "Internal Search" --> SEARX
```

### Directory Structure

```text
llmops-selfhealing-stack/
├── docker/
│   └── compose.observability.template.yml   # n8n 3.5+ Sandbox + SearXNG + local-only Dozzle (:8888)
├── proxy/
│   ├── config.hardened.template.yaml        # Closed-Zone (LGPD) vs. Open-Zone (Router + NVIDIA NIM)
│   ├── proxy_telemetry_logger.py            # Fail-open LiteLLM callback with 10 MB rotation & zero PII
│   └── healthcheck_proxy.py                 # Liveliness, latency, and active-alias verification CLI
├── systemd/
│   ├── proxy_health_watcher.py              # 60s liveliness + telemetry timeout/fail burst scanner
│   ├── proxy-health-watcher.service         # Portable systemd --user oneshot unit
│   └── proxy-health-watcher.timer           # 60-second persistent systemd timer
├── workflows/
│   ├── 01_post_hpc_pipeline.json            # Post-HPC webhook for formatting and parity checks
│   ├── 04_proxy_watchdog.json               # 10-minute health check and proxy auto-recovery
│   ├── 05_nightly_ci_adversarial_evals.json # Daily 0-token CI (03:30) and weekly adversarial evals
│   ├── 06_retraction_watch.json             # Weekly citation retraction audit via OpenAlex & CrossRef
│   └── 07_quality_gate_diff_guard.json      # Pure-JS Diff-Guard (numeric drift + FNV-1a + escalation)
├── .env.example                             # Environment variable contract (no credentials)
├── .gitignore                               # Blocks secrets, volumes, databases, and local logs
├── README.md                                # English documentation
└── README.pt-BR.md                          # Portuguese documentation
```

## Core Components

| Layer / File | Trigger / Role | Operational Function |
| :--- | :--- | :--- |
| `proxy/config.hardened.template.yaml` | Gateway `:4000` | Isolates Closed-Zone (LGPD) aliases from Open-Zone (`:4100` + direct NVIDIA NIM pools) with `least-busy` routing |
| `proxy/proxy_telemetry_logger.py` | LiteLLM Callback | Logs model provenance, fallback flag, TTFT, and duration to JSONL with zero prompts or PII |
| `proxy/healthcheck_proxy.py` | On-demand CLI | Verifies `/health/liveliness` and active alias inventory without printing credentials |
| `docker/compose.observability.template.yml` | Docker Compose | Runs n8n `3.5.6`, internal SearXNG, and local-only Dozzle (`127.0.0.1:8888`, read-only socket, zero analytics) |
| `systemd/proxy_health_watcher.py` | 60s `systemd` timer | Monitors `/health/liveliness` and telemetry tail (`status` case-insensitive + `dur_ms` fallback) for timeout spikes |
| `workflows/01_post_hpc_pipeline.json` | Webhook `POST /sciresearch-hpc-done` | Triggers post-processing and parity verification after HPC runs |
| `workflows/04_proxy_watchdog.json` | 10-minute interval | Polls `/v1/health-stack` and invokes `/v1/recover-proxy` on degradation |
| `workflows/05_nightly_ci_adversarial_evals.json` | Cron `30 3 * * 1-6`, `0 4 * * 0` & Webhook | Runs daily zero-token integrity checks and Sunday adversarial eval suites |
| `workflows/06_retraction_watch.json` | Cron `0 9 * * 1` & Webhook | Audits cited references against retraction registries (OpenAlex and CrossRef) |
| `workflows/07_quality_gate_diff_guard.json` | Webhook `POST /webhook/quality-gate` & Sub-workflow | Pure-JS n8n 3.5+ gate verifying `empty_output`, `numeric_drift`, FNV-1a protected section hashes, and deterministic escalation (`agent-fast` -> `agent-tools` -> `closed-redteam-alt`) |

## Quickstart

```bash
cp .env.example .env
python3 proxy/proxy_telemetry_logger.py
python3 proxy/healthcheck_proxy.py --base-url http://127.0.0.1:4000

# Optional: start n8n 3.5+ and local-only Dozzle (:8888)
docker compose -f docker/compose.observability.template.yml --env-file .env up -d

# Optional: enable 60-second systemd user watcher
mkdir -p ~/.config/systemd/user
cp systemd/proxy-health-watcher.service systemd/proxy-health-watcher.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now proxy-health-watcher.timer
```

After populating your local `.env` (never committed), launch LiteLLM with `proxy/config.hardened.template.yaml`, import the workflows from `workflows/` into n8n (`http://127.0.0.1:5678`), and inspect container logs locally via Dozzle (`http://127.0.0.1:8888`).

## Governance and Security

- **Zero versioned secrets:** all workflows resolve `$env.*` variables at runtime; no literal tokens, API keys, personal paths, or `instanceId` fields are stored in JSON, YAML, or systemd units.
- **Strict Zone isolation:** NVIDIA NIM Open-Zone routes (`nim-heavy`, `nim-fast`, `nim-pii-guard`) are excluded from all Closed-Zone fallback chains to prevent sensitive research payloads from reaching third-party trial-logging endpoints.
- **LGPD-safe telemetry:** `proxy_telemetry_logger.py` enforces a strict regex (`^[A-Za-z0-9_.:-]{1,64}$`) on `run_tag`, discards non-conforming identifiers, and never logs message payloads.
- **Privilege separation:** Dozzle mounts `/var/run/docker.sock` read-only on `127.0.0.1:8888` with analytics disabled, and the n8n container interacts only with explicit endpoints on the authenticated host bridge (`:8787`).
