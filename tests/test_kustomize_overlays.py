from app.services.kustomize_overlays import build_environment_overlays, build_ingress


def test_build_environment_overlays_creates_one_kustomization_per_environment() -> None:
    files = build_environment_overlays(
        "harbor.example.com/deployhub/billing-api",
        [
            {
                "name": "dev",
                "namespace": "billing-dev",
                "argocd_app_name": "billing-dev",
                "auto_sync": True,
            },
            {
                "name": "hom",
                "namespace": "billing-hom",
                "argocd_app_name": "billing-hom",
                "auto_sync": False,
            },
        ],
    )

    assert sorted(files) == [
        "overlays/dev/kustomization.yaml",
        "overlays/dev/namespace.yaml",
        "overlays/hom/kustomization.yaml",
        "overlays/hom/namespace.yaml",
    ]
    assert b"- namespace.yaml" in files["overlays/dev/kustomization.yaml"]
    assert b"namespace: billing-dev" in files["overlays/dev/kustomization.yaml"]
    assert b'newTag: "dev"' in files["overlays/dev/kustomization.yaml"]
    assert b"name: billing-dev" in files["overlays/dev/namespace.yaml"]
    assert b"namespace: billing-hom" in files["overlays/hom/kustomization.yaml"]
    assert b'newTag: "hom"' in files["overlays/hom/kustomization.yaml"]
    assert b"name: billing-hom" in files["overlays/hom/namespace.yaml"]


def test_build_environment_overlays_can_override_dev_image_tag() -> None:
    files = build_environment_overlays(
        "harbor.example.com/deployhub/billing-api",
        [{"name": "dev", "namespace": "billing-dev"}],
        image_tags={"dev": "a1b2c3d4"},
    )

    assert b'newTag: "a1b2c3d4"' in files["overlays/dev/kustomization.yaml"]


def test_build_environment_overlays_quotes_numeric_image_tags() -> None:
    files = build_environment_overlays(
        "harbor.example.com/deployhub/billing-api",
        [{"name": "dev", "namespace": "billing-dev"}],
        image_tags={"dev": "11259015"},
    )

    assert b'newTag: "11259015"' in files["overlays/dev/kustomization.yaml"]


def test_build_ingress_uses_traefik_and_service_backend() -> None:
    ingress = build_ingress("billing-api", "billing.10.1.7.47.sslip.io")

    assert "kind: Ingress" in ingress
    assert "ingressClassName: traefik" in ingress
    assert "host: billing.10.1.7.47.sslip.io" in ingress
    assert "name: billing-api" in ingress
    assert "number: 80" in ingress
