from app.services.artifacts import (
    allow_kubernetes_network_policy_egress,
    allow_kubernetes_network_policy_ingress,
    ensure_kustomization_resource,
    find_environment_variable_refs,
    json_password_values,
    kubernetes_secret_env_ref_names,
    kubernetes_workload_env_names,
    move_json_password_values_to_env_refs,
    move_sensitive_configmap_keys_to_secret_refs,
    normalize_kubernetes_deployment_runtime,
    normalize_kubernetes_http_probe_paths,
    set_kubernetes_deployment_node_hostname,
    set_kubernetes_deployment_revision_history_limit,
    set_kubernetes_env_vars,
    set_kubernetes_image_pull_secret,
    set_kubernetes_runtime_secret_manifest,
    set_kubernetes_secret_env_refs,
)


def test_normalize_kubernetes_security_contexts_adds_run_as_user() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      securityContext:
        runAsGroup: 1001
      containers:
        - name: app
          securityContext:
            runAsGroup: 1001
"""
    }

    normalized = normalize_kubernetes_deployment_runtime(files)

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "runAsGroup: 1001" in text
    assert text.count("runAsUser: 1001") == 2


def test_normalize_kubernetes_deployment_runtime_pulls_dev_images_always() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
          imagePullPolicy: IfNotPresent
"""
    }

    normalized = normalize_kubernetes_deployment_runtime(files)

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "imagePullPolicy: Always" in text


def test_normalize_kubernetes_deployment_runtime_allows_app_writes() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
          securityContext:
            readOnlyRootFilesystem: true
"""
    }

    normalized = normalize_kubernetes_deployment_runtime(files)

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "readOnlyRootFilesystem: false" in text


def test_normalize_kubernetes_http_probe_paths_updates_health_path() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          livenessProbe:
            httpGet:
              path: /health
              port: http
          readinessProbe:
            httpGet:
              path: /health
              port: http
"""
    }

    normalized = normalize_kubernetes_http_probe_paths(files, "/api/health")

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert text.count("path: /api/health") == 2


def test_set_kubernetes_deployment_node_hostname_adds_node_selector() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
"""
    }

    normalized = set_kubernetes_deployment_node_hostname(files, "k8s-wk02")

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "nodeSelector:" in text
    assert "kubernetes.io/hostname: k8s-wk02" in text


def test_set_kubernetes_image_pull_secret_adds_pull_secret() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
"""
    }

    normalized = set_kubernetes_image_pull_secret(files, "harbor-pull-secret")

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "imagePullSecrets:" in text
    assert "name: harbor-pull-secret" in text


def test_set_kubernetes_image_pull_secret_preserves_existing_pull_secret() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      imagePullSecrets:
        - name: existing-secret
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
"""
    }

    normalized = set_kubernetes_image_pull_secret(files, "harbor-pull-secret")

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "name: existing-secret" in text
    assert "name: harbor-pull-secret" in text


def test_find_environment_variable_refs_detects_env_placeholders() -> None:
    refs = find_environment_variable_refs(
        {
            "config.json": b'{"password": "$ENV:OCEANSTOR_PASS"}',
            "README.md": b"$ENV:OTHER_TOKEN",
        }
    )

    assert refs == {"OCEANSTOR_PASS", "OTHER_TOKEN"}


def test_move_json_password_values_to_env_refs_migrates_shared_password() -> None:
    files = {
        "config.json": b"""{
  "storages": {
    "s1570": {"user": "dashboard", "pass": "real-storage-pass"},
    "s1571": {"user": "dashboard", "pass": "real-storage-pass"}
  }
}"""
    }

    normalized, values = move_json_password_values_to_env_refs(files)

    assert values == {"APP_PASSWORD": "real-storage-pass"}
    text = normalized["config.json"].decode("utf-8")
    assert "real-storage-pass" not in text
    assert text.count("$ENV:APP_PASSWORD") == 2


def test_move_json_password_values_to_env_refs_ignores_ambiguous_passwords() -> None:
    files = {
        "config.json": b"""{
  "storages": {
    "s1570": {"pass": "first-pass"},
    "s1571": {"pass": "second-pass"}
  }
}"""
    }

    normalized, values = move_json_password_values_to_env_refs(files)

    assert values == {}
    assert normalized == files


def test_move_json_password_values_to_env_refs_rewrites_ambiguous_when_allowed() -> None:
    files = {
        "config.json": b"""{
  "storages": {
    "s1570": {"pass": "first-pass"},
    "s1571": {"pass": "second-pass"}
  }
}"""
    }

    normalized, values = move_json_password_values_to_env_refs(
        files,
        allow_ambiguous=True,
    )

    assert values == {}
    text = normalized["config.json"].decode("utf-8")
    assert "first-pass" not in text
    assert "second-pass" not in text
    assert text.count("$ENV:APP_PASSWORD") == 2


def test_json_password_values_collects_nested_passwords() -> None:
    values = json_password_values(
        {
            "config.json": b"""{
  "storages": [
    {"pass": "first-pass"},
    {"credentials": {"password": "second-pass"}}
  ]
}"""
        }
    )

    assert values == {"first-pass", "second-pass"}


def test_set_kubernetes_env_vars_adds_env_to_workload_containers() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
"""
    }

    normalized = set_kubernetes_env_vars(files, {"OCEANSTOR_PASS": "secret"})

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "name: OCEANSTOR_PASS" in text
    assert "value: secret" in text
    assert kubernetes_workload_env_names(normalized) == {"OCEANSTOR_PASS"}


