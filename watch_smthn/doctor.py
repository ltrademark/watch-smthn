"""Report what this installation can actually find.

Backs ``watch-smthn --doctor``, which the install scripts call instead of
reimplementing executable discovery in shell.  It only reads: no config file
or favorites file is created, nothing is launched, and every line of output is
a stable ``key value`` pair so a bug report or a script can grep it.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from . import __version__
from .config import (ConfigError, default_config_path, find_config,
                     get_custom_players, get_editor, get_player_paths,
                     load_config)
from .favorites import FAVORITES_FILE
from .launchers import (EDITOR_CANDIDATES, find_opener, resolve_executable,
                        resolve_tool)
from .models import PlayerType
from .players import DEFAULT_PLAYERS, find_available_players
from .updater import install_kind, install_root


def _config_path() -> tuple[Path, bool]:
    found = find_config()
    if found:
        return found, True
    return default_config_path(), False


def _describe_editor(config: dict) -> str:
    configured = get_editor(config)
    if configured:
        head = shlex.split(configured)[0]
        return f"{resolve_executable(head) or 'missing'} (from config)"
    if sys.platform == "win32":
        for candidate in EDITOR_CANDIDATES:
            resolved = resolve_executable(candidate)
            if resolved:
                return f"{resolved} (association, then {', '.join(EDITOR_CANDIDATES)})"
        return f"missing (association, then {', '.join(EDITOR_CANDIDATES)})"
    default = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
    head = (shlex.split(default) or ["nano"])[0]
    return f"{resolve_executable(head) or 'missing'} ({default})"


def _launcher() -> tuple[Path, Path | None]:
    """This install's own command, and the one typing watch-smthn would run.

    The command is the one sitting next to the interpreter running the report,
    so an older copy somewhere else on PATH does not count as this one.
    """
    name = "watch-smthn.exe" if sys.platform == "win32" else "watch-smthn"
    ours = Path(sys.executable).parent / name
    found = resolve_executable("watch-smthn")
    return ours, Path(found) if found else None


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def run_doctor() -> int:
    """Print the report and return 0 when this install can actually run."""
    lines = ["watch-smthn doctor",
             f"version {__version__}",
             f"python {sys.version.split()[0]} ({sys.platform})"]
    root = install_root()
    lines.append(f"install {root} ({install_kind(root)})")

    cfg, present = _config_path()
    try:
        config = load_config()
        state = "present" if present else "missing"
    except ConfigError as exc:
        config = {}
        state = f"unreadable ({exc})"
    lines.append(f"config {cfg} {state}")
    lines.append(f"favorites {FAVORITES_FILE} "
                 f"{'present' if FAVORITES_FILE.exists() else 'missing'}")

    launcher, runs = _launcher()
    on_path = runs is not None and _same_file(runs, launcher)
    shadowed = runs is not None and not on_path
    if on_path:
        lines.append(f"launcher {launcher} (on PATH)")
    elif shadowed:
        lines.append(f"launcher {launcher} (another copy comes first on PATH)")
    else:
        lines.append(f"launcher {launcher} (not on PATH)")

    players = DEFAULT_PLAYERS + get_custom_players(config)
    available = find_available_players(players, get_player_paths(config))
    local = 0
    for player in players:
        if player.player_type is PlayerType.WEB:
            lines.append(f"player {player.name} built in")
            continue
        found = next((p for p in available if p.name == player.name), None)
        if found and found.command:
            lines.append(f"player {player.name} {found.command[0]}")
            local += 1
        else:
            lines.append(f"player {player.name} missing")

    lines.append(f"editor {_describe_editor(config)}")

    opener = find_opener()
    lines.append(f"opener {resolve_executable(opener) if opener else 'missing'}")
    stream = resolve_tool("streamlink", get_player_paths(config))
    lines.append(f"streamlink {stream or 'missing'}")

    # Only a missing player stops the app from playing anything at all, so it
    # alone decides the exit code.  The rest are reported for the install
    # scripts to hint about without failing a working installation.  A
    # launcher that is not on PATH is one of those: it still runs by path.
    gaps = []
    warnings = []
    if not local:
        gaps.append("player")
    if runs is None:
        warnings.append("launcher")
    if not opener:
        warnings.append("opener")
    if not stream:
        warnings.append("streamlink")
    if gaps:
        lines.append(f"missing {', '.join(gaps)}")
    if warnings:
        lines.append(f"warning {', '.join(warnings)} missing")
    if shadowed:
        # Typing watch-smthn starts that copy, not this one: an older install
        # that never updates, which looks exactly like an update that failed.
        lines.append(f"warning another watch-smthn comes first on PATH: {runs}")
    lines.append("status ok" if not gaps else "status not ok")

    print("\n".join(lines))
    return 0 if not gaps else 1
