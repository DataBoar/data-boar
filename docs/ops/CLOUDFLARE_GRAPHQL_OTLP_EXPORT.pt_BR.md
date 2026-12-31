# Cloudflare GraphQL Analytics → OTLP / Grafana (#1599)

**English:** [CLOUDFLARE_GRAPHQL_OTLP_EXPORT.md](CLOUDFLARE_GRAPHQL_OTLP_EXPORT.md)

**Objetivo:** Agendar um exporter **server-side** que consulta a **GraphQL Analytics** da Cloudflare (`httpRequestsAdaptiveGroups`) e emite **métricas agregadas normalizadas** para um collector OTLP / Grafana do operador.

**Fora de escopo:** mudanças de DNS/Workers/Tunnel, Google Analytics, tokens Cloudflare no browser, ou afirmar que esses agregados são **traces distribuídos**.

**Sinais ortogonais:**

| Sinal | `service.name` / origem | Superfície |
| ----- | ----------------------- | ---------- |
| Agregados de **edge** Cloudflare (este doc) | `cloudflare-edge` | GraphQL → métricas OTLP |
| RUM **Faro** do DataBoar Site | browser / Faro | RUM frontend (dashboard separado) |
| OTel do produto Data Boar | `data-boar` (app) | `DATA_BOAR_OTEL_ENABLED` |

JSON do dashboard (somente edge): [`dashboards/cloudflare-edge-metrics.json`](dashboards/cloudflare-edge-metrics.json). **Não** misturar com painéis Faro RUM.

## Segurança e privacidade

- **Token de produção:** API token com escopo de **zona** e permissão **Analytics Read**. Defina `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ZONE_ID` via env / injeção de segredo — **nunca** commitar ou imprimir.
- **Não** dependa de token **all-zones** em export agendado de produção. `CLOUDFLARE_ALLOW_ALL_ZONES_FOR_LOCAL_TEST` só documenta a recusa (export sem zona **não** está implementado); use `--fixture` para local/CI.
- O exporter **não** pede IP, URL/path/query crua, referrer, User-Agent ou cookies como dimensões GraphQL.
- Labels limitados: allowlist de hostname / máximo de hosts, `http.status_class`, `cloudflare.cache_status` allowlisted.
- Credenciais Grafana / OTLP ficam no **host do collector** — nunca em HTML/JS do browser.

## Ambiente

| Variável | Papel |
| -------- | ----- |
| `CLOUDFLARE_API_TOKEN` | Analytics Read com escopo de zona (somente live) |
| `CLOUDFLARE_ZONE_ID` | Zone tag do filtro GraphQL |
| `CLOUDFLARE_GRAPHQL_URL` | Padrão `https://api.cloudflare.com/client/v4/graphql` |
| `CLOUDFLARE_HOSTNAME_ALLOWLIST` | Lista opcional (ex.: `databoar.com.br`) |
| `CLOUDFLARE_EXPORT_LOOKBACK_MINUTES` | Padrão `60` sem watermark |
| `CLOUDFLARE_EXPORT_OVERLAP_MINUTES` | Padrão `0` (evita contagem em dobro). Diferente de zero relê buckets anteriores: só para preencher lacunas. |
| `CLOUDFLARE_EXPORT_LAG_MINUTES` | Padrão `5` (atraso de frescor da Analytics) |
| `CLOUDFLARE_EXPORT_LIMIT` | `limit` GraphQL (padrão `1000`, teto `5000`) |
| `CLOUDFLARE_EXPORT_WATERMARK_PATH` | Padrão `~/.cache/data-boar/cloudflare_edge_watermark.txt` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` / `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | Collector (padrão loopback `:4317`) |

Extra opcional de OTel do produto: `uv sync --extra otel` (os mesmos pacotes da emissão pela aplicação).

## Contrato da query

- **Dataset:** `httpRequestsAdaptiveGroups` (nó atual da GraphQL Analytics da Cloudflare; substitui os nós de grupo por colo, descontinuados).
- **Filtro:** janela meio-aberta `datetime_geq` / `datetime_lt` + `requestSource: "eyeball"` (tráfego de usuário final; exclui muitas ações internas da Cloudflare).
- **Dimensões:** `datetimeHour`, `clientRequestHTTPHost`, `cacheStatus`, `edgeResponseStatus`, este último convertido localmente em **classe** de status.
- **Medidas:** `count`, `sum.visits`, `sum.edgeResponseBytes`.
- **Ressalva sobre visits:** a Cloudflare define visita como uma visualização de página cujo host do referer é diferente do hostname (ou acesso direto). Uma visita pode abranger várias visualizações; **não** são visitantes únicos.

