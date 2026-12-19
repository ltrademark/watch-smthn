"""``watch-smthn --setup`` and ``--uninstall``: doing what the wizards picked.

The wizards return choices; everything here runs after they have closed, in
the plain terminal, so package managers can prompt (sudo, UAC) and their output
stays on screen.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Optional

from . import deps
from .config import CONFIG_DIRS, CONFIG_FILE_NAMES
from .debug import dbg
from .deps import DEPS_BY_KEY, MANAGER_NAMES, Installed
from .updater import install_kind, install_root

Out = Callable[..., None]
Runner = Callable[[list[str]], int]

# Every file the app writes under its config folders. Only these are removed,
# so anything else a user keeps in there survives "Settings & data".
DATA_FILE_NAMES = ("favorites.json", "debug.log", "update-check.json")


def run_command(argv: list[str]) -> int:
    """Run in the foreground, sharing this terminal, and return the exit code."""
    dbg(f"run: {argv}")
    sys.stdout.flush()  # our own lines first, then the command's
    try:
        return subprocess.run(argv).returncode
    except OSError as exc:
        print(f"  could not run {argv[0]}: {exc}")
        return 127


def interactive() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def _refresh_windows_path() -> None:
    """Pick up PATH entries installers just added, without a new terminal."""
    if not deps.is_windows():
        return
    try:
        import winreg
        parts = []
        for root, key in ((winreg.HKEY_LOCAL_MACHINE,
                           r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(root, key) as handle:
                    value, _ = winreg.QueryValueEx(handle, "Path")
                    parts.append(os.path.expandvars(value))
            except OSError:
                continue
        # This process's own entries (the venv, put first) stay first.
        os.environ["PATH"] = ";".join([os.environ.get("PATH", ""), *parts])
    except Exception as exc:
        dbg(f"PATH refresh failed: {exc!r}")


# -- setup ------------------------------------------------------------------------------

def install_deps(manager: Optional[str], keys: list[str], out: Out = print,
                 runner: Runner = run_command) -> tuple[list[str], list[str]]:
    """Install the deps named by keys; returns (installed, failed) keys.

    Each success goes into installed.json at once, so an interrupted run still
    leaves an accurate record for --uninstall.
    """
    groups: dict[str, list[deps.Dep]] = {}
    for key in keys:
        dep = DEPS_BY_KEY[key]
        target = dep.manager_for(manager or "")
        if target != deps.PIP and not manager:
            continue
        groups.setdefault(target, []).append(dep)

    done: list[str] = []
    failed: list[str] = [k for k in keys if not any(DEPS_BY_KEY[k] in g for g in groups.values())]
    for target, group in groups.items():
        packages = [d.package_for(target) for d in group]
        label = MANAGER_NAMES.get(target, target)
        out(f"\nInstalling {', '.join(d.name for d in group)} with {label}...")
        # winget installs one package per command, so each can fail on its own;
        # the others install all or nothing in one go.
        batches = ([[d] for d in group] if target == "winget" else [group])
        for command in deps.refresh_commands(target):
            runner(command)
        for batch in batches:
            commands = deps.install_commands(target, [d.package_for(target) for d in batch])
            ok = all(runner(cmd) == 0 for cmd in commands)
            names = [d.key for d in batch]
            if ok:
                done.extend(names)
                deps.record_installed([Installed(d.key, target, d.package_for(target))
                                       for d in batch])
            else:
                failed.extend(names)
        dbg(f"setup {label}: {packages} done={done} failed={failed}")
    return done, failed


def run_setup(out: Out = print, runner: Runner = run_command, app_factory=None) -> int:
    if not interactive() and app_factory is None:
        out("watch-smthn --setup needs an interactive terminal.")
        return 1
    statuses = [(dep, deps.find_dep(dep)) for dep in deps.platform_deps()]
    managers = deps.available_managers()
    if app_factory is None:
        from .wizard import SetupApp
        app_factory = SetupApp
    choice = app_factory(statuses, managers).run()
    if not choice:
        out("Setup skipped. Run watch-smthn --setup any time to install players.")
        return 0

    done, failed = install_deps(choice.manager, choice.keys, out, runner)
    _refresh_windows_path()
    out("")
    for key in done:
        dep = DEPS_BY_KEY[key]
        where = deps.find_dep(dep)
        out(f"installed {dep.name}" + (f"  {where}" if where else
                                       "  (open a new terminal if it isn't found yet)"))
    for key in failed:
        out(f"could not install {DEPS_BY_KEY[key].name}; see the output above")
    return 0 if not failed else 1


# -- uninstall --------------------------------------------------------------------------

def tilde(path: Path) -> str:
    """A path as people read it: the home folder shortened to ~."""
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home):] if text == home or text.startswith(home + os.sep) else text


def settings_files() -> list[Path]:
    names = [*CONFIG_FILE_NAMES, *(f"{n}.bak" for n in CONFIG_FILE_NAMES), *DATA_FILE_NAMES]
    return [d / n for d in CONFIG_DIRS for n in names if (d / n).is_file()]


def _venv_dir(root: Path) -> Path:
    return root / (".venv-win" if deps.is_windows() else ".venv")


def _command_link() -> Optional[Path]:
    """~/.local/bin/watch-smthn, when it is install.sh's link into this install."""
    if deps.is_windows():
        return None
    link = Path.home() / ".local" / "bin" / "watch-smthn"
    try:
        if link.is_symlink() and install_root() in link.resolve().parents:
            return link
    except OSError:
        pass
    return None