def test_move_sensitive_configmap_keys_to_secret_refs() -> None:
    files = {
        "k8s/configmap.yaml": b"""apiVersion: v1
kind: ConfigMap
metadata:
  name: app-config
data:
  OCEANSTOR_HOST: 192.168.204.10
  OCEANSTOR_PASS: ""
""",
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
          envFrom:
            - configMapRef:
                name: app-config
""",
    }

    normalized = move_sensitive_configmap_keys_to_secret_refs(files, "app-runtime-secret")

    configmap = normalized["k8s/configmap.yaml"].decode("utf-8")
    deployment = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "OCEANSTOR_HOST" in configmap
    assert "OCEANSTOR_PASS" not in configmap
    assert "name: OCEANSTOR_PASS" in deployment
    assert "secretKeyRef:" in deployment
    assert "name: app-runtime-secret" in deployment
    assert "key: OCEANSTOR_PASS" in deployment


def test_set_kubernetes_secret_env_refs_adds_secret_key_refs() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
"""
    }

    normalized = set_kubernetes_secret_env_refs(
        files,
        {"OCEANSTOR_PASS"},
        "app-runtime-secret",
    )

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "name: OCEANSTOR_PASS" in text
    assert "secretKeyRef:" in text
    assert "name: app-runtime-secret" in text
    assert kubernetes_secret_env_ref_names(normalized, "app-runtime-secret") == {
        "OCEANSTOR_PASS"
    }


def test_set_kubernetes_runtime_secret_manifest_adds_secret_and_kustomization() -> None:
    files = {
        "k8s/kustomization.yaml": b"resources:\n  - deployment.yaml\n",
    }

    normalized = set_kubernetes_runtime_secret_manifest(
        files,
        "app-runtime-secret",
        {"VCENTER_PASS": "secret-value"},
    )

    secret = normalized["k8s/runtime-secret.yaml"].decode("utf-8")
    kustomization = normalized["k8s/kustomization.yaml"].decode("utf-8")
    assert "kind: Secret" in secret
    assert "name: app-runtime-secret" in secret
    assert "VCENTER_PASS: secret-value" in secret
    assert "runtime-secret.yaml" in kustomization


def test_set_kubernetes_deployment_revision_history_limit() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  revisionHistoryLimit: 10
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
"""
    }

    normalized = set_kubernetes_deployment_revision_history_limit(files, limit=1)

    text = normalized["k8s/deployment.yaml"].decode("utf-8")
    assert "revisionHistoryLimit: 1" in text


def test_allow_kubernetes_network_policy_egress_adds_cidr_ports() -> None:
    files = {
        "k8s/networkpolicy.yaml": b"""apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
spec:
  podSelector:
    matchLabels:
      app: demo
  policyTypes:
    - Ingress
  ingress: []
"""
    }

    normalized = allow_kubernetes_network_policy_egress(
        files,
        ("192.168.204.0/24", "192.168.200.231/32"),
        (8088,),
    )

    text = normalized["k8s/networkpolicy.yaml"].decode("utf-8")
    assert "Egress" in text
    assert "cidr: 192.168.204.0/24" in text
    assert "cidr: 192.168.200.231/32" in text
    assert "port: 8088" in text


def test_allow_kubernetes_network_policy_ingress_removes_blocking_ingress_rules() -> None:
    files = {
        "k8s/networkpolicy.yaml": b"""apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
spec:
  podSelector:
    matchLabels:
      app: newao
  policyTypes:
    - Ingress
    - Egress
  ingress:
    - from:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: ingress-nginx
      ports:
        - protocol: TCP
          port: 5000
  egress:
    - to:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: kube-system
      ports:
        - protocol: UDP
          port: 53
""",
    }

    normalized = allow_kubernetes_network_policy_ingress(files)

    text = normalized["k8s/networkpolicy.yaml"].decode("utf-8")
    assert "ingress-nginx" not in text
    assert "Ingress" not in text
    assert "Egress" in text
    assert "kube-system" in text


def test_ensure_kustomization_resource_adds_missing_ingress() -> None:
    files = {
        "k8s/kustomization.yaml": b"""apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - deployment.yaml
  - service.yaml
""",
        "k8s/ingress.yaml": b"kind: Ingress\n",
    }

    normalized = ensure_kustomization_resource(
        files,
        "k8s/kustomization.yaml",
        "ingress.yaml",
    )

    assert b"- ingress.yaml" in normalized["k8s/kustomization.yaml"]
