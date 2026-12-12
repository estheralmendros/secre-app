"""OAuth helper for ``calendar-auth`` (specs/calendar/prd2.md section 2). Runs on the PC, once.

Needs no ``ASSISTANT_*`` variable and touches no database. ``OAuthError`` messages are Spanish (the CLI
prints them); they never contain the client secret or any token.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import sys
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from app.agenda.google import SCOPE, TOKEN_URL

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
AUTH_TIMEOUT_S = 300


class OAuthError(Exception):
    """str() is the Spanish message printed by the CLI (exit 1)."""


@dataclass(frozen=True)
class ClientSecret:
    client_id: str
    client_secret: str = field(repr=False)


def load_client_secret(path: Path) -> ClientSecret:
    """Read the Desktop-app client JSON downloaded from Google Cloud Console."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise OAuthError(f"No existe el archivo {path}.") from None
    except (OSError, ValueError):
        raise OAuthError(f"No se pudo leer {path} como JSON de cliente OAuth.") from None
    if isinstance(data, dict) and "web" in data and "installed" not in data:
        raise OAuthError(
            "Este archivo es de un cliente «Aplicación web»: crea un cliente OAuth de tipo "
            "«App de escritorio» (ver deploy/INSTALL.md)."
        )
    block = data.get("installed") if isinstance(data, dict) else None
    client_id = block.get("client_id") if isinstance(block, dict) else None
    client_secret = block.get("client_secret") if isinstance(block, dict) else None
    if not (isinstance(client_id, str) and client_id and isinstance(client_secret, str) and client_secret):
        raise OAuthError(f"{path}: falta «installed» con client_id y client_secret (¿es el JSON correcto?).")
    return ClientSecret(client_id, client_secret)


def make_pkce() -> tuple[str, str]:
    """(verifier, S256 challenge)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def build_auth_url(client_id: str, redirect_uri: str, challenge: str, state: str) -> str:
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": SCOPE,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
        }
    )
    return f"{AUTH_URL}?{query}"


def exchange_code(
    http: httpx.Client, secret: ClientSecret, code: str, verifier: str, redirect_uri: str
) -> str:
    """POST the authorization code to the token endpoint; returns the refresh token."""
    try:
        response = http.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": secret.client_id,
                "client_secret": secret.client_secret,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
    except httpx.TransportError as exc:
        raise OAuthError(f"No se pudo contactar con Google ({type(exc).__name__}).") from None
    try:
        body: Any = response.json()
    except ValueError:
        body = None
    if response.status_code != 200:
        error = body.get("error") if isinstance(body, dict) else None
        detail = error if isinstance(error, str) and error.replace("_", "").isalnum() else "desconocido"
        raise OAuthError(
            f"Google rechazó el código de autorización (error: {detail}, http {response.status_code})."
        )
    token = body.get("refresh_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise OAuthError(
            "Google no devolvió un refresh token: revoca el acceso de la app en "
            "myaccount.google.com/permissions y vuelve a intentarlo."
        )
    return token


def render_block(secret: ClientSecret, refresh_token: str) -> str:
    """A valid ``calendar.yml``; each secret is a JSON-quoted (= YAML double-quoted) string."""
    return (
        f"client_id: {json.dumps(secret.client_id)}\n"
        f"client_secret: {json.dumps(secret.client_secret)}\n"
        f"refresh_token: {json.dumps(refresh_token)}\n"
        "calendar_ids: [primary]\n"
        "working_hours:   # edítalo: días mon..sun, rangos HH:MM-HH:MM separados por comas\n"
        '  mon: "09:00-18:00"\n'
        '  tue: "09:00-18:00"\n'
        '  wed: "09:00-18:00"\n'
        '  thu: "09:00-18:00"\n'
        '  fri: "09:00-18:00"\n'
        "min_free_minutes: 30\n"
        "sync_minutes: 10\n"
    )


class _Server(http.server.HTTPServer):
    result: dict[str, str] | None = None


class _Handler(http.server.BaseHTTPRequestHandler):
    server: _Server
    timeout = 5  # an idle connection (browser preconnect, port probe) must not block the wait loop

    def do_GET(self) -> None:  # noqa: N802 (stdlib name)
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path != "/" or not ("code" in query or "error" in query):
            self._reply(404, "No encontrado.")
            return
        self.server.result = query
        if "error" in query:
            self._reply(200, "No se ha autorizado. Vuelve a la terminal.")
        else:
            self._reply(200, "Listo: ya puedes cerrar esta pestaña y volver a la terminal.")

    def _reply(self, status: int, text: str) -> None:
        body = f"<!doctype html><meta charset=utf-8><title>Asistente</title><p>{escape(text)}</p>".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (stdlib signature)
        pass  # the query holds the authorization code


def _wait_for_redirect(server: _Server, timeout_s: float) -> dict[str, str]:
    deadline = time.monotonic() + timeout_s
    server.timeout = 0.1
    while server.result is None:
        if time.monotonic() >= deadline:
            raise OAuthError("No llegó la autorización en 5 minutos. Vuelve a intentarlo.")
        server.handle_request()
    return server.result


def run_auth(
    client_secret_path: Path,
    *,
    http: httpx.Client,
    open_browser: Callable[[str], bool] = webbrowser.open,
    out: TextIO = sys.stdout,
    timeout_s: float = AUTH_TIMEOUT_S,
) -> None:
    secret = load_client_secret(client_secret_path)
    verifier, challenge = make_pkce()
    state = secrets.token_urlsafe(16)
    try:
        server = _Server(("127.0.0.1", 0), _Handler)
    except OSError as exc:
        raise OAuthError(f"No se pudo abrir el puerto local para la autorización ({exc}).") from None
    try:
        redirect_uri = f"http://127.0.0.1:{server.server_address[1]}/"
        url = build_auth_url(secret.client_id, redirect_uri, challenge, state)
        print("Abriendo el navegador para autorizar el acceso de solo lectura a Google Calendar.", file=out)
        print("Si no se abre, copia esta URL en el navegador:", file=out)
        print(url, file=out)
        print("Esperando la autorización (máximo 5 minutos)...", file=out)
        out.flush()
        try:
            open_browser(url)
        except Exception:  # noqa: BLE001 - the URL is already printed
            pass
        result = _wait_for_redirect(server, timeout_s)
    finally:
        server.server_close()
    if result.get("state") != state:
        raise OAuthError("La respuesta no corresponde a esta autorización (state). Vuelve a intentarlo.")
    if result.get("error") == "access_denied":
        raise OAuthError("Has denegado el acceso. Vuelve a ejecutar el comando para autorizarlo.")
    if "code" not in result:
        error = result.get("error", "desconocido")[:40]
        raise OAuthError(f"Google devolvió un error de autorización ({error}).")
    refresh_token = exchange_code(http, secret, result["code"], verifier, redirect_uri)
    print("\nAutorización correcta. Pega este bloque en la Pi:", file=out)
    print("  sudoedit /etc/assistant/calendar.yml", file=out)
    print("  sudo systemctl restart assistant", file=out)
    print("Contiene secretos: no lo compartas ni lo guardes en el repositorio.\n", file=out)
    print("# --- calendar.yml ---", file=out)
    print(render_block(secret, refresh_token), end="", file=out)
    print("# --- fin ---", file=out)
