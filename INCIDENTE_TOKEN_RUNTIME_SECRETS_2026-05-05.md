# Incidente: DeployHub pedindo token/secret indevido

Data: 2026-05-05

## Resumo

A aplicacao nao estava pedindo token para login no DeployHub. A autenticacao local estava desabilitada em `.env`:

```env
AUTH_ENABLED=false
```

O pedido de "Token" vinha do fluxo de credenciais/runtime secrets. O bug principal era que a UI pegava todas as variaveis de ambiente detectadas pelo KubeForge e criava a aplicacao marcando todas como `required_secrets`.

Isso fazia variaveis comuns como `DASHBOARD_HOST`, `DASHBOARD_PORT` e `DASHBOARD_DEBUG` virarem "secrets obrigatorios", travando o preflight e pedindo valores antes do deploy.

## Estado das integracoes

Foi verificado via API local:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8012/api/system/health'
```

Resultado observado:

- `kubeforge`: ok
- `gitlab`: ok
- `argocd`: ok
- `harbor`: ok
- `rancher`: ok

As credenciais externas estavam cadastradas no banco para:

- GitLab
- ArgoCD
- Harbor
- Rancher

Nenhum token real foi escrito neste arquivo.

## App afetado

Aplicacao atual:

- Nome: `newao`
- ID: `e6745185-dbfe-4d8b-b75d-da02fed19deb`
- Branch: `main`
- Porta detectada: `5000`

Antes da correcao, o contrato tinha:

```json
"required_secrets": [
  "DASHBOARD_DEBUG",
  "DASHBOARD_HOST",
  "DASHBOARD_PORT",
  "OCEANSTOR_PASS"
]
```

Depois da correcao aplicada no contrato do app atual:

```json
"env": {
  "DASHBOARD_PORT": "5000",
  "DASHBOARD_HOST": "0.0.0.0",
  "DASHBOARD_DEBUG": "false"
},
"required_secrets": [
  "OCEANSTOR_PASS"
]
```

O unico secret restante e `OCEANSTOR_PASS`, porque o nome indica senha real (`PASS`). Nao foi preenchido valor falso para ele.

## Arquivos alterados

### `app/web/app.js`

Mudancas:

- Adicionada funcao `isSensitiveEnvKey`.
- A criacao de app a partir da analise agora separa:
  - env vars comuns em `deploy_contract.env`;
  - env vars sensiveis em `deploy_contract.required_secrets`.
- `DASHBOARD_PORT` recebe a porta detectada quando possivel.
- Corrigido bug de UI em que `selectedAppId` continuava apontando para app deletado.

Trechos relevantes:

```js
function isSensitiveEnvKey(key) {
  const normalized = String(key || "").toUpperCase().replaceAll("-", "_");
  return [
    "PASS",
    "PASSWORD",
    "PASSWD",
    "PWD",
    "TOKEN",
    "SECRET",
    "API_KEY",
    "APIKEY",
    "PRIVATE_KEY",
    "CREDENTIAL",
    "AUTH",
  ].some((marker) => normalized.includes(marker));
}
```

```js
const envVars = Array.from(new Set(state.lastAnalysis.env_vars || [])).sort();
const requiredSecrets = envVars.filter(isSensitiveEnvKey);
const runtimeEnv = Object.fromEntries(
  envVars
    .filter((key) => !isSensitiveEnvKey(key))
    .map((key) => [key, key.endsWith("_PORT") && port ? String(port) : ""]),
);
```

### `app/web/index.html`

Mudanca:

- Atualizado o cache-buster do JS para forcar o navegador a carregar o arquivo corrigido:

```html
<script src="/assets/app.js?v=20260505-ui11"></script>
```

### `tests/test_frontend.py`

Testes adicionados:

- `test_frontend_classifies_only_sensitive_env_vars_as_required_secrets`
- `test_frontend_resets_deleted_selected_app_id`

## Comandos executados

Verificacao das credenciais:

```powershell
Invoke-RestMethod http://127.0.0.1:8012/api/credentials
```

Verificacao de saude:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8012/api/system/health'
```

Consulta do preflight do app:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8012/api/apps/e6745185-dbfe-4d8b-b75d-da02fed19deb/preflight'
```

Atualizacao do contrato do app atual:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8012/api/apps/e6745185-dbfe-4d8b-b75d-da02fed19deb/contract' -Method PUT -ContentType 'application/json' -Body $body
```

Testes:

```powershell
uv run pytest -q tests\test_frontend.py
```

Resultado:

```text
6 passed
```

## Estado final observado

O preflight do app `newao` passou a bloquear somente por:

```text
Missing runtime Secret values for newao-runtime-secret: OCEANSTOR_PASS.
```

Isso e esperado enquanto `OCEANSTOR_PASS` nao tiver valor cadastrado como runtime secret ou enquanto o contrato exigir esse secret.

## Observacoes

- O projeto nesta pasta nao parece estar dentro de um repositorio Git valido no momento da verificacao: `git status` retornou `fatal: not a git repository`.
- Nenhum valor real de token, senha, secret ou chave foi incluido neste arquivo.
- A aplicacao local estava acessivel em `http://127.0.0.1:8012`.
