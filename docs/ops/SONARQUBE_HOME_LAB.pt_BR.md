# SonarQube em home lab (Docker) — CI, IDE e MCP

**English:** [SONARQUBE_HOME_LAB.md](SONARQUBE_HOME_LAB.md)

Este guia ajuda a rodar o **SonarQube Server** numa segunda máquina (VM Linux ou host de contêineres) para:

- Apontar o **GitHub Actions** para ele (o mesmo job de `.github/workflows/ci.yml` quando `SONAR_TOKEN` e `SONAR_HOST_URL` estão definidos).
- Ligar o **Cursor / VS Code** (extensão SonarQube e/ou **MCP SonarQube**) ao mesmo servidor.

Complementa [`.cursor/rules/sonarqube_mcp_instructions.mdc`](../../.cursor/rules/sonarqube_mcp_instructions.mdc) (como o **agente** deve usar as ferramentas MCP) e [`sonar-project.properties`](../../sonar-project.properties) (o que analisamos). Para testes e lint do dia a dia, veja [TESTING.pt_BR.md](../TESTING.pt_BR.md).

---

## 1. O que o servidor de lab precisa ter

| Recurso   | Mínimo prático               | Notas                                                                                                                                                             |
| -------   | --------------               | -----                                                                                                                                                             |
| **RAM**   | **4 GB** para SonarQube + BD | 8 GB ou mais é mais confortável; o Elasticsearch embutido no Sonar consome muita memória.                                                                         |
| **Disco** | **20 GB+** livres            | Cresce com o histórico de análises; SSD recomendado.                                                                                                              |
| **CPU**   | 2 vCPU                       | Mais núcleos ajudam na análise em paralelo.                                                                                                                       |
| **SO**    | Linux x86_64                 | Docker Engine ou Podman; VM ou bare metal.                                                                                                                        |
| **Rede**  | Acessível do seu PC          | Para IDE/MCP. Para **runners hospedados no GitHub**, veja a §6: eles precisam alcançar a URL pela **internet pública**, salvo se você usar um **runner self-hosted**. |

---

## 2. Ajustes de kernel no host (Linux)

A camada de busca embutida no SonarQube precisa de um `vm.max_map_count` maior no **host Docker** (não só dentro do contêiner):

```bash
# Aplicar agora
sudo sysctl -w vm.max_map_count=524288

# Persistir como root (exemplo: Debian/Ubuntu)
echo 'vm.max_map_count=524288' | sudo tee /etc/sysctl.d/99-sonarqube.conf
sudo sysctl --system
```

Se o SonarQube encerrar com erros sobre `max virtual memory areas`, confira esse valor de novo.

---

## 3. Docker Compose (SonarQube + PostgreSQL)

Crie um diretório (ex.: `/opt/sonarqube`) e um `docker-compose.yml` como o abaixo. **Não exponha o SonarQube à internet aberta** sem TLS e autenticação forte (veja a §7).

```yaml
services:
  sonarqube:
    image: sonarqube:community
    depends_on:
      db:
        condition: service_healthy
    environment:
      SONAR_JDBC_URL: jdbc:postgresql://db:5432/sonar
      SONAR_JDBC_USERNAME: sonar
      SONAR_JDBC_PASSWORD: ${SONAR_DB_PASSWORD:?set SONAR_DB_PASSWORD in .env}
      # Opcional: limita o heap em VMs pequenas (ajuste à sua RAM)
      SONAR_ES_JAVA_OPTS: "-Xms512m -Xmx512m"
      SONAR_WEB_JAVA_OPTS: "-Xms256m -Xmx512m"
    volumes:

      - sonarqube_data:/opt/sonarqube/data
      - sonarqube_extensions:/opt/sonarqube/extensions
      - sonarqube_logs:/opt/sonarqube/logs

    ports:

      - "9000:9000"

    ulimits:
      nofile:
        soft: 65535
        hard: 65535

  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: sonar
      POSTGRES_PASSWORD: ${SONAR_DB_PASSWORD:?set SONAR_DB_PASSWORD in .env}
      POSTGRES_DB: sonar
    volumes:

      - postgresql_data:/var/lib/postgresql/data

    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U sonar -d sonar"]
      interval: 5s
      timeout: 5s
      retries: 10

volumes:
  sonarqube_data:
  sonarqube_extensions:
  sonarqube_logs:
  postgresql_data:
```

Crie o `.env` no mesmo diretório (chmod `600`):

```bash
SONAR_DB_PASSWORD=your-long-random-secret-here
```

Inicie:

```bash
docker compose up -d
docker compose logs -f sonarqube   # espere até “SonarQube is operational”
```

Abra `http://<ip-do-servidor>:9000`. O login padrão é **admin / admin**; você **precisa** trocar a senha no primeiro acesso.

