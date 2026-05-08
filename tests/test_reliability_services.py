from app.services.circuit_breaker import build_observability_report, evaluate_runtime_circuit
from app.services.drift import build_drift_report


def test_runtime_circuit_breaker_detects_image_pull_backoff() -> None:
    report = evaluate_runtime_circuit(
        {
            "pods": [
                {
                    "name": "demo-123",
                    "ready": False,
                    "restart_count": 0,
                    "state_reason": "ImagePullBackOff",
                }
            ],
            "events": [],
        }
    )

    assert report["ok"] is False
    assert "ImagePullBackOff" in report["breaches"][0]


def test_runtime_circuit_breaker_detects_application_login_failures() -> None:
    report = evaluate_runtime_circuit(
        {
            "pods": [
                {
                    "name": "storage-app-123",
                    "ready": True,
                    "restart_count": 0,
                    "logs": (
                        "[login] Erro API login s1570: "
                        "{'description': 'The user name or password is incorrect.'}"
                    ),
                }
            ],
            "events": [],
        }
    )

    assert report["ok"] is False
    assert "application credential failure" in report["breaches"][0]


def test_runtime_circuit_breaker_ignores_events_from_old_pods() -> None:
    report = evaluate_runtime_circuit(
        {
            "pods": [
                {
                    "name": "demo-new",
                    "ready": True,
                    "restart_count": 0,
                    "logs": "healthy",
                }
            ],
            "events": [
                {
                    "object": "demo-old",
                    "reason": "Unhealthy",
                    "message": "Readiness probe failed: connection refused",
                }
            ],
        }
    )

    assert report["ok"] is True
    assert report["breaches"] == []


def test_observability_report_recommends_registry_fix() -> None:
    report = build_observability_report(
        {
            "cluster": {"name": "lab"},
            "namespace": "demo-dev",
            "pods": [
                {
                    "name": "demo-123",
                    "ready": False,
                    "restart_count": 0,
                    "state_reason": "ErrImagePull",
                    "logs": "pull failed",
                }
            ],
            "events": [],
        }
    )

    assert report["status"] == "degraded"
    assert any("Harbor" in item for item in report["recommendations"])


def test_drift_report_detects_changed_file() -> None:
    report = build_drift_report(
        {"k8s/deployment.yaml": "image: app:v2\n"},
        {"k8s/deployment.yaml": "image: app:v1\n"},
    )

    assert report["status"] == "drifted"
    assert report["changed"][0]["path"] == "k8s/deployment.yaml"
