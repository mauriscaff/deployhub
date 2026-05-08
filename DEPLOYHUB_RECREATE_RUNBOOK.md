# DeployHub - Runbook completo de recriacao e hardening

Este documento descreve como recriar, operar e evoluir o DeployHub sem repetir os erros observados durante os deploys de aplicacoes como `newao` e `testenovo`.

O DeployHub e um automatizador interno de deploy Kubernetes. Ele conecta analise de repositorio, geracao de artefatos, build de imagem, publicacao no Harbor, GitOps, ArgoCD e validacao de runtime pelo Rancher.

Importante: senhas, tokens e chaves reais nao devem ser gravados neste arquivo. Mesmo que tenham sido enviados em conversa, eles nao devem ser persistidos em Markdown. Use os nomes de segredo documentados aqui e cadastre os valores reais no cofre correto: credenciais criptografadas do DeployHub, Kubernetes Secret, SealedSecret ou ExternalSecret.

## 1. Objetivo do DeployHub

O DeployHub deve transformar uma URL de repositorio em uma aplicacao publicada no Kubernetes com GitOps rastreavel e validacoes automaticas.

Objetivos principais:

- padronizar deploys em Kubernetes;
- reduzir configuracao manual no Rancher, ArgoCD, Harbor e GitLab;
- impedir deploy aparentemente saudavel mas quebrado em runtime;
- proteger segredos;
- registrar eventos e diagnosticos;
- permitir promocao entre ambientes `dev`, `hom` e `prd`;
- permitir rollback controlado;
- facilitar operacao por uma interface de console tecnico.

## 2. Visao geral da arquitetura

Fluxo macro:

```text
Usuario
  -> DeployHub UI/API
    -> KubeForge analisa/gera artefatos
      -> GitLab source recebe Dockerfile/.gitlab-ci
        -> GitLab CI builda imagem
          -> Harbor recebe imagem
            -> GitLab GitOps recebe manifests/overlays
              -> ArgoCD sincroniza cluster
                -> Rancher/Kubernetes valida pods, eventos e logs
```

Componentes:

```text
DeployHub API        FastAPI
DeployHub UI         HTML/CSS/JS operacional
Database             PostgreSQL
KubeForge            gerador/analisador de artefatos
GitLab               source repo + GitOps repo + CI
Harbor               registry de imagens
ArgoCD               GitOps controller
Rancher              runtime snapshot, pods, logs, eventos
Kubernetes           destino final dos workloads
Sealed Secrets       opcional para segredos GitOps
```

## 3. Arquivos principais do projeto

```text
app/api/apps.py
```

Rotas de aplicacoes, deploy, status, runtime, observabilidade, eventos, promote, rollback, versions e drift.

```text
app/services/orchestrator.py
```

Orquestracao principal do deploy. Responsavel por:

- resolver projeto fonte;
- detectar tipo da app;
- chamar KubeForge;
- normalizar manifest;
- criar Dockerfile e CI;
- aguardar pipeline;
- validar imagem no Harbor;
- criar GitOps;
- criar/upsert ArgoCD App;
- rodar validacoes pos-deploy;
- marcar status e eventos.

```text
app/services/artifacts.py
```

Normalizacao de manifests Kubernetes:

- runtime de Deployment;
- probes HTTP;
- env vars;
- imagePullSecrets;
- egress de NetworkPolicy;
- node hostname;
- `revisionHistoryLimit`;
- deteccao de `$ENV:VAR`.

```text
app/services/argocd_client.py
```

Cliente ArgoCD:

- health;
- create/upsert application;
- upsert repository;
- get status;
- sync;
- delete.

```text
app/services/harbor_client.py
```

Cliente Harbor:

- listagem de tags;
- validacao de imagem;
- delete de repositorio.

```text
app/services/rancher_client.py
```

Cliente Rancher:

- login;
- snapshot de pods;
- logs;
- eventos;
- delete namespace.

```text
app/services/circuit_breaker.py
```

Validador de runtime:

- ImagePullBackOff;
- CrashLoopBackOff;
- ErrImagePull;
- OOMKilled;
- eventos criticos;
- restart count;
- exit code;
- padroes de logs de credencial/conexao/runtime.

```text
app/services/deploy_policy.py
```

Politicas:

