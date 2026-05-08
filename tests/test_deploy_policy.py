from app.services.deploy_policy import (
    detect_egress_targets,
    plaintext_secret_env_names,
    scan_plaintext_secrets,
    scan_sensitive_configmap_values,
)
from app.services.deploy_profiles import apply_deploy_profile


def test_plaintext_secret_env_names_detects_sensitive_keys() -> None:
    assert plaintext_secret_env_names(
        {
            "DATABASE_URL": "postgres://db",
            "API_TOKEN": "token-value",
            "OCEANSTOR_PASS": "secret-value",
        }
    ) == ["API_TOKEN", "OCEANSTOR_PASS"]


def test_secret_scanner_finds_plaintext_secret_in_gitops_yaml() -> None:
    findings = scan_plaintext_secrets(
        {"k8s/configmap.yaml": b"apiVersion: v1\ndata:\n  password: supersecretvalue\n"}
    )

    assert len(findings) == 1
    assert findings[0].path == "k8s/configmap.yaml"


def test_sensitive_configmap_scanner_blocks_empty_runtime_secret() -> None:
    findings = scan_sensitive_configmap_values(
        {
            "k8s/configmap.yaml": (
                b"apiVersion: v1\n"
                b"kind: ConfigMap\n"
                b"data:\n"
                b"  OCEANSTOR_PASS: \"\"\n"
            )
        }
    )

    assert len(findings) == 1
    assert findings[0].path == "k8s/configmap.yaml"
    assert "OCEANSTOR_PASS" in findings[0].reason


def test_detect_egress_targets_from_artifacts() -> None:
    targets = detect_egress_targets(
        {
            "app.py": (
                b"URL='https://api.internal.example:8443/v1'\n"
                b"STORAGE='192.168.204.10:8088'\n"
            )
        }
    )

    assert "https://api.internal.example:8443/v1" in targets
    assert "192.168.204.10:8088" in targets


def test_apply_deploy_profile_adds_resources_and_rolling_strategy() -> None:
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

    profiled = apply_deploy_profile(files, "web-api")
    text = profiled["k8s/deployment.yaml"].decode("utf-8")

    assert "resources:" in text
    assert "requests:" in text
    assert "strategy:" in text
    assert "maxUnavailable: 0" in text