O texto da query é versionado no código como `QUERY_VERSION` / `httpRequestsAdaptiveGroups.v1`.

## Execução

```bash
# CI / offline (sem segredos):
uv run python scripts/cloudflare_graphql_otel_export.py \
  --fixture tests/fixtures/cloudflare/http_requests_adaptive_groups.json \
  --dry-run --no-watermark

# Dry-run real (token só no ambiente):
export CLOUDFLARE_API_TOKEN=...   # não cole em documentos de histórico do shell
export CLOUDFLARE_ZONE_ID=...
uv run python scripts/cloudflare_graphql_otel_export.py --dry-run \
  --hostname-allowlist databoar.com.br

# Emitir OTLP:
uv sync --extra otel
uv run python scripts/cloudflare_graphql_otel_export.py \
  --hostname-allowlist databoar.com.br
```

Windows: `.\scripts\cloudflare-graphql-otel-export.ps1` (wrapper fino).

### Agendamento

Cron / timer do systemd / Task Scheduler: chame o script a cada 5 a 15 minutos. O watermark avança o início da janela; o **overlap padrão é 0**, para os contadores OTLP não contarem em dobro. Overlap diferente de zero serve só para reconstruções deliberadas. O lag evita ler buckets incompletos da Analytics. Respeite os **limites de taxa** da Cloudflare (o exporter repete em HTTP 429 / 5xx, usando `Retry-After` quando presente).

`CLOUDFLARE_GRAPHQL_URL` é opcional e **precisa** continuar sendo `https://api.cloudflare.com/client/v4/graphql` (HTTPS e só esse host/caminho), para o bearer token não ir a outro lugar.

### Retenção / amostragem

- Prefira dimensões **por hora** (padrão do exporter) a logs por requisição.
- Mantenha a retenção do Grafana alinhada ao plano da sua nuvem ou stack; reduza a resolução dos painéis de longo prazo.
- Descarte hostnames inesperados pela allowlist, para controlar a cardinalidade.

## Desligar / rollback

1. Pare o agendador ou timer.
2. Remova `CLOUDFLARE_API_TOKEN` do ambiente (ou troque/revogue o token na Cloudflare).
3. Remova ou ignore o dashboard do Grafana; as métricas param quando o exporter para. **Nenhum** caminho de código do produto depende deste job.
4. Apague o arquivo de watermark se precisar de uma janela limpa de recarga (espere contagem em dobro por sobreposição se exportar de novo sem ajustar o lookback).

## Métricas emitidas

| Métrica | Significado |
| ------- | ----------- |
| `cloudflare.edge.http.requests` | Contagem de requisições (`count`) |
| `cloudflare.edge.http.visits` | Visitas (`sum.visits`); veja a ressalva |
| `cloudflare.edge.http.response_bytes` | Bytes de resposta do edge |

Resource: `service.name=cloudflare-edge`. Os atributos incluem `http.host`, `http.status_class`, `cloudflare.cache_status`, `telemetry.source=cloudflare-graphql`.

O mapeamento de nomes no Prometheus/Grafana pode trocar pontos por sublinhados (`cloudflare_edge_http_requests_total`), conforme o pipeline do collector. Ajuste as consultas do dashboard depois da primeira exportação bem-sucedida.

## Collector local sem credenciais de produção

Use `--fixture` + `--dry-run`, ou aponte o OTLP para um collector local com um destino Grafana/OTLP de **teste**. Os testes com fixture ficam em `tests/test_cloudflare_edge_metrics.py` e **não** exigem segredo real.

## Referências

- Cloudflare GraphQL Analytics: [developers.cloudflare.com/analytics/graphql-api](https://developers.cloudflare.com/analytics/graphql-api/)
- Migração para adaptive groups: [guia de migração](https://developers.cloudflare.com/analytics/graphql-api/migration-guides/graphql-api-analytics/)
- Critérios entre superfícies (RUM ≠ edge): [PLAN_CROSS_SURFACE_OBSERVABILITY.md](../plans/PLAN_CROSS_SURFACE_OBSERVABILITY.md)
- Stack de recepção do lab: [PLAN_LAB_OP_OBSERVABILITY_STACK.md](../plans/PLAN_LAB_OP_OBSERVABILITY_STACK.md)
- Notas do operador sobre o Grafana Cloud: [GRAFANA_CLOUD_REACTIVATION.pt_BR.md](GRAFANA_CLOUD_REACTIVATION.pt_BR.md)