- detectar segredo em texto claro;
- detectar chaves sensiveis;
- detectar egress;
- bloquear ConfigMap com segredo ou segredo vazio.

```text
app/services/kustomize_overlays.py
```

Gera overlays `dev`, `hom`, `prd` e ingress.

```text
app/web/index.html
app/web/styles.css
app/web/app.js
```

Frontend operacional.

```text
tests/
```

Testes de API, orquestracao, politicas, artifacts, ArgoCD, Harbor, Rancher e confiabilidade.

## 4. Configuracoes obrigatorias

As configuracoes podem vir de `.env` ou das credenciais cadastradas na API do DeployHub. Tokens cadastrados pela API ficam criptografados no banco.

Variaveis base:

```env
DATABASE_URL=postgresql+asyncpg://deployhub:deployhub@postgres:5432/deployhub
KUBEFORGE_URL=http://kubeforge:8000
AUTH_ENABLED=false
AUTH_ADMIN_ROLES=["admin"]
CREDENTIAL_ENCRYPTION_KEY=<chave-32-bytes-ou-config-equivalente>
```

GitLab:

```env
GITLAB_URL=https://gitlab.<dominio>
GITLAB_TOKEN=<usar credencial segura, nao documentar valor>
GITLAB_GROUP_ID=<id-do-grupo>
```

Harbor:

```env
HARBOR_URL=https://harbor.<dominio>
HARBOR_PROJECT=deployhub
HARBOR_ROBOT_USER=<robot-user>
HARBOR_ROBOT_TOKEN=<robot-token>
HARBOR_IMAGE_PULL_SECRET_NAME=harbor-pull-secret
HARBOR_VALIDATE_IMAGE_EXISTS=true
```

ArgoCD:

```env
ARGOCD_URL=https://argocd.<dominio>
ARGOCD_TOKEN=<token-ou-username/password-via-credencial>
ARGOCD_VERIFY_SSL=true
```

Rancher:

```text
Rancher deve ser cadastrado via credencial:
service=rancher
base_url=<url-rancher>
username=<usuario>
password=<senha>
verify_ssl=<true|false>
```

Ingress e rede:

```env
INGRESS_DOMAIN=10.1.7.48.sslip.io
INGRESS_NODE_HOSTNAME=k8s-wk02
KUBERNETES_EGRESS_ALLOW_CIDRS=192.168.204.0/24,192.168.200.231/32
KUBERNETES_EGRESS_ALLOW_TCP_PORTS=<portas-necessarias>
```

Sealed Secrets:

```env
SEALED_SECRETS_ENABLED=true
KUBESEAL_BIN=kubeseal
KUBESEAL_CERT_PATH=/path/to/pub-cert.pem
```

## 5. Credenciais e segredo

Nunca gravar estes valores em Markdown, GitOps, README ou ConfigMap:

- `GITLAB_TOKEN`
- `ARGOCD_TOKEN`
- `HARBOR_ROBOT_TOKEN`
- senha do Rancher
- senha de storage
- tokens de API das aplicacoes
- `DATABASE_PASSWORD`
- qualquer chave contendo `PASS`, `PASSWORD`, `TOKEN`, `SECRET`, `KEY`, `AUTH`, `CREDENTIAL`

Onde gravar:

- credenciais externas do DeployHub: tabela `external_credentials`, criptografada;
- segredo de app Kubernetes: Secret, SealedSecret ou ExternalSecret;
- nunca ConfigMap para valor sensivel.

Regra de ouro:

```text
ConfigMap = configuracao nao sensivel
Secret/SealedSecret/ExternalSecret = segredo
```

