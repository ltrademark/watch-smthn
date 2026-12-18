"""Standalone checks for watch_smthn.updater. No network, no pytest.

Run with: python tests/updater.py
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watch_smthn import __version__, updater  # noqa: E402

FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        FAILURES.append(name)


@contextlib.contextmanager
def patched(obj, name, value):
    old = obj.__dict__[name] if isinstance(obj, type) else getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


@contextlib.contextmanager
def env_var(name, value):
    old = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old


class FakeResponse:
    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def collect():
    lines: list[str] = []
    return lines, lines.append


CUR = tuple(int(p) for p in __version__.split("."))
NEWER = "v{}.{}.{}".format(CUR[0], CUR[1], CUR[2] + 1)
SAME = f"v{__version__}"

with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    cache = tmp / "cfg" / "update-check.json"

    # parse_version
    check("parse v1.2.3", updater.parse_version("v1.2.3") == (1, 2, 3))
    check("parse 1.2.3", updater.parse_version("1.2.3") == (1, 2, 3))
    check("parse 10.20.30", updater.parse_version("v10.20.30") == (10, 20, 30))
    for bad in ("v1.0.0-rc1", "1.2", "v1.2.3.4", "junk", "", "v1.x.3", "latest"):
        check(f"parse rejects {bad!r}", updater.parse_version(bad) is None)

    # fetch_latest_tag
    payload = [{"name": n} for n in ("v0.9.0", "nightly", "v0.10.0", "v0.2.0", "v1.0.0-rc1")]
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["ua"] = request.get_header("User-agent")
        seen["accept"] = request.get_header("Accept")
        seen["url"] = request.full_url
        return FakeResponse(json.dumps(payload).encode())

    with patched(updater.urllib.request, "urlopen", fake_urlopen):
        check("fetch picks highest semver", updater.fetch_latest_tag() == "v0.10.0")
    check("fetch user agent", seen["ua"] == f"watch-smthn/{__version__}", str(seen))
    check("fetch accept header", seen["accept"] == "application/vnd.github+json")
    check("fetch url", seen["url"].endswith("/repos/ltrademark/watch-smthn/tags?per_page=100"), seen["url"])

    def boom(request, timeout=None):
        raise OSError("offline")

    with patched(updater.urllib.request, "urlopen", boom):
        check("fetch network error -> None", updater.fetch_latest_tag() is None)
    with patched(updater.urllib.request, "urlopen", lambda r, timeout=None: FakeResponse(b"not json")):
        check("fetch bad json -> None", updater.fetch_latest_tag() is None)
    with patched(updater.urllib.request, "urlopen", lambda r, timeout=None: FakeResponse(b'{"message":"rate"}')):
        check("fetch non-list payload -> None", updater.fetch_latest_tag() is None)
    with patched(updater.urllib.request, "urlopen", lambda r, timeout=None: FakeResponse(b'[{"name":"nightly"}]')):
        check("fetch no valid tags -> None", updater.fetch_latest_tag() is None)

    # install_kind
    git_dir = tmp / "git"
    (git_dir / ".git").mkdir(parents=True)
    arch_dir = tmp / "arch"
    arch_dir.mkdir()
    for name in ("watch-smthn.sh", "watch-smthn.ps1", "pyproject.toml",
                 updater.INSTALL_MARKER):
        (arch_dir / name).write_text("")
    lookalike = tmp / "lookalike"
    lookalike.mkdir()
    for name in ("watch-smthn.sh", "watch-smthn.ps1", "pyproject.toml"):
        (lookalike / name).write_text("")
    bare_dir = tmp / "bare"
    bare_dir.mkdir()
    partial_dir = tmp / "partial"
    partial_dir.mkdir()
    (partial_dir / "pyproject.toml").write_text("")
    check("kind git", updater.install_kind(git_dir) == "git")
    check("kind archive", updater.install_kind(arch_dir) == "archive")
    check("kind unmanaged", updater.install_kind(bare_dir) == "unmanaged")
    check("kind partial is unmanaged", updater.install_kind(partial_dir) == "unmanaged")
    check("a hand-extracted tree without the marker is never replaced",
          updater.install_kind(lookalike) == "unmanaged")
    (git_dir / "watch-smthn.sh").write_text("")
    check("git wins over archive files", updater.install_kind(git_dir) == "git")

    # hints
    check("archive hint", updater.UpdateInfo("0.1.0", "v0.2.0", "archive").hint == "run watch-smthn --update")
    gh = updater.UpdateInfo("0.1.0", "v0.2.0", "git").hint
    check("git hint", gh.startswith("run git -C ") and gh.endswith(" pull"), gh)
    uh = updater.UpdateInfo("0.1.0", "v0.2.0", "unmanaged").hint
    check("unmanaged hint", "curl" in uh and "irm" in uh, uh)

    # check_for_update
    with patched(updater, "CACHE_FILE", cache), patched(updater, "install_root", lambda: arch_dir), env_var(
        updater.OPT_OUT_ENV, None
    ):
        calls = []

        def fetch_newer():
            calls.append(1)
            return NEWER

        info = updater.check_for_update(now=1000.0, fetch=fetch_newer)
        check("fresh fetch finds update", info is not None and info.latest == NEWER and info.kind == "archive")
        check("fetch called once", len(calls) == 1)
        saved = json.loads(cache.read_text())
        check("cache written", saved == {"checked": 1000.0, "latest": NEWER}, str(saved))

        info = updater.check_for_update(now=1000.0 + 3600, fetch=fetch_newer)
        check("fresh cache skips network", len(calls) == 1 and info is not None and info.latest == NEWER)

        info = updater.check_for_update(now=1000.0 + updater.CACHE_TTL + 1, fetch=fetch_newer)
        check("stale cache refetches", len(calls) == 2)
        check("cache lasts 6 hours", updater.CACHE_TTL == 6 * 3600)

        info = updater.check_for_update(now=1000.0 + updater.CACHE_TTL + 5, force=True, fetch=fetch_newer)
        check("force bypasses cache", len(calls) == 3 and info is not None)

        def fetch_fail():
            calls.append(1)
            return None

        n = len(calls)
        info = updater.check_for_update(now=500000.0, fetch=fetch_fail)
        saved = json.loads(cache.read_text())
        check("failure returns None and caches backoff", info is None and saved == {"checked": 500000.0, "latest": None}, str(saved))
        updater.check_for_update(now=500000.0 + 60, fetch=fetch_fail)
        check("failure backs off", len(calls) == n + 1)
        updater.check_for_update(now=500000.0 + updater.FAILURE_TTL + 1, fetch=fetch_fail)
        check("failure retried after 15 minutes, not 6 hours",
              len(calls) == n + 2 and updater.FAILURE_TTL == 15 * 60)

        info = updater.check_for_update(now=900000.0, fetch=lambda: SAME)
        check("same version -> None", info is None)
        info = updater.check_for_update(now=900001.0, force=True, fetch=lambda: "v0.0.1")
        check("older version -> None", info is None)

        n = len(calls)
        with env_var(updater.OPT_OUT_ENV, "1"):
            info = updater.check_for_update(now=2e6, fetch=fetch_newer)
            check("env opt-out", info is None and len(calls) == n)
            info = updater.check_for_update(now=2e6, force=True, fetch=fetch_newer)
            check("force beats opt-out", info is not None and len(calls) == n + 1)

        cache.write_text("garbage")
        info = updater.check_for_update(now=3e6, fetch=fetch_newer)
        check("corrupt cache tolerated", info is not None)

        # check_now: the refresh arrow, no cache and no opt-out
        n = len(calls)
        with env_var(updater.OPT_OUT_ENV, "1"):
            reached, info = updater.check_now(fetch=fetch_newer, now=4e6)
        check("check_now skips cache and opt-out",
              reached and info is not None and info.latest == NEWER and len(calls) == n + 1)
        check("check_now refreshes the cache", json.loads(cache.read_text())["latest"] == NEWER)
        check("check_now up to date", updater.check_now(fetch=lambda: SAME, now=4e6) == (True, None))
        check("check_now unreachable", updater.check_now(fetch=lambda: None, now=4e6) == (False, None))

    with patched(updater, "CACHE_FILE", tmp / "file" / "sub" / "c.json"):
        (tmp / "file").write_text("i am a file, not a dir")
        info = updater.check_for_update(now=1.0, fetch=lambda: NEWER)
        check("cache write error swallowed", info is not None)

    # archive_url
    check("url posix", updater.archive_url("v1.2.3", windows=False) == "https://github.com/ltrademark/watch-smthn/archive/refs/tags/v1.2.3.tar.gz")
    check("url windows", updater.archive_url("v1.2.3", windows=True) == "https://github.com/ltrademark/watch-smthn/archive/refs/tags/v1.2.3.zip")

    # run_update
    with patched(updater, "CACHE_FILE", cache):
        lines, out = collect()
        with patched(updater, "install_root", lambda: git_dir), patched(updater, "fetch_latest_tag", lambda: NEWER):
            code = updater.run_update(out)
        text = "\n".join(lines)
        check("git: exit 0, hint, tag", code == 0 and f"git -C {git_dir} pull" in text and NEWER in text, text)

        lines, out = collect()
        with patched(updater, "install_root", lambda: bare_dir):
            code = updater.run_update(out)
        text = "\n".join(lines)
        check("unmanaged: exit 1, both one-liners", code == 1 and "curl" in text and "irm" in text, text)

        lines, out = collect()
        with patched(updater, "install_root", lambda: arch_dir), patched(updater, "fetch_latest_tag", lambda: None):
            code = updater.run_update(out)
        check("unreachable: exit 2", code == 2 and "GitHub" in "\n".join(lines))

        lines, out = collect()
        with patched(updater, "install_root", lambda: arch_dir), patched(updater, "fetch_latest_tag", lambda: SAME):
            code = updater.run_update(out)
        check("up to date: exit 0", code == 0 and f"already up to date (v{__version__})" in "\n".join(lines), "\n".join(lines))

        # POSIX exec
        execs = []
        lines, out = collect()
        with patched(updater, "install_root", lambda: arch_dir), patched(updater, "fetch_latest_tag", lambda: NEWER), patched(sys, "platform", "linux"):
            updater.run_update(out, execvpe=lambda *a: execs.append(a))
        ok = len(execs) == 1
        if ok:
            prog, argv, env = execs[0]
            check("posix exec program", prog == "bash" and argv == ["bash", str(arch_dir / "watch-smthn.sh")], str(execs[0][:2]))
            check("posix exec env", env["WATCH_SMTHN_HOME"] == str(arch_dir)
                  and env["WATCH_SMTHN_ARCHIVE_URL"].endswith(f"/{NEWER}.tar.gz"))
            check("posix exec keeps environ", env.get("PATH") == os.environ.get("PATH"))
        else:
            check("posix exec called once", False, str(execs))

        # Reload from the app: install, then exec the same app again
        execs.clear()
        with patched(updater, "install_root", lambda: arch_dir), patched(updater, "fetch_latest_tag", lambda: NEWER), patched(
            sys, "platform", "linux"
        ), patched(sys, "argv", ["watch-smthn", "--debug"]):
            updater.run_update(out, execvpe=lambda *a: execs.append(a), relaunch=True)
        argv = execs[0][1] if execs else []
        check("posix relaunch installs then execs the app",
              argv == ["bash", "-c", 'bash "$0" && exec "$@"', str(arch_dir / "watch-smthn.sh"),
                       sys.executable, "-m", "watch_smthn", "--debug"], str(argv))

        # Windows Popen
        spawns = []

        class FakePopen:
            def __init__(self, args, **kw):
                spawns.append((args, kw))

        quirky = tmp / "it's here"
        quirky.mkdir()
        for name in ("watch-smthn.sh", "watch-smthn.ps1", "pyproject.toml",
                     updater.INSTALL_MARKER):
            (quirky / name).write_text("")
        for have_pwsh in (True, False):
            spawns.clear()
            lines, out = collect()
            with patched(updater, "install_root", lambda: quirky), patched(updater, "fetch_latest_tag", lambda: NEWER), patched(
                sys, "platform", "win32"
            ), patched(updater.shutil, "which", lambda n: "C:\\pwsh.exe" if have_pwsh and n == "pwsh" else None):
                code = updater.run_update(out, popen=FakePopen)
            if len(spawns) != 1:
                check("windows spawn once", False, str(spawns))
                continue
            args, kw = spawns[0]
            tag = "pwsh" if have_pwsh else "powershell"
            check(f"windows shell {tag}", args[0] == tag and args[1:5] == ["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command"], str(args[:5]))
            script = args[5]
            check("windows waits for pid", f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2" in script, script)
            check("windows quotes path", "& '" + str(quirky / "watch-smthn.ps1").replace("'", "''") + "'" in script, script)
            check("windows read-host survives a failed install",
                  "catch {" in script and script.endswith("Read-Host 'Update finished, press Enter to close'"), script)
            check("windows new console", kw["creationflags"] == getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10), str(kw))
            check("windows env", kw["env"]["WATCH_SMTHN_HOME"] == str(quirky)
                  and kw["env"]["WATCH_SMTHN_ARCHIVE_URL"].endswith(f"/{NEWER}.zip"))
            check("windows exit 0 + message", code == 0 and "new window" in "\n".join(lines))

        spawns.clear()
        with patched(updater, "install_root", lambda: quirky), patched(updater, "fetch_latest_tag", lambda: NEWER), patched(
            sys, "platform", "win32"
        ), patched(updater.shutil, "which", lambda n: None), patched(sys, "argv", ["watch-smthn"]):
            updater.run_update(out, popen=FakePopen, relaunch=True)
        script = spawns[0][0][5] if spawns else ""
        app = "'" + sys.executable.replace("'", "''") + "' '-m' 'watch_smthn'"
        check("windows relaunch starts the app only after a good install",
              f"if ($ok) {{ & {app} }} else {{ Read-Host 'Update failed, press Enter to close' }}" in script, script)

# The app's "Reload to apply update" button: main() installs and relaunches
import watch_smthn.__main__ as entry  # noqa: E402
import watch_smthn.app as appmod  # noqa: E402

for result, expect in ((appmod.EXIT_UPDATE, [{"relaunch": True}]), (None, [])):
    updates = []

    class FakeApp:
        def run(self):
            return result

    with patched(appmod, "WatchSmthnApp", FakeApp), patched(
        updater, "run_update", lambda **kw: updates.append(kw) or 0
    ):
        try:
            entry.main([])
        except SystemExit:
            pass
    check(f"main() after the app returns {result!r}", updates == expect, str(updates))

if FAILURES:
    print(f"\n{len(FAILURES)} failed: {', '.join(FAILURES)}")
    sys.exit(1)
print("\nall updater checks passed")
