"""Tests for the session manager, using a fake HTTP layer (no network)."""

import pytest
import requests

from immoware24.session import ImmowareSession, LoginError

BASE = "https://app.example.test"
WWW = "https://www.example.test"
LOGIN_URL = f"{WWW}/router/auth/login"
PAGE = "<html>" + "x" * 6000 + "</html>"


class FakeResponse:
    def __init__(self, url, text="", status_code=200):
        self.url = url
        self.text = text
        self.status_code = status_code
        self.encoding = None

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for {self.url}")


class FakeHttp:
    """Records calls and answers through a handler function."""

    def __init__(self, handler):
        self.headers = {}
        self.calls = []
        self.kwargs = []
        self._handler = handler

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, None))
        self.kwargs.append(kwargs)
        return self._handler("GET", url, None)

    def post(self, url, data=None, **kwargs):
        self.calls.append(("POST", url, data))
        self.kwargs.append(kwargs)
        return self._handler("POST", url, data)


def make_session(handler, **kwargs):
    http = FakeHttp(handler)
    session = ImmowareSession(
        BASE, WWW, "mandant", "user", "secret", delay=0, quiet=True, http=http, **kwargs
    )
    return session, http


def ok_handler(method, url, data):
    return FakeResponse(url, PAGE)


def test_empty_values_are_rejected():
    with pytest.raises(ValueError):
        ImmowareSession(BASE, WWW, "", "user", "secret")
    with pytest.raises(ValueError):
        ImmowareSession(BASE, WWW, "m", "user", "")


def test_user_agent_is_set():
    session, http = make_session(ok_handler, user_agent="test-agent")
    assert http.headers["User-Agent"] == "test-agent"
    assert session.base_url == BASE


def test_login_posts_credentials_and_checks_dashboard():
    session, http = make_session(ok_handler)
    session.login()

    assert session.logged_in is True
    assert session.stats() == {"requests": 0, "logins": 1}
    post = next(call for call in http.calls if call[0] == "POST")
    assert post[1] == LOGIN_URL
    assert post[2]["mandator"] == "mandant"
    assert post[2]["user"] == "user"
    assert post[2]["password"] == "secret"
    assert http.calls[-1][1] == f"{BASE}/dashboard/index/index/o/1/go/1"


def test_every_request_carries_a_timeout():
    session, http = make_session(ok_handler, timeout=12.5)
    session.get_html("/page")
    session.post_form("/save", {"a": "1"})

    assert http.kwargs and all(kw.get("timeout") == 12.5 for kw in http.kwargs)


def test_login_failure_raises():
    def handler(method, url, data):
        if url.startswith(BASE):
            return FakeResponse(LOGIN_URL, "login")
        return FakeResponse(url, "")

    session, _ = make_session(handler)
    with pytest.raises(LoginError):
        session.login()
    assert session.logged_in is False


def test_notification_is_accepted_with_hidden_fields():
    notice = (
        '<form action="/router/auth/show-notification">'
        '<input type="hidden" name="id" value="77">'
        '<input type="submit" name="accept" value="Weiter zur Anwendung"></form>'
    )

    def handler(method, url, data):
        if method == "POST" and url == LOGIN_URL:
            return FakeResponse(f"{WWW}/router/auth/show-notification", notice)
        return FakeResponse(url, PAGE)

    session, http = make_session(handler)
    session.login()

    accepted = [c for c in http.calls if c[1].endswith("/show-notification") and c[0] == "POST"]
    assert len(accepted) == 1
    assert accepted[0][2]["id"] == "77"
    assert accepted[0][2]["accept"] == "Weiter zur Anwendung"


def test_get_html_logs_in_lazily_and_returns_text():
    session, http = make_session(ok_handler)
    html = session.get_html("/some/page")

    assert html.startswith("<html>")
    assert session.login_count == 1
    assert session.request_count == 1
    assert http.calls[-1][1] == f"{BASE}/some/page"


def test_get_html_relogs_when_session_expired():
    state = {"expired": True}

    def handler(method, url, data):
        if url == f"{BASE}/page" and state["expired"]:
            state["expired"] = False
            return FakeResponse(LOGIN_URL, "EINLOGGEN")
        return FakeResponse(url, PAGE)

    session, _ = make_session(handler)
    html = session.get_html("/page")

    assert html.startswith("<html>")
    assert session.login_count == 2


def test_get_html_raises_when_relogin_does_not_help():
    def handler(method, url, data):
        if url == f"{BASE}/page":
            return FakeResponse(LOGIN_URL, "EINLOGGEN")
        return FakeResponse(url, PAGE)

    session, _ = make_session(handler)
    with pytest.raises(LoginError):
        session.get_html("/page")


def test_a_page_with_login_in_its_name_is_not_a_logout():
    def handler(method, url, data):
        return FakeResponse(url, PAGE)

    session, _ = make_session(handler)
    html = session.get_html("/user/login-history")

    assert html.startswith("<html>")
    assert session.login_count == 1


def test_a_login_path_in_the_query_string_is_not_a_logout():
    def handler(method, url, data):
        return FakeResponse(url, PAGE)

    session, _ = make_session(handler)
    session.get_html("/page?next=/auth/login")

    assert session.login_count == 1


def test_http_errors_are_raised():
    def handler(method, url, data):
        if url == f"{BASE}/missing":
            return FakeResponse(url, PAGE, status_code=404)
        return FakeResponse(url, PAGE)

    session, _ = make_session(handler)
    with pytest.raises(requests.HTTPError):
        session.get_html("/missing")


def test_post_form_relogs_when_redirected_to_login():
    state = {"expired": True}

    def handler(method, url, data):
        if method == "POST" and url == f"{BASE}/save" and state["expired"]:
            state["expired"] = False
            return FakeResponse(LOGIN_URL, "")
        return FakeResponse(url, "ok")

    session, _ = make_session(handler)
    response = session.post_form("/save", {"a": "1"})

    assert response.text == "ok"
    assert session.login_count == 2


def test_post_form_raises_when_relogin_does_not_help():
    def handler(method, url, data):
        if method == "POST" and url == f"{BASE}/save":
            return FakeResponse(LOGIN_URL, "")
        return FakeResponse(url, PAGE)

    session, _ = make_session(handler)
    with pytest.raises(LoginError):
        session.post_form("/save", {})


def test_keepalive_is_sent_every_n_requests():
    session, http = make_session(ok_handler, keepalive_every=2)
    dashboard = f"{BASE}/dashboard/index/index/o/1/go/1"
    session.get_html("/a")
    before = sum(1 for c in http.calls if c[1] == dashboard)
    session.get_html("/b")
    after = sum(1 for c in http.calls if c[1] == dashboard)

    assert after == before + 1


def test_from_env(monkeypatch):
    for name in ("IMMOWARE_BASE", "IMMOWARE_WWW", "IMMOWARE_MANDATOR", "IMMOWARE_USER", "IMMOWARE_PASSWORD"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValueError) as error:
        ImmowareSession.from_env()
    assert "IMMOWARE_BASE" in str(error.value)

    monkeypatch.setenv("IMMOWARE_BASE", BASE + "/")
    monkeypatch.setenv("IMMOWARE_WWW", WWW)
    monkeypatch.setenv("IMMOWARE_MANDATOR", "m")
    monkeypatch.setenv("IMMOWARE_USER", "u")
    monkeypatch.setenv("IMMOWARE_PASSWORD", "p")
    session = ImmowareSession.from_env(quiet=True)
    assert session.base_url == BASE