def app_note() -> Optional[str]:
    root = install_root()
    kind = install_kind(root)
    if kind == "archive":
        return f"the app in {tilde(root)} and its command"
    if kind == "git":
        return "venv and command (your clone stays)"
    return None


def describe(choice) -> list[str]:
    root = install_root()
    kind = install_kind(root)
    lines: list[str] = []
    for entry in choice.packages:
        how = MANAGER_NAMES.get(entry.manager, entry.manager)
        extra = ""
        if entry.manager in deps.LINUX_MANAGERS and deps._sudo():
            extra = " (sudo will ask for your password)"
        elif entry.manager == "choco" and not deps.is_admin():
            extra = " (Windows will ask for admin rights)"
        if entry.manager == deps.PIP and choice.app:
            continue  # goes with the venv
        lines.append(f"{DEPS_BY_KEY[entry.key].name if entry.key in DEPS_BY_KEY else entry.key}"
                     f", uninstalled with {how}{extra}")
    if choice.settings:
        lines.extend(tilde(p) for p in settings_files())
        if not settings_files():
            lines.append("settings: none saved yet")
    if choice.app:
        if kind == "archive":
            lines.append(f"the app, its Python packages and venv: {tilde(root)}")
        else:
            lines.append(f"the venv (your clone stays): {tilde(_venv_dir(root))}")
        link = _command_link()
        if link:
            lines.append(f"the watch-smthn command: {tilde(link)}")
        if deps.is_windows():
            lines.append(f"its entry in your user PATH: {tilde(_venv_dir(root) / 'Scripts')}")
    return lines


def _remove_packages(entries: list[Installed], skip_pip: bool, out: Out,
                     runner: Runner) -> list[Installed]:
    gone: list[Installed] = []
    by_manager: dict[str, list[Installed]] = {}
    for entry in entries:
        if entry.manager == deps.PIP and skip_pip:
            gone.append(entry)
            continue
        by_manager.setdefault(entry.manager, []).append(entry)
    for manager, group in by_manager.items():
        label = MANAGER_NAMES.get(manager, manager)
        out(f"\nRemoving {', '.join(e.label for e in group)}...")
        batches = [[e] for e in group] if manager == "winget" else [group]
        for batch in batches:
            commands = deps.remove_commands(manager, [e.package for e in batch])
            if all(runner(cmd) == 0 for cmd in commands):
                gone.extend(batch)
            else:
                out(f"  {label} could not remove {', '.join(e.package for e in batch)}")
    return gone


def _remove_settings(keep_manifest: bool, out: Out) -> None:
    for path in settings_files():
        try:
            path.unlink()
            out(f"removed {tilde(path)}")
        except OSError as exc:
            out(f"could not remove {tilde(path)}: {exc}")
    if not keep_manifest:
        deps.MANIFEST_FILE.unlink(missing_ok=True)
    for folder in CONFIG_DIRS:
        try:
            folder.rmdir()  # only when nothing else is left in it
        except FileNotFoundError:
            pass
        except OSError:
            out(f"kept {tilde(folder)}, since it holds other files")


UNINSTALL_LOG = Path(tempfile.gettempdir()) / "watch-smthn-uninstall.log"
USER_ENV_KEY = "Environment"


def _broadcast_environment_change() -> None:
    """Tell Explorer the user environment changed, so new terminals see it."""
    try:
        import ctypes
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(result))
    except Exception as exc:
        dbg(f"environment broadcast failed: {exc!r}")


