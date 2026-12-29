"""Regression tests for Wave C2 local security wall: OriginGuard, Bearer auth, split CSP, SSRF, and masked secrets."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from providers import catalog
from service.library_service import LibraryService
from web.backend.app import create_app
from web.backend.deps import reset_dependency_caches
from web.backend.static import mount_frontend


@pytest.fixture
def secured_app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    lib_root = tmp_path / "vault"
    config_path = tmp_path / "config.yaml"
    config_path.write_text("llm:\n  default_provider: deepseek\nrag:\n  embedding_backend: disabled\n", encoding="utf-8")
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_CONFIG", str(config_path))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(lib_root))
    LibraryService(str(home)).initialize(str(lib_root), name="Study")

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body><div id='root'></div></body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    reset_dependency_caches()
    app = create_app()
    mount_frontend(app, dist)
    try:
        yield app, home, lib_root
    finally:
        reset_dependency_caches()


def test_origin_guard_rejects_bad_host_origin_and_cross_site_fetch(secured_app):
    app, _, _ = secured_app
    client = TestClient(app)

    # Default TestClient Host: testserver from client.host == "testclient" is allowed.
    assert client.get("/api/health").status_code == 200

    # Valid loopback Host variants are allowed.
    for host in ("127.0.0.1:8000", "localhost:5173", "[::1]:8000", "localhost"):
        res = client.get("/api/health", headers={"Host": host})
        assert res.status_code == 200, host

    # DNS rebinding / non-loopback Host is rejected 403.
    for bad_host in ("evil.com", "127.0.0.1.evil.com:8000", "192.168.1.50:8000", "evil.localhost:8000"):
        res = client.get("/api/health", headers={"Host": bad_host})
        assert res.status_code == 403, bad_host
        assert res.json()["error"]["code"] == "forbidden_origin"

    # Cross-site / untrusted Origin is rejected 403 (including null and file:// without Electron UA).
    for bad_origin in (
        "https://evil.com",
        "http://127.0.0.1.evil.com",
        "http://192.168.1.2:8000",
        "null",
        "file://",
        "file:///C:/Users/victim/evil.html",
    ):
        res = client.get("/api/health", headers={"Host": "127.0.0.1:8000", "Origin": bad_origin})
        assert res.status_code == 403, bad_origin

    # Allowed local / Electron Origins succeed.
    for good_origin, extra in (
        ("http://127.0.0.1:8000", {}),
        ("http://localhost:5173", {}),
        ("http://[::1]:8000", {}),
        ("app://bobodan", {}),
        ("file://", {"User-Agent": "Mozilla/5.0 Electron/33.0.0 Chrome/130.0.0.0"}),
        ("file:///C:/Program%20Files/Bobodan/splash.html", {"User-Agent": "Mozilla/5.0 Electron/33.0.0"}),
        ("null", {"User-Agent": "Mozilla/5.0 Electron/33.0.0 Chrome/130.0.0.0"}),
    ):
        res = client.get("/api/health", headers={"Host": "127.0.0.1:8000", "Origin": good_origin, **extra})
        assert res.status_code == 200, good_origin

    # Sec-Fetch-Site: cross-site is ALWAYS rejected 403 (even with Electron UA or no Origin).
    res = client.post(
        "/api/settings/providers",
        headers={
            "Host": "127.0.0.1:8000",
            "Sec-Fetch-Site": "cross-site",
            "User-Agent": "Mozilla/5.0 Electron/33.0.0",
        },
        json={"name": "evil", "base_url": "https://evil.com/v1"},
    )
    assert res.status_code == 403

    # Non-testclient client claiming Host: testserver must be rejected.
    from web.backend.security import is_allowed_host

    assert is_allowed_host("testserver", "testclient") is True
    assert is_allowed_host("testserver", "127.0.0.1") is False
    assert is_allowed_host("testserver:8000", "198.51.100.1") is False


def test_bearer_auth_opt_in_and_lifo_middleware_ordering(secured_app, monkeypatch):
    app, _, _ = secured_app
    client = TestClient(app)

    # Without BOBODAN_API_TOKEN set, API works normally.
    monkeypatch.delenv("BOBODAN_API_TOKEN", raising=False)
    assert client.get("/api/settings").status_code == 200

    # Enable BOBODAN_API_TOKEN.
    monkeypatch.setenv("BOBODAN_API_TOKEN", "secret-token-256bit-value")

    # /api/health remains open without auth.
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"ok": True}

    # Static frontend HTML & JS assets remain loadable without auth so Electron/browser can boot.
    assert client.get("/").status_code == 200
    assert client.get("/assets/app.js").status_code == 200

    # API requests without token -> 401.
    unauth = client.get("/api/settings")
    assert unauth.status_code == 401
    assert unauth.json()["error"]["code"] == "unauthorized"

    # Wrong token -> 401.
    wrong = client.get("/api/settings", headers={"Authorization": "Bearer wrong-token"})
    assert wrong.status_code == 401

    # Valid Bearer token -> 200.
    ok_bearer = client.get("/api/settings", headers={"Authorization": "Bearer secret-token-256bit-value"})
    assert ok_bearer.status_code == 200

    # Valid X-Bobodan-Token -> 200.
    ok_header = client.get("/api/settings", headers={"X-Bobodan-Token": "secret-token-256bit-value"})
    assert ok_header.status_code == 200

    # CRITICAL LIFO ORDERING CHECK:
    # /api/chat/sessions requires a registered library (would return 409 if resolve_library ran first).
    # 1) Bad Host MUST return 403 BEFORE auth (401) and BEFORE library resolution (409).
    bad_host_scoped = client.get("/api/chat/sessions", headers={"Host": "evil.com"})
    assert bad_host_scoped.status_code == 403

    # 2) Missing token MUST return 401 BEFORE library resolution (409).
    no_token_scoped = client.get("/api/chat/sessions")
    assert no_token_scoped.status_code == 401


def test_split_csp_headers_on_html_vs_api(secured_app):
    app, _, _ = secured_app
    client = TestClient(app)

    html_res = client.get("/")
    assert html_res.status_code == 200
    html_csp = html_res.headers.get("content-security-policy", "")
    assert "default-src 'self'" in html_csp
    assert "object-src 'none'" in html_csp
    assert "frame-ancestors 'none'" in html_csp
    assert html_res.headers.get("x-content-type-options") == "nosniff"
    assert html_res.headers.get("x-frame-options") == "DENY"

    api_res = client.get("/api/health")
    assert api_res.status_code == 200
    api_csp = api_res.headers.get("content-security-policy", "")
    assert "default-src 'none'" in api_csp
    assert api_res.headers.get("x-content-type-options") == "nosniff"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0:8000/v1",
        "http://[::]:8000/v1",
        "http://[::ffff:169.254.169.254]/v1",
        "http://2852039166/latest/meta-data/",
        "http://025177524776/",
        "http://0251.0376.0251.0376/",
        "http://0xa9fea9fe/v1",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://100.100.100.200/latest/meta-data/",
        "http://224.0.0.1:8000/v1",
        "file:///C:/Windows/win.ini",
        "ftp://example.com/models",
        "gopher://127.0.0.1:11434/_GET",
    ],
)
def test_ssrf_blocks_metadata_and_non_http_schemes_on_fetch_models_and_rag(secured_app, bad_url):
    app, _, _ = secured_app
    client = TestClient(app)

    res_models = client.post("/api/settings/providers/fetch-models", json={"base_url": bad_url})
    assert res_models.status_code == 422, (bad_url, res_models.text)

    res_ollama = client.get("/api/settings/rag/ollama-models", params={"url": bad_url})
    assert res_ollama.status_code == 422, (bad_url, res_ollama.text)

    res_rag_test = client.post(
        "/api/settings/rag/test",
        json={"mode": "custom", "base_url": bad_url, "model": "bge-m3", "api_key": "sk-test"},
    )
    assert res_rag_test.status_code == 422, (bad_url, res_rag_test.text)


def test_ssrf_allows_loopback_local_model_servers(secured_app, monkeypatch):
    app, _, _ = secured_app
    client = TestClient(app)

    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, headers=None, timeout=10: httpx.Response(
            200,
            json={"models": [{"name": "qwen2.5:7b"}]},
            request=httpx.Request("GET", url),
        ),
    )

    for local_url in ("http://127.0.0.1:11434/v1", "http://localhost:1234/v1", "http://[::1]:8000/v1"):
        res = client.post("/api/settings/providers/fetch-models", json={"base_url": local_url})
        assert res.status_code == 200, (local_url, res.text)

    ollama_res = client.get("/api/settings/rag/ollama-models", params={"url": "http://127.0.0.1:11434"})
    assert ollama_res.status_code == 200
    assert ollama_res.json()["reachable"] is True


def test_outbound_probes_disable_redirects_and_bypass_proxy_on_loopback(secured_app, monkeypatch):
    app, _, _ = secured_app
    client = TestClient(app)

    client_kwargs_seen: list[dict] = []
    real_client = httpx.Client

    def recording_client(*args, **kwargs):
        client_kwargs_seen.append(dict(kwargs))
        def handler(req: httpx.Request) -> httpx.Response:
            if str(req.url).startswith("https://redirect.example/"):
                return httpx.Response(
                    302,
                    headers={"Location": "http://169.254.169.254/latest/meta-data/"},
                    request=req,
                )
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}]}, request=req)
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr("providers.catalog.httpx.Client", recording_client)

    # 1) Loopback fetch-models -> follow_redirects=False & trust_env=False
    res_local = client.post("/api/settings/providers/fetch-models", json={"base_url": "http://127.0.0.1:11434/v1"})
    assert res_local.status_code == 200
    assert client_kwargs_seen[-1]["follow_redirects"] is False
    assert client_kwargs_seen[-1]["trust_env"] is False

    # 2) Loopback ollama-models -> follow_redirects=False & trust_env=False
    res_ollama = client.get("/api/settings/rag/ollama-models", params={"url": "http://localhost:11434"})
    assert res_ollama.status_code == 200
    assert res_ollama.json()["reachable"] is True
    assert client_kwargs_seen[-1]["follow_redirects"] is False
    assert client_kwargs_seen[-1]["trust_env"] is False

    # 3) Remote 302 redirect to metadata IP -> follow_redirects=False & trust_env=True, NOT followed
    res_redir = client.post("/api/settings/providers/fetch-models", json={"base_url": "https://redirect.example/v1"})
    assert res_redir.status_code == 409
    assert client_kwargs_seen[-1]["follow_redirects"] is False
    assert client_kwargs_seen[-1]["trust_env"] is True


def test_masked_sentinel_preserves_existing_secrets_on_put_providers_and_rag(secured_app, monkeypatch):
    app, _, _ = secured_app
    client = TestClient(app)

    # Save initial provider secret.
    put1 = client.put(
        "/api/settings/providers",
        json={
            "name": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "type": "deepseek",
            "api_key": "sk-real-provider-secret",
            "model_default": "deepseek-chat",
            "models": [{"id": "deepseek-chat", "name": "DeepSeek Chat"}],
        },
    )
    assert put1.status_code == 200

    # Updating with "********" sentinel MUST preserve the existing secret.
    put2 = client.put(
        "/api/settings/providers",
        json={
            "name": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "type": "deepseek",
            "api_key": "********",
            "model_default": "deepseek-reasoner",
            "models": [{"id": "deepseek-reasoner", "name": "DeepSeek Reasoner"}],
        },
    )
    assert put2.status_code == 200
    assert catalog.load_catalog()["providers"]["deepseek"]["api_key"] == "sk-real-provider-secret"

    # Submitting "********" on fetch-models must reuse the stored secret rather than sending Bearer ********.
    seen_auth: list[str] = []

    def fake_get(url, headers=None, timeout=10):
        seen_auth.append((headers or {}).get("Authorization", ""))
        return httpx.Response(200, json={"data": [{"id": "deepseek-chat"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    fetch_res = client.post(
        "/api/settings/providers/fetch-models",
        json={"base_url": "https://api.deepseek.com/v1", "api_key": "********", "provider_name": "deepseek"},
    )
    assert fetch_res.status_code == 200
    assert seen_auth[-1] == "Bearer sk-real-provider-secret"

    # Save initial RAG embedding secret.
    rag1 = client.put(
        "/api/settings/rag",
        json={
            "mode": "custom",
            "preset": "siliconflow",
            "base_url": "https://api.siliconflow.cn/v1",
            "model": "BAAI/bge-m3",
            "api_key": "sk-real-rag-secret",
        },
    )
    assert rag1.status_code == 200

    # Updating RAG with "********" sentinel MUST preserve existing secret.
    rag2 = client.put(
        "/api/settings/rag",
        json={
            "mode": "custom",
            "preset": "siliconflow",
            "base_url": "https://api.siliconflow.cn/v1",
            "model": "Qwen/Qwen3-Embedding-8B",
            "api_key": "********",
        },
    )
    assert rag2.status_code == 200
    assert catalog.get_embedding_config()["api_key"] == "sk-real-rag-secret"
    assert catalog.get_embedding_config()["saved_custom"]["api_key"] == "sk-real-rag-secret"


def test_html_csp_connect_src_uses_valid_chromium_tokens():
    from web.backend.security import HTML_CSP

    directives = {}
    for part in HTML_CSP.split(";"):
        part = part.strip()
        if not part:
            continue
        tokens = part.split()
        directives[tokens[0]] = tokens[1:]

    connect_src = directives["connect-src"]
    assert "'self'" in connect_src
    assert all("[" not in tok and "]" not in tok for tok in connect_src), connect_src
    assert "http://127.0.0.1:*" in connect_src
    assert "http://localhost:*" in connect_src
