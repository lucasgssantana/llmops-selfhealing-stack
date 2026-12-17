<h1><img src="./docs/assets/watchdog.png" width="100%" alt="llmops-selfhealing-stack — Just a flesh wound."></h1>

<p align="center">
  <a href="./README.md">English</a> · <strong>PT-BR</strong> &nbsp; | &nbsp;
  <a href="#arquitetura">Arquitetura</a> · <a href="#quickstart">Quickstart</a>
</p>

O **llmops-selfhealing-stack** roteia requisições entre modelos, separa a zona fechada da LGPD da zona aberta (roteador local e NVIDIA NIM), monitora a saúde do proxy a cada 60 segundos via `systemd`, aplica Quality Gates determinísticos em JavaScript no n8n 3.5+ e registra métricas sem armazenar prompts ou dados pessoais.

## Recuperação do proxy

Um timer local do `systemd` verifica a saúde e a telemetria do LiteLLM a cada 60 segundos, enquanto o watchdog do n8n audita a stack a cada dez minutos e aciona a recuperação pela ponte autenticada em caso de degradação.

![VERIFICAR → DETECTAR → RECUPERAR](./docs/assets/pt.svg)

## Arquitetura

A stack separa a orquestração agendada (Docker Compose com n8n 3.5+ e observabilidade local via Dozzle) da execução privilegiada no host via ponte HTTP autenticada (`host-bridge`), combinada a um proxy LiteLLM com balanceamento multi-chave, isolamento estrito entre Zona Fechada e Zona Aberta (incluindo pools diretos NVIDIA NIM), telemetria fail-open e Quality Gate + Diff-Guard em JavaScript.

```mermaid
flowchart LR
    N8N["n8n 3.5+ Orchestrator (Docker Compose)"]
    DOZZLE["Dozzle Log Viewer (127.0.0.1:8888)"]
    BRIDGE["Authenticated Host Bridge (:8787)"]
    PROXY["LiteLLM Multi-Model Proxy (:4000)"]
    WATCHER["systemd Health Watcher (60s)"]
    TELEM["Telemetry Logger (JSONL, Zero PII)"]
    ROUTER["Open-Zone Router (:4100)"]
    NIM["NVIDIA NIM Open Zone (Direto)"]
    QG["Quality Gate + Diff-Guard (JS / FNV-1a)"]
    SEARX["Private SearXNG (Interno Docker)"]

    N8N -- "X-SciResearch-Token" --> BRIDGE
    N8N -- "POST /webhook/quality-gate" --> QG
    DOZZLE -. "Socket Docker Read-Only" .-> N8N
    BRIDGE -- "Health & Auto-Recover" --> PROXY
    WATCHER -- "Liveliness 60s + Tail Scan" --> PROXY
    PROXY -- "Proveniência & TTFT" --> TELEM
    PROXY -- "Zona Aberta A" --> ROUTER
    PROXY -- "Zona Aberta B (Sem Fallback Fechado)" --> NIM
    N8N -- "Busca Interna" --> SEARX
```

### Estrutura de Diretórios

```text
llmops-selfhealing-stack/
├── docker/
│   └── compose.observability.template.yml   # n8n 3.5+ Sandbox + SearXNG + Dozzle local-only (:8888)
├── proxy/
│   ├── config.hardened.template.yaml        # Roteamento Zona Fechada (LGPD) vs. Zona Aberta (Router + NVIDIA NIM)
│   ├── proxy_telemetry_logger.py            # Callback LiteLLM fail-open com rotação 10 MB e zero PII
│   └── healthcheck_proxy.py                 # Verificação de liveliness, latência e aliases ativos
├── systemd/
│   ├── proxy_health_watcher.py              # Scanner de liveliness 60s + picos de timeout/falhas na telemetria
│   ├── proxy-health-watcher.service         # Unit systemd --user portátil (sem caminhos pessoais)
│   └── proxy-health-watcher.timer           # Timer persistente de 60 segundos
├── workflows/
│   ├── 01_post_hpc_pipeline.json            # Webhook pós-HPC para formatação e checagem de paridade
│   ├── 04_proxy_watchdog.json               # Monitoramento a cada 10 min e auto-recuperação de proxies
│   ├── 05_nightly_ci_adversarial_evals.json # CI diário 0-token (03:30) e evals adversariais semanais
│   ├── 06_retraction_watch.json             # Auditoria semanal de retratações via OpenAlex e CrossRef
│   └── 07_quality_gate_diff_guard.json      # Diff-Guard em JS puro (numeric drift + FNV-1a + escalonamento)
├── .env.example                             # Contrato de variáveis de ambiente sem credenciais
├── .gitignore                               # Bloqueio de segredos, volumes, bancos e logs locais
├── README.md                                # Documentação principal (Inglês)
└── README.pt-BR.md                          # Documentação em Português
```

