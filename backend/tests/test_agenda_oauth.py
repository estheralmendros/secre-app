import base64
import hashlib
import io
import json
import socket
import threading
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from app.agenda import oauth
from app.agenda.config import load_calendar_config
from app.agenda.google import SCOPE, TOKEN_URL
from app.agenda.oauth import ClientSecret, OAuthError
from tests.agenda_fixtures import CLIENT_SECRET

SECRET_JSON = {
    "installed": {"client_id": "1234-abc.apps.googleusercontent.com", "client_secret": "GOCSPX-zzz"}
}


@pytest.fixture
def secret_file(tmp_path):
    path = tmp_path / "client_secret.json"
    path.write_text(json.dumps(SECRET_JSON), encoding="utf-8")
    return path


class Browser:
    """Fake ``open_browser``: records the URL and, in a thread, performs the redirect with urllib."""

    def __init__(self, **query):
        self.query = query  # overrides: code/state/error; a value of None drops the key
        self.url = None
        self.status = None
        self.body = None
        self.redirect_uri = None
        self.thread = None

    def __call__(self, url):
        self.url = url
        params = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        self.redirect_uri = params["redirect_uri"]
        answer = {"code": "abc", "state": params["state"]}
        answer.update(self.query)
        qs = "&".join(f"{k}={v}" for k, v in answer.items() if v is not None)
        self.thread = threading.Thread(target=self._hit, args=(self.redirect_uri + "?" + qs,))
        self.thread.start()
        return True

    def _hit(self, target):
        try:
            with urllib.request.urlopen(target, timeout=5) as r:
                self.status, self.body = r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            self.status, self.body = e.code, e.read().decode()

    def join(self):
        if self.thread:
            self.thread.join(5)


def port_is_free(redirect_uri):
    port = urlparse(redirect_uri).port
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))
    return True


def run(secret_file, browser, out=None, timeout_s=5, router=None):
    out = out or io.StringIO()
    with httpx.Client() as http:
        oauth.run_auth(secret_file, http=http, open_browser=browser, out=out, timeout_s=timeout_s)
    return out.getvalue()


def test_end_to_end_on_loopback(secret_file, tmp_path):
    browser = Browser()
    with respx.mock() as router:
        token = router.post(TOKEN_URL).respond(200, json={"refresh_token": "1//rt-xyz", "access_token": "a"})
        text = run(secret_file, browser)
    browser.join()
    url = urlparse(browser.url)
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert f"{url.scheme}://{url.netloc}{url.path}" == oauth.AUTH_URL
    assert q["response_type"] == "code" and q["client_id"] == SECRET_JSON["installed"]["client_id"]
    assert q["code_challenge_method"] == "S256" and q["access_type"] == "offline"
    assert q["prompt"] == "consent" and q["scope"] == SCOPE
    redirect = urlparse(q["redirect_uri"])
    assert redirect.hostname == "127.0.0.1" and redirect.scheme == "http" and redirect.path == "/"
    assert browser.status == 200 and "Listo" in browser.body
    form = {k: v[0] for k, v in parse_qs(token.calls[0].request.content.decode()).items()}
    assert form["grant_type"] == "authorization_code" and form["code"] == "abc"
    assert form["redirect_uri"] == q["redirect_uri"]
    assert form["client_secret"] == "GOCSPX-zzz"
    digest = hashlib.sha256(form["code_verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == q["code_challenge"]
    assert browser.url in text
    block = text.split("# --- calendar.yml ---\n")[1].split("# --- fin ---")[0]
    path = tmp_path / "calendar.yml"
    path.write_text(block, encoding="utf-8")
    config = load_calendar_config(path)
    assert config.client_id == SECRET_JSON["installed"]["client_id"]
    assert config.client_secret == "GOCSPX-zzz" and config.refresh_token == "1//rt-xyz"
    assert config.calendar_ids == ("primary",)
    assert port_is_free(browser.redirect_uri)


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ({"state": "wrong"}, "La respuesta no corresponde a esta autorización (state). Vuelve a intentarlo."),
        (
            {"code": None, "error": "access_denied"},
            "Has denegado el acceso. Vuelve a ejecutar el comando para autorizarlo.",
        ),
    ],
)
def test_bad_redirects(secret_file, query, message):
    browser = Browser(**query)
    with respx.mock(assert_all_called=False) as router:
        token = router.post(TOKEN_URL)
        with pytest.raises(OAuthError) as exc:
            run(secret_file, browser)
    browser.join()
    assert str(exc.value) == message
    assert token.call_count == 0
    assert port_is_free(browser.redirect_uri)


def test_other_paths_get_404_and_are_ignored(secret_file):
    class Favicon(Browser):
        def _hit(self, target):
            base = target.split("?")[0]
            try:
                urllib.request.urlopen(base + "favicon.ico", timeout=5)
            except urllib.error.HTTPError as e:
                self.favicon = e.code
            super()._hit(target)

    browser = Favicon()
    with respx.mock() as router:
        router.post(TOKEN_URL).respond(200, json={"refresh_token": "rt"})
        run(secret_file, browser)
    browser.join()
    assert browser.favicon == 404 and browser.status == 200


