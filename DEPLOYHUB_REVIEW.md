# DeployHub - Review Técnico Para Outra IA

## Objetivo

Este documento resume apenas o estado e as mudanças feitas no projeto `DeployHub`, para que outra IA consiga revisar a arquitetura, os riscos e os próximos ajustes.

Projeto local:

```text
c:\Users\mscaff\Desktop\deployhub
```

## O Que É O DeployHub

O DeployHub é uma aplicação Python/FastAPI que automatiza o fluxo de deploy de aplicações em Kubernetes.

Fluxo principal:

1. recebe uma aplicação cadastrada;
2. usa KubeForge para gerar artefatos Docker/Kubernetes;
3. cria/atualiza arquivos no projeto fonte no GitLab;
4. dispara pipeline GitLab CI para build da imagem;
5. publica imagem no Harbor;
6. cria/atualiza repositório GitOps;
7. cria/atualiza aplicação no ArgoCD;
8. consulta estado do runtime via Rancher.

## Arquivos Principais

```text
app/services/orchestrator.py
```

Orquestra o deploy de ponta a ponta.

```text
app/services/artifacts.py
```

Normaliza manifests Kubernetes gerados pelo KubeForge.

```text
app/services/argocd_client.py
```

Cliente da API do ArgoCD.

```text
app/services/kustomize_overlays.py
```

Gera overlays Kustomize para `dev`, `hom` e `prd`.

```text
app/api/apps.py
```

Rotas principais da API de aplicações.

```text
app/config.py
```

Configurações via `.env`.

```text
tests/test_orchestrator.py
tests/test_artifacts.py
tests/test_kustomize_overlays.py
```

Testes principais das mudanças.

## Problemas Identificados No DeployHub

### 1. ArgoCD Podia Manter Recursos Antigos

O DeployHub criava aplicação no ArgoCD sem garantir sempre:

- `prune`;
- `selfHeal`;
- sync explícito;
- upsert idempotente.

Risco:

Uma aplicação podia parecer publicada, mas o ArgoCD ainda manter ReplicaSets/pods antigos, inclusive pods em `ImagePullBackOff`.

### 2. `newTag` Do Kustomize Podia Sair Como Número

Quando a tag da imagem parecia numérica, o YAML podia gerar:

```yaml
newTag: 12345
```

O Kustomize espera string:

```yaml
newTag: "12345"
```

Erro observado:

```text
json: cannot unmarshal number into Go struct field Image.images.newTag of type string
```

### 3. Ambientes HOM/PRD Podiam Apontar Para Tags Inexistentes

No bootstrap inicial, overlays `hom` e `prd` podiam apontar para tags como:

```text
:hom
:prd
```

Mas essas tags ainda não existiam no Harbor.

Risco:

ArgoCD tenta puxar imagem inexistente.

### 4. `.dockerignore` Podia Excluir Arquivos Do Frontend

O `.dockerignore` gerado era restritivo demais.

Risco:

Aplicações Flask/static podiam subir sem `index.html`, `js`, `css`, assets ou templates.

### 5. Gunicorn Sync Worker Sofria Com Requests Lentos

O Dockerfile Flask gerado usava worker sync.

Risco:

Requests lentos ou chamadas externas demoradas podiam bloquear workers e causar erros `500`, `502`, `503` ou timeout.

### 6. NetworkPolicy Gerada Podia Bloquear Egress Necessário

Algumas aplicações precisam consultar serviços externos dentro da rede corporativa.

Se o manifest gerado contém `NetworkPolicy` com `policyTypes: Egress`, a saída fica bloqueada exceto pelo que estiver explicitamente permitido.

Risco:

Pod sobe saudável, mas a aplicação não consegue acessar dependências externas.

### 7. Variáveis `$ENV:VAR` Podiam Ficar Sem Configuração

Algumas aplicações usam arquivos de configuração com placeholders:

```text
$ENV:OCEANSTOR_PASS
$ENV:API_TOKEN
$ENV:DATABASE_PASSWORD
```

Antes, o DeployHub publicava a aplicação mesmo se a variável não estivesse presente no Deployment.

Risco:

