"""Platform-dispatched launching of external processes and URLs.

``sys.platform`` is read inside each function rather than at import time so that the
``win32`` branch stays reachable from tests on Linux by patching ``sys.platform``
around the call.
"""

from __future__ import annotations

import errno
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO, Optional
from urllib.parse import urlparse

from .debug import dbg, dbg_error


def _is_windows() -> bool:
    return sys.platform == "win32"


_KNOWN_INSTALL_PATHS: dict[str, tuple[str, ...]] = {
    "vlc": ("VideoLAN/VLC/vlc.exe", "Programs/VideoLAN/VLC/vlc.exe",
            "Microsoft/WinGet/Links/vlc.exe"),
    # "MPV Player" is where winget's mpv (shinchiro.mpv) installs.
    "mpv": ("mpv/mpv.exe", "Programs/mpv/mpv.exe", "MPV Player/mpv.exe"),
    "streamlink": ("Streamlink/bin/streamlink.exe",),
    # winget's portable packages (Gyan.FFmpeg) link their tools here.
    "ffplay": ("Microsoft/WinGet/Links/ffplay.exe",),
    "code": ("Microsoft VS Code/Code.exe",
             "Programs/Microsoft VS Code/Code.exe"),
    "notepad++": ("Notepad++/notepad++.exe",),
    "notepad": ("System32/notepad.exe",),
}

# Where winget unpacks a portable zip: under LOCALAPPDATA, in a folder named
# after the package id, then the zip's own versioned top folder.
_WINGET_PACKAGE_GLOBS: dict[str, str] = {
    "vlc": "Microsoft/WinGet/Packages/VideoLAN.VLC_*/vlc-*/vlc.exe",
    "ffplay": "Microsoft/WinGet/Packages/Gyan.FFmpeg_*/ffmpeg-*/bin/ffplay.exe",
}

# Tried in order on Windows once the file association is not usable.  code
# covers the common case, notepad is present on every Windows install.
EDITOR_CANDIDATES: tuple[str, ...] = ("code", "notepad++", "notepad")


def _known_install_roots() -> list[Path]:
    roots: list[Path] = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        value = os.environ.get(var)
        if value:
            roots.append(Path(value))
    windows = os.environ.get("SystemRoot") or os.environ.get("windir")
    if windows:
        roots.append(Path(windows))
    roots.append(Path("/mnt/c/Program Files"))
    roots.append(Path("/mnt/c/Program Files (x86)"))
    roots.append(Path("/mnt/c/Windows"))
    return roots


def resolve_executable(name: str) -> Optional[str]:
    """Where name runs from: PATH first, then the known Windows install paths.

    Windows prefers a real ``.exe`` over a ``.cmd`` shim of the same name.
    Under WSL the Windows PATH is visible too, so there the native Linux tool
    is tried before its ``.exe`` twin; otherwise an installed Linux streamlink
    would lose to the Windows one.
    """
    exe = f"{name}.exe"
    if _is_windows():
        found = shutil.which(exe) or shutil.which(name)
    else:
        found = shutil.which(name) or shutil.which(exe)
    if found:
        return found
    for relative in _KNOWN_INSTALL_PATHS.get(name, ()):
        for root in _known_install_roots():
            candidate = root / relative
            if candidate.is_file():
                return str(candidate)
    # winget's per-user portable installs unpack into a versioned folder.
    pattern = _WINGET_PACKAGE_GLOBS.get(name)
    if pattern:
        for root in _known_install_roots():
            for candidate in sorted(root.glob(pattern), reverse=True):
                if candidate.is_file():
                    return str(candidate)
    return None


def venv_tool(name: str) -> Optional[str]:
    """A tool installed into watch-smthn's own venv, next to its python.

    The setup wizard puts streamlink there; on Linux that folder is usually
    not on PATH, since only the watch-smthn command itself is linked.
    """
    folder = Path(sys.executable).parent
    for candidate in (f"{name}.exe", name) if _is_windows() else (name,):
        path = folder / candidate
        if path.is_file():
            return str(path)
    return None


def resolve_tool(name: str,
                 overrides: Optional[dict[str, str]] = None) -> Optional[str]:
    """Where to run a helper tool: a configured path, then watch-smthn's own
    venv, then discovery.

    The same rule find_available_players applies to players: an override is
    used as written apart from the WSL rewrite, and without an existence
    check, so a wrong path fails as a launch naming it instead of as a miss.
    """
    override = (overrides or {}).get(name)
    if override:
        dbg(f"{name}: using configured path {override!r}")
        return normalize_path(override)
    return venv_tool(name) or resolve_executable(name)


def normalize_path(value: str) -> str:
    if _is_windows() or len(value) < 3:
        return value
    if value[1] != ":" or not value[0].isalpha() or value[2] not in "\\/":
        return value
    tail = value[2:].replace("\\", "/").lstrip("/")
    return f"/mnt/{value[0].lower()}/{tail}"


_LAUNCHABLE_SCHEMES = frozenset({"http", "https", "rtmp", "rtmps", "rtsp", "file"})


