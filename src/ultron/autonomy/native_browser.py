"""Read-only, host-scoped browser tool for native autonomy tasks."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from ultron.autonomy.browser_policy import (
    browser_url_allowed,
    normalize_browser_hosts,
)
from ultron.core.types import ToolResult
from ultron.tools._stubs import BaseTool, ToolSpec


class _IsolatedBrowserSession:
    """Fresh ephemeral Playwright context with service workers/downloads off."""

    def __init__(self) -> None:
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

    @property
    def page(self):
        if self._page is None:
            from playwright.sync_api import sync_playwright

            self._playwright = sync_playwright().start()
            self._browser = self._playwright.chromium.launch(headless=True)
            self._context = self._browser.new_context(
                service_workers="block",
                accept_downloads=False,
                java_script_enabled=False,
            )
            self._page = self._context.new_page()
        return self._page

    def close(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        finally:
            try:
                if self._browser is not None:
                    self._browser.close()
            finally:
                try:
                    if self._playwright is not None:
                        self._playwright.stop()
                finally:
                    self._page = self._context = self._browser = self._playwright = None


class NativeBrowserReadTool(BaseTool):
    """Navigate and read public pages without form, click, or profile access."""

    tool_id = "native_browser_read"
    is_local = False

    def __init__(self, allowed_hosts: list[str] | tuple[str, ...]) -> None:
        self._allowed_hosts = normalize_browser_hosts(list(allowed_hosts))
        if not self._allowed_hosts:
            raise ValueError("At least one exact browser hostname must be approved.")
        # A fresh context prevents access to the user's authenticated browser.
        self._session = _IsolatedBrowserSession()
        self._routed_page = None
        self._audit_log: list[dict[str, Any]] = []

    @property
    def audit_log(self) -> list[dict[str, Any]]:
        return [dict(entry) for entry in self._audit_log]

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Open and read a public web page using the task's exact approved "
                "hostnames. This tool cannot click, type, submit forms, or use "
                "the user's authenticated browser profile."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": (
                            "HTTP(S) URL on an exact task-approved hostname."
                        ),
                    },
                    "wait_for": {
                        "type": "string",
                        "enum": ["load", "domcontentloaded", "networkidle"],
                    },
                },
                "required": ["url"],
            },
            category="browser",
            timeout_seconds=30.0,
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        url = str(params.get("url") or "").strip()
        wait_for = params.get("wait_for", "load")
        if wait_for not in {"load", "domcontentloaded", "networkidle"}:
            wait_for = "load"
        host = self._host_for_audit(url)
        if not self._url_is_allowed(url):
            return self._record(
                host,
                success=False,
                reason="URL is outside the task's approved browser scope.",
            )

        try:
            page = self._session.page
            if self._routed_page is not page:
                page.context.route("**/*", self._guard_request)
                route_web_socket = getattr(page.context, "route_web_socket", None)
                if callable(route_web_socket):
                    route_web_socket("**/*", lambda socket: socket.close())
                self._routed_page = page
            response = page.goto(url, wait_until=wait_for, timeout=20_000)
            final_url = str(getattr(page, "url", "") or url)
            if not self._url_is_allowed(final_url):
                return self._record(
                    self._host_for_audit(final_url),
                    success=False,
                    reason="Browser navigation left the task's approved scope.",
                )
            title = str(page.title() or "")[:500]
            text = str(page.inner_text("body") or "")
            if len(text) > 5000:
                text = text[:5000] + "\n\n[Content truncated]"
            final_host = self._host_for_audit(final_url)
            status = getattr(response, "status", None) if response else None
            result = self._record(
                final_host,
                success=True,
                status=status,
                title=title,
            )
            result.content = f"Title: {title}\n\n{text}"
            result.metadata.update(
                {"host": final_host, "status": status, "title": title}
            )
            return result
        except ImportError:
            return self._record(
                host,
                success=False,
                reason="Playwright is unavailable; install the browser extra.",
            )
        except Exception as exc:
            # Do not echo raw URLs or query strings from third-party exceptions
            # into persisted output or the model context.
            return self._record(
                host,
                success=False,
                reason=f"Browser navigation failed ({type(exc).__name__}).",
            )

    def _url_is_allowed(self, url: str) -> bool:
        if not browser_url_allowed(url, self._allowed_hosts):
            return False
        from ultron.security.ssrf import check_ssrf

        try:
            return check_ssrf(url) is None
        except Exception:
            return False

    def _guard_request(self, route: Any) -> None:
        """Check each resource and redirect before Chromium is allowed to fetch it."""
        try:
            allowed = (
                str(route.request.method).upper() in {"GET", "HEAD"}
                and self._url_is_allowed(str(route.request.url))
            )
        except Exception:
            allowed = False
        if allowed:
            route.continue_()
        else:
            route.abort()

    def _record(
        self,
        host: str,
        *,
        success: bool,
        reason: str = "",
        status: int | None = None,
        title: str = "",
    ) -> ToolResult:
        event: dict[str, Any] = {
            "operation": "navigate_read",
            "host": host,
            "success": success,
        }
        if status is not None:
            event["status"] = status
        if title:
            event["title"] = title[:200]
        if reason:
            event["reason"] = reason
        self._audit_log.append(event)
        return ToolResult(
            tool_name=self.tool_id,
            content=reason or f"Read page from approved host {host}.",
            success=success,
            metadata={key: value for key, value in event.items() if key != "operation"},
        )

    @staticmethod
    def _host_for_audit(url: str) -> str:
        try:
            return (urlsplit(url).hostname or "")[:253]
        except ValueError:
            return ""

    def close(self) -> None:
        self._session.close()


__all__ = ["NativeBrowserReadTool"]
