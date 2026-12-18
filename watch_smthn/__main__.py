"""Entry point for watch somethin."""

from __future__ import annotations

import argparse
import os
import sys

from . import __version__
from .debug import dbg, setup_debug


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="watch-smthn",
        description="A terminal browser for stream playlists.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="trace config and launch decisions to a log file",
    )
    parser.add_argument(
        "--debug-log",
        metavar="PATH",
        default=None,
        help="where --debug writes (default ~/.config/watch-smthn/debug.log)",
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="report what this installation can find, then exit",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="install the newest release, if there is one, then exit",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="pick players and tools to install (mpv, VLC, ffplay, streamlink)",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="pick what to remove: the app, settings, players it installed",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    if args.debug or os.environ.get("WATCH_SMTHN_DEBUG"):
        path = setup_debug(args.debug_log)
        dbg(f"debug log: {path}")
        dbg(f"platform={sys.platform} python={sys.version.split()[0]}")
        dbg(f"argv={sys.argv}")
    if args.doctor:
        from .doctor import run_doctor
        sys.exit(run_doctor())
    if args.update:
        from .updater import run_update
        sys.exit(run_update())
    if args.setup:
        from .manage import run_setup
        sys.exit(run_setup())
    if args.uninstall:
        from .manage import run_uninstall
        sys.exit(run_uninstall())
    from .app import EXIT_UPDATE, WatchSmthnApp
    if WatchSmthnApp().run() == EXIT_UPDATE:
        from .updater import run_update
        sys.exit(run_update(relaunch=True))


if __name__ == "__main__":
    main()