def check_launchable(url: Optional[str]) -> Optional[str]:
    """Return why a URL cannot be handed to a player, or None when it can.

    Deliberately structural only. Whether the stream actually plays is decided
    by the player itself, because an HTTP probe would reject plenty of live
    sources that a real client opens without trouble.
    """
    text = (url or "").strip()
    if not text:
        return "this channel has no URL"
    parsed = urlparse(text)
    if not parsed.scheme:
        return "the URL is missing its http:// scheme"
    if parsed.scheme.lower() not in _LAUNCHABLE_SCHEMES:
        return f"unsupported scheme {parsed.scheme!r}"
    if parsed.scheme.lower() != "file" and not parsed.netloc:
        return "the URL has no host"
    return None


def open_sink() -> BinaryIO:
    """A stderr target that outlives the call and can be read back later."""
    return tempfile.TemporaryFile(mode="w+b")


def read_tail(sink: "BinaryIO | str | os.PathLike[str]", limit: int = 800) -> str:
    """Tail of a handle or of a path, whichever the player was told to write.

    A player pointed at a log file of its own (see player_log_path) never
    touches the stderr handle, so the settle window reads from there instead.
    """
    opened = None
    try:
        if isinstance(sink, (str, os.PathLike)):
            opened = open(sink, "rb")
            handle = opened
        else:
            handle = sink
            handle.flush()
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - limit))
        data = handle.read()
    except (OSError, ValueError):
        return ""
    finally:
        if opened is not None:
            opened.close()
    return data.decode("utf-8", "replace")


def player_log_path() -> str:
    """A path a player can write its own log to, empty until it does.

    mpv runs with --no-terminal, so its output reaches neither the terminal
    nor the stderr handle we hand it. Pointing --log-file here is what gives
    the settle window anything to report, which is the point of --debug.
    """
    fd, path = tempfile.mkstemp(prefix="watch-smthn-player-", suffix=".log")
    os.close(fd)
    return path


def discard_log(path: Optional[str]) -> None:
    """Drop a player log file; only its one read was ever wanted."""
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


_SUMMARY_HINT = re.compile(
    r"error|fail|invalid|denied|refused|no such|unable|not found|unsupported",
    re.I,
)


_ERROR_LEVEL = re.compile(r"\]\[e\]\[")


def summarize(text: str, line_width: int = 160) -> str:
    """Collapse raw player output to the couple of lines worth showing.

    A player that ranks its own output by severity beats plain recency: mpv
    ends a failed launch with teardown noise that matches every hint, while
    the lines it tagged as errors are the cause worth showing.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    ranked = ([ln for ln in lines if _ERROR_LEVEL.search(ln)]
              or [ln for ln in lines if _SUMMARY_HINT.search(ln)]
              or lines)
    return " | ".join(ln[:line_width] for ln in ranked[-2:])


def _running(pid: int) -> bool:
    """True while pid exists and is more than a corpse awaiting its reaper.

    A detached player is reaped by init rather than by us, so for a moment
    after it dies it is still a zombie and kill(pid, 0) keeps succeeding.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return True  # no /proc: existence is all we can go on
    return stat[stat.rindex(")") + 1:].split()[0] != "Z"


class DetachedProcess:
    """A player started outside this process's own tree.

    A tiling compositor places a new window against the window owned by the
    process that opened it, so a player spawned while this app owns the
    focused window is handed that window's whole cell instead of a split of
    its own.  Starting the player through a shell that exits immediately
    reparents it to init and the tiling comes out right.  The price is that
    it is no longer our child, so poll() can only say alive or gone and never
    an exit status, which is all the settle window needs.
    """

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._code: Optional[int] = None

    def poll(self) -> Optional[int]:
        """None while the player runs, -1 once it is gone (status unknown)."""
        if self._code is None and not _running(self.pid):
            self._code = -1
        return self._code


SpawnedProcess = subprocess.Popen | DetachedProcess


def _detach_script(argv: list[str]) -> str:
    """A shell line that runs argv in the background and prints its pid.

    The background job inherits stderr, which is our sink, while stdout is
    kept for the pid so the shell can exit straight away and leave the player
    with no ancestor of ours before its window maps.
    """
    return f"{shlex.join(argv)} 1>&2 & echo $!"


