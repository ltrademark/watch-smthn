"""Players and tools watch-smthn can install for you, and how to undo it.

The setup wizard installs what the user ticks with the platform's package
manager and writes each success to ``installed.json``. Uninstalling only ever
offers what that record lists, so a player the user installed themselves is
never touched. streamlink is the exception to the package managers: it goes
into watch-smthn's own venv with pip, where distro packages can't leave it too
old for Twitch, and it leaves with the venv.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .debug import dbg
from .launchers import resolve_executable, venv_tool

CONFIG_DIR = Path.home() / ".config" / "watch-smthn"
MANIFEST_FILE = CONFIG_DIR / "installed.json"

PIP = "pip"
LINUX_MANAGERS = ("apt", "dnf", "pacman", "zypper")
WINDOWS_MANAGERS = ("winget", "choco")
# winget packages that offer a per-user install, so no admin prompt. mpv's
# only Windows build installs machine-wide, so it always asks for admin.
WINGET_USER_SCOPE = {"VideoLAN.VLC"}
WINGET_NEEDS_ADMIN = {"shinchiro.mpv"}

# The command each manager is found by, where it differs from its name.
MANAGER_COMMANDS = {"apt": "apt-get"}
MANAGER_NAMES = {"apt": "apt", "dnf": "dnf", "pacman": "pacman", "zypper": "zypper",
                 "winget": "winget", "choco": "Chocolatey", PIP: "pip"}


PLAYERS, TOOLS = "players", "tools"
SECTIONS = ((PLAYERS, "Video players"), (TOOLS, "Other tools"))


@dataclass(frozen=True)
class Dep:
    key: str
    name: str
    about: str  # what it is, in plain words, for the wizards
    section: str
    tool: str
    packages: dict[str, str] = field(default_factory=dict)
    pip: Optional[str] = None
    wsl_only: bool = False

    def package_for(self, manager: str) -> Optional[str]:
        return self.pip if self.pip else self.packages.get(manager)

    def manager_for(self, manager: str) -> str:
        """The manager that actually installs this one: pip for streamlink."""
        return PIP if self.pip else manager


DEPS: tuple[Dep, ...] = (
    Dep("mpv", "mpv", "A small, fast video player. The best pick if you're not sure.",
        PLAYERS, "mpv",
        {"apt": "mpv", "dnf": "mpv", "pacman": "mpv", "zypper": "mpv",
         "winget": "shinchiro.mpv", "choco": "mpv"}),
    Dep("vlc", "VLC", "A popular, full-featured player with its own menus and controls.",
        PLAYERS, "vlc",
        {"apt": "vlc", "dnf": "vlc", "pacman": "vlc", "zypper": "vlc",
         "winget": "VideoLAN.VLC", "choco": "vlc"}),
    Dep("ffplay", "ffplay", "A bare-bones player that comes with FFmpeg. Just the video, no menus.",
        PLAYERS, "ffplay",
        {"apt": "ffmpeg", "dnf": "ffmpeg-free", "pacman": "ffmpeg", "zypper": "ffmpeg",
         "winget": "Gyan.FFmpeg", "choco": "ffmpeg"}),
    Dep("streamlink", "streamlink",
        "Needed to watch Twitch, YouTube and other live streams. It hands the stream to your player.",
        TOOLS, "streamlink", pip="streamlink"),
    Dep("wslu", "wslu", "Lets watch-smthn open web pages in your Windows browser from WSL.",
        TOOLS, "wslview",
        {"apt": "wslu"}, wsl_only=True),
)
DEPS_BY_KEY = {dep.key: dep for dep in DEPS}
PLAYER_KEYS = ("mpv", "vlc", "ffplay")


def is_windows() -> bool:
    return sys.platform == "win32"


def is_wsl() -> bool:
    if is_windows():
        return False
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def platform_deps() -> list[Dep]:
    return [d for d in DEPS if not d.wsl_only or is_wsl()]


def find_dep(dep: Dep) -> Optional[str]:
    """Where this dep already is, or None. streamlink counts in the venv too."""
    if dep.key == "streamlink":
        return venv_tool("streamlink") or resolve_executable("streamlink")
    if dep.key == "wslu":
        return shutil.which(dep.tool)
    return resolve_executable(dep.tool)


def available_managers() -> list[str]:
    """Package managers this machine has, preferred first."""
    names = WINDOWS_MANAGERS if is_windows() else LINUX_MANAGERS
    return [m for m in names if shutil.which(MANAGER_COMMANDS.get(m, m))]


def _sudo() -> list[str]:
    if is_windows() or not hasattr(os, "geteuid") or os.geteuid() == 0:
        return []
    return ["sudo"] if shutil.which("sudo") else []


def needs_admin(dep: Dep, manager: Optional[str]) -> bool:
    """Whether installing dep with manager brings up a Windows admin prompt."""
    if not manager or dep.pip or is_admin():
        return False
    if manager == "choco":
        return True
    return manager == "winget" and dep.package_for("winget") in WINGET_NEEDS_ADMIN


def is_admin() -> bool:
    if not is_windows():
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _elevated(argv: list[str]) -> list[str]:
    """Chocolatey needs an admin shell: run it through a UAC prompt if not one."""
    if is_admin():
        return argv
    quoted = ",".join("'" + a.replace("'", "''") + "'" for a in argv[1:])
    script = (f"$p = Start-Process -FilePath '{argv[0]}' -ArgumentList {quoted} "
              "-Verb RunAs -Wait -PassThru; exit $p.ExitCode")
    return ["powershell", "-NoProfile", "-Command", script]


def refresh_commands(manager: str) -> list[list[str]]:
    """Run once before installing: a fresh WSL or container has no apt lists."""
    if manager == "apt":
        return [[*_sudo(), "apt-get", "update"]]
    return []


def install_commands(manager: str, packages: list[str]) -> list[list[str]]:
    """The commands that install packages with manager, run one after another."""
    if not packages:
        return []
    sudo = _sudo()
    if manager == PIP:
        return [[sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                 *packages]]
    if manager == "apt":
        return [[*sudo, "apt-get", "install", "-y", *packages]]
    if manager == "dnf":
        return [[*sudo, "dnf", "install", "-y", *packages]]
    if manager == "pacman":
        return [[*sudo, "pacman", "-S", "--needed", "--noconfirm", *packages]]
    if manager == "zypper":
        return [[*sudo, "zypper", "--non-interactive", "install", *packages]]
    if manager == "winget":
        return [["winget", "install", "--id", p, "-e",
                 *(["--scope", "user"] if p in WINGET_USER_SCOPE else []),
                 "--accept-source-agreements", "--accept-package-agreements",
                 "--disable-interactivity"]
                for p in packages]
    if manager == "choco":
        return [_elevated(["choco", "install", *packages, "-y"])]
    raise ValueError(f"unknown package manager {manager!r}")


def remove_commands(manager: str, packages: list[str]) -> list[list[str]]:
    if not packages:
        return []
    sudo = _sudo()
    if manager == PIP:
        return [[sys.executable, "-m", "pip", "uninstall", "-y", *packages]]
    if manager == "apt":
        return [[*sudo, "apt-get", "remove", "-y", *packages]]
    if manager == "dnf":
        return [[*sudo, "dnf", "remove", "-y", *packages]]
    if manager == "pacman":
        return [[*sudo, "pacman", "-R", "--noconfirm", *packages]]
    if manager == "zypper":
        return [[*sudo, "zypper", "--non-interactive", "remove", *packages]]
    if manager == "winget":
        return [["winget", "uninstall", "--id", p, "-e", "--accept-source-agreements",
                 "--disable-interactivity"] for p in packages]
    if manager == "choco":
        return [_elevated(["choco", "uninstall", *packages, "-y"])]
    raise ValueError(f"unknown package manager {manager!r}")


# -- the record of what watch-smthn installed ------------------------------------------

@dataclass(frozen=True)
class Installed:
    key: str
    manager: str
    package: str

    @property
    def label(self) -> str:
        dep = DEPS_BY_KEY.get(self.key)
        name = dep.name if dep else self.key
        return f"{name} ({MANAGER_NAMES.get(self.manager, self.manager)})"


def load_manifest() -> list[Installed]:
    try:
        data = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
        return [Installed(e["key"], e["manager"], e["package"])
                for e in data.get("installed", [])
                if isinstance(e, dict) and {"key", "manager", "package"} <= e.keys()]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, AttributeError) as exc:
        dbg(f"installed.json unreadable: {exc!r}")
        return []


def save_manifest(entries: list[Installed]) -> None:
    if not entries:
        MANIFEST_FILE.unlink(missing_ok=True)
        return
    MANIFEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {"installed": [{"key": e.key, "manager": e.manager, "package": e.package}
                             for e in entries]}
    MANIFEST_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def record_installed(new: list[Installed]) -> None:
    entries = load_manifest()
    for entry in new:
        if entry not in entries:
            entries.append(entry)
    save_manifest(entries)


def forget_installed(gone: list[Installed]) -> None:
    save_manifest([e for e in load_manifest() if e not in gone])
