from app.main import create_app


def test_openapi_contains_backend_contract_routes() -> None:
    schema = create_app().openapi()
    paths = schema["paths"]

    expected_routes = {
        ("/health", "get"),
        ("/api/metrics", "get"),
        ("/api/system/health", "get"),
        ("/api/analyze", "post"),
        ("/api/events", "get"),
        ("/api/apps", "get"),
        ("/api/apps", "post"),
        ("/api/apps/summary", "get"),
        ("/api/apps/{app_id}", "get"),
        ("/api/apps/{app_id}", "delete"),
        ("/api/apps/{app_id}", "patch"),
        ("/api/apps/{app_id}/deploy", "post"),
        ("/api/apps/{app_id}/healthcheck/{environment_name}", "post"),
        ("/api/apps/{app_id}/preflight", "get"),
        ("/api/apps/{app_id}/promote/{target_environment}", "post"),
        ("/api/apps/{app_id}/rollback/{environment_name}", "post"),
        ("/api/apps/{app_id}/rollback-test/{environment_name}", "post"),
        ("/api/apps/{app_id}/versions", "get"),
        ("/api/apps/{app_id}/status", "get"),
        ("/api/apps/{app_id}/events", "get"),
        ("/api/credentials", "get"),
        ("/api/credentials/{service}", "put"),
        ("/api/credentials/{service}", "delete"),
        ("/api/credentials/{service}/verify", "get"),
    }

    for path, method in expected_routes:
        assert path in paths
        assert method in paths[path]