## Componentes Principais

| Camada / Arquivo | Gatilho / Papel | Função Operacional |
| :--- | :--- | :--- |
| `proxy/config.hardened.template.yaml` | Gateway `:4000` | Isola aliases de Zona Fechada (LGPD) da Zona Aberta (`:4100` + pools diretos NVIDIA NIM) com `least-busy` |
| `proxy/proxy_telemetry_logger.py` | Callback LiteLLM | Grava proveniência de modelo, fallback, TTFT e duração em JSONL sem prompts ou PII |
| `proxy/healthcheck_proxy.py` | CLI sob demanda | Valida `/health/liveliness` e inventário de aliases ativos sem imprimir chaves |
| `docker/compose.observability.template.yml` | Docker Compose | Sobe n8n `3.5.6`, SearXNG interno e Dozzle local-only (`127.0.0.1:8888`, socket read-only, sem analytics) |
| `systemd/proxy_health_watcher.py` | Timer `systemd` (60s) | Monitora `/health/liveliness` e cauda da telemetria (`status` case-insensitive + fallback `dur_ms`) |
| `workflows/01_post_hpc_pipeline.json` | Webhook `POST /sciresearch-hpc-done` | Dispara pós-processamento e checagem de paridade após rodadas HPC |
| `workflows/04_proxy_watchdog.json` | Intervalo de 10 minutos | Monitora `/v1/health-stack` e aciona `/v1/recover-proxy` em caso de queda |
| `workflows/05_nightly_ci_adversarial_evals.json` | Cron `30 3 * * 1-6`, `0 4 * * 0` e Webhook | Executa CI diário sem consumo de tokens e bateria adversarial aos domingos |
| `workflows/06_retraction_watch.json` | Cron `0 9 * * 1` e Webhook | Audita referências citadas contra bases de retratação (OpenAlex e CrossRef) |
| `workflows/07_quality_gate_diff_guard.json` | Webhook `POST /webhook/quality-gate` e Sub-workflow | Gate em JS puro para n8n 3.5+ validando `empty_output`, `numeric_drift`, hash FNV-1a de seções protegidas e cadeia determinística (`agent-fast` -> `agent-tools` -> `closed-redteam-alt`) |

## Quickstart

```bash
cp .env.example .env
python3 proxy/proxy_telemetry_logger.py
python3 proxy/healthcheck_proxy.py --base-url http://127.0.0.1:4000

# Opcional: subir n8n 3.5+ e Dozzle local-only (:8888)
docker compose -f docker/compose.observability.template.yml --env-file .env up -d

# Opcional: ativar o watcher local de 60s via systemd --user
mkdir -p ~/.config/systemd/user
cp systemd/proxy-health-watcher.service systemd/proxy-health-watcher.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now proxy-health-watcher.timer
```

Após preencher o `.env` local (nunca versionado), inicie o LiteLLM com `proxy/config.hardened.template.yaml`, importe os fluxos de `workflows/` no n8n (`http://127.0.0.1:5678`) e acompanhe os logs dos containers localmente pelo Dozzle (`http://127.0.0.1:8888`).

## Governança e Segurança

- **Zero segredos versionados:** todos os workflows consomem variáveis `$env.*` em tempo de execução; nenhum token literal, chave de API, caminho pessoal ou `instanceId` reside em JSON, YAML ou units do `systemd`.
- **Isolamento estrito de zonas:** as rotas NVIDIA NIM da Zona Aberta (`nim-heavy`, `nim-fast`, `nim-pii-guard`) são excluídas de todas as cadeias de fallback da Zona Fechada, impedindo que dados sensíveis alcancem endpoints com logging de API Trial.
- **Telemetria LGPD-safe:** `proxy_telemetry_logger.py` valida `run_tag` contra regex estrita (`^[A-Za-z0-9_.:-]{1,64}$`), descarta identificadores fora do padrão e nunca registra corpo de mensagens.
- **Separação de privilégios:** o Dozzle monta `/var/run/docker.sock` em modo somente leitura em `127.0.0.1:8888` sem analytics, e o container do n8n comunica-se apenas com endpoints explícitos na ponte autenticada (`:8787`).
