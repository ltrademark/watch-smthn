"""Update checks and the ``watch-smthn --update`` flow.

Releases are git tags named ``vX.Y.Z``. Installs made by the one-liner
scripts (``watch-smthn.sh`` / ``watch-smthn.ps1``) are re-run to update; git
checkouts are only pointed at ``git pull`` and never modified.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__
from .debug import dbg, dbg_error

REPO = "ltrademark/watch-smthn"
CACHE_FILE = Path.home() / ".config" / "watch-smthn" / "update-check.json"
# How long a launch trusts the last answer before asking GitHub again. A
# failed check (offline, timeout, rate limit) is retried much sooner, so one
# bad moment doesn't hide a release for hours.
CACHE_TTL = 6 * 60 * 60
FAILURE_TTL = 15 * 60
OPT_OUT_ENV = "WATCH_SMTHN_NO_UPDATE_CHECK"

SH_ONE_LINER = f"curl -fsSL https://raw.githubusercontent.com/{REPO}/master/watch-smthn.sh | bash"
PS_ONE_LINER = f"irm https://raw.githubusercontent.com/{REPO}/master/watch-smthn.ps1 | iex"

Version = tuple[int, int, int]


def parse_version(tag: str) -> Version | None:
    """Parse ``v1.2.3`` or ``1.2.3``; anything else (prereleases, junk) is None."""
    if not isinstance(tag, str):
        return None
    text = tag.strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    parts = text.split(".")
    if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def fetch_latest_tag(timeout: float = 5.0) -> str | None:
    """Return the highest ``vX.Y.Z`` tag on GitHub, or None on any failure."""
    url = f"https://api.github.com/repos/{REPO}/tags?per_page=100"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"watch-smthn/{__version__}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        best: tuple[Version, str] | None = None
        for entry in payload:
            name = entry.get("name") if isinstance(entry, dict) else None
            version = parse_version(name) if name else None
            if version is not None and (best is None or version > best[0]):
                best = (version, name)
        return best[1] if best else None
    except Exception as exc:  # network, HTTP, JSON, shape: all mean "unknown"
        dbg_error("update check failed", exc)
        return None


def install_root() -> Path:
    return Path(__file__).resolve().parent.parent


# Written by watch-smthn.sh / watch-smthn.ps1 into the directory they manage.
# --update replaces that whole directory, so it only ever acts on one that
# carries this marker, never on a source tree that merely looks like one.
INSTALL_MARKER = ".watch-smthn-install"


def install_kind(root: Path) -> str:
    root = Path(root)
    if (root / ".git").exists():
        return "git"
    if (root / INSTALL_MARKER).is_file():
        return "archive"
    return "unmanaged"


@dataclass
class UpdateInfo:
    current: str
    latest: str
    kind: str

    @property
    def hint(self) -> str:
        if self.kind == "archive":
            return "run watch-smthn --update"
        if self.kind == "git":
            return f"run git -C {install_root()} pull"
        return f"reinstall with: {SH_ONE_LINER}  (Windows: {PS_ONE_LINER})"


def _read_cache() -> dict | None:
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("checked"), (int, float)):
            return data
    except Exception as exc:
        dbg(f"update cache unreadable: {exc!r}")
    return None


def _write_cache(latest: str | None, now: float) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps({"checked": now, "latest": latest}), encoding="utf-8")
    except Exception as exc:
        dbg(f"update cache not written: {exc!r}")


def _newer_than_current(latest: str | None) -> bool:
    latest_v = parse_version(latest) if latest else None
    current_v = parse_version(__version__)
    return latest_v is not None and current_v is not None and latest_v > current_v


def check_for_update(
    *,
    force: bool = False,
    now: float | None = None,
    fetch: Callable[[], str | None] = fetch_latest_tag,
) -> UpdateInfo | None:
    if not force and os.environ.get(OPT_OUT_ENV):
        return None
    now = time.time() if now is None else now
    cache = None if force else _read_cache()
    age = now - cache["checked"] if cache is not None else None
    ttl = CACHE_TTL if cache is not None and cache.get("latest") else FAILURE_TTL
    if age is not None and 0 <= age < ttl:
        latest = cache.get("latest")
        dbg(f"update check: cached {latest!r} from {int(age)}s ago")
    else:
        latest = fetch()
        _write_cache(latest, now)
        dbg(f"update check: asked GitHub, latest {latest!r}")
    if not _newer_than_current(latest):
        dbg(f"update check: v{__version__} is current")
        return None
    return UpdateInfo(current=__version__, latest=latest, kind=install_kind(install_root()))


def check_now(fetch: Callable[[], str | None] = fetch_latest_tag,
              now: float | None = None) -> tuple[bool, UpdateInfo | None]:
    """Ask GitHub right away, for the refresh button: no cache, no opt-out.

    Returns whether GitHub answered, and the update if there is one, so the
    caller can tell "you're up to date" apart from "couldn't check".
    """
    latest = fetch()
    _write_cache(latest, time.time() if now is None else now)
    dbg(f"update check (manual): latest {latest!r}")
    if latest is None:
        return False, None
    if not _newer_than_current(latest):
        return True, None
    return True, UpdateInfo(current=__version__, latest=latest, kind=install_kind(install_root()))


def archive_url(tag: str, *, windows: bool) -> str:
    ext = "zip" if windows else "tar.gz"
    return f"https://github.com/{REPO}/archive/refs/tags/{tag}.{ext}"


def _update_env(root: Path, tag: str, windows: bool) -> dict[str, str]:
    env = dict(os.environ)
    env["WATCH_SMTHN_HOME"] = str(root)
    env["WATCH_SMTHN_ARCHIVE_URL"] = archive_url(tag, windows=windows)
    return env


def _relaunch_argv() -> list[str]:
    """How to start this same app again, with the flags it was started with."""
    return [sys.executable, "-m", "watch_smthn", *sys.argv[1:]]


def run_update(out: Callable[..., None] = print, *, execvpe=None, popen=None,
               relaunch: bool = False) -> int:
    """Install the newest release over this one.

    With relaunch, the app starts again once the install succeeds: that is
    the "Reload to apply update" button, as opposed to ``--update``.
    """
    root = install_root()
    kind = install_kind(root)

    if kind == "git":
        out(f"{root} is a git checkout, so watch-smthn will not modify it.")
        out(f"Update with: git -C {root} pull")
        latest = fetch_latest_tag()
        if latest:
            out(f"Latest release tag: {latest} (installed: v{__version__})")
        return 0

    if kind == "unmanaged":
        out("This copy of watch-smthn was not installed by the one-liner, so it cannot update itself.")
        out("Reinstall with one of:")
        out(f"  {SH_ONE_LINER}")
        out(f"  {PS_ONE_LINER}")
        return 1

    latest = fetch_latest_tag()
    _write_cache(latest, time.time())
    if latest is None:
        out("Could not reach GitHub to look for updates.")
        return 2
    if not _newer_than_current(latest):
        out(f"watch-smthn is already up to date (v{__version__})")
        return 0

    out(f"Updating watch-smthn v{__version__} -> {latest}")
    windows = sys.platform == "win32"
    env = _update_env(root, latest, windows)

    if not windows:
        sys.stdout.flush()
        sys.stderr.flush()
        argv = ["bash", str(root / "watch-smthn.sh")]
        if relaunch:
            # bash runs the installer, then replaces itself with the new app,
            # so the terminal goes straight back into watch-smthn.
            argv = ["bash", "-c", 'bash "$0" && exec "$@"', argv[1], *_relaunch_argv()]
        (execvpe or os.execvpe)("bash", argv, env)
        return 0  # only reached when a patched exec returns

    # The running watch-smthn.exe shim and the venv's python.exe are locked
    # until this process exits, so the installer runs in a new console after.
    def ps_quote(text: str) -> str:
        return "'" + text.replace("'", "''") + "'"

    if relaunch:
        # Start the new version in that window once the install worked; a
        # failed one keeps the window open on its error instead.
        app = " ".join(ps_quote(a) for a in _relaunch_argv())
        after = (f"if ($ok) {{ & {app} }} "
                 "else { Read-Host 'Update failed, press Enter to close' }")
    else:
        after = "Read-Host 'Update finished, press Enter to close'"
    script = (
        f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
        "Start-Sleep -Seconds 2; "
        "$ok = $false; "
        f"try {{ & {ps_quote(str(root / 'watch-smthn.ps1'))}; $ok = ($LASTEXITCODE -eq 0) }} "
        "catch { Write-Host $_ -ForegroundColor Red }; "
        + after
    )
    shell = "pwsh" if shutil.which("pwsh") else "powershell"
    (popen or subprocess.Popen)(
        [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        env=env,
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10),
    )
    if relaunch:
        out("The update continues in a new window, and watch-smthn opens there when it's done.")
    else:
        out("The update continues in a new window; this one can be closed.")
    return 0
