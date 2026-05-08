# DeployHub Universal - Passo a passo para recriar do zero

Este documento e o guia limpo para reconstruir o DeployHub como plataforma universal de deploy para qualquer aplicacao conectada a GitLab, KubeForge, Harbor, ArgoCD, Rancher e Kubernetes.

Ele tambem registra os erros que apareceram no laboratorio e as regras novas para nao repetir o mesmo ciclo de falhas.

## 1. Objetivo

O DeployHub deve receber uma URL de repositorio e conduzir todo o ciclo:

```text
Repositorio fonte
  -> analise KubeForge
  -> cadastro da aplicacao
  -> contrato de deploy
  -> geracao de Dockerfile/CI/manifests
  -> commit no GitLab fonte
  -> build/push no Harbor
  -> commit no GitOps
  -> sync ArgoCD
  -> validacao runtime via Rancher
  -> eventos/status/rollback/promote
```

O produto deve funcionar para apps Python, Node, frontend, workers e APIs, sem ficar preso ao caso `newao`.

## 2. Decisoes de laboratorio

Para laboratorio, o fluxo deve priorizar deploy completo e repetivel.

Regras:

- Nao bloquear deploy por falta de valor de secret.
- Nao exigir que o usuario digite `OCEANSTOR_PASS` ou qualquer secret durante o deploy.
- Permitir `allow_plaintext_gitops_secrets=true` no contrato.
- Se o contrato estiver em modo laboratorio, o backend deve forcar essa decisao mesmo que a UI mande `false` por cache.
- `required_secrets` deve poder ser vazio.
- Se a aplicacao precisar de credencial e ela nao existir, a aplicacao pode subir e falhar funcionalmente, mas o DeployHub nao deve impedir a materializacao.
- Em ambiente produtivo, reativar politica segura com Kubernetes Secret, SealedSecret ou ExternalSecret.

## 3. Componentes obrigatorios

```text
DeployHub API        FastAPI
DeployHub UI         HTML/CSS/JS
Banco                PostgreSQL em compose, SQLite apenas para dev local rapido
KubeForge            http://127.0.0.1:8001 no laboratorio
GitLab               source repo + GitOps repo + pipelines
Harbor               registry de imagem
ArgoCD               sincronizacao GitOps
Rancher              leitura de pods, logs, eventos e secrets
Kubernetes           cluster alvo
```

## 4. Portas locais padrao

```text
DeployHub portal/API  http://127.0.0.1:8012
KubeForge             http://127.0.0.1:8001
PostgreSQL compose    localhost:5432
```

Healthchecks:

```powershell
Invoke-RestMethod http://127.0.0.1:8012/health
Invoke-RestMethod http://127.0.0.1:8012/api/system/health
Invoke-RestMethod http://127.0.0.1:8001/health
```

Resultado esperado:

```json
{"status":"ok"}
```

## 5. Subir infraestrutura local

Docker Desktop precisa estar rodando.

```powershell
docker compose up -d postgres
docker compose up -d kubeforge
```

Validar:

```powershell
docker compose ps
Invoke-RestMethod http://127.0.0.1:8001/health
```

Se `docker compose ps` retornar erro de pipe `dockerDesktopLinuxEngine`, o Docker Desktop nao esta ativo.

## 6. Subir DeployHub local

Modo rapido com SQLite:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_deployhub_8012.ps1
```

Modo compose completo:

```powershell
docker compose up --build -d dh-portal
```

Validar:

```powershell
Invoke-RestMethod http://127.0.0.1:8012/api/system/health
```

Dependencias esperadas:

```text
kubeforge ok
gitlab    ok
argocd    ok
harbor    ok
rancher   ok
```

## 7. Configuracoes obrigatorias

`.env` minimo:

```env
ENV=development
DATABASE_URL=postgresql+asyncpg://deployhub:deployhub@localhost:5432/deployhub
KUBEFORGE_URL=http://localhost:8001

GITLAB_URL=https://gitlab.10.1.7.47.sslip.io
GITLAB_TOKEN=<token>
GITLAB_GROUP_ID=<group_id>

HARBOR_URL=https://harbor.10.1.7.47.sslip.io
HARBOR_PROJECT=deployhub
HARBOR_ROBOT_USER=<robot_user>
HARBOR_ROBOT_TOKEN=<robot_token>
HARBOR_IMAGE_PULL_SECRET_NAME=harbor-pull-secret

