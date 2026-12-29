"""Synchronous inference clients share trust settings, not HTTP state."""

from __future__ import annotations

import ssl
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx
import pytest

from ultron.core.config import UltronConfig
from ultron.core.registry import EngineRegistry
from ultron.engine import _http
from ultron.engine._discovery import get_engine
from ultron.engine.nim import NIMEngine
from ultron.engine.ollama import OllamaEngine
from ultron.engine.openai_compat_engines import VLLMEngine


@pytest.fixture(autouse=True)
def _fresh_context(monkeypatch):
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(_http, "_default_context", None)


def test_clients_share_verified_context_but_close_independently():
    with patch.object(httpx, "Client", wraps=httpx.Client) as client:
        engines = [OllamaEngine(), VLLMEngine(), NIMEngine(host="https://nim.test")]
    try:
        contexts = [call.kwargs["verify"] for call in client.call_args_list]
        assert len(contexts) == 3
        assert all(ctx is contexts[0] for ctx in contexts)
        assert contexts[0].verify_mode == ssl.CERT_REQUIRED
        assert contexts[0].check_hostname

        assert len({engine._client for engine in engines}) == 3
        engines[0].close()
        assert engines[0]._client.is_closed
        assert all(not engine._client.is_closed for engine in engines[1:])
    finally:
        for engine in engines:
            engine.close()


def test_parallel_discovery_loads_the_default_bundle_once():
    with (
        patch.object(
            httpx, "create_ssl_context", wraps=httpx.create_ssl_context
        ) as load,
        ThreadPoolExecutor(max_workers=4) as pool,
    ):
        futures = [pool.submit(_http.shared_ssl_context) for _ in range(4)]
        contexts = [f.result() for f in futures]
    load.assert_called_once_with()
    assert all(ctx is contexts[0] for ctx in contexts)


@pytest.mark.parametrize("name", ["SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE"])
def test_environment_overrides_are_never_cached(monkeypatch, name):
    with patch.object(
        httpx, "create_ssl_context", side_effect=[object() for _ in range(3)]
    ):
        default = _http.shared_ssl_context()
        monkeypatch.setenv(name, "custom-path")
        custom = _http.shared_ssl_context()
        assert custom is not default
        assert _http.shared_ssl_context() is not custom
        monkeypatch.delenv(name)
        assert _http.shared_ssl_context() is default


def test_get_engine_observes_a_stopped_server_immediately():
    EngineRegistry.register_value("ollama", OllamaEngine)
    cfg = UltronConfig()
    cfg.engine.ollama.host = "http://localhost:11434"
    responses = [httpx.Response(200), httpx.ConnectError("stopped")]
    with patch.object(httpx.Client, "get", side_effect=responses) as probe:
        first = get_engine(cfg, "ollama")
        assert first is not None
        first[1].close()
        assert get_engine(cfg, "ollama") is None
        assert probe.call_count == 2
