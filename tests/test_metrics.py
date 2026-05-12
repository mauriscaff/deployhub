from fastapi.testclient import TestClient

from app.main import create_app
from app.services.observability import MetricsRegistry


def test_metrics_registry_tracks_deploy_counts_and_duration() -> None:
    registry = MetricsRegistry()

    started = registry.deploy_started()
    registry.phase("argocd_sync", "success")
    registry.deploy_finished(started, success=True)

    snapshot = registry.snapshot()
    deployments = snapshot["deployments"]
    assert deployments["total"] == 1
    assert deployments["success"] == 1
    assert deployments["failure"] == 0
    assert deployments["running"] == 0
    assert deployments["last_status"] == "success"
    assert deployments["last_duration_seconds"] is not None
    assert deployments["by_phase"] == {"argocd_sync:success": 1}


def test_metrics_registry_tracks_failures_and_alerts() -> None:
    registry = MetricsRegistry()

    started = registry.deploy_started()
    registry.alert("argocd", "sync failed", app="billing-dev")
    registry.deploy_finished(started, success=False, error="sync failed")

    snapshot = registry.snapshot()
    deployments = snapshot["deployments"]
    assert deployments["failure"] == 1
    assert deployments["last_error"] == "sync failed"
    assert snapshot["alerts"][0]["source"] == "argocd"
    assert snapshot["alerts"][0]["message"] == "sync failed"


def test_metrics_endpoint_returns_snapshot_shape() -> None:
    client = TestClient(create_app())

    response = client.get("/api/metrics")

    assert response.status_code == 200
    body = response.json()
    assert "deployments" in body
    assert "alerts" in body
    assert {"total", "success", "failure", "running"} <= set(body["deployments"])


def test_prometheus_metrics_endpoint_returns_text() -> None:
    client = TestClient(create_app())

    response = client.get("/metrics")

    assert response.status_code == 200
    assert "deployhub_deploys_total" in response.text