## 6. API principal do DeployHub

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
GET    /api/apps/{id}
PATCH  /api/apps/{id}
DELETE /api/apps/{id}
```

Deploy:

```text
GET  /api/apps/{id}/preflight
POST /api/apps/{id}/deploy
GET  /api/apps/{id}/status
GET  /api/apps/{id}/runtime
GET  /api/apps/{id}/observability
GET  /api/apps/{id}/drift
GET  /api/apps/{id}/events
GET  /api/apps/{id}/versions
```

Ciclo de vida:

```text
POST /api/apps/{id}/promote/{env}
POST /api/apps/{id}/rollback/{env}
```

Eventos:

```text
GET /api/events
```

Credenciais:

```text
GET    /api/credentials
PUT    /api/credentials/{service}
DELETE /api/credentials/{service}
```

## 7. Modelo de dados

Aplicacao:

```text
id
name
sid
source_git_url
source_branch
language
framework
detected_port
image_repository
gitops_repo_url
gitlab_project_id
source_gitlab_project_id
kubeforge_session_id
status
created_by
created_at
updated_at
```

Ambiente:

```text
app_id
name: dev|hom|prd
namespace
current_image_tag
argocd_app_name
auto_sync
ingress_host
```

Evento:

```text
app_id
environment
event_type
image_tag
triggered_by
timestamp
status
error_message
git_commit_sha
```

Credencial externa:

```text
service
base_url
config
secrets criptografado
```

## 8. Status e fases

Status/fases usados na operacao:

```text
pending_review      cadastro criado, aguardando preflight/deploy
deploying           orquestracao em execucao
image_pending       build/push ainda nao publicou imagem
image_failed        pipeline falhou ou imagem nao chegou ao Harbor
materialized        GitOps criado/atualizado
cluster_pending     Argo/Kubernetes ainda convergindo
runtime_degraded    pod esta vivo, mas logs/runtime indicam falha real
deployed            app publicada e validada
failed              ultima execucao falhou
```

Regra:

```text
Healthy no Kubernetes nao significa app funcional.
DeployHub so deve marcar deployed quando imagem, Argo, pod e runtime estiverem coerentes.
```

## 9. Fluxo completo de deploy

### 9.1 Cadastro

Usuario informa:

```text
name
sid
source_git_url
source_branch
detected_port opcional
created_by
```

DeployHub cria app como `pending_review`.

### 9.2 Analise KubeForge

DeployHub envia repo/branch para KubeForge.

KubeForge retorna:

```text
session_id
language
framework
port
env_vars
```

DeployHub salva `kubeforge_session_id`.

### 9.3 Preflight

Preflight deve validar:

- GitLab configurado;
- Harbor configurado;
- ArgoCD configurado;
- Rancher disponivel quando necessario;
- app nao esta `deploying`;
- app tem KubeForge session;
- porta detectada ou informada;
- Harbor image validation habilitada;
- egress configurado quando houver dependencia externa;
- variaveis sensiveis nao estao em ConfigMap;
- secrets nao estao em texto claro;
- `$ENV:VAR` referenciado existe no workload.

### 9.4 Geracao de artefatos

Orchestrator chama KubeForge com:

```text
app_name
image
namespace
port
replicas
env
```

KubeForge retorna ZIP com artefatos.

DeployHub separa:

```text
source_files -> app source repo
gitops_files -> GitOps repo
```

### 9.5 Normalizacao Kubernetes

DeployHub aplica:

- runtime adequado;
- perfil de deploy;
- estrategia rolling/canary/blue-green;
- env vars nao sensiveis;
- `nodeSelector` por hostname se configurado;
- `imagePullSecrets`;
- egress allow list em NetworkPolicy;
- `revisionHistoryLimit: 1`;
- probes HTTP corretas;
- ingress;
- Secret/SealedSecret policy.

### 9.6 Source repo e CI

DeployHub commita no source repo:

- `Dockerfile`;
- `.gitlab-ci.yml`;
- `.dockerignore`;
- wrapper Flask quando necessario.

CI gerada usa Kaniko:

- builda imagem;
- publica tag `CI_COMMIT_SHORT_SHA`;
- publica tag `dev`;
- usa `HARBOR_USER` e `HARBOR_TOKEN` como variaveis CI.

### 9.7 Pipeline GitLab

DeployHub espera pipeline:

```text
started -> running -> success
```

Se pipeline falhar:

```text
image_failed
```

### 9.8 Validacao Harbor

Depois do pipeline, DeployHub valida se a tag existe no Harbor.

Problema ja visto:

```text
CERTIFICATE_VERIFY_FAILED
```

Regra:

- respeitar `verify_ssl` da credencial Harbor;
- em laboratorio com CA interna, configurar corretamente a CA ou usar `verify_ssl=false` somente quando aprovado.

### 9.9 GitOps

DeployHub cria/atualiza repo GitOps.

Estrutura:

```text
k8s/
  deployment.yaml
  service.yaml
  configmap.yaml
  ingress.yaml
  kustomization.yaml
