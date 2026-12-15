# llmops-selfhealing-stack

Arquitetura local de LLMOps com roteamento multi-modelo (Zona Fechada LGPD vs. Zona Aberta), telemetria sem PII, watchdog auto-recuperavel de proxies, CI noturno deterministico e evals adversariais.

![Python](https://img.shields.io/badge/Python-3.12+-111827?style=flat-square&logo=python&logoColor=F1F5F9)
![Docker](https://img.shields.io/badge/Docker-Compose-1F2937?style=flat-square&logo=docker&logoColor=F1F5F9)
![LiteLLM](https://img.shields.io/badge/Gateway-LiteLLM-374151?style=flat-square)
![Privacy](https://img.shields.io/badge/Privacy-LGPD%20Ready-1E4E79?style=flat-square)

## Arquitetura

A stack separa a orquestracao agendada (container n8n em sandbox) da execucao privilegiada no host via ponte HTTP autenticada (`host-bridge`), combinada a um proxy LiteLLM com balanceamento multi-chave, fallback deterministico e callback de telemetria fail-open.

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

### Estrutura de Diretorios

```text
llmops-selfhealing-stack/
├── proxy/
│   ├── config.hardened.template.yaml       # Roteamento Zona Fechada (LGPD) vs. Zona Aberta + fallbacks
│   ├── proxy_telemetry_logger.py           # Callback LiteLLM fail-open com rotacao 10 MB e zero PII
│   └── healthcheck_proxy.py                # Verificacao de liveliness, latencia e aliases ativos
├── workflows/
│   ├── 01_post_hpc_pipeline.json           # Webhook pos-HPC para formatacao e checagem de paridade
│   ├── 04_proxy_watchdog.json              # Monitoramento a cada 10 min e auto-recuperacao de proxies
│   ├── 05_nightly_ci_adversarial_evals.json # CI diario 0-token (03:30) e evals adversariais semanais
│   └── 06_retraction_watch.json            # Auditoria semanal de retratacoes via OpenAlex e CrossRef
├── .env.example                            # Contrato de variaveis de ambiente sem credenciais
├── .gitignore                              # Bloqueio de segredos, volumes, bancos e logs locais
└── README.md
```

## Componentes Principais

| Camada / Arquivo | Gatilho / Papel | Funcao Operacional |
| :--- | :--- | :--- |
| `proxy/config.hardened.template.yaml` | Gateway `:4000` | Isola aliases de Zona Fechada (LGPD) da Zona Aberta (`:4100`) com `least-busy` e fallback |
| `proxy/proxy_telemetry_logger.py` | Callback LiteLLM | Grava proveniencia de modelo, fallback, TTFT e duracao em JSONL sem prompts ou PII |
| `proxy/healthcheck_proxy.py` | CLI sob demanda | Valida `/health/liveliness` e inventario de aliases ativos sem imprimir chaves |
| `workflows/01_post_hpc_pipeline.json` | Webhook `POST /sciresearch-hpc-done` | Dispara pos-processamento e checagem de paridade apos rodadas HPC |
| `workflows/04_proxy_watchdog.json` | Intervalo de 10 minutos | Monitora `/v1/health-stack` e aciona `/v1/recover-proxy` em caso de queda |
| `workflows/05_nightly_ci_adversarial_evals.json` | Cron `30 3 * * 1-6`, `0 4 * * 0` e Webhook | Executa CI diario sem consumo de tokens e bateria adversarial aos domingos |
| `workflows/06_retraction_watch.json` | Cron `0 9 * * 1` e Webhook | Audita referencias citadas contra bases de retratacao (OpenAlex e CrossRef) |

## Quickstart

```bash
cp .env.example .env
python proxy/proxy_telemetry_logger.py
python proxy/healthcheck_proxy.py --base-url http://127.0.0.1:4000
```

Após preencher o `.env` local (nunca versionado), inicie o LiteLLM apontando para `proxy/config.hardened.template.yaml`, importe os arquivos de `workflows/` no n8n (`http://localhost:5678`) e exponha `SCIRESEARCH_BRIDGE_TOKEN` ao container para autenticacao dos cabecalhos `X-SciResearch-Token`.

## Governanca e Seguranca

- **Zero segredos versionados:** todos os workflows consomem `={{ $env.SCIRESEARCH_BRIDGE_TOKEN }}` em tempo de execucao; nenhum token literal, chave de API ou `instanceId` reside em JSON ou YAML.
- **Telemetria LGPD-safe:** `proxy_telemetry_logger.py` valida `run_tag` contra regex estrita (`^[A-Za-z0-9_.:-]{1,64}$`), descarta qualquer identificador fora do padrao e nunca registra corpo de mensagens.
- **Separacao de privilegios:** o container do n8n comunica-se apenas com endpoints explicitos na ponte autenticada (`:8787`), sem acesso direto ao sistema de arquivos do host.
