"""Standalone checks for --setup and --uninstall. No package managers run, no pytest.

Every command goes to a fake runner and every path lives in a sandbox home, so
nothing on this machine is installed or removed.

Run with: python tests/manage.py
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
import tempfile
from pathlib import Path

SANDBOX_HOME = Path(tempfile.mkdtemp(prefix="watch-smthn-manage-"))
os.environ["HOME"] = os.environ["USERPROFILE"] = str(SANDBOX_HOME)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watch_smthn import deps, launchers, manage, updater  # noqa: E402
from watch_smthn.deps import Installed  # noqa: E402
from watch_smthn.wizard import (SetupApp, SetupChoice, UninstallApp,  # noqa: E402
                                UninstallChoice)

FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        FAILURES.append(name)


@contextlib.contextmanager
def patched(obj, name, value):
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


def collect():
    lines: list[str] = []
    return lines, lambda *a: lines.append(" ".join(str(x) for x in a))


class Runner:
    """Records commands; fails any whose argv contains a word in fail_on."""

    def __init__(self, fail_on=()):
        self.calls: list[list[str]] = []
        self.fail_on = set(fail_on)

    def __call__(self, argv):
        self.calls.append(list(argv))
        return 1 if self.fail_on & set(argv) else 0


class FakeApp:
    """Stands in for a wizard: returns a preset choice from run()."""

    def __init__(self, result):
        self.result = result
        self.args = None

    def __call__(self, *args):
        self.args = args
        return self

    def run(self):
        return self.result


def reset_home():
    for path in sorted(SANDBOX_HOME.rglob("*"), reverse=True):
        if path.is_dir() and not path.is_symlink():
            path.rmdir()
        else:
            path.unlink()


# -- commands -----------------------------------------------------------------------------

print("[commands]")
with patched(deps, "_sudo", lambda: ["sudo"]):
    check("apt installs in one go with sudo",
          deps.install_commands("apt", ["mpv", "vlc"]) == [["sudo", "apt-get", "install", "-y", "mpv", "vlc"]])
    check("apt refreshes its lists first", deps.refresh_commands("apt") == [["sudo", "apt-get", "update"]])
    check("pacman skips what's already there",
          deps.install_commands("pacman", ["mpv"]) == [["sudo", "pacman", "-S", "--needed", "--noconfirm", "mpv"]])
    check("dnf removes", deps.remove_commands("dnf", ["mpv"]) == [["sudo", "dnf", "remove", "-y", "mpv"]])
with patched(deps, "_sudo", lambda: []):
    check("root needs no sudo", deps.install_commands("zypper", ["mpv"])
          == [["zypper", "--non-interactive", "install", "mpv"]])
check("only apt needs a refresh", deps.refresh_commands("dnf") == [] and deps.refresh_commands("winget") == [])
check("winget installs one package per command",
      [c[3] for c in deps.install_commands("winget", ["shinchiro.mpv", "VideoLAN.VLC"])]
      == ["shinchiro.mpv", "VideoLAN.VLC"])
vlc_cmd, mpv_cmd = deps.install_commands("winget", ["VideoLAN.VLC", "shinchiro.mpv"])
check("winget installs VLC per user, so no admin prompt",
      vlc_cmd[5:7] == ["--scope", "user"] and "--scope" not in mpv_cmd, f"{vlc_cmd} {mpv_cmd}")
with patched(deps, "is_admin", lambda: False):
    check("mpv through winget is flagged as asking for admin",
          deps.needs_admin(deps.DEPS_BY_KEY["mpv"], "winget")
          and not deps.needs_admin(deps.DEPS_BY_KEY["vlc"], "winget")
          and not deps.needs_admin(deps.DEPS_BY_KEY["streamlink"], "choco")
          and deps.needs_admin(deps.DEPS_BY_KEY["vlc"], "choco"))
with patched(deps, "is_admin", lambda: True):
    check("nothing is flagged in an admin shell", not deps.needs_admin(deps.DEPS_BY_KEY["mpv"], "winget"))
check("pip installs into this venv's python",
      deps.install_commands("pip", ["streamlink"])[0][:4] == [sys.executable, "-m", "pip", "install"])
with patched(deps, "is_admin", lambda: True):
    check("choco in an admin shell runs as is",
          deps.install_commands("choco", ["mpv", "vlc"]) == [["choco", "install", "mpv", "vlc", "-y"]])
with patched(deps, "is_admin", lambda: False):
    cmd = deps.install_commands("choco", ["mpv"])[0]
    check("choco without admin goes through a UAC prompt",
          cmd[0] == "powershell" and "-Verb RunAs" in cmd[-1] and "'mpv'" in cmd[-1], str(cmd))
check("no packages, no commands", deps.install_commands("apt", []) == [])
check("streamlink goes through pip with any manager",
      deps.DEPS_BY_KEY["streamlink"].manager_for("apt") == "pip"
      and deps.DEPS_BY_KEY["mpv"].manager_for("winget") == "winget")
check("every player has a package for every manager",
      all(deps.DEPS_BY_KEY[k].packages.get(m) for k in deps.PLAYER_KEYS
          for m in (*deps.LINUX_MANAGERS, *deps.WINDOWS_MANAGERS)))
with patched(deps, "is_wsl", lambda: False):
    check("wslu is only offered on WSL", "wslu" not in [d.key for d in deps.platform_deps()])
with patched(deps, "is_wsl", lambda: True):
    check("wslu is offered on WSL", "wslu" in [d.key for d in deps.platform_deps()])

venv_bin = SANDBOX_HOME / "venv" / "bin"
venv_bin.mkdir(parents=True)
(venv_bin / "streamlink").write_text("")
with patched(launchers.sys, "executable", str(venv_bin / "python")), \
        patched(launchers, "_is_windows", lambda: False), \
        patched(launchers, "resolve_executable", lambda name: "/usr/bin/" + name):
    check("streamlink in watch-smthn's venv wins over the system one",
          launchers.resolve_tool("streamlink") == str(venv_bin / "streamlink"))
    check("a configured path still wins over the venv",
          launchers.resolve_tool("streamlink", {"streamlink": "/opt/sl"}) == "/opt/sl")
    check("tools not in the venv fall back to discovery",
          launchers.resolve_tool("ffplay") == "/usr/bin/ffplay")
portable = SANDBOX_HOME / "lad" / "Microsoft/WinGet/Packages/VideoLAN.VLC_x_y/vlc-3.0.24/vlc.exe"
portable.parent.mkdir(parents=True)
portable.write_text("")
with patched(launchers.shutil, "which", lambda name: None), \
        patched(launchers, "_known_install_roots", lambda: [SANDBOX_HOME / "lad"]):
    winget_mpv = SANDBOX_HOME / "lad" / "MPV Player" / "mpv.exe"
    winget_mpv.parent.mkdir(parents=True)
    winget_mpv.write_text("")
    check("winget's mpv in Program Files\\MPV Player is found",
          launchers.resolve_executable("mpv") == str(winget_mpv), str(launchers.resolve_executable("mpv")))
    check("a per-user portable VLC from winget is found",
          launchers.resolve_executable("vlc") == str(portable), str(launchers.resolve_executable("vlc")))
reset_home()

# -- the record of what watch-smthn installed ------------------------------------------------

print("\n[installed.json]")
check("no record is an empty list", deps.load_manifest() == [])
mpv, vlc, sl = (Installed("mpv", "apt", "mpv"), Installed("vlc", "apt", "vlc"),
                Installed("streamlink", "pip", "streamlink"))
deps.record_installed([mpv, sl])
deps.record_installed([mpv, vlc])
check("recording keeps each package once", deps.load_manifest() == [mpv, sl, vlc], str(deps.load_manifest()))
deps.forget_installed([mpv, sl, vlc])
check("forgetting everything removes the file", not deps.MANIFEST_FILE.exists())
deps.MANIFEST_FILE.parent.mkdir(parents=True, exist_ok=True)
deps.MANIFEST_FILE.write_text("{not json")
check("a corrupt record reads as empty", deps.load_manifest() == [])
check("labels name the manager", mpv.label == "mpv (apt)" and sl.label == "streamlink (pip)")
reset_home()

# -- setup ----------------------------------------------------------------------------------

print("\n[setup]")
run = Runner()
lines, out = collect()
with patched(deps, "_sudo", lambda: ["sudo"]):
    done, failed = manage.install_deps("apt", ["mpv", "vlc", "streamlink"], out, run)
check("apt refreshes, installs players together, pip does streamlink",
      run.calls == [["sudo", "apt-get", "update"],
                    ["sudo", "apt-get", "install", "-y", "mpv", "vlc"],
                    [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "streamlink"]],
      str(run.calls))
check("successes are reported and recorded",
      done == ["mpv", "vlc", "streamlink"] and not failed
      and deps.load_manifest() == [mpv, vlc, sl], f"{done} {failed} {deps.load_manifest()}")
reset_home()

run = Runner(fail_on={"VideoLAN.VLC"})
done, failed = manage.install_deps("winget", ["mpv", "vlc"], out, run)
check("one winget failure doesn't sink the others", done == ["mpv"] and failed == ["vlc"], f"{done} {failed}")
check("only the success is recorded", deps.load_manifest() == [Installed("mpv", "winget", "shinchiro.mpv")])
reset_home()

run = Runner(fail_on={"pacman"})
with patched(deps, "_sudo", lambda: []):
    done, failed = manage.install_deps("pacman", ["mpv", "vlc"], out, run)
check("a failed batch records nothing", not done and failed == ["mpv", "vlc"] and deps.load_manifest() == [])

run = Runner()
done, failed = manage.install_deps(None, ["mpv", "streamlink"], out, run)
check("without a package manager, pip still installs streamlink",
      done == ["streamlink"] and failed == ["mpv"], f"{done} {failed}")
reset_home()

lines, out = collect()
fake = FakeApp(None)
code = manage.run_setup(out, Runner(), app_factory=fake)
check("skipping setup installs nothing and says how to come back",
      code == 0 and any("--setup" in line for line in lines), str(lines))
fake = FakeApp(SetupChoice("apt", ["mpv"]))
run = Runner()
with patched(deps, "_sudo", lambda: []), patched(deps, "available_managers", lambda: ["apt"]):
    code = manage.run_setup(out, run, app_factory=fake)
check("setup hands the wizard what's found and what can install it",
      fake.args[1] == ["apt"] and all(len(s) == 2 for s in fake.args[0]), str(fake.args))
check("setup runs the choice", code == 0 and ["apt-get", "install", "-y", "mpv"] in run.calls, str(run.calls))
reset_home()

# -- uninstall ------------------------------------------------------------------------------

print("\n[uninstall]")


def make_install(kind: str) -> Path:
    root = SANDBOX_HOME / "share" / "watch-smthn"
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "watch-smthn").write_text("")
    (root / "watch_smthn").mkdir()
    if kind == "archive":
        (root / updater.INSTALL_MARKER).write_text("")
    elif kind == "git":
        (root / ".git").mkdir()
    link = SANDBOX_HOME / ".local" / "bin" / "watch-smthn"
    link.parent.mkdir(parents=True)
    link.symlink_to(root / ".venv" / "bin" / "watch-smthn")
    return root


def make_settings() -> Path:
    cfg = SANDBOX_HOME / ".config" / "watch-smthn"
    cfg.mkdir(parents=True, exist_ok=True)
    for name in ("config.yaml", "config.yaml.bak", "favorites.json", "debug.log"):
        (cfg / name).write_text("x")
    return cfg


posix = sys.platform != "win32"
if posix:
    root = make_install("archive")
    cfg = make_settings()
    deps.record_installed([mpv, sl])
    (cfg / "my-notes.txt").write_text("keep me")
    with patched(manage, "install_root", lambda: root), patched(deps, "_sudo", lambda: []):
        lines = manage.describe(UninstallChoice(app=True, settings=True, packages=[mpv, sl]))
        check("confirm lists the package, the settings, the folder and the command",
              any(line.startswith("mpv, uninstalled with apt") for line in lines)
              and not any(line.startswith("streamlink") for line in lines)
              and any("config.yaml" in line for line in lines)
              and any(line.startswith("the app, its Python packages") for line in lines)
              and any(line.startswith("the watch-smthn command:") for line in lines), "\n".join(lines))
        run = Runner()
        lines, out = collect()
        code = manage.run_uninstall(
            out, run, app_factory=FakeApp(UninstallChoice(app=True, settings=True, packages=[mpv, sl])))
    check("removing everything uninstalls the apt package, not pip (it goes with the venv)",
          run.calls == [["apt-get", "remove", "-y", "mpv"]], str(run.calls))
    check("the install folder and the command link are gone",
          code == 0 and not root.exists() and not (SANDBOX_HOME / ".local/bin/watch-smthn").is_symlink(),
          "\n".join(lines))
    check("it says it's done, and why the config folder stayed",
          any(line.strip() == "watch-smthn has been removed." for line in lines)
          and any(line.startswith("kept ~") and "other files" in line for line in lines), "\n".join(lines))
    check("settings go, a file of the user's own stays",
          not (cfg / "config.yaml").exists() and not (cfg / "favorites.json").exists()
          and (cfg / "my-notes.txt").exists())
    check("the record is gone with everything in it", deps.load_manifest() == [])
    reset_home()

    root = make_install("git")
    with patched(manage, "install_root", lambda: root):
        check("a clone's app option names the venv and keeps the clone",
              "your clone stays" in manage.app_note())
        lines, out = collect()
        manage.run_uninstall(out, Runner(), app_factory=FakeApp(UninstallChoice(app=True)))
    check("a clone loses its venv and command, never its source",
          not (root / ".venv").exists() and (root / "watch_smthn").exists() and (root / ".git").exists()
          and not (SANDBOX_HOME / ".local/bin/watch-smthn").is_symlink(), "\n".join(lines))
    reset_home()

root = SANDBOX_HOME / "plain"
(root / "watch_smthn").mkdir(parents=True)
with patched(manage, "install_root", lambda: root):
    check("a pip install can't remove itself, so the option is off", manage.app_note() is None)
    fake = FakeApp(UninstallChoice(app=True))
    lines, out = collect()
    manage.run_uninstall(out, Runner(), app_factory=fake)
    check("and asking anyway removes nothing", root.exists())
reset_home()

cfg = make_settings()
deps.record_installed([mpv])
lines, out = collect()
manage.run_uninstall(out, Runner(), app_factory=FakeApp(UninstallChoice(settings=True)))
check("removing settings keeps the record while its players are still installed",
      deps.load_manifest() == [mpv] and not (cfg / "config.yaml").exists())
run = Runner(fail_on={"remove"})
with patched(deps, "_sudo", lambda: []):
    code = manage.run_uninstall(out, run, app_factory=FakeApp(UninstallChoice(packages=[mpv])))
check("a failed removal keeps it on the record", code == 1 and deps.load_manifest() == [mpv])
with patched(deps, "_sudo", lambda: []):
    code = manage.run_uninstall(out, Runner(), app_factory=FakeApp(UninstallChoice(packages=[mpv])))
check("a removed player comes off the record", code == 0 and deps.load_manifest() == [])
lines, out = collect()
check("cancelling removes nothing",
      manage.run_uninstall(out, Runner(), app_factory=FakeApp(None)) == 0 and "Nothing removed." in lines)
reset_home()

root = SANDBOX_HOME / "win" / "watch-smthn"
(root / ".venv-win" / "Scripts").mkdir(parents=True)
(root / updater.INSTALL_MARKER).write_text("")
spawns, path_removed = [], []
with patched(manage, "install_root", lambda: root), patched(deps, "is_windows", lambda: True), \
        patched(manage, "remove_from_user_path", lambda folder: path_removed.append(folder) or True):
    lines, out = collect()
    manage.run_uninstall(out, Runner(), app_factory=FakeApp(UninstallChoice(app=True)),
                         popen=lambda args, **kw: spawns.append((args, kw)))
args, kw = spawns[0] if spawns else ([""], {})
script = args[-1]
check("Windows takes the app off the PATH right away, in this window",
      path_removed == [root / ".venv-win" / "Scripts"]
      and any("from your PATH" in line for line in lines), f"{path_removed} {lines}")
check("only the folder waits, in a hidden background step after this exits",
      f"Wait-Process -Id {os.getpid()}" in script and "Remove-Item -LiteralPath $t" in script
      and str(root) in script and root.exists()
      and kw.get("creationflags") == 0x08000000 and "Read-Host" not in script, f"{kw} {script}")
check("a folder that stays locked is reported in a log, and the user is told where",
      str(manage.UNINSTALL_LOG) in script.replace("''", "'")
      and any("will say what" in line for line in lines)
      and any(line.strip() == "watch-smthn has been uninstalled." for line in lines), "\n".join(lines))
reset_home()

if sys.platform == "win32":
    import winreg
    key_name = r"Software\watch-smthn-test-env"
    folder = Path(os.environ["USERPROFILE"]) / "app" / ".venv-win" / "Scripts"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_name) as key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ,
                          f"{folder}\\;%USERPROFILE%\\tools;;C:\\x")
    try:
        removed = manage.remove_from_user_path(folder, key_name)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name) as key:
            value, kind = winreg.QueryValueEx(key, "Path")
        check("PATH removal keeps %VAR% entries, empty entries and the value type",
              removed and value == "%USERPROFILE%\\tools;;C:\\x" and kind == winreg.REG_EXPAND_SZ,
              f"{removed} {value!r} {kind}")
        check("a folder not on PATH leaves it alone", not manage.remove_from_user_path(folder, key_name))
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_name)

check("~ shortens paths in the home folder",
      manage.tilde(SANDBOX_HOME / ".config" / "x") == os.path.join("~", ".config", "x")
      and manage.tilde(Path("/opt/x")) == str(Path("/opt/x")))

check("--update never opens the setup wizard",
      updater._update_env(SANDBOX_HOME, "v1.0.0", windows=False).get("WATCH_SMTHN_NO_SETUP") == "1")


# -- the wizards themselves -------------------------------------------------------------------

print("\n[wizards]")


async def wizards():
    dep = deps.DEPS_BY_KEY
    none_found = [(dep["mpv"], None), (dep["vlc"], None), (dep["streamlink"], None)]
    app = SetupApp(none_found, ["winget", "choco"])
    async with app.run_test(size=(100, 44)) as pilot:
        await pilot.pause(0.2)
        check("with no player at all, mpv starts ticked", app.selected() == ["mpv"], str(app.selected()))
        check("each option says what it is, in its section",
              "small, fast video player" in str(app.query_one("#about-mpv").render())
              and "Twitch" in str(app.query_one("#about-streamlink").render())
              and [str(l.render()) for l in app.query(".section")] == ["Video players", "Other tools"])
        check("keyboard starts on the first option", app.focused and app.focused.id == "dep-mpv")
        await pilot.press("tab", "space")
        await pilot.pause(0.1)
        check("tab and space tick the next one", app.selected() == ["mpv", "vlc"], str(app.selected()))
        await pilot.click("#install")
        await pilot.pause(0.2)
    check("install returns the manager and the ticks",
          app.return_value == SetupChoice("winget", ["mpv", "vlc"]), str(app.return_value))

    app = SetupApp([(dep["mpv"], "/usr/bin/mpv"), (dep["vlc"], None)], ["winget", "choco"])
    async with app.run_test(size=(100, 44)) as pilot:
        await pilot.pause(0.2)
        check("with a player found, nothing starts ticked", app.selected() == [])
        check("what's already there is named under its section, not offered",
              "Already installed: mpv" in str(app.query_one("#note-players").render())
              and not app.query("#dep-mpv"))
        notes = []
        app.notify = lambda msg, **kw: notes.append(msg)
        await pilot.click("#install")
        await pilot.pause(0.2)
        check("install with nothing ticked asks for a tick", notes and app.is_running, str(notes))
        with patched(deps, "is_admin", lambda: False):
            await pilot.click("#manager-choco")
            await pilot.pause(0.2)
            check("picking Chocolatey switches the manager and marks the admin prompt",
                  app.manager == "choco" and "asks for admin" in str(app.query_one("#dep-vlc").label),
                  f"{app.manager} {app.query_one('#dep-vlc').label}")
        await pilot.click("#skip")
        await pilot.pause(0.2)
    check("skip returns nothing", app.return_value is None)

    app = SetupApp([(dep["mpv"], "/usr/bin/mpv")], [])
    async with app.run_test(size=(100, 44)) as pilot:
        await pilot.pause(0.2)
        await pilot.click("#install")
        await pilot.pause(0.2)
    check("nothing missing installs nothing", app.return_value is None)

    wl = Installed("wslu", "apt", "wslu")
    installed = [mpv, sl, wl]
    app = UninstallApp("the app in ~/x and its command", "config", installed, lambda c: ["line"])
    async with app.run_test(size=(100, 44)) as pilot:
        await pilot.pause(0.2)
        check("there's no option for watch-smthn itself; it always goes",
              not app.query("#rm-app") and "This removes watch-smthn" in str(app.query(".intro").first().render()))
        check("players and tools are listed one by one, streamlink rides with the app",
              [b.id for b in app._parts()] == ["rm-settings", "rm-pkg-0", "rm-pkg-2"]
              and any("goes with it" in str(n.render()) for n in app.query(".section-note")),
              str([b.id for b in app._parts()]))
        check("nothing extra starts ticked", app.choice() == UninstallChoice(app=True, packages=[sl]),
              str(app.choice()))
        await pilot.press("space")
        await pilot.pause(0.1)
        check("Everything below ticks every row", all(b.value for b in app._parts()))
        app.query_one("#rm-pkg-0").value = False
        await pilot.pause(0.1)
        check("unticking one row unticks Everything", not app.query_one("#all").value)
        app.query_one("#rm-pkg-0").value = True
        await pilot.pause(0.1)
        check("ticking the last one ticks Everything again", app.query_one("#all").value)
        await pilot.click("#continue")
        await pilot.pause(0.2)
        await pilot.click("#back")
        await pilot.pause(0.2)
        check("Back returns to the list without removing", app.return_value is None and app.is_running)
        await pilot.click("#continue")
        await pilot.pause(0.2)
        await pilot.click("#remove")
        await pilot.pause(0.2)
    check("Remove returns everything picked",
          app.return_value == UninstallChoice(app=True, settings=True, packages=installed),
          str(app.return_value))

    app = UninstallApp(None, "config", [sl], lambda c: [])
    async with app.run_test(size=(100, 44)) as pilot:
        await pilot.pause(0.2)
        check("a pip install says how to remove it, and offers its pip streamlink",
              "pip uninstall watch-smthn" in str(app.query(".intro").first().render())
              and [b.id for b in app._parts()] == ["rm-settings", "rm-pkg-0"])
        notes = []
        app.notify = lambda msg, **kw: notes.append(msg)
        await pilot.click("#continue")
        await pilot.pause(0.2)
        check("continuing with nothing picked asks for a pick", notes and app.is_running, str(notes))
        await pilot.click("#cancel")
        await pilot.pause(0.2)
    check("cancel returns nothing", app.return_value is None)


async def small_windows():
    """A short window used to push the wizards' buttons below the bottom edge."""
    def clickable(screen, ids):
        hits = []
        for wid in ids:
            w = screen.query_one(f"#{wid}")
            try:
                hit = screen.get_widget_at(w.region.x + 1, w.region.y + 1)[0]
            except Exception:
                hit = None
            hits.append(hit is w)
        return all(hits)

    every = [(d, None) for d in deps.DEPS]
    many = [Installed(k, "winget", k) for k in ("mpv", "vlc", "ffplay")] + [Installed("wslu", "apt", "wslu")]
    long_lines = [f"C:/some/long/path/{i}" for i in range(12)]
    for height in (12, 20):
        app = SetupApp(every, ["winget", "choco"])
        async with app.run_test(size=(80, height)) as pilot:
            await pilot.pause(0.4)
            check(f"setup at {height} rows keeps Skip and Install on screen",
                  clickable(app.screen, ["skip", "install"]) and app.query_one("#wizard-body").max_scroll_y > 0)
        app = UninstallApp("the app in ~/x and its command", "config", many, lambda c: long_lines)
        async with app.run_test(size=(80, height)) as pilot:
            await pilot.pause(0.4)
            check(f"uninstall at {height} rows keeps Cancel and Continue on screen",
                  clickable(app.screen, ["cancel", "continue"]))
            app.query_one("#continue").press()
            await pilot.pause(0.4)
            check(f"confirm at {height} rows keeps Back and Remove on screen, list scrolls",
                  clickable(app.screen, ["back", "remove"])
                  and app.screen.query_one("#wizard-body").max_scroll_y > 0)


asyncio.run(wizards())
asyncio.run(small_windows())

if FAILURES:
    print(f"\n{len(FAILURES)} failed: {', '.join(FAILURES)}")
    sys.exit(1)
print("\nall setup / uninstall checks passed")