overlays/
  dev/kustomization.yaml
  hom/kustomization.yaml
  prd/kustomization.yaml
```

Regra para Kustomize:

```yaml
images:
  - name: harbor.10.1.7.47.sslip.io/deployhub/app
    newName: harbor.10.1.7.47.sslip.io/deployhub/app
    newTag: "b7947056"
```

`newTag` sempre string.

### 9.10 ArgoCD

DeployHub registra repo e faz upsert de app:

```text
dev auto_sync=true
hom auto_sync=false
prd auto_sync=false
```

DEV deve usar:

```text
automated.prune=true
automated.selfHeal=true
syncOptions:
  CreateNamespace=true
  PrunePropagationPolicy=foreground
  RespectIgnoreDifferences=true
ignoreDifferences:
  apps/Deployment /spec/replicas
```

Motivo:

- limpar recursos antigos;
- evitar ImagePullBackOff de ReplicaSet velho;
- permitir HPA alterar replicas sem Argo ficar OutOfSync.

### 9.11 Runtime validation

DeployHub consulta Rancher:

- pods;
- phase;
- ready;
- image;
- restarts;
- events;
- logs.

Circuit breaker deve reprovar:

```text
ImagePullBackOff
ErrImagePull
CrashLoopBackOff
CreateContainerConfigError
CreateContainerError
RunContainerError
OOMKilled
last_exit_code != 0
restart_count > limite
ready_pods abaixo do minimo
event Failed/BackOff/Unhealthy
```

Tambem deve reprovar logs com:

```text
erro api login
the user name or password is incorrect
invalid credentials
authentication failed
unauthorized
connection refused
connection timed out
network is unreachable
no route to host
temporary failure in name resolution
```

## 10. Fluxo de promocao

Promocao deve:

1. validar ambiente origem;
2. obter `current_image_tag`;
3. atualizar overlay alvo;
4. commitar GitOps;
5. registrar evento;
6. permitir Argo sincronizar ambiente alvo.

Regras:

- `dev -> hom`;
- `hom -> prd`;
- PRD exige admin quando auth estiver habilitado;
- nao promover se DEV estiver `runtime_degraded`, `failed`, `image_failed` ou `cluster_pending`.

## 11. Fluxo de rollback

Rollback deve:

1. receber tag;
2. atualizar overlay do ambiente;
3. commitar GitOps;
4. sincronizar Argo quando aplicavel;
5. registrar evento.

Rollback automatico deve ser usado quando:

- smoke test falhar;
- runtime circuit breaker abrir;
- deploy request usar `on_failure=rollback`.

## 12. Fluxo de exclusao

Exclusao ideal:

- remover ArgoCD apps;
- remover namespaces no Rancher/Kubernetes;
- remover repositorio Harbor;
- remover GitOps project;
- remover cadastro local;
- manter logs da operacao quando `verbose=true`.

Se alguma exclusao externa falhar:

- em modo estrito, preservar cadastro local;
- em modo nao estrito, remover local com warnings.

## 13. Incidentes que nao podem repetir

### 13.1 ImagePullBackOff em pod antigo

Sintoma:

```text
container waiting to start: image can't be pulled
```

Causa vista:

- ReplicaSet antigo mantido;
- Argo nao podou recurso antigo;
- imagem antiga nunca existiu no Harbor.

Prevencao:

- `revisionHistoryLimit: 1`;
- Argo prune/selfHeal;
- sync explicito;
- validar tag no Harbor antes de commitar overlay;
- status mostrar imagem real em execucao.

### 13.2 Argo OutOfSync por replica/HPA

Sintoma:

```text
ArgoCD OutOfSync
Deployment replicas divergente
```

Prevencao:

- `ignoreDifferences` para `/spec/replicas`;
- `RespectIgnoreDifferences=true`;
- nao tratar HPA como drift real.

### 13.3 Kustomize newTag numerico

Erro:

```text
json: cannot unmarshal number into Go struct field Image.images.newTag of type string
```

Prevencao:

- gerar `newTag` sempre com aspas;
- teste automatizado para tag numerica.

### 13.4 Harbor SSL

Erro:

```text
CERTIFICATE_VERIFY_FAILED
```

Prevencao:

- HarborClient deve receber `verify_ssl` da credencial Harbor;
- configurar CA interna ou `verify_ssl=false` quando o ambiente exigir;
- nao misturar config de `.env` com credencial cadastrada.

### 13.5 Frontend nao vai junto

Sintoma:

- app sobe sem `index.html`, CSS, JS ou assets.

Causa vista:

- `.dockerignore` gerado podia ser agressivo.

Prevencao:

- `.dockerignore` nao deve excluir `templates`, `static`, `assets`, `css`, `js`, `dist`, `build`;
- ignorar apenas lixo claro: `.git`, `.venv`, `node_modules`, cache, `.env`, logs.

### 13.6 App Healthy mas sem dados

Sintoma:

- `/api/health` 200;
- `/api/data` 200;
- UI com 0, Unknown ou vazia;
- logs mostram falha de login ou dependencia.

Causa vista:

- runtime config nao foi junto;
- ConfigMap gerado com segredo vazio, exemplo `OCEANSTOR_PASS: ""`.

Prevencao:

- bloquear chave sensivel em ConfigMap;
- bloquear valor sensivel vazio;
- exigir Secret/SealedSecret/ExternalSecret;
- runtime circuit breaker por logs.

### 13.7 NetworkError no browser

Sintoma:

```text
TypeError: NetworkError when attempting to fetch resource
```

Diagnostico:

- testar endpoint por fora;
- verificar timeout e latencia;
- checar logs no mesmo horario;
- diferenciar falha de rede real de timeout/transiente.

No incidente testado, `/api/data` respondia 200 em chamadas repetidas, mas demorava 4-5 segundos porque tentava login em dependencias com config errada.

### 13.8 Egress bloqueado

Sintoma:

- pod Healthy;
- chamadas externas falham;
- app retorna 500/502/503 ou dados vazios.

Prevencao:

- detectar targets egress;
- configurar `KUBERNETES_EGRESS_ALLOW_CIDRS`;
- configurar `KUBERNETES_EGRESS_ALLOW_TCP_PORTS`;
- validar DNS, firewall e rota do node.

## 14. Politicas obrigatorias

### 14.1 Segredos

Bloquear:

```yaml
kind: ConfigMap
data:
  API_TOKEN: "..."
  PASSWORD: "..."
  OCEANSTOR_PASS: ""
