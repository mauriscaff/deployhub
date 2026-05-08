# DeployHub - Documentacao completa do projeto

Data: 2026-05-05

## 1. Objetivo do projeto

DeployHub e um portal interno para automatizar deploy GitOps em Kubernetes a partir de uma URL de repositorio GitLab.

O fluxo pretendido e:

```text
Repositorio fonte
  -> analise KubeForge
  -> cadastro da aplicacao
  -> contrato de deploy
  -> preflight
  -> geracao de artefatos
  -> commit no GitLab
  -> build/push no Harbor
  -> commit GitOps
  -> sync ArgoCD
  -> validacao runtime via Rancher
  -> eventos, status, promocao e rollback
```

O projeto foi pensado para ser universal, ou seja, nao ficar preso a uma aplicacao especifica. Deve atender APIs Python, Node, frontends, workers e outros perfis com contrato de deploy configuravel.

## 2. Stack tecnica

Backend:

- Python 3.12+
- FastAPI
- SQLAlchemy async
- Alembic
- Pydantic / pydantic-settings
- HTTPX
- PyYAML
- Cryptography

Frontend:

- HTML estatico
- CSS
- JavaScript puro
- Servido pelo proprio FastAPI em `/`

Banco:

- PostgreSQL no Docker Compose
- SQLite para desenvolvimento local rapido em `deployhub-dev.db`

Ferramentas externas integradas:

- KubeForge: analise de repositorio e geracao de artefatos
- GitLab: repositorio fonte, GitOps, commits e pipelines
- Harbor: registry de imagens
- ArgoCD: sincronizacao GitOps
- Rancher: namespaces, secrets, pods, logs e status runtime
- Kubernetes: cluster alvo

## 3. Estrutura principal do repositorio

```text
app/
  api/                 Rotas FastAPI
  core/                Auth e criptografia
  db/                  Base SQLAlchemy e modelos
  repositories/        Acesso ao banco
  schemas/             Schemas Pydantic
  services/            Clientes externos e orquestracao
  web/                 UI HTML/CSS/JS

alembic/               Migrations
scripts/               Scripts de dev/diagnostico/start
tests/                 Testes unitarios e API
docs/api.http          Exemplos manuais de chamadas HTTP
docker-compose.yml     Postgres, DeployHub e KubeForge
Dockerfile             Build do portal
pyproject.toml         Dependencias e configuracao Python
README.md              Guia basico
```

## 4. Como subir localmente

Modo SQLite rapido:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_deployhub_8012.ps1
```

Esse script usa:

```text
DATABASE_URL=sqlite+aiosqlite:///./deployhub-dev.db
host=127.0.0.1
port=8012
```

Modo Docker Compose:

```powershell
docker compose up --build -d
```

Servicos do compose:

- `postgres`: PostgreSQL 16
- `dh-portal`: FastAPI/DeployHub
- `kubeforge`: imagem `ghcr.io/mauriscaff/kubeforge:latest`

Portas padrao:

```text
DeployHub:  http://127.0.0.1:8012
KubeForge:  http://127.0.0.1:8001
Postgres:   localhost:5432
```

Healthchecks:

```powershell
Invoke-RestMethod http://127.0.0.1:8012/health
Invoke-RestMethod http://127.0.0.1:8012/api/system/health
Invoke-RestMethod http://127.0.0.1:8001/health
```

## 5. Configuracao

Arquivo principal: `.env`

Campos relevantes:

```env
ENV=development
LOG_LEVEL=INFO
DATABASE_URL=postgresql+asyncpg://deployhub:deployhub@localhost:5432/deployhub
KUBEFORGE_URL=http://localhost:8001

GITLAB_URL=
GITLAB_TOKEN=
GITLAB_GROUP_ID=

HARBOR_URL=
HARBOR_PROJECT=deployhub
HARBOR_ROBOT_USER=
HARBOR_ROBOT_TOKEN=
HARBOR_IMAGE_PULL_SECRET_NAME=

