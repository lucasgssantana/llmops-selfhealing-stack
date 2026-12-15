<h1><img src="./docs/assets/watchdog.png" width="100%" alt="llmops-selfhealing-stack — Just a flesh wound."></h1>

<p align="center">
  <a href="./README.md">English</a> · <strong>PT-BR</strong> &nbsp; | &nbsp;
  <a href="#arquitetura">Arquitetura</a> · <a href="#quickstart">Quickstart</a>
</p>

O **llmops-selfhealing-stack** roteia requisições entre modelos, separa a zona fechada da LGPD da zona aberta e registra métricas sem armazenar prompts ou dados pessoais.

## Recuperação do proxy

A cada dez minutos, o watchdog do n8n verifica o proxy LiteLLM. Se detectar degradação, solicita a recuperação pela ponte autenticada.

![VERIFICAR → DETECTAR → RECUPERAR](./docs/assets/pt.svg)

## Arquitetura

A stack separa a orquestração agendada (container n8n em sandbox) da execução privilegiada no host via ponte HTTP autenticada (`host-bridge`), combinada a um proxy LiteLLM com balanceamento multi-chave, fallback determinístico e callback de telemetria fail-open.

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

### Estrutura de Diretórios

```text
llmops-selfhealing-stack/
├── proxy/
│   ├── config.hardened.template.yaml       # Roteamento Zona Fechada (LGPD) vs. Zona Aberta + fallbacks
│   ├── proxy_telemetry_logger.py           # Callback LiteLLM fail-open com rotação 10 MB e zero PII
│   └── healthcheck_proxy.py                # Verificação de liveliness, latência e aliases ativos
├── workflows/
│   ├── 01_post_hpc_pipeline.json           # Webhook pós-HPC para formatação e checagem de paridade
│   ├── 04_proxy_watchdog.json              # Monitoramento a cada 10 min e auto-recuperação de proxies
│   ├── 05_nightly_ci_adversarial_evals.json # CI diário 0-token (03:30) e evals adversariais semanais
│   └── 06_retraction_watch.json            # Auditoria semanal de retratações via OpenAlex e CrossRef
├── .env.example                            # Contrato de variáveis de ambiente sem credenciais
├── .gitignore                              # Bloqueio de segredos, volumes, bancos e logs locais
├── README.md                               # Documentação principal (Inglês)
└── README.pt-BR.md                         # Documentação em Português
```

## Componentes Principais

| Camada / Arquivo | Gatilho / Papel | Função Operacional |
| :--- | :--- | :--- |
| `proxy/config.hardened.template.yaml` | Gateway `:4000` | Isola aliases de Zona Fechada (LGPD) da Zona Aberta (`:4100`) com `least-busy` e fallback |
| `proxy/proxy_telemetry_logger.py` | Callback LiteLLM | Grava proveniência de modelo, fallback, TTFT e duração em JSONL sem prompts ou PII |
| `proxy/healthcheck_proxy.py` | CLI sob demanda | Valida `/health/liveliness` e inventário de aliases ativos sem imprimir chaves |
| `workflows/01_post_hpc_pipeline.json` | Webhook `POST /sciresearch-hpc-done` | Dispara pós-processamento e checagem de paridade após rodadas HPC |
| `workflows/04_proxy_watchdog.json` | Intervalo de 10 minutos | Monitora `/v1/health-stack` e aciona `/v1/recover-proxy` em caso de queda |
| `workflows/05_nightly_ci_adversarial_evals.json` | Cron `30 3 * * 1-6`, `0 4 * * 0` e Webhook | Executa CI diário sem consumo de tokens e bateria adversarial aos domingos |
| `workflows/06_retraction_watch.json` | Cron `0 9 * * 1` e Webhook | Audita referências citadas contra bases de retratação (OpenAlex e CrossRef) |

## Quickstart

```bash
cp .env.example .env
python proxy/proxy_telemetry_logger.py
python proxy/healthcheck_proxy.py --base-url http://127.0.0.1:4000
```

Após preencher o `.env` local (nunca versionado), inicie o LiteLLM apontando para `proxy/config.hardened.template.yaml`, importe os arquivos de `workflows/` no n8n (`http://localhost:5678`) e exponha `SCIRESEARCH_BRIDGE_TOKEN` ao container para autenticação dos cabeçalhos `X-SciResearch-Token`.

## Governança e Segurança

- **Zero segredos versionados:** todos os workflows consomem `={{ $env.SCIRESEARCH_BRIDGE_TOKEN }}` em tempo de execução; nenhum token literal, chave de API ou `instanceId` reside em JSON ou YAML.
- **Telemetria LGPD-safe:** `proxy_telemetry_logger.py` valida `run_tag` contra regex estrita (`^[A-Za-z0-9_.:-]{1,64}$`), descarta qualquer identificador fora do padrão e nunca registra corpo de mensagens.
- **Separação de privilégios:** o container do n8n comunica-se apenas com endpoints explícitos na ponte autenticada (`:8787`), sem acesso direto ao sistema de arquivos do host.
