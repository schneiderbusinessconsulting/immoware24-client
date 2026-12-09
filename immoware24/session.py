"""Authenticated session handling for an Immoware24 instance.

Immoware24 offers no public REST API. This module logs in the same way a
browser does (session cookie), keeps the session alive, logs in again when it
expires and throttles requests so the server is not hammered.

Nothing in here is specific to one customer: the hosts and the credentials are
passed in by the caller.
"""

from __future__ import annotations

import os
import time
from typing import Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

DEFAULT_USER_AGENT = "immoware24-client/0.1"
LOGIN_PATH = "/auth/login"


class LoginError(RuntimeError):
    """Raised when the server rejects the credentials or the session cannot be restored."""


class ImmowareSession:
    """A logged-in session with auto-relogin, keepalive and throttling.

    Args:
        base_url: Host of the application itself, e.g. ``https://app.example``.
        www_url: Host that serves the login form, e.g. ``https://www.example``.
        mandator: Client (Mandant) identifier of your Immoware24 account.
        user: User name.
        password: Password. Never hard-code it; read it from the environment.
        object_id: Property object used for the post-login check and keepalive.
        delay: Minimum seconds between two requests.
        keepalive_every: Send a cheap keepalive request every N requests.
        timeout: Seconds to wait for the server before giving up.
        user_agent: Value of the ``User-Agent`` header.
        quiet: Suppress progress messages.
        http: Optional ``requests.Session``, mainly for tests.
    """

    def __init__(
        self,
        base_url: str,
        www_url: str,
        mandator: str,
        user: str,
        password: str,
        *,
        object_id: int = 1,
        delay: float = 0.4,
        keepalive_every: int = 15,
        timeout: float = 30.0,
        user_agent: str = DEFAULT_USER_AGENT,
        quiet: bool = False,
        http: Optional[requests.Session] = None,
    ) -> None:
        for name, value in (
            ("base_url", base_url),
            ("www_url", www_url),
            ("mandator", mandator),
            ("user", user),
            ("password", password),
        ):
            if not value:
                raise ValueError(f"{name} must not be empty")

        self.base_url = base_url.rstrip("/")
        self.www_url = www_url.rstrip("/")
        self._mandator = mandator
        self._user = user
        self._password = password
        self.object_id = object_id
        self.delay = delay
        self.keepalive_every = keepalive_every
        self.timeout = timeout
        self.quiet = quiet

        self.http = http or requests.Session()
        self.http.headers.update({"User-Agent": user_agent})

        self.logged_in = False
        self.request_count = 0
        self.login_count = 0
        self._last_request = 0.0

    @classmethod
    def from_env(cls, **kwargs) -> "ImmowareSession":
        """Build a session from ``IMMOWARE_*`` environment variables."""
        names = {
            "base_url": "IMMOWARE_BASE",
            "www_url": "IMMOWARE_WWW",
            "mandator": "IMMOWARE_MANDATOR",
            "user": "IMMOWARE_USER",
            "password": "IMMOWARE_PASSWORD",
        }
        missing = [env for env in names.values() if not os.getenv(env)]
        if missing:
            raise ValueError("Missing environment variables: " + ", ".join(missing))
        values = {key: os.environ[env] for key, env in names.items()}
        return cls(**values, **kwargs)

    # -- internals ---------------------------------------------------------

    def _log(self, message: str) -> None:
        if not self.quiet:
            print(message)

    def _throttle(self) -> None:
        wait = self.delay - (time.time() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.time()

    def _dashboard_url(self) -> str:
        oid = self.object_id
        return f"{self.base_url}/dashboard/index/index/o/{oid}/go/{oid}"

    def _get(self, url: str) -> requests.Response:
        return self.http.get(url, allow_redirects=True, timeout=self.timeout)

    @staticmethod
    def _is_login_url(url: str) -> bool:
        # Only the path counts, a query string like "?next=/auth/login" does not.
        return LOGIN_PATH in urlparse(url).path.lower()

    def _looks_logged_out(self, response: requests.Response) -> bool:
        if self._is_login_url(response.url):
            return True
        return len(response.text) < 5000 and "EINLOGGEN" in response.text

    def _accept_notification(self, response: requests.Response) -> None:
        """Click through the 'continue to the application' notice, if shown."""
        soup = BeautifulSoup(response.text, "html.parser")
        form = soup.find("form")
        if form is None:
            return
        data = {
            field.get("name"): field.get("value", "")
            for field in form.find_all("input")
            if field.get("name") and field.get("type") != "submit"
        }
        data["accept"] = "Weiter zur Anwendung"
        self.http.post(
            f"{self.www_url}/router/auth/show-notification",
            data=data,
            allow_redirects=True,
            timeout=self.timeout,
        )

    # -- public API --------------------------------------------------------

    def login(self) -> None:
        """Log in. Raises ``LoginError`` if the credentials are rejected."""
        self._log("[auth] logging in")
        self._get(f"{self.www_url}/router/auth/login")
        response = self.http.post(
            f"{self.www_url}/router/auth/login",
            data={
                "mandator": self._mandator,
                "user": self._user,
                "password": self._password,
                "submit": "Einloggen",
            },
            allow_redirects=True,
            timeout=self.timeout,
        )

        if "show-notification" in response.url or "Weiter zur Anwendung" in response.text:
            self._accept_notification(response)

        check = self._get(self._dashboard_url())
        if self._is_login_url(check.url):
            self.logged_in = False
            raise LoginError("Login failed, check mandator, user and password")

        self.logged_in = True
        self.login_count += 1
        self._log("[auth] logged in")

    def ensure_logged_in(self) -> None:
        if not self.logged_in:
            self.login()

    def get_html(self, path: str) -> str:
        """GET ``path`` (relative to ``base_url``) and return the HTML text.

        Raises ``LoginError`` if the session cannot be restored and
        ``requests.HTTPError`` for HTTP error status codes.
        """
        self.ensure_logged_in()
        self._throttle()
        self.request_count += 1

        if self.keepalive_every and self.request_count % self.keepalive_every == 0:
            self._get(self._dashboard_url())
            self._throttle()

        url = f"{self.base_url}{path}"
        response = self._get(url)

        if self._looks_logged_out(response):
            self._log("[auth] session expired, logging in again")
            self.login()
            self._throttle()
            response = self._get(url)
            if self._looks_logged_out(response):
                raise LoginError("Session could not be restored after logging in again")

        response.raise_for_status()
        response.encoding = "utf-8"
        return response.text

    def post_form(self, path: str, data: dict) -> requests.Response:
        """POST form data to ``path`` and return the response.

        Raises ``LoginError`` if the session cannot be restored and
        ``requests.HTTPError`` for HTTP error status codes.
        """
        self.ensure_logged_in()
        self._throttle()
        self.request_count += 1

        url = f"{self.base_url}{path}"
        response = self.http.post(url, data=data, allow_redirects=True, timeout=self.timeout)

        if self._is_login_url(response.url):
            self._log("[auth] session expired, logging in again")
            self.login()
            self._throttle()
            response = self.http.post(url, data=data, allow_redirects=True, timeout=self.timeout)
            if self._is_login_url(response.url):
                raise LoginError("Session could not be restored after logging in again")

        response.raise_for_status()
        return response

    def stats(self) -> dict:
        return {"requests": self.request_count, "logins": self.login_count}