def remove_from_user_path(folder: Path, key_name: str = USER_ENV_KEY) -> bool:
    """Take folder off the user PATH; returns whether it was on it.

    The value is read and written raw, so entries like %USERPROFILE%\\bin stay
    variables and the value keeps its registry type. Only this folder's
    entries go; everything else is written back exactly as it was.
    """
    import winreg
    access = winreg.KEY_READ | winreg.KEY_WRITE
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name, 0, access) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return False
        target = str(folder).rstrip("\\").casefold()
        entries = str(value).split(";")
        keep = [e for e in entries
                if not (e and os.path.expandvars(e).rstrip("\\").casefold() == target)]
        if len(keep) == len(entries):
            return False
        if any(keep):
            if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                kind = winreg.REG_EXPAND_SZ
            winreg.SetValueEx(key, "Path", 0, kind, ";".join(keep))
        else:
            winreg.DeleteValue(key, "Path")
    _broadcast_environment_change()
    return True


def _windows_removal_script(target: Path, log: Path) -> str:
    """Deletes target once this process has exited, retrying while Windows
    still holds its files, and leaves a note in log if it can't."""
    def q(text) -> str:
        return "'" + str(text).replace("'", "''") + "'"
    return (
        f"$t = {q(target)}; $log = {q(log)}; "
        f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
        "for ($i = 0; $i -lt 20 -and (Test-Path -LiteralPath $t); $i++) { "
        "Start-Sleep -Milliseconds 500; "
        "Remove-Item -LiteralPath $t -Recurse -Force -ErrorAction SilentlyContinue }; "
        "if (Test-Path -LiteralPath $t) { "
        "\"watch-smthn could not remove $t (something still had files open). Delete it by hand.\" "
        "| Set-Content -LiteralPath $log } "
        "else { Remove-Item -LiteralPath $log -ErrorAction SilentlyContinue }"
    )


def _remove_app(out: Out, popen=None) -> None:
    root = install_root()
    kind = install_kind(root)
    target = root if kind == "archive" else _venv_dir(root)
    link = _command_link()
    if deps.is_windows():
        scripts = _venv_dir(root) / "Scripts"
        try:
            if remove_from_user_path(scripts):
                out(f"removed {tilde(scripts)} from your PATH")
        except OSError as exc:
            out(f"could not update your PATH: {exc}")
        # The running watch-smthn.exe and python.exe stay locked until this
        # process exits, so only the folder itself goes afterwards, from a
        # hidden background step instead of a window of its own.
        UNINSTALL_LOG.unlink(missing_ok=True)
        script = _windows_removal_script(target, UNINSTALL_LOG)
        shell = "pwsh" if shutil.which("pwsh") else "powershell"
        (popen or subprocess.Popen)(
            [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", script],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        out(f"{tilde(target)} is deleted a few seconds after this closes.")
        out(f"If anything is left behind, {tilde(UNINSTALL_LOG)} will say what.")
        if kind == "git":
            out(f"your clone at {tilde(root)} stays; delete it yourself if you're done with it")
        out("\nwatch-smthn has been uninstalled.")
        return
    if link:
        link.unlink(missing_ok=True)
        out(f"removed {tilde(link)}")
    shutil.rmtree(target, ignore_errors=True)
    out(f"removed {tilde(target)}" if not target.exists() else f"could not fully remove {tilde(target)}")
    if kind == "git":
        out(f"your clone at {tilde(root)} is still there; delete it yourself if you're done with it")
    out("\nwatch-smthn has been removed.")


def run_uninstall(out: Out = print, runner: Runner = run_command, app_factory=None,
                  popen=None) -> int:
    if not interactive() and app_factory is None:
        out("watch-smthn --uninstall needs an interactive terminal.")
        return 1
    if app_factory is None:
        from .wizard import UninstallApp
        app_factory = UninstallApp
    settings_note = f"config, favorites and logs in {tilde(CONFIG_DIRS[0])}"
    choice = app_factory(app_note(), settings_note, deps.load_manifest(), describe).run()
    if not choice:
        out("Nothing removed.")
        return 0

    if choice.app and app_note() is None:
        choice.app = False
    failed = False
    if choice.packages:
        gone = _remove_packages(choice.packages, skip_pip=choice.app, out=out, runner=runner)
        deps.forget_installed(gone)
        failed = len(gone) < len(choice.packages)
    if choice.settings:
        _remove_settings(keep_manifest=bool(deps.load_manifest()), out=out)
    if choice.app:
        # pip installs live in the venv, so they leave with it either way.
        deps.forget_installed([e for e in deps.load_manifest() if e.manager == deps.PIP])
        _remove_app(out, popen)
    elif not failed:
        out("Done.")
    return 1 if failed else 0
