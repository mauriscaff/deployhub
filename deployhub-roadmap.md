# 🚀 DeployHub — Roadmap de Evolução

> **Visão:** Transformar o DeployHub de executor de deploy em uma plataforma de confiabilidade — um mini ArgoCD + policy engine + platform engineering tool.

---

## 📊 Prioridade por Impacto × Esforço

| # | Feature | Impacto | Esforço | Prioridade |
|---|---------|---------|---------|------------|
| 1 | Validação pós-deploy + rollback automático | 🔴 Alto | 🟡 Médio | ⭐⭐⭐⭐⭐ |
| 2 | Preflight inteligente (env + egress + secrets) | 🔴 Alto | 🟡 Médio | ⭐⭐⭐⭐⭐ |
| 3 | Secrets obrigatórios (sem plaintext) | 🔴 Alto | 🟢 Baixo | ⭐⭐⭐⭐⭐ |
| 4 | Validação de imagem no registry | 🟠 Médio | 🟢 Baixo | ⭐⭐⭐⭐ |
| 5 | Perfis de deploy (padronização) | 🟠 Médio | 🟡 Médio | ⭐⭐⭐⭐ |
| 6 | Smoke tests automáticos por app | 🟠 Médio | 🟡 Médio | ⭐⭐⭐⭐ |
| 7 | Deploy progressivo (canary / blue-green) | 🔴 Alto | 🔴 Alto | ⭐⭐⭐ |
| 8 | Drift detection (diff real vs desejado) | 🟠 Médio | 🟡 Médio | ⭐⭐⭐ |
| 9 | Observabilidade integrada | 🟠 Médio | 🟡 Médio | ⭐⭐⭐ |
| 10 | Detecção automática de tipo de app | 🟡 Baixo | 🟡 Médio | ⭐⭐ |
| 11 | Circuit breaker de deploy | 🟠 Médio | 🟡 Médio | ⭐⭐⭐ |
| 12 | Scanner de secrets no GitOps | 🔴 Alto | 🟢 Baixo | ⭐⭐⭐⭐⭐ |

---

## 🔥 1. Post-Deploy Validation Engine

> *"Deploy só passa se provar que funciona"*

**Problema:** hoje você valida antes (env, tag, etc.), mas não valida **depois** de subir.
**Solução:** criar um engine de validação pós-deploy com rollback automático.

### Fluxo

```
deploy acontece
    └── kubectl rollout status (aguarda rollout completo)
            └── executa validações:
                    ├── HTTP check configurável (/health, /api/test)
                    ├── checagem de logs (regex de erro)
                    ├── eventos do Kubernetes (CrashLoop, OOM, etc.)
                    └── latência básica (tempo de resposta)
                            └── FALHOU? → rollback automático
```

### Implementação

```python
class PostDeployValidator:
    def __init__(self, namespace: str, deployment: str):
        self.namespace = namespace
        self.deployment = deployment

    def wait_rollout(self) -> bool:
        result = subprocess.run(
            ["kubectl", "rollout", "status",
             f"deployment/{self.deployment}", "-n", self.namespace,
             "--timeout=120s"],
            capture_output=True
        )
        return result.returncode == 0

    def check_http(self, url: str, timeout: int = 5) -> dict:
        start = time.time()
        try:
            resp = requests.get(url, timeout=timeout)
            latency = round((time.time() - start) * 1000)
            return {"ok": resp.status_code < 400, "status": resp.status_code, "latency_ms": latency}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def rollback(self):
        subprocess.run([
            "kubectl", "rollout", "undo",
            f"deployment/{self.deployment}", "-n", self.namespace
        ])
```

### Payload de exemplo

```json
{
  "validations": {
    "http": ["/health", "/api/ping"],
    "log_error_pattern": "(ERROR|FATAL|Exception)",
    "max_latency_ms": 500,
    "check_events": true
  },
  "on_failure": "rollback"
}
```

> 💡 **Isso elimina o clássico:** "subiu verde no ArgoCD mas tá quebrado"

---

## 🧠 2. Preflight Inteligente

> *Nível sênior: analisador completo de deploy*

### Output esperado

```
ENV CHECK:
  DATABASE_URL      ❌ missing
  API_TOKEN         🔒 should be secret
  REDIS_HOST        ✅ ok
  APP_VERSION       ✅ ok

EGRESS DETECTED:
  api.internal.company:443
  192.168.1.10:5432
  redis://cache:6379

WARNINGS:
  ⚠️  3 env vars referenciadas no código não encontradas no payload
  ⚠️  Possível credencial exposta em API_TOKEN (valor parece um JWT)
```

### Implementação