Aplicação sobe saudável, mas falha em runtime porque tenta usar placeholder literal como senha/token/config.

## Mudanças Feitas No DeployHub

### ArgoCD Upsert + Prune + SelfHeal

Arquivo:

```text
app/services/argocd_client.py
```

Mudanças:

- adicionada função `upsert_application(...)`;
- criação/atualização de app usa `POST /api/v1/applications?upsert=true`;
- `syncPolicy.automated.prune=true`;
- `syncPolicy.automated.selfHeal=true`;
- `syncOptions`:

```text
CreateNamespace=true
PrunePropagationPolicy=foreground
```

Também foi ajustado:

```text
sync(name, prune=True)
```

### Orchestrator Usa Upsert E Sync Explícito

Arquivo:

```text
app/services/orchestrator.py
```

Mudanças:

- troca de `create_application` para `upsert_application`;
- sync explícito depois do upsert;
- sync com prune;
- correção para não sobrescrever `argocd_app_name` de `dev` ao iterar `hom/prd`.

### `revisionHistoryLimit: 1`

Arquivo:

```text
app/services/artifacts.py
```

Função adicionada:

```python
set_kubernetes_deployment_revision_history_limit(files, limit=1)
```

Objetivo:

Evitar acúmulo de ReplicaSets antigos causando confusão no ArgoCD.

### Kustomize `newTag` Sempre String

Arquivo:

```text
app/services/kustomize_overlays.py
```

Mudança:

`newTag` agora é gerado com `json.dumps(str(image_tag))`, garantindo YAML string.

### Overlays Iniciais Usam A Tag Real Do Build

Arquivo:

```text
app/services/orchestrator.py
```

Mudança:

No deploy inicial, os overlays `dev`, `hom` e `prd` recebem a tag real do commit buildado.

Promoções e rollback continuam atualizando a tag do ambiente alvo depois.

### `.dockerignore` Menos Agressivo

Arquivo:

```text
app/services/orchestrator.py
```

O `.dockerignore` gerado passou a ignorar apenas itens óbvios, como:

```text
.git
.venv
venv
__pycache__
node_modules
.env
.env.*
*.log
*.sqlite
```

Ele não bloqueia mais frontend/assets/templates por padrão.

### Gunicorn Com `gthread`

Arquivo:

```text
app/services/orchestrator.py
```

Dockerfile Flask gerado passou a usar:

```text
gunicorn
--worker-class gthread
--threads 8
--timeout 120
```

Objetivo:

Evitar travamento fácil quando a aplicação faz chamadas externas lentas.

### Suporte A `imagePullSecrets`

Arquivos:

```text
app/config.py
app/api/apps.py
app/services/artifacts.py
app/services/orchestrator.py
.env.example
```

Config adicionada:

```env
HARBOR_IMAGE_PULL_SECRET_NAME=
```

Função adicionada:

```python
set_kubernetes_image_pull_secret(files, secret_name)
```

Objetivo:

Permitir que workloads gerados recebam:

```yaml
imagePullSecrets:
  - name: harbor-pull-secret
```

### Egress Configurável Em NetworkPolicy

Arquivos:

```text
app/config.py
app/api/apps.py
app/services/artifacts.py
app/services/orchestrator.py
.env.example
```

Configs adicionadas:

```env
KUBERNETES_EGRESS_ALLOW_CIDRS=
KUBERNETES_EGRESS_ALLOW_TCP_PORTS=
```

Exemplo:

```env
KUBERNETES_EGRESS_ALLOW_CIDRS=192.168.204.0/24,192.168.200.231/32
KUBERNETES_EGRESS_ALLOW_TCP_PORTS=8088
```

Função adicionada:

```python
allow_kubernetes_network_policy_egress(files, cidrs, tcp_ports)
```

Objetivo:

Se a app tiver uma `NetworkPolicy`, o DeployHub pode injetar egress permitido para CIDRs/portas configurados.

### Detecção De `$ENV:VAR`

Arquivos:

```text
app/services/artifacts.py
app/services/orchestrator.py
tests/test_artifacts.py
tests/test_orchestrator.py
```

Funções adicionadas:

