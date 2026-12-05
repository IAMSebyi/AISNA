from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import app

client = TestClient(app)


def test_default_cors_origins_restricts_to_frontend_dev_origin():
    default_settings = Settings()
    assert default_settings.BACKEND_CORS_ORIGINS == ["http://localhost:5173"]
    assert "*" not in default_settings.BACKEND_CORS_ORIGINS


def test_cors_allows_configured_frontend_origin_with_credentials():
    response = client.get("/health", headers={"Origin": "http://localhost:5173"})

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert response.headers.get("access-control-allow-credentials") == "true"


def test_cors_blocks_untrusted_origin():
    response = client.get("/health", headers={"Origin": "https://evil.example.com"})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_cors_preflight_restricts_allowed_methods():
    allowed_preflight = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert allowed_preflight.status_code == 200
    allowed_methods = {
        method.strip()
        for method in allowed_preflight.headers.get("access-control-allow-methods", "").split(",")
        if method.strip()
    }
    assert allowed_methods == {"GET", "POST", "PUT", "DELETE", "OPTIONS"}

    disallowed_preflight = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "PATCH",
        },
    )
    assert disallowed_preflight.status_code == 400
