from fastapi.testclient import TestClient

from app.main import create_app


def test_root_serves_frontend_shell() -> None:
    client = TestClient(create_app())

    response = client.get("/")

    assert response.status_code == 200
    assert "DeployHub" in response.text
    assert "/assets/" in response.text
    assert 'type="module"' in response.text


def test_frontend_assets_are_served() -> None:
    client = TestClient(create_app())

    index_response = client.get("/")
    css_path = _extract_asset_path(index_response.text, ".css")
    js_path = _extract_asset_path(index_response.text, ".js")
    css_response = client.get(css_path)
    js_response = client.get(js_path)

    assert css_response.status_code == 200
    assert js_response.status_code == 200
    assert "DeployHub" in js_response.text


def test_frontend_spa_routes_return_shell() -> None:
    client = TestClient(create_app())

    response = client.get("/aplicacoes")

    assert response.status_code == 200
    assert "DeployHub" in response.text
    assert '<div id="root"></div>' in response.text


def test_frontend_does_not_mask_unknown_api_routes() -> None:
    client = TestClient(create_app())

    response = client.get("/api/does-not-exist")

    assert response.status_code == 404


def test_favicon_request_does_not_return_not_found() -> None:
    client = TestClient(create_app())

    response = client.get("/favicon.ico")

    assert response.status_code == 204


def _extract_asset_path(html: str, suffix: str) -> str:
    for token in html.replace('"', " ").split():
        if token.startswith("/assets/") and token.endswith(suffix):
            return token
    raise AssertionError(f"No {suffix} asset found in frontend shell.")
