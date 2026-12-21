from __future__ import annotations

from types import SimpleNamespace

import pytest

from ultron.autonomy.browser_policy import (
    browser_url_allowed,
    normalize_browser_hosts,
)
from ultron.autonomy.native_browser import NativeBrowserReadTool


@pytest.mark.parametrize(
    "value",
    [
        ["*.example.com"],
        ["https://example.com"],
        ["example.com:443"],
        ["localhost"],
        ["service.local"],
        ["127.0.0.1"],
        ["example.com", "EXAMPLE.COM."],
        ["a" * 64 + ".example.com"],
        "example.com",
    ],
)
def test_browser_host_policy_rejects_non_exact_or_non_public_names(value):
    with pytest.raises(ValueError):
        normalize_browser_hosts(value)


def test_browser_host_policy_canonicalizes_exact_dns_names():
    assert normalize_browser_hosts(["Docs.Example.com."]) == ("docs.example.com",)


@pytest.mark.parametrize(
    "url",
    [
        "http://docs.example.com",
        "https://docs.example.com:443/guide",
    ],
)
def test_browser_url_policy_allows_exact_host_standard_ports(url):
    assert browser_url_allowed(url, ("docs.example.com",))


@pytest.mark.parametrize(
    "url",
    [
        "https://sub.docs.example.com",
        "https://docs.example.com:8443",
        "https://user:pass@docs.example.com",
        "file:///C:/Users/secret.txt",
        "https://other.example.com",
    ],
)
def test_browser_url_policy_rejects_urls_outside_scope(url):
    assert not browser_url_allowed(url, ("docs.example.com",))


class _FakeRoute:
    def __init__(self, url: str, method: str = "GET") -> None:
        self.request = SimpleNamespace(url=url, method=method)
        self.continued = False
        self.aborted = False

    def continue_(self) -> None:
        self.continued = True

    def abort(self) -> None:
        self.aborted = True


class _FakePage:
    def __init__(self) -> None:
        self.url = "https://docs.example.com/guide"
        self.handler = None
        self.routes: list[_FakeRoute] = []
        self.context = SimpleNamespace(
            route=self._route,
            route_web_socket=lambda _pattern, _handler: None,
        )

    def _route(self, pattern, handler):
        assert pattern == "**/*"
        self.handler = handler

    def goto(self, url, *, wait_until, timeout):
        assert wait_until == "load"
        assert timeout == 20_000
        for request_url, method in (
            (url, "GET"),
            ("https://cdn.example.net/image.png", "GET"),
            ("https://docs.example.com/form", "POST"),
        ):
            route = _FakeRoute(request_url, method)
            self.routes.append(route)
            self.handler(route)
        return SimpleNamespace(status=200)

    @staticmethod
    def title():
        return "Installation"

    @staticmethod
    def inner_text(_selector):
        return "Install the package from the official documentation."


class _FakeSession:
    def __init__(self) -> None:
        self._page = _FakePage()
        self.closed = False

    @property
    def page(self):
        return self._page

    def close(self):
        self.closed = True


def test_native_browser_read_guards_resources_and_records_metadata(
    monkeypatch,
):
    import ultron.security.ssrf as ssrf_module

    session = _FakeSession()
    monkeypatch.setattr(
        "ultron.autonomy.native_browser._IsolatedBrowserSession",
        lambda: session,
    )
    monkeypatch.setattr(ssrf_module, "check_ssrf", lambda _url: None)
    tool = NativeBrowserReadTool(["docs.example.com"])

    result = tool.execute(
        url="https://docs.example.com/guide?private=do-not-log"
    )

    assert result.success
    assert "Installation" in result.content
    assert session._page.routes[0].continued
    assert session._page.routes[1].aborted
    assert session._page.routes[2].aborted
    assert result.metadata["host"] == "docs.example.com"
    assert "private=do-not-log" not in repr(tool.audit_log)
    assert tool.audit_log[0]["operation"] == "navigate_read"

    tool.close()
    assert session.closed


def test_native_browser_read_rejects_out_of_scope_or_ssrf_urls(monkeypatch):
    import ultron.security.ssrf as ssrf_module

    session = _FakeSession()
    monkeypatch.setattr(
        "ultron.autonomy.native_browser._IsolatedBrowserSession",
        lambda: session,
    )
    tool = NativeBrowserReadTool(["docs.example.com"])

    monkeypatch.setattr(ssrf_module, "check_ssrf", lambda _url: None)
    out_of_scope = tool.execute(url="https://sub.docs.example.com/guide")
    assert not out_of_scope.success
    assert not session._page.routes

    monkeypatch.setattr(
        ssrf_module, "check_ssrf", lambda _url: "URL resolves to private IP"
    )
    blocked = tool.execute(url="https://docs.example.com/guide")
    assert not blocked.success
    assert "outside the task's approved browser scope" in blocked.content
    assert not session._page.routes
    tool.close()