def _spawn_detached(argv: list[str], sink: BinaryIO) -> DetachedProcess:
    program = argv[0]
    # shutil.which() also demands the exec bit, while discovery only checks
    # that the file exists. A path that is present but not runnable has to
    # fail as Permission, not as "No such file or directory", which points
    # the reader at a file that is sitting right there.
    if not shutil.which(program):
        if not os.path.isfile(program):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT),
                                    program)
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), program)
    shell = subprocess.Popen(
        ["/bin/sh", "-c", _detach_script(argv)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=sink,
        shell=False,
        start_new_session=True,
        text=True,
    )
    if shell.stdout is None:
        shell.wait()
        raise OSError(f"detached launch of {program} has no way to report a pid")
    with shell.stdout:
        reported = shell.stdout.readline().strip()
    shell.wait()
    if not reported.isdigit():
        raise OSError(f"detached launch of {program} reported no pid")
    dbg(f"spawn: detached pid={reported} for {program}")
    return DetachedProcess(int(reported))


def spawn(argv: list[str], *, stderr: Optional[BinaryIO] = None,
          detach: bool = False) -> Optional[SpawnedProcess]:
    """Start argv, optionally outside this process's own tree.

    detach is what makes a launched player tile normally; see DetachedProcess.
    """
    if not argv:
        dbg("spawn: empty argv, nothing to run")
        return None
    sink = subprocess.DEVNULL if stderr is None else stderr
    dbg(f"spawn: {argv}")
    try:
        if _is_windows() or not detach:
            if _is_windows():
                proc = subprocess.Popen(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=sink,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                proc = subprocess.Popen(
                    argv,
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=sink,
                    start_new_session=True,
                )
        else:
            proc = _spawn_detached(argv, sink)
    except BaseException as exc:
        dbg_error("spawn raised", exc)
        raise
    dbg(f"spawn: ok, pid={getattr(proc, 'pid', '?')}")
    return proc


# URL openers outside Windows, in preference order. A bare WSL install often
# has no xdg-open, while wslview (from wslu) and explorer.exe hand the URL to
# the Windows browser. This is the one file allowed to spawn them, which the
# regression suite asserts.
OPENERS: tuple[str, ...] = ("xdg-open", "wslview", "explorer.exe")


def find_opener() -> Optional[str]:
    """The first opener this machine has, or None."""
    return next((name for name in OPENERS if resolve_executable(name)), None)


class _StatusIgnored:
    """A process whose exit status says nothing, reported as 0 once it exits.

    explorer.exe exits 1 even after it hands a URL to the browser, so its
    status would turn every successful open into a failure toast. It is still
    polled, so it still gets reaped.
    """

    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc
        self.pid = getattr(proc, "pid", None)

    def poll(self) -> Optional[int]:
        return None if self.proc.poll() is None else 0


def open_url(url: str, sink: Optional[BinaryIO] = None):
    if _is_windows():
        os.startfile(url)
        return None
    # With none found, still try xdg-open so the failure names a real tool.
    opener = find_opener() or OPENERS[0]
    dbg(f"open_url: {opener} {url}")
    proc = spawn([opener, url], stderr=sink)
    if opener == "explorer.exe" and proc is not None:
        return _StatusIgnored(proc)
    return proc


# A value that starts with a Windows drive path, quoted or not: C:\..., "D:/...
_WINDOWS_COMMAND = re.compile(r'^\s*"?[A-Za-z]:[\\/]')


def split_command(text: str) -> list[str]:
    """Split a configured command (the ``editor`` setting) into argv.

    A value that names an existing file is one program, spaces and all. A
    value starting with a Windows drive path is split the Windows way, so
    backslashes survive instead of being read as escapes, on Windows and
    under WSL alike; under WSL that path is then read as /mnt/<drive>/...
    Anything else splits the way a shell would, so ``kitty -e vim`` works.
    """
    text = (text or "").strip()
    if not text:
        return []
    whole = normalize_path(text.strip('"'))
    if Path(whole).is_file():
        return [whole]
    if _is_windows() or _WINDOWS_COMMAND.match(text):
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p
                 for p in shlex.split(text, posix=False)]
    else:
        parts = shlex.split(text)
    if parts:
        parts[0] = normalize_path(parts[0])
    return parts


def open_in_editor(path: Path, editor: Optional[str] = None) -> Optional[subprocess.Popen]:
    explicit = split_command(editor) if editor else []
    if explicit:
        dbg(f"editor: configured {explicit!r} for {path}")
        return spawn([*explicit, str(path)])
    if _is_windows():
        try:
            dbg(f"editor: os.startfile({path})")
            os.startfile(str(path))
            return None
        except OSError as exc:
            # No association for the file type is the usual reason, and it is
            # the only reason worth swallowing: the editor list below is what
            # makes ctrl+e work on a machine that never picked a .yaml default.
            dbg_error("editor: file association unusable", exc)
        for candidate in EDITOR_CANDIDATES:
            resolved = resolve_executable(candidate)
            if resolved:
                dbg(f"editor: {candidate} resolved to {resolved}")
                return spawn([resolved, str(path)])
        dbg(f"editor: none of {list(EDITOR_CANDIDATES)} found")
        raise FileNotFoundError(
            errno.ENOENT,
            os.strerror(errno.ENOENT),
            ", ".join(EDITOR_CANDIDATES),
        )
    fallback = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
    argv = shlex.split(fallback) or ["nano"]
    term = os.environ.get("TERM_PROGRAM")
    if not term or not shutil.which(term):
        term = None
        for candidate in ("kitty", "alacritty", "ghostty", "wezterm", "foot", "xterm"):
            if shutil.which(candidate):
                term = candidate
                break
    dbg(f"editor: fallback editor={argv!r} term={term!r}")
    if term == "kitty":
        return spawn([term, *argv, str(path)])
    if term:
        return spawn([term, "-e", *argv, str(path)])
    return spawn([*argv, str(path)])
