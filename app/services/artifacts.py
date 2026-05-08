import json
import re
from io import BytesIO
from zipfile import BadZipFile, ZipFile

import yaml

from app.services.deploy_policy import is_sensitive_key

ENVIRONMENT_REF_RE = re.compile(r"\$ENV:([A-Za-z_][A-Za-z0-9_]*)")


class ArtifactError(ValueError):
    pass


class UnsafeSecretError(ArtifactError):
    pass


def extract_zip_files(zip_bytes: bytes) -> dict[str, bytes]:
    try:
        with ZipFile(BytesIO(zip_bytes)) as archive:
            files = {}
            for info in archive.infolist():
                if info.is_dir():
                    continue
                path = _safe_path(info.filename)
                files[path] = archive.read(info)
            return files
    except BadZipFile as exc:
        raise ArtifactError("KubeForge returned an invalid ZIP archive.") from exc


def reject_plain_kubernetes_secrets(files: dict[str, bytes]) -> None:
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue

        text = content.decode("utf-8", errors="ignore")
        if _looks_like_plain_secret(text):
            raise UnsafeSecretError(
                f"Refusing to commit plain Kubernetes Secret generated at '{path}'."
            )


def normalize_kubernetes_deployment_runtime(files: dict[str, bytes]) -> dict[str, bytes]:
    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if isinstance(document, dict):
                changed = _normalize_security_context(document) or changed
                changed = _normalize_image_pull_policy(document) or changed
                changed = _normalize_writable_application_filesystem(document) or changed
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def normalize_kubernetes_security_contexts(files: dict[str, bytes]) -> dict[str, bytes]:
    return normalize_kubernetes_deployment_runtime(files)


def find_environment_variable_refs(files: dict[str, bytes]) -> set[str]:
    refs: set[str] = set()
    for content in files.values():
        text = content.decode("utf-8", errors="ignore")
        refs.update(ENVIRONMENT_REF_RE.findall(text))
    return refs


