"""Local security wall for Bobodan FastAPI backend (Wave C2).

Enforces:
1. OriginGuard: Host allowlist (loopback + testserver for TestClient only),
   Origin validation, and Sec-Fetch-Site cross-site rejection (HTTP 403).
2. Opt-in Bearer auth: active ONLY when BOBODAN_API_TOKEN is non-empty;
   keeps /api/health and non-API static assets accessible while guarding /api/*.
3. Split CSP and baseline security headers on HTML, media-embed, and API responses.
"""

from __future__ import annotations

import hmac
import os
from urllib.parse import urlparse

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from providers.catalog import validate_outbound_url  # noqa: F401  (re-export)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOWED_FETCH_SITES = frozenset({"same-origin", "same-site", "none"})

HTML_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data: blob:; "
    "connect-src 'self' http://127.0.0.1:* http://localhost:* ws://127.0.0.1:* ws://localhost:*; "
    "frame-src 'self' blob:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
API_CSP = "default-src 'none'; frame-ancestors 'none'"
MEDIA_EMBED_CSP = "default-src 'none'; frame-ancestors 'self'"


def _parse_host_header(host_header: str | None) -> str | None:
    """Return normalized lowercase hostname from a Host header, or None if invalid."""
    if not host_header:
        return None
    raw = host_header.strip().lower()
    if not raw or any(ch in raw for ch in (" ", "\t", "/", "\\", "@")):
        return None
    if raw.startswith("["):
        end = raw.find("]")
        if end < 0:
            return None
        hostname = raw[1:end]
        rest = raw[end + 1 :]
        if rest:
            if not rest.startswith(":"):
                return None
            port_str = rest[1:]
            if not port_str.isdigit() or not (1 <= int(port_str) <= 65535):
                return None
        return hostname
    if raw.count(":") > 1:
        return None
    if ":" in raw:
        hostname, port_str = raw.split(":", 1)
        if not port_str.isdigit() or not (1 <= int(port_str) <= 65535):
            return None
        return hostname
    return raw


def is_allowed_host(host_header: str | None, client_host: str | None) -> bool:
    """Allow loopback hosts on any port, plus testserver ONLY for Starlette TestClient."""
    hostname = _parse_host_header(host_header)
    if not hostname:
        return False
    if hostname in _LOOPBACK_HOSTS:
        return True
    if hostname == "testserver" and client_host == "testclient":
        return True
    return False


def is_allowed_origin(
    origin_header: str | None,
    *,
    client_host: str | None = None,
    user_agent: str | None = None,
) -> bool:
    """Validate Origin header when present."""
    if origin_header is None or not origin_header.strip():
        return True
    cleaned = origin_header.strip()
    lower = cleaned.lower()
    if lower == "null" or lower == "file://" or lower.startswith("file:///"):
        return "electron" in (user_agent or "").lower()
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return False
    scheme = (parsed.scheme or "").lower()
    if scheme == "app" and bool(parsed.netloc):
        return True
    if scheme in {"http", "https"}:
        if parsed.username is not None or parsed.password is not None:
            return False
        hostname = (parsed.hostname or "").lower()
        if hostname in _LOOPBACK_HOSTS:
            return True
        if hostname == "testserver" and client_host == "testclient":
            return True
    return False


def is_allowed_fetch_site(sec_fetch_site: str | None) -> bool:
    """Reject cross-site browser requests (Sec-Fetch-Site: cross-site)."""
    if sec_fetch_site is None or not sec_fetch_site.strip():
        return True
    return sec_fetch_site.strip().lower() in _ALLOWED_FETCH_SITES


def extract_api_token(request: Request) -> str:
    """Extract bearer token from Authorization or X-Bobodan-Token header."""
    auth = (request.headers.get("authorization") or "").strip()
    if len(auth) >= 7 and auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    alt = (request.headers.get("x-bobodan-token") or "").strip()
    return alt


def apply_security_headers(request: Request, response: Response) -> Response:
    """Attach split CSP and baseline security headers."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")

    content_type = (response.headers.get("content-type") or "").lower()
    path = request.url.path

    if content_type.startswith("text/html"):
        response.headers.setdefault("Content-Security-Policy", HTML_CSP)
        response.headers.setdefault("X-Frame-Options", "DENY")
    elif path.startswith("/api/") and path.endswith(("/raw", "/asset")):
        response.headers.setdefault("Content-Security-Policy", MEDIA_EMBED_CSP)
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    elif path == "/api" or path.startswith("/api/"):
        response.headers.setdefault("Content-Security-Policy", API_CSP)
        response.headers.setdefault("X-Frame-Options", "DENY")
    return response


def _forbidden(message: str) -> JSONResponse:
    return JSONResponse(
        status_code=403,
        content={"error": {"code": "forbidden_origin", "message": message, "details": None}},
    )


def _unauthorized() -> JSONResponse:
    return JSONResponse(
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
        content={"error": {"code": "unauthorized", "message": "Missing or invalid API token.", "details": None}},
    )


def register_security_middleware(app: FastAPI) -> None:
    """Register AuthGuard and OriginGuard on a FastAPI app.

    CRITICAL Starlette LIFO rule: middlewares registered LATER run EARLIER
    (outermost). Call this function AFTER `resolve_library` so execution order is:
        origin_guard -> auth_guard -> resolve_library -> route handler.
    """

    @app.middleware("http")
    async def auth_guard(request: Request, call_next):
        expected = os.environ.get("BOBODAN_API_TOKEN", "").strip()
        if expected:
            path = request.url.path
            is_api = path == "/api" or path.startswith("/api/")
            if is_api and path != "/api/health":
                provided = extract_api_token(request)
                if not provided or not hmac.compare_digest(provided, expected):
                    return _unauthorized()
        return await call_next(request)

    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        client_host = request.client.host if request.client else None
        host_header = request.headers.get("host")
        if not is_allowed_host(host_header, client_host):
            return apply_security_headers(request, _forbidden("Forbidden Host header."))

        sec_fetch_site = request.headers.get("sec-fetch-site")
        if not is_allowed_fetch_site(sec_fetch_site):
            return apply_security_headers(request, _forbidden("Cross-site requests are forbidden."))

        origin_header = request.headers.get("origin")
        user_agent = request.headers.get("user-agent")
        if not is_allowed_origin(origin_header, client_host=client_host, user_agent=user_agent):
            return apply_security_headers(request, _forbidden("Forbidden Origin header."))

        response = await call_next(request)
        return apply_security_headers(request, response)
