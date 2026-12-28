"""Spotify and Strava renew an expired access token during a sync."""

from __future__ import annotations

import base64
import json
from datetime import datetime
from urllib.parse import parse_qs

import httpx
import pytest

from ultron.connectors.spotify import SpotifyConnector
from ultron.connectors.strava import StravaConnector

_TOKENS = {
    "access_token": "old",
    "refresh_token": "refresh-1",
    "client_id": "id",
    "client_secret": "secret",
}


@pytest.fixture(params=[SpotifyConnector, StravaConnector], ids=["spotify", "strava"])
def connector(request, tmp_path):
    path = tmp_path / "tokens.json"
    path.write_text(json.dumps(_TOKENS), encoding="utf-8")
    return request.param(token_path=str(path))


@pytest.fixture()
def service(monkeypatch):
    """A fake API that accepts only the token "new", and its token endpoint."""

    class Service:
        refreshes = []
        reply = {"access_token": "new", "expires_in": 3600}
        status = 401

    def get(url, *, headers, **kwargs):
        ok = headers["Authorization"] == "Bearer new"
        body = {"items": []} if "spotify" in url else []
        return httpx.Response(
            200 if ok else Service.status, json=body, request=httpx.Request("GET", url)
        )

    def post(url, *, data, headers=None, **kwargs):
        request = httpx.Request("POST", url, data=data, headers=headers)
        Service.refreshes.append(request)
        return httpx.Response(200, json=Service.reply, request=request)

    Service.refreshes = []
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    return Service


def _saved(connector):
    return json.loads(connector._token_path.read_text(encoding="utf-8"))


def test_expired_token_is_renewed_and_saved(connector, service):
    list(connector.sync(since=datetime(2026, 4, 1)))
    list(connector.sync(since=datetime(2026, 4, 1)))

    (request,) = service.refreshes
    form = parse_qs(request.content.decode())
    assert form["grant_type"] == ["refresh_token"]
    assert form["refresh_token"] == ["refresh-1"]
    if connector.connector_id == "spotify":
        login = base64.b64encode(b"id:secret").decode()
        assert request.headers["Authorization"] == f"Basic {login}"
    else:
        assert form["client_id"] == ["id"]
        assert form["client_secret"] == ["secret"]
    assert _saved(connector) == {**_TOKENS, "access_token": "new", "expires_in": 3600}


def test_a_replaced_refresh_token_is_kept(connector, service):
    service.reply = {"access_token": "new", "refresh_token": "refresh-2"}

    list(connector.sync(since=datetime(2026, 4, 1)))

    assert _saved(connector)["refresh_token"] == "refresh-2"


def test_other_errors_do_not_renew_the_token(connector, service):
    service.status = 429

    with pytest.raises(httpx.HTTPStatusError):
        list(connector.sync(since=datetime(2026, 4, 1)))

    assert service.refreshes == []


def test_without_a_refresh_token_it_asks_to_connect_again(connector, service):
    connector._token_path.write_text('{"access_token": "old"}', encoding="utf-8")

    with pytest.raises(RuntimeError, match="connect it again"):
        list(connector.sync(since=datetime(2026, 4, 1)))
