# Roteiro da demo de integração (parceiro)

**English:** [INTEGRATION_DEMO_SCRIPT.md](INTEGRATION_DEMO_SCRIPT.md)

O que mostrar, em que ordem, o que cada passo prova e o que **não** prometer. Só dados sintéticos, em uma máquina Linux, tudo em loopback. Issue: [#2541](https://github.com/DataBoar/data-boar/issues/2541).

Roteiro mais longo, com canais de chat e de chamados: [DEMO_ENTERPRISE_POC.pt_BR.md](../DEMO_ENTERPRISE_POC.pt_BR.md). Mais bancos e compartilhamentos: [deploy/demo-local](../../deploy/demo-local/README.md).

## Antes da reunião

Você precisa de Linux, Podman sem root, `uv` e um `python3` do sistema com `pip` (para o pacote `/extras`). Baixe as imagens na véspera.

```bash
uv run --no-sync --with "psycopg2-binary>=2.9.11" \
  python deploy/demo-local/integration_rehearsal.py --out ./demo-out
```

- O script roda todos os passos, confere os resultados e remove seus contêineres (`p5demo-*`) e arquivos temporários.
- `--only text,siem` roda só alguns passos. Código de saída `1` quer dizer que uma conferência falhou.
- `demo-out/` recebe `results.md`, `sample.xlsx` e `sample_report.md`. Não faça commit da planilha.

## Ordem e o que cada passo prova

| # | Passo (`--only`) | Mostrar | Prova |
| --- | --- | --- | --- |
| 1 | `text` | Entra texto, saem categorias e quantidades | Dá para conferir o texto antes de mandar a um LLM, e a resposta nunca repete o valor |
| 2 | `siem` | Duas varreduras, dois eventos no receptor | O receptor recebe um evento autenticado; o segundo traz só o que é novo, e nenhum traz dado pessoal |
| 3 | `pgvector` | Três tabelas encontradas, com o resultado da sonda | O produto acha tabelas que guardam texto ao lado dos vetores e liga cada uma aos achados desse texto |
| 4 | `s3` | Achados dentro de um bucket, mais um ZIP quebrado | Ele lê um servidor compatível com S3 e avisa quando não consegue ler um arquivo |
| 5 | `redis` | `--check-extras` sem e com o pacote, depois a varredura | A imagem publicada ganha um conector a partir de uma pasta, sem nova construção |
| 6 | `sample` | A planilha | Arquivos, banco e bucket terminam em um só relatório, com as falhas incluídas |
| 7 | `upload` | Nada: diga que ainda não existe | Veja "Não prometer" |

### Comandos para digitar ao vivo

Varredura de texto, linha de comando:

```bash
echo "Contato: pessoa1@example.com" | uv run --no-sync python main.py --scan-stdin
```

Varredura de texto, API. A configuração precisa de `api.scan_text: true`, `api.require_api_key: true` e `api.api_key_from_env: DATA_BOAR_DEMO_API_KEY`. Use a porta do seu servidor:

```bash
curl -s http://127.0.0.1:8099/scan-text -H "X-API-Key: $DATA_BOAR_DEMO_API_KEY" \
  -H "Content-Type: application/json" -d '{"text": "Contato: pessoa1@example.com"}'
```

Conector Redis a partir de uma pasta:

```bash
python3 scripts/build_extras_pack.py --extra nosql --out ./extras-pack
podman run --rm -v "$PWD/extras-pack:/extras:ro" \
  docker.io/fabioleitao/data_boar:1.8.1.post2 main.py --check-extras
```

Exemplos de configuração: SIEM, S3 e sonda de vetores em [USAGE.pt_BR.md](../USAGE.pt_BR.md); `/extras` em [DOCKER_SETUP.pt_BR.md](../DOCKER_SETUP.pt_BR.md).

## Ensaio de 2027-01-01

Uma rodada completa na estação Linux principal de desenvolvimento, com outros trabalhos na mesma máquina (a suíte de testes inteira). Total: **2 min 7 s**. Os passos `text`, `siem`, `pgvector` e `s3` rodaram no branch `epic/post3`, commit `86b263631` (`1.8.1.post3`, preparada). O `s3` rodou de novo depois do conserto da #2731. `redis` e `sample` rodaram na imagem publicada `1.8.1.post2`.

| Passo | Resultado | Observado | Tempo | Lido e não lido |
| --- | --- | --- | ---: | --- |
| `text` | OK | Linha de comando e API deram a mesma resposta: 1 `EMAIL`, 1 `LGPD_CPF`, nenhum valor. Texto limpo deu lista vazia. Sem a chave de API: 401 | 12,7 s | Texto inteiro |
| `siem` | OK | 2 eventos com o token. Primeiro: 1 achado, sem comparação. Segundo: `new_findings_count: 1`, só o arquivo novo. Nenhum CPF ou e-mail nos dois | 8,4 s | 2 de 2 arquivos, 0 falhas |
| `pgvector` | OK | 3 tabelas com texto e vetores. `atendimento.texto` tem CPF e e-mail; sonda: `derived_from_pii` verdadeiro, nota 0,41 | 8,3 s | 24 de 24 vetores; colunas de texto por amostra; 0 falhas |
| `s3` | OK | CPF e e-mail em 2 objetos. ZIP quebrado registrado como `archive_read_error` e contado em `skipped` (`extract_failed=1`). `http://` sem a opção explícita foi recusado | 11,7 s | 3 de 4 objetos lidos, 1 não lido, e o contador do produto confere |
| `redis` | OK | `nosql` ausente sem o pacote, `OK` vindo de `/extras` com ele. Achou as 6 chaves com dado pessoal (texto, hash, lista, conjunto, conjunto ordenado, stream), mais 1 falso positivo | 59,0 s | 9 chaves, abaixo do limite definido na demo; 0 falhas |
| `upload` | **Não disponível** | A ferramenta recusa, com código de saída `2` | 0,3 s | Nada a ler |
| `sample` | OK | 1 planilha com 12 achados, 6 deles só `ML_DETECTED` | 26,9 s | 3 arquivos, 3 tabelas e 4 objetos oferecidos; o ZIP quebrado não foi lido |

O tempo do `redis` inclui baixar e montar o pacote.

Relatório de amostra, em texto: [integration_demo_sample_report_2541_2027-01-01.md](evidence/integration_demo_sample_report_2541_2027-01-01.md).

**O esforço poupado não foi medido.** Estes são tempos de máquina em um conjunto muito pequeno. Ninguém cronometrou o mesmo trabalho feito à mão, então não há comparação para citar.

## Não prometer

- **Upload do prospecto.** Não foi construído ([#2289](https://github.com/DataBoar/data-boar/issues/2289), [#2290](https://github.com/DataBoar/data-boar/issues/2290)). `prospect.py up <nome> --upload` recusa.
- **Poucos falsos positivos.** Com o modelo padrão, um texto sem nenhuma palavra conhecida pode sair como `HIGH`, `ML_DETECTED`, confiança 99 ([#2706](https://github.com/DataBoar/data-boar/issues/2706)). Aponte as linhas `LGPD_CPF` e `EMAIL`, e diga isso antes que o parceiro pergunte.
- **Leitura completa.** As colunas de banco são lidas por amostra. O Redis lê 5 chaves por padrão. A partir da `1.8.1.post3` ele grava `limit_reached` quando para ali; a imagem `1.8.1.post2` usada nesta demo não grava ([#2732](https://github.com/DataBoar/data-boar/issues/2732)). A demo usa `file_scan.sample_limit: 5000`.
- **Redis sem ajuste.** A demo também declara os nomes das chaves como `non_sensitive` em `sensitivity_detection.ml_terms`. Sem isso, uma chave pode ser apontada só pelo nome, e o valor dela não é lido.
- **Só a aba de cobertura da imagem `1.8.1.post2`.** Com o ZIP quebrado, ela diz 4 de 4 objetos, completo. A `1.8.1.post3` diz 3 de 4 ([#2731](https://github.com/DataBoar/data-boar/issues/2731)). Mostre também a "Scan failures".
- **A sonda de vetores como prova.** A demo usa `stub://3`, um substituto local, não um modelo real de embeddings. Nota alta não prova dado pessoal nos vetores, e nota baixa não os libera.
- **Um SIEM específico.** O receptor é um substituto local para o formato Splunk HEC. Nenhum Splunk, Sentinel ou Elastic real foi usado aqui.
- **Todo fornecedor de S3.** Este ensaio usou MinIO em HTTP local. O que foi testado e o que não foi: [evidência da #2519](evidence/object_storage_minio_garage_2519_2027-01-01.pt_BR.md).
- **Que a varredura de texto bloqueia algo.** Ela responde com categorias e quantidades; bloquear ou mascarar cabe a quem chama. Ela usa só os padrões embutidos, então não pega o nome de uma pessoa em texto livre.
- **Velocidade ou conformidade.** O conjunto é pequeno demais para falar de velocidade, e o relatório é evidência do que foi lido, não parecer jurídico.

## Se algo der errado

| Sintoma | Causa |
| --- | --- |
| A planilha diz "Output withheld" | A varredura rodou de um clone de desenvolvimento, marcado como `untrusted`. Use a imagem publicada |
| `config_error` no bucket | `http://` precisa de `allow_insecure_http` e de `allow_private_networks` |
| `/scan-text` responde 404 | `api.scan_text` está desligado, que é o padrão |
| `nosql` ausente no `--check-extras` | O pacote não está montado em `/extras` |