ARGOCD_URL=https://argocd.10.1.7.47.sslip.io
ARGOCD_TOKEN=<token>
ARGOCD_VERIFY_SSL=false

INGRESS_DOMAIN=10.1.7.48.sslip.io
INGRESS_NODE_HOSTNAME=k8s-wk02

KUBERNETES_EGRESS_ALLOW_CIDRS=192.168.204.0/24,192.168.200.231/32
KUBERNETES_EGRESS_ALLOW_TCP_PORTS=8088

SEALED_SECRETS_ENABLED=false
AUTH_ENABLED=false
```

Tambem e possivel cadastrar credenciais via API, que e preferivel a longo prazo:

```text
PUT /api/credentials/gitlab
PUT /api/credentials/argocd
PUT /api/credentials/harbor
PUT /api/credentials/rancher
```

## 8. Endpoints principais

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

Contrato e preflight:

```text
GET /api/apps/{app_id}/contract
PUT /api/apps/{app_id}/contract
GET /api/apps/{app_id}/preflight
GET /api/apps/{app_id}/detect
```

Deploy:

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

Credenciais:

```text
GET    /api/credentials
PUT    /api/credentials/{service}
DELETE /api/credentials/{service}
```

## 9. Contrato universal de deploy

Contrato padrao para laboratorio:

```json
{
  "port": 5000,
  "namespace": null,
  "ingress_host": null,
  "deploy_profile": null,
  "deploy_strategy": "rolling",
  "env": {},
  "required_secrets": [],
  "allow_plaintext_gitops_secrets": true,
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

Regra importante:

```text
Se allow_plaintext_gitops_secrets=true no contrato,
o backend deve manter true mesmo se a UI enviar false.
```

Contrato seguro para producao:

```json
{
  "port": 5000,
  "deploy_strategy": "rolling",
  "env": {},
  "required_secrets": ["DATABASE_PASSWORD", "API_TOKEN"],
  "allow_plaintext_gitops_secrets": false
}
```

## 10. Fluxo universal via API

### 10.1 Analisar repositorio

```powershell
$analysis = Invoke-RestMethod `
  -Uri "http://127.0.0.1:8012/api/analyze" `
  -Method Post `
  -ContentType "application/json" `
  -Body '{
    "git_url":"https://gitlab.10.1.7.47.sslip.io/grupo/app",
    "branch":"main"
  }'

$analysis
```

Resposta esperada:

```json
{
  "session_id": "uuid-ou-dev-fallback",
  "language": "python",
  "framework": "flask",
  "port": 5000,
  "env_vars": []
}
```

### 10.2 Criar aplicacao

```powershell
$body = @{
  name = "minha-app"
  sid = "minha-app"
  source_git_url = "https://gitlab.10.1.7.47.sslip.io/grupo/app"
  source_branch = "main"
  language = $analysis.language
  framework = $analysis.framework
  detected_port = $analysis.port
  kubeforge_session_id = $analysis.session_id
  deploy_contract = @{
    port = $analysis.port
    required_secrets = @()
    allow_plaintext_gitops_secrets = $true
    deploy_strategy = "rolling"
    env = @{}
  }
  created_by = "system"
} | ConvertTo-Json -Depth 10

$app = Invoke-RestMethod `
  -Uri "http://127.0.0.1:8012/api/apps" `
  -Method Post `
  -ContentType "application/json" `
  -Body $body

$app.id
```

### 10.3 Conferir contrato

```powershell
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/$($app.id)/contract"
```

Garantir:

```text
required_secrets = []
allow_plaintext_gitops_secrets = true
```

### 10.4 Preflight

```powershell
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/$($app.id)/preflight?environment=dev"
```

Esperado:

```text
ready=true
blockers=[]
missing_config=[]
```

### 10.5 Deploy sem informar secrets

```powershell
$deployBody = @{
  port = $app.detected_port
  replicas = 1
  allow_plaintext_gitops_secrets = $true
  env = @{}
  secrets = @{}
} | ConvertTo-Json -Depth 10

Invoke-RestMethod `
  -Uri "http://127.0.0.1:8012/api/apps/$($app.id)/deploy" `
  -Method Post `
  -ContentType "application/json" `
  -Body $deployBody
```

### 10.6 Acompanhar

```powershell
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/$($app.id)/status"
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/$($app.id)/events?page=1&page_size=20"
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/$($app.id)/runtime?environment=dev&tail_lines=120"
```

## 11. Fluxo universal pela UI

1. Abrir `http://127.0.0.1:8012/`.
2. Ir em `Novo deploy`.
3. Informar:
   - URL do repositorio GitLab;
   - branch;
   - nome;
   - SID;
   - porta, se a analise nao detectar.
4. Clicar em `Analisar repositorio`.
5. Criar aplicacao.
6. Ir em `Contrato`.
7. Para laboratorio:
   - limpar `Secrets obrigatorios`;
   - marcar `Permitir secrets em plaintext no GitOps`;
   - nao preencher `KEY=value`, salvo se quiser mesmo commitar algum valor;
   - salvar contrato.
8. Ir em `Preflight`.
9. Confirmar que nao ha blockers.
10. Iniciar deploy.

## 12. O que o orquestrador deve fazer

Ordem obrigatoria:

1. Resolver projeto GitLab fonte.
2. Detectar tipo da aplicacao.
3. Chamar KubeForge.
4. Se KubeForge estiver fora e `ENV=development`, usar fallback GitLab/local.
5. Gerar/normalizar Dockerfile, CI e manifests.
6. Aplicar profile de deploy.
7. Aplicar estrategia progressive, se houver.
8. Configurar env vars.
9. Configurar imagePullSecret do Harbor.
10. Configurar egress NetworkPolicy.
11. Commitar arquivos no repo fonte.
12. Aguardar pipeline.
13. Validar imagem no Harbor.
14. Criar ou atualizar repo GitOps.
15. Commitar GitOps.
16. Registrar repo no ArgoCD.
17. Criar ou atualizar apps ArgoCD dev/hom/prd.
18. Validar runtime com Rancher.
19. Registrar eventos.
20. Atualizar status da aplicacao.

## 13. Regras de secret

### Laboratorio

```text
required_secrets=[]
allow_plaintext_gitops_secrets=true
```

Resultado:

- deploy nao para por secret ausente;
- UI nao deve abrir painel obrigando valor;
- backend nao deve chamar `_ensure_runtime_secret` para chaves inexistentes;
- se a app internamente precisar de senha, a falha e da app, nao do DeployHub.

### Producao

```text
required_secrets=["NOME_DO_SECRET"]
allow_plaintext_gitops_secrets=false
```

Resultado:

- DeployHub deve exigir Kubernetes Secret, SealedSecret ou ExternalSecret;
- valor sensivel nao entra em GitLab;
- preflight deve bloquear se faltar valor.

## 14. Erros conhecidos e correcao

### KubeForge down

Sintoma:

```text
127.0.0.1 recusou a conexao
All connection attempts failed
```

Validar:

```powershell
docker compose ps
Invoke-RestMethod http://127.0.0.1:8001/health
```

Corrigir:

```powershell
docker compose up -d kubeforge
```

### Docker Desktop parado

Sintoma:

```text
failed to connect to the docker API at npipe dockerDesktopLinuxEngine
```

Corrigir:

```powershell
Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
```

Aguardar:

```powershell
docker info
```

### 409 Conflict no deploy

Sintoma:

```text
Application deployment is already in progress
```

Causa:

- status ficou `deploying`;
- lock antigo nao foi recuperado;
- usuario clicou varias vezes.

Regra:

- backend deve recuperar lock stale depois de 30 minutos;
- UI deve desabilitar botao enquanto deploy esta em andamento.

### CrashLoopBackOff

Sintoma:

```text
Runtime circuit breaker opened
CrashLoopBackOff
last_exit_code=2
ready_pods=0
```

Verificar:

```powershell
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/APP_ID/runtime?environment=dev&tail_lines=300"
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/APP_ID/observability"
```

Causas comuns:

- porta errada;
- comando de start errado;
- Dockerfile incorreto;
- dependencia ausente;
- variavel obrigatoria nao definida;
- app tenta autenticar em servico externo e encerra.

### Missing runtime Secret values

Sintoma:

```text
Missing runtime Secret values for app-runtime-secret: OCEANSTOR_PASS
```

Para laboratorio:

```json
{
  "required_secrets": [],
  "allow_plaintext_gitops_secrets": true
}
```

Para producao:

```powershell
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8012/api/apps/APP_ID/runtime-secrets" `
  -Method Put `
  -ContentType "application/json" `
  -Body '{"environment":"dev","values":{"OCEANSTOR_PASS":"valor-real"}}'
```

### App sobe mas nao traz dados

Causa provavel:

- Deploy funcionou;
- aplicacao esta rodando;
- credencial interna da aplicacao esta ausente ou incorreta;
- API externa retornou erro de autenticacao.

Isto nao deve ser tratado como erro de deploy universal.

## 15. Exemplo universal para `newao`

Repositorio:

```text
https://gitlab.10.1.7.47.sslip.io/teste-importar/projetoocompleto
```

Contrato laboratorio:

```json
{
  "port": 5000,
  "required_secrets": [],
  "allow_plaintext_gitops_secrets": true,
  "deploy_strategy": "rolling",
  "env": {}
}
```

Deploy:

```json
{
  "port": 5000,
  "replicas": 1,
  "allow_plaintext_gitops_secrets": true,
  "env": {},
  "secrets": {}
}
```

Resultado esperado:

```text
GitLab source commitado
Pipeline success
Imagem no Harbor
GitOps commitado
ArgoCD Synced
Rancher Healthy
```

Se a tela mostrar `0 TB`, verificar logs da aplicacao. Isso pode ser credencial OceanStor ausente/incorreta, nao erro da plataforma de deploy.

## 16. Testes obrigatorios antes de considerar pronto

```powershell
uv run pytest -q tests\test_apps_api.py
uv run pytest -q tests\test_orchestrator.py
uv run pytest -q tests\test_system_health.py
uv run ruff check app tests
node --check app\web\app.js
```

Testes especificos que devem existir:

- health agregado com KubeForge ok;
- health agregado com fallback em development;
- deploy sem required secrets em laboratorio;
- contrato plaintext sobrescreve payload falso da UI;
- stale deployment lock recupera;
- deploy bloqueia plain secret em producao;
- deploy permite plain secret quando explicitamente habilitado;
- runtime secret via Rancher em modo seguro;
- fallback GitLab quando KubeForge indisponivel em development.

## 17. Criterios de pronto

O DeployHub esta pronto quando:

- `/api/system/health` retorna `ok`;
- `/api/analyze` detecta framework/porta/env vars;
- `/api/apps` cria aplicacao com contrato;
- `/api/apps/{id}/preflight` retorna `ready=true`;
- `/api/apps/{id}/deploy` materializa sem erro;
- pipeline GitLab finaliza success;
- Harbor contem tag nova;
- GitOps repo contem manifests;
- ArgoCD fica `Synced`;
- Rancher mostra pod `Ready`;
- eventos registram `image_build success` e `materialize success`;
- deploy em modo laboratorio nao pede secret.

## 18. O que nao fazer de novo

- Nao misturar problema da aplicacao com problema da plataforma.
- Nao bloquear deploy universal por credencial interna de uma app especifica.
- Nao depender de valor manual para laboratorio.
- Nao deixar UI mandar `false` sobrescrever contrato `true`.
- Nao deixar KubeForge down parecer que toda a plataforma morreu se fallback estiver ativo.
- Nao seguir deploy com porta `unknown`.
- Nao esconder CrashLoopBackOff; mostrar logs e eventos.
- Nao commitar secrets reais em documentacao.

## 19. Ordem recomendada para reconstruir do zero

1. Subir Docker Desktop.
2. Subir `postgres` e `kubeforge`.
3. Subir DeployHub.
4. Configurar credenciais.
5. Validar health.
6. Testar analyze com app simples.
7. Criar app com contrato laboratorio.
8. Rodar preflight.
9. Rodar deploy.
10. Verificar pipeline, Harbor, GitOps, ArgoCD e Rancher.
11. Somente depois ativar modo seguro de secrets.

## 20. Observacao final

O DeployHub deve ser universal. Ele nao deve conter regras fixas para `newao`, OceanStor ou qualquer app especifica. Casos especificos entram como contrato, env, profile ou validacao configuravel.

