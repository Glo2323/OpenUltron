"""Tell CLI users when a newer OpenUltron release is out."""

from __future__ import annotations

import sys

from ultron import update_check

# Commands that surface the "new version available" nudge. We deliberately
# cast a wide net for interactive commands (anything a human runs at a
# terminal and would benefit from knowing about an update), and skip
# automation-facing ones (``_bootstrap``, ``daemon``, ``host``) so we
# don't add noise to background processes or CI.
_CHECK_COMMANDS = {
    "ask",
    "chat",
    "serve",
    "doctor",
    "init",
    "quickstart",
    "model",
    "agents",
    "skill",
    "memory",
    "bench",
    "telemetry",
    "config",
    "eval",
    "optimize",
}


def check_for_updates(command_name: str) -> None:
    """Print a message if a newer version is available. Best-effort, never raises.

    Honors ``OPENJARVIS_NO_UPDATE_CHECK=1``, ``CI=true`` and ``[updates]
    auto_update = false``. See ``update_check.check_disabled``.
    """
    if command_name not in _CHECK_COMMANDS:
        return
    if update_check.check_disabled():
        return
    try:
        _do_check()
    except Exception:
        pass


def _do_check() -> None:
    from ultron.cli._install_detect import detect_install

    info = detect_install()
    release = update_check.available_update(info.repo_root)
    if release is None:
        return
    current = update_check.installed_version(info.repo_root)
    change = f"v{current} → v{release.version}" if current else f"v{release.version}"
    # OpenUltron isn't on PyPI (openjarvis there is the upstream project), so only a
    # Git checkout has an update command.
    update = "ultron self-update" if info.repo_root else release.url
    sys.stderr.write(
        f"\033[33mA new version of Ultron is available ({change})\n"
        f"Update: {update}\n"
        f"What's new: {release.url}\033[0m\n"
    )
