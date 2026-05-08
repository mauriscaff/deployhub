import yaml


def apply_progressive_strategy(
    files: dict[str, bytes],
    strategy: str,
    app_name: str,
    canary_steps: list[int] | None = None,
    pause_between_steps: str = "2m",
) -> dict[str, bytes]:
    if strategy == "rolling":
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
                    _deployment_to_rollout(
                        document,
                        strategy,
                        app_name,
                        canary_steps or [10, 50, 100],
                        pause_between_steps,
                    )
                    or changed
                )
        if changed:
            normalized[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
    return normalized


def _deployment_to_rollout(
    document: dict,
    strategy: str,
    app_name: str,
    canary_steps: list[int],
    pause_between_steps: str,
) -> bool:
    if document.get("kind") != "Deployment":
        return False

    spec = document.setdefault("spec", {})
    if not isinstance(spec, dict):
        return False

    document["apiVersion"] = "argoproj.io/v1alpha1"
    document["kind"] = "Rollout"
    if strategy == "canary":
        spec["strategy"] = {
            "canary": {
                "steps": _canary_steps(canary_steps, pause_between_steps),
            }
        }
    elif strategy == "blue-green":
        spec["strategy"] = {
            "blueGreen": {
                "activeService": app_name,
                "autoPromotionEnabled": True,
            }
        }
    else:
        raise ValueError(f"Unsupported deploy strategy: {strategy}")
    return True


def _canary_steps(weights: list[int], pause_between_steps: str) -> list[dict]:
    steps: list[dict] = []
    for weight in weights:
        bounded = max(0, min(100, int(weight)))
        steps.append({"setWeight": bounded})
        if bounded < 100:
            steps.append({"pause": {"duration": pause_between_steps}})
    return steps
