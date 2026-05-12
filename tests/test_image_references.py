from app.services.image_references import update_image_references


def test_update_image_references_updates_kubernetes_manifest_images() -> None:
    result = update_image_references(
        {
            "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/billing-api:dev
        - name: sidecar
          image: busybox:1.36
"""
        },
        "harbor.example.com/deployhub/billing-api",
        "abc12345",
    )

    text = result.files["k8s/deployment.yaml"].decode("utf-8")
    assert "harbor.example.com/deployhub/billing-api:abc12345" in text
    assert "busybox:1.36" in text
    assert result.changed_paths == ["k8s/deployment.yaml"]


def test_update_image_references_updates_helm_values_image_dict() -> None:
    result = update_image_references(
        {
            "chart/values.yaml": b"""image:
  repository: harbor.example.com/deployhub/billing-api
  tag: dev
sidecars:
  metrics:
    image:
      repository: harbor.example.com/deployhub/metrics
      tag: old
"""
        },
        "harbor.example.com/deployhub/billing-api",
        "abc12345",
    )

    text = result.files["chart/values.yaml"].decode("utf-8")
    assert "tag: abc12345" in text
    assert "repository: harbor.example.com/deployhub/metrics" in text
    assert "tag: old" in text


def test_update_image_references_updates_helm_values_image_string() -> None:
    result = update_image_references(
        {
            "values.yaml": b"""app:
  image: harbor.example.com/deployhub/billing-api:dev
"""
        },
        "harbor.example.com/deployhub/billing-api",
        "11259015",
    )

    assert b"harbor.example.com/deployhub/billing-api:11259015" in result.files["values.yaml"]


def test_update_image_references_leaves_unrelated_files_unchanged() -> None:
    files = {
        "values.yaml": b"""image:
  repository: harbor.example.com/deployhub/other
  tag: dev
"""
    }

    result = update_image_references(
        files,
        "harbor.example.com/deployhub/billing-api",
        "abc12345",
    )

    assert result.files == files
    assert result.changed_paths == []