def test_idle_connection_does_not_stall_the_flow(secret_file, monkeypatch):
    monkeypatch.setattr(oauth._Handler, "timeout", 0.3)
    idle = []

    class Idle(Browser):
        def __call__(self, url):
            host, port = urlparse(parse_qs(urlparse(url).query)["redirect_uri"][0]).netloc.split(":")
            sock = socket.create_connection((host, int(port)))  # connects, sends nothing
            idle.append(sock)
            return super().__call__(url)

    browser = Idle()
    with respx.mock() as router:
        router.post(TOKEN_URL).respond(200, json={"refresh_token": "rt"})
        try:
            run(secret_file, browser, timeout_s=5)
        finally:
            for s in idle:
                s.close()
    browser.join()
    assert browser.status == 200


def test_handler_has_a_socket_timeout():
    assert oauth._Handler.timeout and oauth._Handler.timeout <= 10


def test_server_creation_failure_is_an_oauth_error(secret_file, monkeypatch):
    def boom(*a, **kw):
        raise OSError(98, "Address already in use")

    monkeypatch.setattr(oauth, "_Server", boom)
    with pytest.raises(OAuthError) as exc:
        run(secret_file, lambda url: False)
    assert str(exc.value).startswith("No se pudo abrir el puerto local para la autorización (")


def test_timeout(secret_file):
    seen = {}

    def lazy(url):
        seen["uri"] = parse_qs(urlparse(url).query)["redirect_uri"][0]
        return False

    with pytest.raises(OAuthError) as exc:
        run(secret_file, lazy, timeout_s=0.2)
    assert str(exc.value) == "No llegó la autorización en 5 minutos. Vuelve a intentarlo."
    assert port_is_free(seen["uri"])


def test_browser_failure_is_ignored(secret_file):
    def boom(url):
        raise RuntimeError("no browser")

    with pytest.raises(OAuthError) as exc:
        run(secret_file, boom, timeout_s=0.2)
    assert "No llegó" in str(exc.value)


def test_token_answer_without_refresh_token(secret_file):
    browser = Browser()
    with respx.mock() as router:
        router.post(TOKEN_URL).respond(200, json={"access_token": "a"})
        with pytest.raises(OAuthError) as exc:
            run(secret_file, browser)
    browser.join()
    assert str(exc.value) == (
        "Google no devolvió un refresh token: revoca el acceso de la app en "
        "myaccount.google.com/permissions y vuelve a intentarlo."
    )
    assert port_is_free(browser.redirect_uri)


def test_token_rejection_names_only_google_error_code(secret_file):
    browser = Browser()
    with respx.mock() as router:
        router.post(TOKEN_URL).respond(400, json={"error": "invalid_grant", "error_description": "leaky"})
        with pytest.raises(OAuthError) as exc:
            run(secret_file, browser)
    browser.join()
    assert "invalid_grant" in str(exc.value)
    assert "leaky" not in str(exc.value) and "GOCSPX-zzz" not in str(exc.value)


def test_exchange_code_transport_error(secret_file):
    with respx.mock() as router:
        router.post(TOKEN_URL).mock(side_effect=httpx.ConnectError("x"))
        with httpx.Client() as http, pytest.raises(OAuthError) as exc:
            oauth.exchange_code(http, ClientSecret("id", "sec"), "c", "v", "http://127.0.0.1:1/")
    assert "ConnectError" in str(exc.value) and "sec" not in str(exc.value).replace("secret", "")


def test_server_binds_loopback_only(secret_file, monkeypatch):
    bound = []

    class Spy(oauth._Server):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            bound.append(self.server_address)

    monkeypatch.setattr(oauth, "_Server", Spy)
    with pytest.raises(OAuthError):
        run(secret_file, lambda url: False, timeout_s=0.1)
    assert bound[0][0] == "127.0.0.1" and bound[0][1] != 0


def test_web_client_file_is_rejected(tmp_path):
    path = tmp_path / "web.json"
    path.write_text(json.dumps({"web": {"client_id": "a", "client_secret": "b"}}))
    with pytest.raises(OAuthError) as exc:
        oauth.load_client_secret(path)
    assert "«Aplicación web»" in str(exc.value) and "«App de escritorio»" in str(exc.value)


@pytest.mark.parametrize(
    "content",
    [
        None,
        "not json",
        "[]",
        "{}",
        json.dumps({"installed": {"client_id": "a"}}),
        json.dumps({"installed": {"client_id": "a", "client_secret": ""}}),
    ],
)
def test_bad_client_files_name_the_file_not_the_secret(tmp_path, content):
    path = tmp_path / "cs.json"
    if content is not None:
        path.write_text(content)
    with pytest.raises(OAuthError) as exc:
        oauth.load_client_secret(path)
    assert str(path) in str(exc.value)


def test_load_client_secret_ok_and_repr_hides_secret(secret_file):
    secret = oauth.load_client_secret(secret_file)
    assert secret.client_id == SECRET_JSON["installed"]["client_id"] and secret.client_secret == "GOCSPX-zzz"
    assert "GOCSPX" not in repr(secret)


def test_pkce_shape():
    verifier, challenge = oauth.make_pkce()
    assert 43 <= len(verifier) <= 128
    digest = hashlib.sha256(verifier.encode()).digest()
    assert challenge == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    assert oauth.make_pkce()[0] != verifier


def test_render_block_quotes_secrets_as_json():
    block = oauth.render_block(ClientSecret("id", 'se"c'), "1//rt")
    assert 'client_secret: "se\\"c"' in block and 'refresh_token: "1//rt"' in block
    assert CLIENT_SECRET not in block
