import yaml

SUPPORTED_DEPLOY_PROFILES = ("web-api", "frontend", "worker", "cronjob", "ml-inference")

PROFILE_DEFAULTS: dict[str, dict[str, object]] = {
    "web-api": {
        "resources": {
            "requests": {"cpu": "100m", "memory": "128Mi"},
            "limits": {"cpu": "500m", "memory": "512Mi"},
        },
        "strategy": {
            "type": "RollingUpdate",
            "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0},
        },
    },
    "frontend": {
        "resources": {
            "requests": {"cpu": "50m", "memory": "64Mi"},
            "limits": {"cpu": "250m", "memory": "256Mi"},
        },
        "strategy": {
            "type": "RollingUpdate",
            "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0},
        },
    },
    "worker": {
        "resources": {
            "requests": {"cpu": "100m", "memory": "128Mi"},
            "limits": {"cpu": "1000m", "memory": "768Mi"},
        },
        "strategy": {
            "type": "RollingUpdate",
            "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0},
        },
    },
    "cronjob": {
        "resources": {
            "requests": {"cpu": "50m", "memory": "64Mi"},
            "limits": {"cpu": "500m", "memory": "512Mi"},
        },
    },
    "ml-inference": {
        "resources": {
            "requests": {"cpu": "500m", "memory": "1Gi"},
            "limits": {"cpu": "2000m", "memory": "4Gi"},
        },
        "strategy": {
            "type": "RollingUpdate",
            "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0},
        },
    },
}


def apply_deploy_profile(files: dict[str, bytes], profile_name: str | None) -> dict[str, bytes]:
    if not profile_name:
        return files
    if profile_name not in PROFILE_DEFAULTS:
        raise ValueError(f"Unsupported deploy profile: {profile_name}")

    profile = PROFILE_DEFAULTS[profile_name]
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
                changed = _apply_profile_to_document(document, profile) or changed
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def _apply_profile_to_document(document: dict, profile: dict[str, object]) -> bool:
    pod_spec = _pod_spec_for_workload(document)
    if not isinstance(pod_spec, dict):
        return False

    changed = False
    resources = profile.get("resources")
    if isinstance(resources, dict):
        for container in _pod_spec_containers(pod_spec):
            if not isinstance(container.get("resources"), dict):
                container["resources"] = resources
                changed = True

    if document.get("kind") == "Deployment":
        strategy = profile.get("strategy")
        spec = document.setdefault("spec", {})
        if isinstance(strategy, dict) and isinstance(spec, dict) and not spec.get("strategy"):
            spec["strategy"] = strategy
            changed = True
    return changed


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


def _pod_spec_containers(pod_spec: dict) -> list[dict]:
    containers: list[dict] = []
    for key in ("containers", "initContainers"):
        value = pod_spec.get(key)
        if isinstance(value, list):
            containers.extend(item for item in value if isinstance(item, dict))
    return containers