def move_json_password_values_to_env_refs(
    files: dict[str, bytes],
    env_name: str = "APP_PASSWORD",
    *,
    allow_ambiguous: bool = False,
) -> tuple[dict[str, bytes], dict[str, str]]:
    values = json_password_values(files)
    if len(values) != 1 and not allow_ambiguous:
        return files, {}

    secret_value = next(iter(values)) if len(values) == 1 else None
    normalized = dict(files)
    changed_any = False
    replacement = f"$ENV:{env_name}"
    for path, content in files.items():
        if not path.replace("\\", "/").lower().endswith(".json"):
            continue
        try:
            document = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        changed = _replace_json_password_values(document, replacement)
        if changed:
            normalized[path] = json.dumps(
                document,
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            changed_any = True

    if not changed_any:
        return files, {}
    return normalized, {env_name: secret_value} if secret_value is not None else {}


def json_password_values(files: dict[str, bytes]) -> set[str]:
    values: set[str] = set()
    for path, content in files.items():
        if not path.replace("\\", "/").lower().endswith(".json"):
            continue
        try:
            document = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        _collect_json_password_values(document, values)
    return values


def kubernetes_workload_env_names(files: dict[str, bytes]) -> set[str]:
    names: set[str] = set()
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        for document in documents:
            if isinstance(document, dict):
                names.update(_workload_env_names(document))
    return names


def kubernetes_secret_env_ref_names(
    files: dict[str, bytes],
    secret_name: str | None = None,
) -> set[str]:
    names: set[str] = set()
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        for document in documents:
            if isinstance(document, dict):
                names.update(_workload_secret_env_ref_names(document, secret_name))
    return names


def set_kubernetes_env_vars(
    files: dict[str, bytes],
    env_vars: dict[str, str],
) -> dict[str, bytes]:
    if not env_vars:
        return files

    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if isinstance(document, dict):
                changed = _set_workload_env_vars(document, env_vars) or changed
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def set_kubernetes_secret_env_refs(
    files: dict[str, bytes],
    env_names: set[str] | list[str] | tuple[str, ...],
    secret_name: str,
) -> dict[str, bytes]:
    names = {str(name) for name in env_names if str(name).strip()}
    if not names:
        return files

    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if isinstance(document, dict):
                changed = _set_workload_secret_env_refs(document, names, secret_name) or changed
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def move_sensitive_configmap_keys_to_secret_refs(
    files: dict[str, bytes],
    secret_name: str,
) -> dict[str, bytes]:
    sensitive_names = _sensitive_configmap_keys(files)
    if not sensitive_names:
        return files

    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if not isinstance(document, dict):
                continue
            changed = _remove_sensitive_configmap_keys(document, sensitive_names) or changed
            changed = (
                _set_workload_secret_env_refs(document, sensitive_names, secret_name)
                or changed
            )
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def normalize_kubernetes_http_probe_paths(
    files: dict[str, bytes],
    probe_path: str | None,
) -> dict[str, bytes]:
    if not probe_path:
        return files

    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if isinstance(document, dict):
                changed = _normalize_http_probe_path(document, probe_path) or changed
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def set_kubernetes_deployment_node_hostname(
    files: dict[str, bytes],
    hostname: str | None,
) -> dict[str, bytes]:
    if not hostname:
        return files

    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if isinstance(document, dict):
                changed = _set_deployment_node_hostname(document, hostname) or changed
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def set_kubernetes_image_pull_secret(
    files: dict[str, bytes],
    secret_name: str | None,
) -> dict[str, bytes]:
    if not secret_name:
        return files

    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if isinstance(document, dict):
                changed = _set_image_pull_secret(document, secret_name) or changed
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def allow_kubernetes_network_policy_egress(
    files: dict[str, bytes],
    cidrs: tuple[str, ...],
    tcp_ports: tuple[int, ...],
) -> dict[str, bytes]:
    if not cidrs or not tcp_ports:
        return files

    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if isinstance(document, dict):
                changed = (
                    _allow_network_policy_egress(document, cidrs, tcp_ports)
                    or changed
                )
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def allow_kubernetes_network_policy_ingress(
    files: dict[str, bytes],
) -> dict[str, bytes]:
    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if isinstance(document, dict):
                changed = _allow_network_policy_ingress(document) or changed
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def ensure_kustomization_resource(
    files: dict[str, bytes],
    kustomization_path: str,
    resource_path: str,
) -> dict[str, bytes]:
    content = files.get(kustomization_path)
    if content is None:
        return files
    try:
        document = yaml.safe_load(content.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError):
        return files
    if not isinstance(document, dict):
        return files
    resources = document.get("resources")
    if not isinstance(resources, list):
        resources = []
    if resource_path in resources:
        return files
    document["resources"] = [*resources, resource_path]
    normalized = dict(files)
    normalized[kustomization_path] = yaml.safe_dump(
        document,
        sort_keys=False,
    ).encode("utf-8")
    return normalized


def set_kubernetes_runtime_secret_manifest(
    files: dict[str, bytes],
    secret_name: str,
    values: dict[str, str],
    *,
    path: str = "k8s/runtime-secret.yaml",
) -> dict[str, bytes]:
    secret_values = {key: value for key, value in sorted(values.items()) if key.strip()}
    if not secret_name or not secret_values:
        return files

    document = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {
            "name": secret_name,
            "labels": {
                "app.kubernetes.io/managed-by": "deployhub",
            },
        },
        "type": "Opaque",
        "stringData": secret_values,
    }
    normalized = dict(files)
    normalized[path] = yaml.safe_dump(document, sort_keys=False).encode("utf-8")
    kustomization_path = "/".join([*path.split("/")[:-1], "kustomization.yaml"])
    if kustomization_path not in normalized:
        normalized[kustomization_path] = b"resources: []\n"
    return ensure_kustomization_resource(normalized, kustomization_path, path.split("/")[-1])