```python
SENSITIVE_KEYWORDS = ["PASS", "TOKEN", "SECRET", "KEY", "CREDENTIALS", "AUTH", "PWD"]

def preflight_check(manifest: dict, env_vars: dict) -> dict:
    report = {"env": {}, "egress": [], "warnings": []}
    for key, value in env_vars.items():
        is_sensitive = any(kw in key.upper() for kw in SENSITIVE_KEYWORDS)
        status = "🔒 should be secret" if is_sensitive else "✅ ok"
        report["env"][key] = status
    return report
```

---

## 🔐 3. Secrets de Verdade (Crítico)

**Regra simples:**

```python
SENSITIVE_KEYWORDS = ["PASS", "TOKEN", "SECRET", "KEY", "CREDENTIALS", "AUTH"]

def enforce_secret(name: str, value: str):
    if any(kw in name.upper() for kw in SENSITIVE_KEYWORDS):
        raise ValueError(f"❌ '{name}' deve ser um Kubernetes Secret, não plaintext!")
```

### Opções de integração

| Opção | Complexidade | Recomendação |
|-------|-------------|--------------|
| **Kubernetes Secrets nativos** | 🟢 Baixa | Rápida, converte automático |
| **Sealed Secrets** | 🟡 Média | Criptografa no GitOps |
| **External Secrets Operator** | 🟡 Média | Vault / AWS SSM / GCP Secret Manager |
| **HashiCorp Vault** | 🔴 Alta | Melhor para enterprises |

---

## 🧬 4. Deploy Profiles

> *Diferencial forte: configurações reutilizáveis por tipo de app*

```yaml
# profiles/web-api.yaml
profile: web-api
resources:
  requests: { cpu: "100m", memory: "128Mi" }
  limits:   { cpu: "500m", memory: "512Mi" }
probes:
  liveness:  { path: /health, port: 8080 }
  readiness: { path: /ready,  port: 8080 }
rollout:
  strategy: RollingUpdate
  maxSurge: 1
  maxUnavailable: 0
networkPolicy:
  egress: allow-internal
  ingress: allow-ingress-controller
logging:
  format: json
  level: info
```

### Catálogo de perfis

| Profile | Uso | NetworkPolicy | Strategy |
|---------|-----|---------------|----------|
| `web-api` | APIs REST/gRPC | ingress + egress internal | RollingUpdate |
| `frontend` | SPAs, SSR | ingress only | RollingUpdate |
| `worker` | Processamento async | egress only | RollingUpdate |
| `cronjob` | Jobs agendados | deny-all | Recreate |
| `ml-inference` | Modelos ML | ingress + egress | RollingUpdate (slow) |

---

## 🧪 5. Smoke Tests Automáticos

```json
{
  "tests": [
    { "type": "http", "url": "/health",      "expect_status": 200 },
    { "type": "http", "url": "/api/v1/ping", "expect_body": "pong" },
    { "type": "tcp",  "host": "postgres",    "port": 5432 },
    { "type": "tcp",  "host": "redis",       "port": 6379 }
  ]
}
```

---

## 🔄 6. Deploy Progressivo (Canary / Blue-Green)

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Rollout
spec:
  strategy:
    canary:
      steps:
        - setWeight: 10
        - pause: { duration: "2m" }
        - setWeight: 50
        - pause: { duration: "5m" }
        - setWeight: 100
```

```json
{
  "deploy_strategy": "canary",
  "canary": {
    "steps": [10, 50, 100],
    "pause_between_steps": "2m",
    "auto_promote_on": { "error_rate_below": 0.01 },
    "auto_rollback_on": { "error_rate_above": 0.05 }
  }
}
```

---

## 📦 7. Validação de Imagem no Registry

```python
def validate_image_exists(registry: str, image: str, tag: str, credentials: dict) -> bool:
    url = f"https://{registry}/v2/{image}/manifests/{tag}"
    resp = requests.head(url, auth=(credentials["user"], credentials["pass"]))
    if resp.status_code == 404:
        raise DeployError(f"❌ Imagem {image}:{tag} não encontrada no registry {registry}")
    return resp.status_code == 200
```

**Fluxo atualizado:**
```
payload recebido
    └── valida image:tag no registry  ← NOVO
            └── atualiza overlay GitOps
                    └── deploy
```

---

## 🧱 8. Circuit Breaker de Deploy

```yaml
fail_policy:
  crashloop_backoff: true
  max_restart_count: 3
  max_readiness_failures: 5
  max_oom_events: 2
  min_ready_seconds: 30
  on_breach: rollback  # rollback | alert | pause
