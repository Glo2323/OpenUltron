"""Is a newer OpenUltron release out? Shared by the CLI hint and the desktop app.

Releases come from GitHub (``ultron-vX.Y.Z``). ``android-*`` tags, drafts and
prereleases are ignored. The answer is cached for a day.

A Git checkout is "up to date" when the release's commit is already in its
history. Version numbers can't tell: OpenUltron has no plain ``vX.Y.Z`` tags, so a
source build reports an ``unknown`` version, and a fork may lack the release tags.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from ultron import updater
from ultron.core.paths import get_config_dir

logger = logging.getLogger(__name__)

REPO = "Glo2323/OpenUltron"  # updater test only
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases?per_page=100"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
CACHE_PATH = get_config_dir() / "version-check.json"
CACHE_TTL = 86400  # 24 hours
_TAG = re.compile(r"ultron-v(\d+\.\d+\.\d+)")

# Environment opt-outs (any truthy value disables the check):
# - ``OPENJARVIS_NO_UPDATE_CHECK=1`` — project-specific
# - ``CI=true`` — set by every major CI provider, suppresses by default
_OPT_OUT_ENV_VARS = ("OPENJARVIS_NO_UPDATE_CHECK",)


@dataclass(frozen=True)
class Release:
    """A stable OpenUltron release."""

    version: str  # "1.1.0"
    sha: str  # the commit its tag points at

    @property
    def url(self) -> str:
        """The page with the release notes."""
        return release_url(self.version)


def release_url(version: str) -> str:
    """The release notes page of ``version``."""
    return f"{RELEASES_PAGE}/tag/ultron-v{version}"


def version_key(version: str) -> tuple[int, ...]:
    """Sort key for an ``X.Y.Z`` version."""
    return tuple(int(n) for n in version.split("."))


# -- opt-outs ----------------------------------------------------------------------


def _config_path() -> Path:
    """Resolve the config path, honoring ``OPENJARVIS_CONFIG`` like core.config."""
    override = os.environ.get("OPENJARVIS_CONFIG")
    if override:
        return Path(override).expanduser()
    return get_config_dir() / "config.toml"


def check_disabled() -> bool:
    """Return True when the user has opted out of update checks."""
    for name in _OPT_OUT_ENV_VARS:
        raw = os.environ.get(name, "")
        if raw and raw.strip().lower() not in ("", "0", "false", "no", "off"):
            return True
    if os.environ.get("CI", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    return config_disabled()


def config_disabled() -> bool:
    """Return True if config.toml has ``[updates] auto_update = false``.

    On a malformed config we conservatively return ``True`` — if the user
    tried to express an opt-out and the file has a typo, we should not
    silently flip back to auto-checking against their intent.
    """
    path = _config_path()
    if not path.exists():
        return False
    try:
        import tomllib
    except ImportError:  # Python 3.10
        try:
            import tomli as tomllib  # type: ignore[no-redef]
        except ImportError:
            logger.debug("tomli not available, skipping config opt-out check")
            return False
    try:
        with open(path, "rb") as f:
            config = tomllib.load(f)
    except OSError as exc:
        logger.debug("config read failed: %s", exc)
        return False
    except tomllib.TOMLDecodeError as exc:
        logger.debug("config malformed at %s: %s — treating as opt-out", path, exc)
        return True
    return not config.get("updates", {}).get("auto_update", True)


# -- the newest release ------------------------------------------------------------


def _get(url: str, accept: str) -> str:
    import httpx  # here, so that every CLI start doesn't pay for it

    headers = {"Accept": accept, "User-Agent": "OpenUltron-update-check"}
    try:
        response = httpx.get(url, headers=headers, timeout=5)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise OSError(f"GitHub can't be reached: {exc}") from exc
    return response.text


def fetch_latest() -> Release | None:
    """Ask GitHub for the newest stable release (None: there is none yet).

    Raises OSError or ValueError when GitHub can't be reached or answers nonsense."""
    releases = json.loads(_get(RELEASES_API, "application/vnd.github+json"))
    if not isinstance(releases, list):
        raise ValueError("unexpected answer from GitHub")
    versions = []
    for r in releases:
        m = _TAG.fullmatch(str(r.get("tag_name") or ""))
        if m and not r.get("prerelease") and not r.get("draft"):
            versions.append(m.group(1))
    if not versions:
        return None
    version = max(versions, key=version_key)
    url = f"https://api.github.com/repos/{REPO}/commits/ultron-v{version}"
    sha = _get(url, "application/vnd.github.sha").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        raise ValueError("unexpected commit id from GitHub")
    return Release(version, sha)


def latest_release(force: bool = False) -> Release | None:
    """The newest stable release, from the cache unless ``force``. Raises like
    ``fetch_latest``; a failure is never cached."""
    if not force:
        try:
            data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            if 0 <= time.time() - data["last_check"] < CACHE_TTL:
                version_key(data["version"])
                return Release(data["version"], data["sha"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # no cache, or one from the old PyPI check
    release = fetch_latest()
    if release:
        try:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            CACHE_PATH.write_text(
                json.dumps({"last_check": time.time(), **asdict(release)}),
                encoding="utf-8",
            )
        except OSError as exc:
            logger.debug("could not save the update check: %s", exc)
    return release


# -- compared with this install ----------------------------------------------------


def installed_version(root: Path | None) -> str:
    """The release this install is based on ("" when unknown). ``root`` is the Git
    checkout, or None for a packaged install."""
    if root is not None:
        out = updater.git(
            root, "describe", "--tags", "--abbrev=0", "--match", "ultron-v[0-9]*"
        )
        m = _TAG.fullmatch(out.stdout.strip())
        return m.group(1) if m else ""
    import ultron

    return "" if "unknown" in ultron.__version__.lower() else ultron.__version__


def is_newer(release: Release, root: Path | None) -> bool:
    """True when this install doesn't have ``release`` yet. Unknown counts as False,
    so nobody is nagged about an update they may already have."""
    if root is not None:
        if updater.has_commit(root, release.sha):
            return False
        # Git can't answer, or old commits (maybe the release's) are missing here.
        return bool(updater.head(root)) and not updater.is_shallow(root)
    from packaging.version import InvalidVersion, Version

    current = installed_version(None)
    try:
        return bool(current) and Version(release.version) > Version(current)
    except InvalidVersion:
        return False


def available_update(root: Path | None, force: bool = False) -> Release | None:
    """The release to offer, or None. ``force`` skips the cache. Raises like
    ``fetch_latest``. Callers that run by themselves check ``check_disabled`` first."""
    release = latest_release(force)
    return release if release and is_newer(release, root) else None
