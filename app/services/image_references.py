from dataclasses import dataclass, field

import yaml


@dataclass(frozen=True)
class ImageReferenceUpdateResult:
    files: dict[str, bytes]
    changed_paths: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)


def update_image_references(
    files: dict[str, bytes],
    image_repository: str,
    image_tag: str,
) -> ImageReferenceUpdateResult:
    updated = dict(files)
    changed_paths: list[str] = []
    logs: list[str] = []
    desired_image = f"{image_repository}:{image_tag}"

    for path, content in files.items():
        normalized_path = path.replace("\\", "/").lower()
        if not normalized_path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue

        changed = False
        if normalized_path.endswith(("values.yaml", "values.yml")):
            for document in documents:
                changed = _update_values_document(document, image_repository, image_tag) or changed
        else:
            for document in documents:
                changed = (
                    _update_manifest_document(document, image_repository, desired_image)
                    or changed
                )

        if changed:
            updated[path] = yaml.safe_dump_all(
                documents,
                sort_keys=False,
                explicit_start=False,
            ).encode("utf-8")
            changed_paths.append(path)
            logs.append(f"{path}: image updated to {desired_image}")

    return ImageReferenceUpdateResult(files=updated, changed_paths=changed_paths, logs=logs)


def _update_values_document(document: object, image_repository: str, image_tag: str) -> bool:
    if not isinstance(document, dict):
        return False
    changed = _walk_values(document, image_repository, image_tag)
    changed = (
        _update_manifest_document(
            document,
            image_repository,
            f"{image_repository}:{image_tag}",
        )
        or changed
    )
    return changed


def _walk_values(node: object, image_repository: str, image_tag: str) -> bool:
    changed = False
    if isinstance(node, dict):
        repository = node.get("repository")
        if isinstance(repository, str) and _same_repository(repository, image_repository):
            if node.get("tag") != image_tag:
                node["tag"] = image_tag
                changed = True

        image = node.get("image")
        if isinstance(image, str) and _same_repository(
            _repository_from_image(image),
            image_repository,
        ):
            desired = f"{image_repository}:{image_tag}"
            if image != desired:
                node["image"] = desired
                changed = True
        elif isinstance(image, dict):
            image_repository_value = image.get("repository")
            if (
                isinstance(image_repository_value, str)
                and _same_repository(image_repository_value, image_repository)
                and image.get("tag") != image_tag
            ):
                image["tag"] = image_tag
                changed = True

        for value in node.values():
            changed = _walk_values(value, image_repository, image_tag) or changed
    elif isinstance(node, list):
        for item in node:
            changed = _walk_values(item, image_repository, image_tag) or changed
    return changed


def _update_manifest_document(
    document: object,
    image_repository: str,
    desired_image: str,
) -> bool:
    changed = False
    if isinstance(document, dict):
        for key, value in document.items():
            if key == "image" and isinstance(value, str):
                if (
                    _same_repository(_repository_from_image(value), image_repository)
                    and value != desired_image
                ):
                    document[key] = desired_image
                    changed = True
            else:
                changed = (
                    _update_manifest_document(value, image_repository, desired_image)
                    or changed
                )
    elif isinstance(document, list):
        for item in document:
            changed = _update_manifest_document(item, image_repository, desired_image) or changed
    return changed


def _repository_from_image(image: str) -> str:
    if "@" in image:
        image = image.split("@", 1)[0]
    last_segment = image.rsplit("/", 1)[-1]
    if ":" not in last_segment:
        return image
    return image.rsplit(":", 1)[0]


def _same_repository(left: str, right: str) -> bool:
    return left.strip() == right.strip()