```python
find_environment_variable_refs(files)
kubernetes_workload_env_names(files)
set_kubernetes_env_vars(files, env_vars)
```

Comportamento novo:

Se os artefatos contêm:

```text
$ENV:ALGUMA_VARIAVEL
```

o DeployHub verifica se essa variável está declarada no workload Kubernetes ou foi informada no payload `env` do deploy.

Se estiver faltando, o deploy falha cedo com mensagem parecida com:

```text
Application artifacts reference environment variables that are not configured
in the Kubernetes workload: ALGUMA_VARIAVEL.
Provide them in the deploy env payload or define them in the Kubernetes manifests.
```

Objetivo:

Evitar que uma aplicação suba saudável no Kubernetes, mas quebre em runtime por falta de env/secret.

### Injeção De Env Vars Do Payload

Se o deploy recebe:

```json
{
  "env": {
    "MINHA_VARIAVEL": "valor"
  }
}
```

o DeployHub injeta no container do Deployment:

```yaml
env:
  - name: MINHA_VARIAVEL
    value: valor
```

## Testes Executados

Comando:

```powershell
.\.venv\Scripts\pytest.exe -q tests\test_artifacts.py tests\test_orchestrator.py tests\test_kustomize_overlays.py
```

Resultado:

```text
36 passed
```

Lint:

```powershell
.\.venv\Scripts\ruff.exe check app tests
```

Resultado:

```text
All checks passed!
```

Rebuild local:

```powershell
docker compose up --build -d
```

Resultado:

```text
dh-portal iniciado
/api/apps respondendo na porta 8012
```

## Pontos Para Outra IA Revisar

### 1. Segurança De Segredos

Hoje o DeployHub consegue injetar `DeployRequest.env` como env simples no Deployment.

Isso é funcional, mas pode ser inseguro para senhas/tokens.

Sugestão:

- detectar nomes sensíveis como `PASS`, `PASSWORD`, `TOKEN`, `SECRET`, `KEY`;
- exigir Secret/SealedSecret para esses casos;
- não commitar valores sensíveis em texto claro no GitOps.

### 2. SealedSecret / Secret Manager

O projeto já tem suporte a SealedSecret em parte do fluxo.

Revisar se o DeployHub deveria:

- gerar SealedSecret automaticamente para envs marcadas como secretas;
- ou integrar com Vault/External Secrets;
- ou criar Kubernetes Secret via Rancher/cluster API.

### 3. Escopo Do Egress Global

As configs:

```env
KUBERNETES_EGRESS_ALLOW_CIDRS
KUBERNETES_EGRESS_ALLOW_TCP_PORTS
```

são globais.

Revisar se isso deve ser:

- por aplicação;
- por ambiente;
- por template;
- por perfil de deploy.

### 4. Detecção De Placeholders

Hoje o DeployHub detecta:

```text
$ENV:VAR
```

Revisar se deveria detectar também:

```text
${VAR}
$VAR
os.getenv("VAR")
os.environ["VAR"]
process.env.VAR
```

### 5. Preflight Mais Forte

Seria bom o preflight avisar antes do deploy:

- quais env vars a app precisa;
- quais estão faltando;
- quais parecem secretas;
- quais egress externos foram detectados ou precisam ser informados.

### 6. NetworkPolicy

Hoje o DeployHub injeta egress em policies existentes.

Revisar se ele também deveria:

- criar uma NetworkPolicy padrão quando não existir;
- não mexer em NetworkPolicy de apps que já têm policy customizada;
- diferenciar egress de DNS, registry, banco, API externa etc.

### 7. Runtime Validation

Após deploy, o DeployHub poderia validar além de `/api/health`:

- endpoint funcional configurável;
- logs recentes com padrões de erro;
- conectividade a dependências externas;
- eventos de Argo/Kubernetes.

## Pergunta Principal Para Revisão

As mudanças atuais são suficientes para impedir deploys aparentemente saudáveis, mas quebrados por:

- imagem/tag errada;
- Argo sem prune;
- frontend ausente;
- egress bloqueado;
- env vars `$ENV:VAR` faltando;
- workers bloqueados por I/O lento?

Se não, quais proteções faltam no design do DeployHub?