```

Permitir:

```yaml
kind: Secret
```

Somente se selado ou criado fora do GitOps conforme politica.

Preferido:

```yaml
kind: SealedSecret
```

ou:

```yaml
kind: ExternalSecret
```

### 14.2 GitOps

Nunca commitar:

- senha;
- token;
- `.env` real;
- Secret puro;
- ConfigMap com chave sensivel.

### 14.3 Deploy

Nao marcar `deployed` ate:

- pipeline success;
- imagem no Harbor;
- Argo Synced;
- Health Healthy;
- runtime circuit OK;
- sem blockers.

### 14.4 Status

Se runtime falhar, status deve ser:

```text
runtime_degraded
```

Nao usar `deployed` nesse caso.

## 15. Frontend operacional esperado

Direcao visual:

- dark mode tecnico;
- alta densidade;
- sidebar fixa;
- topbar contextual;
- status strip;
- timeline de deploy;
- terminal/log viewer;
- tabelas compactas;
- painel de blockers.

Telas:

- lista de apps;
- detalhe da aplicacao;
- pipeline/logs;
- eventos/diagnostico;
- credenciais;
- ambientes/promocao/rollback;
- GitOps/status.

Na tela de detalhe, mostrar:

- app selecionada;
- status global;
- Sync;
- Health;
- namespace;
- tag atual;
- imagem em execucao;
- blockers;
- Resource Tree;
- Image Details;
- Target Environment;
- Recent Events.

Na tela de pipeline/logs, mostrar:

- fases;
- build;
- push;
- materialize;
- Argo;
- runtime;
- terminal com eventos, blockers e logs recentes.

## 16. Validacoes automatizadas obrigatorias

Antes do deploy:

- config externa;
- KubeForge session;
- porta;
- secrets;
- egress;
- placeholders `$ENV:VAR`;
- Dockerfile/frontend assets;
- Harbor credential.

Durante o deploy:

- pipeline GitLab;
- tag no Harbor;
- GitOps commit;
- Argo upsert/sync;
- prune/selfHeal.

Depois do deploy:

- HTTP health;
- smoke tests configurados;
- Rancher runtime snapshot;
- eventos K8s;
- logs criticos;
- imagem real em execucao;
- drift.

## 17. Smoke tests recomendados

Payload exemplo:

```json
{
  "validations": {
    "http": [
      {"path": "/api/health", "expect_status": 200, "timeout_seconds": 5},
      {"path": "/api/data", "expect_status": 200, "timeout_seconds": 20}
    ],
    "check_events": true,
    "log_error_pattern": "(ERROR|FATAL|Traceback|unauthorized|invalid credentials)"
  },
  "on_failure": "rollback"
}
```

Para apps frontend simples:

```json
{
  "validations": {
    "http": [
      {"path": "/", "expect_status": 200, "timeout_seconds": 5}
    ],
    "check_events": true
  }
}
```

## 18. Recriacao limpa do DeployHub

### Passo 1 - Preparar ambiente

```powershell
uv sync
Copy-Item .env.example .env
```

Editar `.env` apenas com placeholders seguros localmente. Valores reais devem ir por variavel de ambiente segura ou pela tela/API de credenciais.

### Passo 2 - Subir banco e portal

```powershell
docker compose up --build -d
```

Validar:

```powershell
Invoke-RestMethod http://127.0.0.1:8012/health
```

### Passo 3 - Rodar migrations

O container roda migrations no startup. Para rodar manual:

```powershell
make migrate
```

### Passo 4 - Cadastrar credenciais

Cadastrar:

- GitLab;
- ArgoCD;
- Harbor;
- Rancher.

Usar API ou UI. Nao registrar valor real neste Markdown.

### Passo 5 - Validar health agregado

```powershell
Invoke-RestMethod http://127.0.0.1:8012/api/system/health | ConvertTo-Json -Depth 8
```

Esperado:

```text
gitlab ok
argocd ok
harbor ok
rancher ok
```

### Passo 6 - Criar app de teste

Criar app pequena com:

- `/api/health`;
- Dockerfile simples;
- sem dependencia externa;
- sem segredo.

Fazer deploy DEV e validar:

```text
pipeline success
Harbor tag existe
Argo Synced/Healthy
runtime deployed
```

### Passo 7 - Testar app com segredo

Criar app que referencia `$ENV:APP_SECRET`.

Validar que DeployHub bloqueia se:

- Secret nao existe;
- ConfigMap tenta usar `APP_SECRET`;
- valor esta vazio.

### Passo 8 - Testar app com egress

Criar app que chama IP interno.

Validar:

- preflight mostra egress;
- NetworkPolicy permite CIDR/porta;
- runtime nao retorna erro de conexao.

### Passo 9 - Testar falhas conhecidas

Garantir que o DeployHub bloqueia:

- tag inexistente no Harbor;
- tag numerica sem aspas;
- Secret puro em GitOps;
- ConfigMap com chave sensivel;
- runtime com `invalid credentials`;
- runtime com `connection timed out`;
- pod `ImagePullBackOff`;
- pod `CrashLoopBackOff`.

### Passo 10 - Congelar baseline

So considerar DeployHub recriado quando:

```powershell
uv run ruff check .
uv run pytest -q
docker compose up --build -d dh-portal
Invoke-RestMethod http://127.0.0.1:8012/health
```

Tudo deve passar.

## 19. Checklist de pronto para producao

- [ ] Credenciais externas cadastradas e criptografadas.
- [ ] `.env` sem token real commitado.
- [ ] Health agregado OK.
- [ ] Harbor SSL configurado corretamente.
- [ ] Argo upsert/prune/selfHeal funcionando.
- [ ] `ignoreDifferences` de replicas configurado.
- [ ] `revisionHistoryLimit: 1` aplicado.
- [ ] Kustomize `newTag` sempre string.
- [ ] imagePullSecret configurado.
- [ ] NetworkPolicy egress revisada.
- [ ] Secret scanner ativo.
- [ ] ConfigMap sensivel bloqueado.
- [ ] Sealed Secrets ou External Secrets definido.
- [ ] Runtime circuit breaker ativo.
- [ ] Smoke tests por app suportados.
- [ ] Rollback testado.
- [ ] Delete/cleanup testado.
- [ ] UI mostra blockers de forma clara.
- [ ] Eventos historicos paginados.
- [ ] Testes automatizados verdes.

## 20. Comandos uteis

Rodar testes:

```powershell
uv run pytest -q
```

Lint:

```powershell
uv run ruff check .
```

Corrigir lint simples:

```powershell
uv run ruff check . --fix
```

Subir portal:

```powershell
docker compose up --build -d dh-portal
```

Logs:

```powershell
docker compose logs --tail=200 dh-portal
```

Health:

```powershell
Invoke-RestMethod http://127.0.0.1:8012/health
Invoke-RestMethod http://127.0.0.1:8012/api/system/health | ConvertTo-Json -Depth 8
```

Listar apps:

```powershell
Invoke-RestMethod http://127.0.0.1:8012/api/apps | ConvertTo-Json -Depth 8
```

Status de app:

```powershell
$apps = Invoke-RestMethod http://127.0.0.1:8012/api/apps
$app = @($apps | Where-Object { $_.name -eq "<app-name>" })[0]
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/$($app.id)/status" | ConvertTo-Json -Depth 8
```

Runtime:

```powershell
Invoke-RestMethod "http://127.0.0.1:8012/api/apps/$($app.id)/runtime?environment=dev&tail_lines=500" | ConvertTo-Json -Depth 8
```

## 21. Erros e mensagens conhecidas

### `Image tag not found in Harbor`

Possiveis causas:

- pipeline ainda nao publicou;
- tag errada;
- SSL Harbor falhou;
- credencial Harbor incorreta;
- projeto/repo Harbor errado.

Acao:

- validar pipeline;
- listar tags;
- revisar `verify_ssl`;
- revisar `HARBOR_PROJECT`.

### `json: cannot unmarshal number into Go struct field Image.images.newTag`

Causa:

- `newTag` numerico no YAML.

Acao:

- garantir aspas.

### `ImagePullBackOff`

Causas:

- tag inexistente;
- imagePullSecret ausente;
- pod antigo nao podado;
- registry inacessivel.

Acao:

- validar tag Harbor;
- validar secret no namespace;
- prune/selfHeal;
- revisionHistoryLimit.

### `runtime_degraded`

Causas:

- pod vivo, app quebrada;
- logs com falha de login;
- dependencia externa indisponivel;
- erro de rede;
- env/secret faltando.

Acao:

- abrir blockers;
- revisar logs Rancher;
- revisar Secret/ConfigMap;
- rodar smoke test funcional.

### `OutOfSync`

Causas:

- drift real;
- replicas mudadas por HPA;
- Argo nao respeitando ignoreDifferences.

Acao:

- verificar diff;
- aplicar ignore replicas;
- sync manual se necessario.

## 22. Roadmap recomendado

Prioridade maxima:

1. Preflight inteligente com leitura real de env/secret/egress.
2. SealedSecret/ExternalSecret first-class.
3. Runtime validation obrigatoria para todos os deploys.
4. Smoke tests configuraveis por app.
5. Rollback automatico confiavel.
6. Drift detection real contra cluster.
7. UI de diagnostico com causa raiz, nao somente log bruto.

Depois:

- deploy canary/blue-green real;
- perfis por tecnologia;
- catalogo de templates;
- audit log de usuario;
- RBAC/OIDC;
- notificacao por webhook/chat;
- metricas Prometheus.

## 23. Definicao de sucesso

O DeployHub recriado esta correto quando consegue:

- criar uma app do zero;
- gerar artefatos seguros;
- buildar e publicar imagem;
- criar GitOps;
- sincronizar Argo;
- validar runtime;
- bloquear segredo errado;
- bloquear tag inexistente;
- detectar app quebrada apesar do pod Healthy;
- promover para HOM/PRD somente quando DEV esta confiavel;
- fazer rollback;
- explicar o erro para o operador sem exigir adivinhar pelo Argo.

## 24. Regra final

O DeployHub nao deve ser apenas "um botao de deploy". Ele deve ser um gate de confiabilidade:

```text
Se nao consegue provar que a aplicacao esta funcional, nao deve marcar como deployed.
```
