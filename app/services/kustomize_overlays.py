import json


def build_environment_overlays(
    image_repository: str,
    environments: list[dict[str, object]],
    image_tags: dict[str, str] | None = None,
) -> dict[str, bytes]:
    files = {}
    for environment in environments:
        name = str(environment["name"])
        namespace = str(environment["namespace"])
        files[f"overlays/{name}/kustomization.yaml"] = _kustomization(
            image_repository=image_repository,
            namespace=namespace,
            image_tag=(image_tags or {}).get(name, name),
        ).encode("utf-8")
        files[f"overlays/{name}/namespace.yaml"] = _namespace(namespace).encode("utf-8")
    return files


def build_ingress(
    app_name: str,
    host: str,
    service_name: str | None = None,
    service_port: int = 80,
    ingress_class_name: str = "traefik",
) -> str:
    service = service_name or app_name
    return f"""apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: {app_name}
  labels:
    app: {app_name}
spec:
  ingressClassName: {ingress_class_name}
  rules:
  - host: {host}
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: {service}
            port:
              number: {service_port}
"""


def _kustomization(image_repository: str, namespace: str, image_tag: str) -> str:
    quoted_image_tag = json.dumps(str(image_tag))
    return f"""resources:
  - namespace.yaml
  - ../../k8s

namespace: {namespace}

images:
  - name: {image_repository}
    newName: {image_repository}
    newTag: {quoted_image_tag}
"""


def _namespace(namespace: str) -> str:
    return f"""apiVersion: v1
kind: Namespace
metadata:
  name: {namespace}
"""