def _normalize_security_context(node: object) -> bool:
    changed = False
    if isinstance(node, dict):
        security_context = node.get("securityContext")
        if (
            isinstance(security_context, dict)
            and "runAsGroup" in security_context
            and "runAsUser" not in security_context
        ):
            security_context["runAsUser"] = security_context["runAsGroup"]
            changed = True
        for value in node.values():
            changed = _normalize_security_context(value) or changed
    elif isinstance(node, list):
        for item in node:
            changed = _normalize_security_context(item) or changed
    return changed


def _normalize_http_probe_path(document: dict, probe_path: str) -> bool:
    if document.get("kind") != "Deployment":
        return False

    pod_spec = (
        document.get("spec", {})
        .get("template", {})
        .get("spec", {})
    )
    if not isinstance(pod_spec, dict):
        return False

    changed = False
    containers = pod_spec.get("containers", [])
    if not isinstance(containers, list):
        return False
    for container in containers:
        if not isinstance(container, dict):
            continue
        for probe_name in ("livenessProbe", "readinessProbe"):
            probe = container.get(probe_name)
            if not isinstance(probe, dict):
                continue
            http_get = probe.get("httpGet")
            if not isinstance(http_get, dict):
                continue
            if http_get.get("path") == "/health":
                http_get["path"] = probe_path
                changed = True
    return changed


def _set_deployment_node_hostname(document: dict, hostname: str) -> bool:
    if document.get("kind") != "Deployment":
        return False

    pod_spec = (
        document.get("spec", {})
        .get("template", {})
        .get("spec", {})
    )
    if not isinstance(pod_spec, dict):
        return False

    selector = pod_spec.get("nodeSelector")
    if not isinstance(selector, dict):
        selector = {}
        pod_spec["nodeSelector"] = selector
    if selector.get("kubernetes.io/hostname") == hostname:
        return False
    selector["kubernetes.io/hostname"] = hostname
    return True


def _set_image_pull_secret(document: dict, secret_name: str) -> bool:
    pod_spec = _pod_spec_for_workload(document)
    if not isinstance(pod_spec, dict):
        return False

    pull_secrets = pod_spec.get("imagePullSecrets")
    if not isinstance(pull_secrets, list):
        pull_secrets = []
        pod_spec["imagePullSecrets"] = pull_secrets

    if any(isinstance(item, dict) and item.get("name") == secret_name for item in pull_secrets):
        return False

    pull_secrets.append({"name": secret_name})
    return True


def _workload_env_names(document: dict) -> set[str]:
    pod_spec = _pod_spec_for_workload(document)
    if not isinstance(pod_spec, dict):
        return set()

    names: set[str] = set()
    for container in _pod_spec_containers(pod_spec):
        env = container.get("env", [])
        if not isinstance(env, list):
            continue
        for item in env:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                names.add(item["name"])
    return names


def _workload_secret_env_ref_names(
    document: dict,
    secret_name: str | None,
) -> set[str]:
    pod_spec = _pod_spec_for_workload(document)
    if not isinstance(pod_spec, dict):
        return set()

    names: set[str] = set()
    for container in _pod_spec_containers(pod_spec):
        env = container.get("env", [])
        if not isinstance(env, list):
            continue
        for item in env:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            value_from = item.get("valueFrom")
            if not isinstance(value_from, dict):
                continue
            ref = value_from.get("secretKeyRef")
            if not isinstance(ref, dict):
                continue
            if secret_name is not None and ref.get("name") != secret_name:
                continue
            names.add(item["name"])
    return names


def _sensitive_configmap_keys(files: dict[str, bytes]) -> set[str]:
    names: set[str] = set()
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        for document in documents:
            if not isinstance(document, dict) or document.get("kind") != "ConfigMap":
                continue
            data = document.get("data")
            if not isinstance(data, dict):
                continue
            names.update(str(name) for name in data if is_sensitive_key(str(name)))
    return names