**Tag da imagem:** `sonarqube:community` acompanha as releases atuais do Community Build. Para mais reprodutibilidade, fixe um digest ou uma tag de versão explícita do [Docker Hub](https://hub.docker.com/_/sonarqube).

---

## 4. Criar projeto e token (para CI, IDE e MCP)

1. **Crie um projeto** no SonarQube com **Project key** igual ao `sonar.projectKey` deste repositório (`data-boar`, a menos que você o altere).
1. **Token de usuário (não de projeto):** **My Account → Security → Generate Tokens.**
   - A regra MCP [`.cursor/rules/sonarqube_mcp_instructions.mdc`](../../.cursor/rules/sonarqube_mcp_instructions.mdc) diz que o SonarQube espera tokens de **usuário** para uso por API/MCP.
1. **Secrets do repositório no GitHub** (para o job sonar do `ci.yml`):
   - `SONAR_TOKEN` — o token de usuário.
   - `SONAR_HOST_URL` — a URL base do seu servidor, ex.: `https://sonarqube.home.example` (sem barra final).
   - **Não** defina `sonar.organization` no `sonar-project.properties` para o SonarQube Server (isso é do SonarCloud).
1. **XML de cobertura:** o job Sonar **baixa** o artefato **`coverage-xml`** gerado pela célula Test em Python **3.13** (`pytest --cov --cov-report=xml`). `sonar.python.coverage.reportPaths=coverage.xml`. Se o job Test falhar antes do upload, o Sonar nem começa. Detalhes: [TESTING.pt_BR.md](../TESTING.pt_BR.md).

Scripts locais (ex.: `scripts/sonar_issues.py`) usam as mesmas variáveis:

```bash
export SONAR_HOST_URL=http://<seu-host-sonar>:9000   # hostname ou IP da LAN; não commite valores reais no repositório público
export SONAR_TOKEN=squ_xxxxxxxx
uv run python scripts/sonar_issues.py
```

---

## 5. Cursor / VS Code — extensão SonarQube

1. Instale a extensão **SonarQube** (SonarSource) no Cursor/VS Code.
1. Adicione um servidor em **connected mode**: o seu `SONAR_HOST_URL` + o **token de usuário**.
1. Vincule o workspace à project key que está em `sonar-project.properties`.

A extensão usa a mesma configuração de análise do CI (`sonar-project.properties`).

---

## 6. GitHub Actions e a rede do home lab (importante)

Os runners **hospedados** do GitHub rodam na nuvem do GitHub. Eles só conseguem chamar o `SONAR_HOST_URL` se ele for **alcançável pela internet pública** (ou pela rede do GitHub), por exemplo com:

- **Proxy reverso HTTPS** (Caddy, nginx, Traefik) com um nome DNS real ou interno.
- **Tailscale** com **subnet router** ou **saída pública**, para um hostname estável resolver para o serviço (prefira TLS mesmo assim).
- **Cloudflare Tunnel** (ou similar), para expor a `9000` sem abrir portas no roteador.

**Alternativa (muitas vezes mais simples num lab):** rode um **[runner self-hosted do GitHub Actions](https://docs.github.com/en/actions/hosting-your-own-runners)** na mesma LAN do SonarQube. O runner alcança o SonarQube por uma **URL interna** (ex.: `http://sonarqube:9000`), sem exposição pública.

Escolha uma abordagem; combinar "só IP privado" com **apenas** runners hospedados no GitHub **não** funciona.

---

## 7. Checklist de segurança (home lab)

- Troque a senha padrão do **admin** imediatamente.
- Prefira **HTTPS** na frente do SonarQube (proxy reverso com Let’s Encrypt ou CA interna).
- **Firewall:** libere a `9000` (ou a `443` pelo proxy) só para IPs confiáveis ou para a sua interface **Tailscale**.
- Trate o `SONAR_TOKEN` como senha; troque-o se vazar.
- O SonarQube guarda metadados **derivados do código-fonte**; faça backup dos volumes (`sonarqube_data`, volume do BD) se o histórico importar.

---

## 8. MCP SonarQube no Cursor

Os servidores MCP variam conforme a implementação; os requisitos típicos são:

- **URL base do servidor** — igual ao `SONAR_HOST_URL`.
- **Token de usuário** — igual ao do scanner.
- O comportamento do lado do agente (ex.: `analyze_file_list`, `toggle_automatic_analysis`) está em [`.cursor/rules/sonarqube_mcp_instructions.mdc`](../../.cursor/rules/sonarqube_mcp_instructions.mdc).

Adicione o servidor MCP em **Cursor Settings → MCP**, conforme o README do provedor (os nomes das variáveis de ambiente podem mudar). Quando o contêiner do SonarQube estiver saudável e o token funcionar no navegador ou na extensão, aponte o MCP para a mesma URL e o mesmo token.

---

## 9. Solução de problemas

| Sintoma                          | O que conferir                                                                                                                                                 |
| -------                          | --------------                                                                                                                                                 |
| Contêiner encerra ao iniciar     | `vm.max_map_count`, `docker compose logs sonarqube`, RAM (OOM).                                                                                                |
| `Not authorized` (API/MCP)       | Token de usuário ou de projeto; tipo e validade do token.                                                                                                      |
| CI não conecta                   | Runner hospedado com IP privado: use túnel ou runner self-hosted (§6).                                                                                         |
| IDE conecta, CI falha            | URLs diferentes ou secret `SONAR_HOST_URL` ausente; barra final na URL.                                                                                        |
| Quality gate sempre vermelho     | Restrinja as regras na interface do SonarQube ou faça a baseline da primeira análise; corrija ou ajuste o gate em projetos novos.                              |
| Cobertura 0% ou vazia            | A célula Test em Python **3.13** não enviou o `coverage.xml` (job falhou ou a etapa `--cov` foi pulada). O ruleset de **code coverage** estava vazio antes da #1719. |

---

## Ver também

- [HOMELAB_VALIDATION.pt_BR.md](HOMELAB_VALIDATION.pt_BR.md) — testes de smoke de deploy e **alvos de dados** sintéticos ou reais (filesystem, SQL, arquivos compactados) numa segunda máquina; complementa o SonarQube (qualidade de código).
- [TESTING.pt_BR.md](../TESTING.pt_BR.md) — seção de SonarQube/SonarCloud e `scripts/sonar_issues.py`.
- [sonar-project.properties](../../sonar-project.properties) — project key, fontes, exclusões.
- `.github/workflows/ci.yml` — condições do job `sonar` e `SonarSource/sonarqube-scan-action`.
