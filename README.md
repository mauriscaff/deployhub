# DeployHub

Portal interno de GitOps automatizado: da URL do repositório ao deploy em Kubernetes.

## Desenvolvimento local

```powershell
uv sync
Copy-Item .env.example .env
make run
```

Healthcheck:

```powershell
curl http://localhost:8000/health
```

## Primeiro fluxo implementado

- `GET /health`
- `POST /api/analyze`
- `GET /api/apps`
- `GET /api/apps/summary`
- `POST /api/apps`
- `GET /api/apps/{id}`
- `PATCH /api/apps/{id}`
- `DELETE /api/apps/{id}`
- `GET /api/apps/{id}/preflight`
- `POST /api/apps/{id}/deploy`
- `GET /api/apps/{id}/status`
- `GET /api/apps/{id}/events`
- `GET /api/apps/{id}/versions`
- `POST /api/apps/{id}/promote/{env}`
- `POST /api/apps/{id}/rollback/{env}`
- `GET /api/system/health`
- `GET /api/events`
- `GET /api/credentials`
- `PUT /api/credentials/{service}`
- `DELETE /api/credentials/{service}`

O endpoint de análise recebe uma URL Git e encaminha para o KubeForge.

A listagem de aplicações aceita filtros úteis para operação:

```powershell
curl "http://localhost:8012/api/apps?q=billing"
curl "http://localhost:8012/api/apps?status=pending_review&created_by=mauri"
curl "http://localhost:8012/api/apps?page=1&page_size=25"
```

Resumo operacional para dashboards:

```powershell
curl http://localhost:8012/api/apps/summary
```

Histórico de eventos com filtros e paginação:

```powershell
curl "http://localhost:8012/api/apps/{id}/events?event_type=deploy&status=failed&page=1&page_size=25"
curl "http://localhost:8012/api/events?event_type=deploy&status=failed&page=1&page_size=25"
```

Exemplos manuais de chamadas ficam em:

```text
docs/api.http
```

## Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up --build
```

O container roda migrations automaticamente antes de iniciar o Uvicorn.
No Compose local, o portal web fica em `http://localhost:8012` e a API fica sob `/api`.

Comandos úteis:

```powershell
make migrate
make compose-up
make compose-logs
```

## Sealed Secrets

O DeployHub exige Sealed Secrets para GitOps. Qualquer `kind: Secret` puro gerado pelo
KubeForge ou pelo próprio DeployHub é bloqueado antes do commit no repositório GitOps.
Quando há um sealer configurado, o backend chama `kubeseal --format yaml` automaticamente
e só permite seguir se a saída for `kind: SealedSecret`.

Disponibilize o binário `kubeseal` no container e configure:

```env
KUBESEAL_BIN=kubeseal
KUBESEAL_CERT_PATH=/path/to/pub-cert.pem
```

`SEALED_SECRETS_ENABLED` é mantido apenas por compatibilidade e não libera Secret puro.

## Auth Interno

Até entrar OIDC, o backend suporta um modo simples por cabeçalhos internos:

```env
AUTH_ENABLED=true
AUTH_ADMIN_ROLES=["admin"]
```

Headers esperados:

```text
X-DeployHub-User: mauri
X-DeployHub-Role: developer
```

Operações em PRD exigem papel admin.

## Healthcheck Operacional

O backend expõe um healthcheck agregado para validar configuração e conectividade externa:

```powershell
curl http://localhost:8012/api/system/health
```

Status geral:

```text
ok        -> todas as dependências responderam
degraded  -> alguma dependência falhou ou está sem configuração
```

Valores placeholder do `.env.example`, como `*.example.com` e `placeholder`, aparecem como
`missing_config`. Para validar integrações reais, substitua:

```text
GITLAB_URL
GITLAB_TOKEN
GITLAB_GROUP_ID
ARGOCD_URL
ARGOCD_TOKEN
HARBOR_URL
HARBOR_ROBOT_USER
HARBOR_ROBOT_TOKEN
HARBOR_IMAGE_PULL_SECRET_NAME
```

Também é possível cadastrar credenciais via API. Os tokens são criptografados no banco e nunca
retornam nas respostas:

```text
PUT /api/credentials/gitlab
PUT /api/credentials/argocd
PUT /api/credentials/harbor
PUT /api/credentials/rancher
```

Para validar se um token cadastrado ou vindo do `.env` ainda é aceito pela API externa:

```text
GET /api/credentials/gitlab/verify
GET /api/credentials/argocd/verify
GET /api/credentials/harbor/verify
```

O DeployHub também executa essa validação antes de iniciar deploy. Se GitLab, ArgoCD ou Harbor
retornarem token inválido/expirado, o deploy é bloqueado antes de gerar manifests ou commits e um
evento `credential_validation` é registrado com instrução de renovação via `PUT /api/credentials/*`
ou atualização das variáveis no `.env`.

GitLab ainda exige `Personal Access Token` e `group_id` para automação de criação/commit de repos.
Usuário/senha do root pode ser útil para acessar a UI, mas não substitui o token da API.

Se o projeto Harbor for privado, crie um secret Docker Registry em cada namespace alvo
(`{sid}-dev`, `{sid}-hom`, `{sid}-prd`) e configure `HARBOR_IMAGE_PULL_SECRET_NAME` com esse
nome. O DeployHub referencia esse secret nos manifests para que o Kubernetes consiga puxar as
imagens do Harbor sem gravar token puro no GitOps.

## Preflight de Deploy

Antes de disparar deploy, o backend consegue validar se a aplicação e as integrações mínimas estão
prontas:

```powershell
curl http://localhost:8012/api/apps/{id}/preflight
```

A resposta indica:

```text
ready          -> pode seguir para deploy
missing_config -> variáveis/credenciais externas ausentes
blockers       -> problemas da aplicação que bloqueiam deploy
warnings       -> pontos que o usuário deve revisar
```

## Remoção Local

Para limpar uma aplicação cadastrada no DeployHub:

```powershell
curl -X DELETE http://localhost:8012/api/apps/{id}
```

Essa ação remove registros locais da aplicação, ambientes e eventos. Ela não apaga repositórios,
imagens ou aplicações já criadas fora do DeployHub.
"# deployhub" 