def _remove_sensitive_configmap_keys(document: dict, sensitive_names: set[str]) -> bool:
    if document.get("kind") != "ConfigMap":
        return False
    data = document.get("data")
    if not isinstance(data, dict):
        return False

    changed = False
    for name in tuple(data):
        if str(name) in sensitive_names:
            data.pop(name)
            changed = True
    return changed


def _collect_json_password_values(node: object, values: set[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if _is_json_password_key(str(key)) and isinstance(value, str):
                normalized_value = value.strip()
                if normalized_value and not normalized_value.startswith("$ENV:"):
                    values.add(normalized_value)
            else:
                _collect_json_password_values(value, values)
    elif isinstance(node, list):
        for item in node:
            _collect_json_password_values(item, values)


def _replace_json_password_values(node: object, replacement: str) -> bool:
    changed = False
    if isinstance(node, dict):
        for key, value in node.items():
            if (
                _is_json_password_key(str(key))
                and isinstance(value, str)
                and value.strip()
                and not value.strip().startswith("$ENV:")
            ):
                node[key] = replacement
                changed = True
            else:
                changed = _replace_json_password_values(value, replacement) or changed
    elif isinstance(node, list):
        for item in node:
            changed = _replace_json_password_values(item, replacement) or changed
    return changed


def _is_json_password_key(key: str) -> bool:
    normalized = key.strip().lower()
    return normalized in {"pass", "password", "pwd", "senha"} or normalized.endswith(
        ("_pass", "_password", "-pass", "-password")
    )


def _set_workload_secret_env_refs(
    document: dict,
    sensitive_names: set[str],
    secret_name: str,
) -> bool:
    pod_spec = _pod_spec_for_workload(document)
    if not isinstance(pod_spec, dict):
        return False

    changed = False
    for container in _pod_spec_containers(pod_spec):
        env = container.get("env")
        if not isinstance(env, list):
            env = []
            container["env"] = env
            changed = True
        by_name = {
            item.get("name"): item
            for item in env
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        for name in sorted(sensitive_names):
            desired = {
                "name": name,
                "valueFrom": {
                    "secretKeyRef": {
                        "name": secret_name,
                        "key": name,
                    }
                },
            }
            current = by_name.get(name)
            if current is None:
                env.append(desired)
                changed = True
            elif current != desired:
                current.clear()
                current.update(desired)
                changed = True
    return changed


def _set_workload_env_vars(document: dict, env_vars: dict[str, str]) -> bool:
    pod_spec = _pod_spec_for_workload(document)
    if not isinstance(pod_spec, dict):
        return False

    changed = False
    for container in _pod_spec_containers(pod_spec):
        env = container.get("env")
        if not isinstance(env, list):
            env = []
            container["env"] = env
            changed = True
        by_name = {
            item.get("name"): item
            for item in env
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        for name, value in env_vars.items():
            current = by_name.get(name)
            desired = {"name": name, "value": str(value)}
            if current is None:
                env.append(desired)
                changed = True
            elif current.get("value") != desired["value"] or "valueFrom" in current:
                current.clear()
                current.update(desired)
                changed = True
    return changed


def _pod_spec_containers(pod_spec: dict) -> list[dict]:
    containers: list[dict] = []
    for key in ("containers", "initContainers"):
        value = pod_spec.get(key)
        if isinstance(value, list):
            containers.extend(item for item in value if isinstance(item, dict))
    return containers


def _allow_network_policy_egress(
    document: dict,
    cidrs: tuple[str, ...],
    tcp_ports: tuple[int, ...],
) -> bool:
    if document.get("kind") != "NetworkPolicy":
        return False
    spec = document.setdefault("spec", {})
    if not isinstance(spec, dict):
        return False

    policy_types = spec.setdefault("policyTypes", [])
    if isinstance(policy_types, list) and "Egress" not in policy_types:
        policy_types.append("Egress")

    egress = spec.setdefault("egress", [])
    if not isinstance(egress, list):
        return False

    rule = {
        "to": [{"ipBlock": {"cidr": cidr}} for cidr in cidrs],
        "ports": [{"protocol": "TCP", "port": port} for port in tcp_ports],
    }
    if rule in egress:
        return False
    egress.append(rule)
    return True


def _allow_network_policy_ingress(document: dict) -> bool:
    if document.get("kind") != "NetworkPolicy":
        return False
    spec = document.get("spec")
    if not isinstance(spec, dict) or "ingress" not in spec:
        return False

    spec.pop("ingress", None)
    policy_types = spec.get("policyTypes")
    if isinstance(policy_types, list) and "Ingress" in policy_types:
        policy_types.remove("Ingress")
        if not policy_types:
            spec.pop("policyTypes", None)
    return True


def _pod_spec_for_workload(document: dict) -> dict | None:
    kind = document.get("kind")
    if kind in {"Deployment", "StatefulSet", "DaemonSet"}:
        pod_spec = (
            document.get("spec", {})
            .get("template", {})
            .get("spec", {})
        )
        return pod_spec if isinstance(pod_spec, dict) else None
    if kind == "CronJob":
        pod_spec = (
            document.get("spec", {})
            .get("jobTemplate", {})
            .get("spec", {})
            .get("template", {})
            .get("spec", {})
        )
        return pod_spec if isinstance(pod_spec, dict) else None
    return None


def _normalize_image_pull_policy(document: dict) -> bool:
    if document.get("kind") != "Deployment":
        return False

    pod_spec = (
        document.get("spec", {})
        .get("template", {})
        .get("spec", {})
    )
    if not isinstance(pod_spec, dict):
        return False

    changed = False
    containers = pod_spec.get("containers", [])
    if not isinstance(containers, list):
        return False
    for container in containers:
        if not isinstance(container, dict):
            continue
        image = str(container.get("image", ""))
        if image.endswith(":dev") and container.get("imagePullPolicy") != "Always":
            container["imagePullPolicy"] = "Always"
            changed = True
    return changed


def _normalize_writable_application_filesystem(document: dict) -> bool:
    if document.get("kind") != "Deployment":
        return False

    pod_spec = (
        document.get("spec", {})
        .get("template", {})
        .get("spec", {})
    )
    if not isinstance(pod_spec, dict):
        return False

    changed = False
    containers = pod_spec.get("containers", [])
    if not isinstance(containers, list):
        return False
    for container in containers:
        if not isinstance(container, dict):
            continue
        security_context = container.get("securityContext")
        if not isinstance(security_context, dict):
            continue
        if security_context.get("readOnlyRootFilesystem") is True:
            security_context["readOnlyRootFilesystem"] = False
            changed = True
    return changed


def set_kubernetes_deployment_revision_history_limit(
    files: dict[str, bytes],
    limit: int = 1,
) -> dict[str, bytes]:
    normalized = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        changed = False
        for document in documents:
            if (
                isinstance(document, dict)
                and document.get("kind") in {"Deployment", "StatefulSet"}
            ):
                spec = document.setdefault("spec", {})
                if isinstance(spec, dict) and spec.get("revisionHistoryLimit") != limit:
                    spec["revisionHistoryLimit"] = limit
                    changed = True
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def _safe_path(path: str) -> str:
    normalized = path.replace("\\", "/").lstrip("/")
    if not normalized or normalized.startswith("../") or "/../" in normalized:
        raise ArtifactError(f"Unsafe artifact path in ZIP: '{path}'.")
    return normalized


def _looks_like_plain_secret(text: str) -> bool:
    has_secret_kind = "kind: Secret" in text or "kind:Secret" in text
    has_sealed_secret_kind = "kind: SealedSecret" in text or "kind:SealedSecret" in text
    return has_secret_kind and not has_sealed_secret_kind