```

---

## 🧾 9. Observabilidade Integrada

```json
{
  "deploy_id": "dep-a1b2c3",
  "status": "failed",
  "reason": "CrashLoopBackOff",
  "duration_seconds": 87,
  "rollback_triggered": true,
  "health_checks": {
    "http_health": { "ok": false, "status": 503 },
    "log_errors": true,
    "latency_ms": null
  },
  "logs_excerpt": [
    "[ERROR] Failed to connect to database: connection refused",
    "[FATAL] Shutting down after 3 failed retries"
  ],
  "events": [
    { "reason": "CrashLoopBackOff", "count": 4, "message": "Back-off restarting failed container" }
  ],
  "recommendations": [
    "Verifique DATABASE_URL — possível host inacessível",
    "Considere aumentar initialDelaySeconds nas readiness probes"
  ]
}
```

---

## 🧠 10. Detecção Automática de Tipo de App

```python
DETECTION_RULES = {
    "flask":   {"files": ["app.py", "wsgi.py"],   "suggests": "gunicorn app:app"},
    "fastapi": {"files": ["main.py"],             "suggests": "uvicorn main:app"},
    "node":    {"files": ["package.json"],        "suggests": "npm start"},
    "next":    {"files": ["next.config.js"],      "suggests": "next start"},
    "static":  {"files": ["index.html"],          "suggests": "nginx"},
    "go":      {"files": ["main.go", "go.mod"],   "suggests": "./app"},
    "django":  {"files": ["manage.py"],           "suggests": "gunicorn wsgi:application"},
}
```

---

## 🧯 11. Secret Scanner no GitOps

```python
SECRET_PATTERNS = [
    (r"(?i)(password|passwd|pwd)\s*[:=]\s*\S+",   "Possível senha em plaintext"),
    (r"(?i)(api[_-]?key|apikey)\s*[:=]\s*\S+",    "Possível API key"),
    (r"eyJ[a-zA-Z0-9_-]{10,}",                       "Possível JWT token"),
    (r"AKIA[0-9A-Z]{16}",                             "AWS Access Key"),
    (r"-----BEGIN (RSA|EC|OPENSSH) PRIVATE KEY-----", "Chave privada"),
]
```

**Hook pre-commit:**
```bash
#!/bin/bash
deployhub scan-secrets --staged
if [ $? -ne 0 ]; then
  echo "❌ Secrets detectados. Commit bloqueado."
  exit 1
fi
```

---

## 🧩 12. Drift Detection

```
CHANGES DETECTED (atual → novo):
  📦 image:        myapp:v1.2.0 → myapp:v2.0.0
  🔢 replicas:     2 → 3
  ➕ env added:    API_URL=https://api.new.internal
  ❌ env removed:  LEGACY_FLAG
  💾 memory limit: 256Mi → 512Mi
```

---

## 🗺️ Roadmap de Implementação

### Fase 1 — Fundação (2–3 semanas)
- [ ] Secret scanner (pré-commit + runtime)
- [ ] Validação de imagem no registry
- [ ] Preflight inteligente (env + egress)

### Fase 2 — Confiabilidade (3–4 semanas)
- [ ] Post-Deploy Validation Engine
- [ ] Rollback automático
- [ ] Observabilidade integrada (response enriquecido)

### Fase 3 — Padronização (2–3 semanas)
- [ ] Deploy Profiles (web-api, frontend, worker, cronjob)
- [ ] Smoke tests automáticos por app
- [ ] Circuit breaker de deploy

### Fase 4 — Evolução (4–6 semanas)
- [ ] Deploy progressivo (canary / blue-green)
- [ ] Drift detection
- [ ] Detecção automática de tipo de app

---

## 🎯 Top 5 — Muda o Jogo Imediatamente

| # | Feature | Por quê priorizar |
|---|---------|-------------------|
| ✅ | **Validação pós-deploy + rollback automático** | Elimina deploys quebrados silenciosos |
| ✅ | **Preflight inteligente (env + egress + secrets)** | Shift-left: detecta problemas antes de subir |
| ✅ | **Secrets obrigatórios (sem plaintext)** | Segurança básica inegociável |
| ✅ | **Validação de imagem no registry** | Evita "tag existe no GitOps mas não no Harbor" |
| ✅ | **Perfis de deploy** | Escala e padroniza sem esforço manual |

---

## 🧠 Arquitetura Final

```
┌─────────────────────────────────────────────────────────┐
│                      DeployHub                          │
│                                                         │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  │
│  │   Preflight  │  │    Deploy    │  │  Post-Deploy │  │
│  │   Engine     │→ │   Engine     │→ │  Validator   │  │
│  │  (análise)   │  │  (execução)  │  │  (garantia)  │  │
│  └──────────────┘  └──────────────┘  └──────────────┘  │
│                                                         │
│  ┌──────────────────────────────────────────────────┐   │
│  │          Policy Engine + Observabilidade         │   │
│  │  secrets • circuit breaker • drift • profiles    │   │
│  └──────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────┘
```

> De **"script que faz deploy"** para **plataforma de confiabilidade de deploy**.

---

*Gerado em: 2026-05-02 | DeployHub Roadmap v1.0*