ARGOCD_URL=
ARGOCD_TOKEN=
ARGOCD_VERIFY_SSL=true

INGRESS_DOMAIN=
INGRESS_NODE_HOSTNAME=
KUBERNETES_EGRESS_ALLOW_CIDRS=
KUBERNETES_EGRESS_ALLOW_TCP_PORTS=

SEALED_SECRETS_ENABLED=false
KUBESEAL_BIN=kubeseal
KUBESEAL_CERT_PATH=

AUTH_ENABLED=false
AUTH_ADMIN_ROLES=["admin"]
```

Credenciais tambem podem ser cadastradas via banco/API, preferivel a longo prazo:

```text
PUT /api/credentials/gitlab
PUT /api/credentials/argocd
PUT /api/credentials/harbor
PUT /api/credentials/rancher
```

Os secrets sao criptografados no banco e nao sao retornados nas respostas.

## 6. Modelo de dados

Tabelas principais:

### `applications`

Representa uma aplicacao cadastrada.

Campos importantes:

- `id`
- `name`
- `sid`
- `source_git_url`
- `source_branch`
- `language`
- `framework`
- `detected_port`
- `image_repository`
- `gitops_repo_url`
- `gitlab_project_id`
- `source_gitlab_project_id`
- `kubeforge_session_id`
- `deploy_contract`
- `status`
- `created_by`

### `environments`

Representa ambiente por aplicacao.

Campos importantes:

- `app_id`
- `name`
- `namespace`
- `current_image_tag`
- `argocd_app_name`
- `auto_sync`
- `ingress_host`

### `deployment_events`

Historico operacional.

Campos importantes:

- `app_id`
- `environment`
- `event_type`
- `image_tag`
- `triggered_by`
- `timestamp`
- `status`
- `error_message`
- `git_commit_sha`

### `external_credentials`

Credenciais externas criptografadas.

Campos importantes:

- `service`
- `base_url`
- `config`
- `secrets`

## 7. API principal

Sistema:

```text
GET /health
GET /api/system/health
```

Analise:

```text
POST /api/analyze
```

Aplicacoes:

```text
GET    /api/apps
GET    /api/apps/summary
POST   /api/apps
GET    /api/apps/{app_id}
PATCH  /api/apps/{app_id}
DELETE /api/apps/{app_id}
```

Contrato, secrets e preflight:

```text
GET /api/apps/{app_id}/contract
PUT /api/apps/{app_id}/contract
GET /api/apps/{app_id}/runtime-secrets
PUT /api/apps/{app_id}/runtime-secrets
GET /api/apps/{app_id}/preflight
GET /api/apps/{app_id}/detect
```

Deploy e runtime:

```text
POST /api/apps/{app_id}/deploy
GET  /api/apps/{app_id}/status
GET  /api/apps/{app_id}/runtime
GET  /api/apps/{app_id}/observability
GET  /api/apps/{app_id}/drift
GET  /api/apps/{app_id}/events
GET  /api/apps/{app_id}/versions
```

Promocao e rollback:

```text
POST /api/apps/{app_id}/promote/{target_environment}
POST /api/apps/{app_id}/rollback/{environment_name}
```

Eventos globais:

```text
GET /api/events
```

Credenciais:

```text
GET    /api/credentials
PUT    /api/credentials/{service}
DELETE /api/credentials/{service}
```

## 8. Fluxo funcional da UI

A UI fica em `app/web`.

Telas principais:

- Aplicacoes
- Resumo operacional
- Pipeline
- GitOps
- Ambientes
- Exclusao
- Contrato
- Novo deploy
- Credenciais
- Eventos

Fluxo de uso esperado:

1. Usuario informa URL GitLab, branch, nome e SID.
2. UI chama `POST /api/analyze`.
3. DeployHub/KubeForge detecta linguagem, framework, porta e variaveis.
4. Usuario cria a aplicacao.
5. UI cria `deploy_contract`.
6. Usuario revisa contrato/preflight.
7. Usuario inicia deploy.
8. Backend executa orquestracao.
9. UI acompanha pipeline, logs, eventos e status por ambiente.

## 9. Contrato de deploy

O contrato controla como a aplicacao deve ser materializada.

Campos principais:

```json
{
  "port": 5000,
  "namespace": null,
  "ingress_host": null,
  "deploy_profile": null,
  "deploy_strategy": "rolling",
  "env": {},
  "required_secrets": [],
  "allow_plaintext_gitops_secrets": false,
  "validations": {
    "http": [],
    "log_error_pattern": null,
    "max_latency_ms": null,
    "check_events": true
  },
  "smoke_tests": [],
  "environment_policies": {},
  "on_failure": "fail"
}
```

Regra atual da UI:

- Variaveis comuns detectadas entram em `env`.
- Variaveis com nomes sensiveis entram em `required_secrets`.
- Nomes sensiveis incluem `PASS`, `PASSWORD`, `PWD`, `TOKEN`, `SECRET`, `KEY`, `CREDENTIAL`, `AUTH`.

## 10. Segredos e politica de seguranca

Por padrao, o projeto tenta evitar segredo puro no GitOps.

Modos suportados:

- Runtime secrets via Rancher/Kubernetes Secret
- Sealed Secrets com `kubeseal`
- Modo laboratorio com `allow_plaintext_gitops_secrets=true`

Regra de seguranca:

- Secrets reais nao devem ir para Markdown.
- `.env.example` deve conter placeholders.
- Tokens cadastrados via API ficam criptografados.
- O backend nao retorna valores de secrets.

## 11. Orquestracao

Servico principal:

```text
app/services/orchestrator.py
```

Responsabilidades:

- Resolver repositorio fonte no GitLab
- Gerar ou reaproveitar sessao KubeForge
- Gerar Dockerfile, CI e manifests
- Aplicar env vars e secrets aos manifests
- Criar/atualizar projeto GitOps
- Criar commit no GitLab
- Configurar pipeline/variaveis
- Publicar imagem no Harbor
- Criar/sincronizar app no ArgoCD
- Registrar ambientes e eventos
- Validar runtime via Rancher

Clientes externos:

```text
app/services/gitlab_client.py
app/services/argocd_client.py
app/services/harbor_client.py
app/services/rancher_client.py
app/services/kubeforge_client.py
```

## 12. Observabilidade e confiabilidade

Recursos existentes:

- `/api/system/health`: saude agregada das dependencias
- `/api/apps/{id}/status`: status da aplicacao e ambientes
- `/api/apps/{id}/runtime`: logs runtime via Rancher
- `/api/apps/{id}/observability`: relatorio de runtime
- `/api/apps/{id}/drift`: comparacao/deriva de estado
- `/api/apps/{id}/events`: historico por aplicacao
- `/api/events`: historico global

Ha tambem circuit breaker simples para detectar padroes de falha em logs, como:

- `erro api login`
- `authentication failed`
- `unauthorized`

## 13. Autenticacao

Modo atual simples por headers:

```env
AUTH_ENABLED=true
AUTH_ADMIN_ROLES=["admin"]
```

Headers:

```text
X-DeployHub-User: usuario
X-DeployHub-Role: admin
```

Se `AUTH_ENABLED=false`, o backend usa usuario `system` com papel `admin`.

Operacoes sensiveis, como delete e promocao para PRD, chamam `require_admin`.

## 14. Estado observado em 2026-05-05

Ambiente local:

```text
DeployHub: http://127.0.0.1:8012
AUTH_ENABLED=false
```

Saude observada:

```text
kubeforge ok
gitlab    ok
argocd    ok
harbor    ok
rancher   ok
```

App existente:

```text
name: newao
id: e6745185-dbfe-4d8b-b75d-da02fed19deb
status: pending_review
port: 5000
```

Contrato atual do app:

```json
{
  "env": {
    "DASHBOARD_PORT": "5000",
    "DASHBOARD_HOST": "0.0.0.0",
    "DASHBOARD_DEBUG": "false"
  },
  "required_secrets": [
    "OCEANSTOR_PASS"
  ]
}
```

Preflight atual ainda bloqueia por:

```text
Missing runtime Secret values for newao-runtime-secret: OCEANSTOR_PASS.
```

Isso acontece porque `OCEANSTOR_PASS` continua sendo classificado como senha real.

## 15. Mudancas recentes aplicadas

Arquivo `app/web/app.js`:

- Separacao de env comum vs secret sensivel ao criar app pela analise.
- `DASHBOARD_*` deixa de virar secret automaticamente.
- Correcao de `selectedAppId` preso em app deletado.

Arquivo `app/web/index.html`:

- Cache-buster do JS atualizado para `20260505-ui11`.

Arquivo `tests/test_frontend.py`:

- Testes adicionados para classificacao de env vars.
- Testes adicionados para reset de app deletado.

Arquivo criado anteriormente:

- `INCIDENTE_TOKEN_RUNTIME_SECRETS_2026-05-05.md`

## 16. Testes

Comando executado:

```powershell
uv run pytest -q tests\test_frontend.py
```

Resultado:

```text
6 passed
```

Suite completa esperada:

```powershell
uv run pytest -q
```

Lint esperado:

```powershell
uv run ruff check .
```

## 17. Problemas conhecidos

- O projeto depende de varias ferramentas externas reais; quando qualquer credencial/URL esta errada, o fluxo falha em pontos diferentes.
- O modo seguro de secrets bloqueia deploy quando `required_secrets` nao tem valor. Para laboratorio isso pode ser frustrante.
- O modo laboratorio com plaintext existe, mas precisa ser usado conscientemente.
- Git status retornou `fatal: not a git repository`, entao a pasta atual nao parece estar com metadados `.git` validos.
- O fluxo ainda pode ficar complexo para usuario final se a UI nao explicar claramente diferenca entre:
  - credencial de integracao;
  - token de API externa;
  - runtime secret da aplicacao;
  - auth interna do DeployHub.

## 18. Pendencias recomendadas

Para continuar o projeto com menos atrito:

1. Criar um modo `LAB_MODE=true` para nao bloquear deploy por runtime secret ausente.
2. Mostrar na UI uma tela unica de "o que falta" separando integracao, contrato e runtime.
3. Permitir ignorar `required_secrets` no primeiro deploy DEV.
4. Implementar OIDC ou remover auth interna ate existir necessidade real.
5. Criar seed/setup para credenciais locais sem precisar cadastrar manualmente toda vez.
6. Adicionar testes end-to-end do fluxo completo com mocks de GitLab/Harbor/ArgoCD/Rancher.
7. Padronizar logs e mensagens em portugues direto, sem termos genericos como "token" quando o problema e "runtime secret".

## 19. Comandos uteis

Subir rapido:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_deployhub_8012.ps1
```

Health:

```powershell
Invoke-RestMethod http://127.0.0.1:8012/health
Invoke-RestMethod http://127.0.0.1:8012/api/system/health
```

Listar apps:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8012/api/apps?page=1&page_size=50'
```

Ver preflight:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8012/api/apps/{app_id}/preflight'
```

Ver contrato:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8012/api/apps/{app_id}/contract'
```

Testes:

```powershell
uv run pytest -q
```

## 20. Conclusao

DeployHub ja tem uma base grande implementada: API, UI, modelo de dados, credenciais criptografadas, preflight, deploy, GitOps, runtime, eventos, promocao e rollback.

O maior problema nao e falta de codigo, e excesso de acoplamento operacional com credenciais e ferramentas externas. Para virar uma ferramenta usavel, o proximo passo deveria ser reduzir bloqueios no modo laboratorio/dev e melhorar a clareza da UI sobre o que realmente falta antes de cada deploy.
