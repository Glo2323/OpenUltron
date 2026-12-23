"""The release check shared by the CLI and the desktop app."""

from __future__ import annotations

import json
import subprocess
import time

import httpx
import pytest

from ultron import update_check, updater
from ultron.update_check import Release

SHA = "a" * 40


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for v in ("OPENJARVIS_NO_UPDATE_CHECK", "CI"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(update_check, "CACHE_PATH", tmp_path / "version-check.json")


def _github(monkeypatch, releases) -> list[str]:
    urls: list[str] = []

    def get(url, _accept):
        urls.append(url)
        if "/commits/" in url:
            return SHA
        return json.dumps(releases)

    monkeypatch.setattr(update_check, "_get", get)
    return urls


def _r(tag, **kw):
    return {"tag_name": tag, "prerelease": False, "draft": False, **kw}


def test_only_stable_desktop_releases_count(monkeypatch):
    urls = _github(
        monkeypatch,
        [
            _r("android-v9.0.0"),
            _r("ultron-v3.0.0", prerelease=True),
            _r("ultron-v2.5.0", draft=True),
            _r("ultron-v2.0.0-rc1"),
            _r("v7.0.0"),
            _r("ultron-v1.9.0"),
            _r("ultron-v1.10.0"),
        ],
    )
    assert update_check.fetch_latest() == Release("1.10.0", SHA)
    assert urls[0].startswith(
        "https://api.github.com/repos/codeWithNitish01/OpenUltron/releases"
    )
    assert urls[1].endswith("/commits/ultron-v1.10.0")


def test_no_release_yet(monkeypatch):
    _github(monkeypatch, [_r("android-v1.0.1")])
    assert update_check.latest_release() is None


def test_rate_limit_answer_is_an_error(monkeypatch):
    _github(monkeypatch, {"message": "API rate limit exceeded"})
    with pytest.raises(ValueError):
        update_check.latest_release()
    assert not update_check.CACHE_PATH.exists()


def test_unreachable_github_is_an_os_error(monkeypatch):
    def offline(*_a, **_k):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "get", offline)
    with pytest.raises(OSError, match="can't be reached"):
        update_check.latest_release()


def test_asks_github_once_a_day(monkeypatch):
    urls = _github(monkeypatch, [_r("ultron-v1.1.0")])
    first = update_check.latest_release()
    assert update_check.latest_release() == first
    assert len(urls) == 2  # the list and the tag's commit, once
    update_check.latest_release(force=True)
    assert len(urls) == 4
    data = json.loads(update_check.CACHE_PATH.read_text())
    data["last_check"] = time.time() - update_check.CACHE_TTL - 1
    update_check.CACHE_PATH.write_text(json.dumps(data))
    update_check.latest_release()
    assert len(urls) == 6


@pytest.mark.parametrize(
    "cache",
    [
        '{"last_check": 9e99, "latest_version": "9.9.9"}',
        json.dumps({"last_check": time.time(), "latest_version": "9.9.9"}),  # PyPI's
        "[]",
        "not json",
    ],
    ids=["future", "pypi", "list", "garbage"],  # fixed, or pytest-xdist refuses them
)
def test_unusable_cache_is_ignored(monkeypatch, cache):
    _github(monkeypatch, [_r("ultron-v1.1.0")])
    update_check.CACHE_PATH.write_text(cache)
    assert update_check.latest_release().version == "1.1.0"


@pytest.mark.parametrize(
    ("current", "expected"),
    [("1.1.0", True), ("1.2.0", False), ("0.0.0+unknown", False)],
)
def test_packaged_install_compares_versions(monkeypatch, current, expected):
    monkeypatch.setattr("ultron.__version__", current)
    assert update_check.is_newer(Release("1.2.0", SHA), None) is expected


def test_checkout_compares_history(tmp_path):
    def git(*args):
        cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
        return subprocess.run(
            cmd, cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "one")
    git("tag", "ultron-v1.1.0")
    git("tag", "android-v5.0.0")
    git("commit", "-q", "--allow-empty", "-m", "two")
    assert update_check.installed_version(tmp_path) == "1.1.0"
    # In the history: up to date, whatever the version number says.
    assert not update_check.is_newer(Release("9.0.0", updater.head(tmp_path)), tmp_path)
    assert update_check.is_newer(Release("1.2.0", SHA), tmp_path)
    assert not update_check.is_newer(Release("1.2.0", SHA), tmp_path / "gone")


@pytest.mark.parametrize(
    ("text", "disabled"),
    [
        ("", False),
        ("[updates]\nauto_update = false\n", True),
        ("[updates]\nauto_update = true\n", False),
        ("[updates\nauto_update = false\n", True),  # a typo is taken as an opt-out
    ],
)
def test_config_opt_out(tmp_path, text, disabled):
    (tmp_path / "config.toml").write_text(text)
    assert update_check.check_disabled() is disabled


@pytest.mark.parametrize(
    ("value", "disabled"), [("1", True), ("yes", True), ("0", False), ("", False)]
)
def test_environment_opt_out(monkeypatch, value, disabled):
    monkeypatch.setenv("OPENJARVIS_NO_UPDATE_CHECK", value)
    assert update_check.check_disabled() is disabled
