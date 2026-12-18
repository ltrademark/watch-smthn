#!/usr/bin/env bash
# Install watch-smthn on Linux (including WSL) and report what is still missing.
#
# Idempotent: on a machine that already works it changes nothing and touches no
# config. It deliberately does not probe for players itself, because the app
# resolves executables through more than PATH (player_paths overrides, .exe
# names, /mnt/c roots). All discovery happens in `watch-smthn --doctor`, which
# runs the app's own code.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here"

say() { printf '%s\n' "$*"; }
# Step-by-step detail only with --verbose (or WATCH_SMTHN_VERBOSE=1, or
# --debug / WATCH_SMTHN_DEBUG): by default you see one line, the setup wizard,
# then anything that still needs doing.
verbose="${WATCH_SMTHN_VERBOSE:-${WATCH_SMTHN_DEBUG:-}}"
for arg in "$@"; do
    case "$arg" in --verbose|-v|--debug) verbose=1 ;; esac
done
detail() { if [ -n "$verbose" ]; then say "$*"; fi; }
# Exit codes are part of the contract: 1 means the install ran and the report
# still found no player, 2 means this script itself could not do its job.
# CI allows 1 on a bare runner and fails on anything above it.
die() { printf 'install.sh: %s\n' "$*" >&2; exit 2; }

python=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
        python=$candidate
        break
    fi
done
[ -n "$python" ] || die "python3 not found; install Python 3.10 or newer first"

if ! "$python" -c 'import sys; raise SystemExit(sys.version_info < (3, 10))'; then
    die "$("$python" --version 2>&1) is too old; 3.10 or newer is required"
fi

# Defined up here because a link with no target is evidence worth reporting
# before anything is repaired. Windows keeps its own venv (.venv-win) and
# never touches this one, so a dangling link is either a manual deletion or
# the shared layout from before that split.
ours="$here/.venv/bin/watch-smthn"
link="$HOME/.local/bin/watch-smthn"
if [ -L "$link" ] && [ ! -e "$link" ]; then
    say "note: $link points at a .venv that no longer holds watch-smthn"
    say "      running this script puts it back; Windows uses .venv-win and leaves .venv alone"
fi

# Prove the venv runs rather than trusting that its python file exists: a
# checkout shared with Windows or WSL can hold one platform's interpreter
# beside a pyvenv.cfg naming the other's. A venv is entirely derived, so
# rebuild it rather than fail later on a confusing missing-path error.
if [ -d .venv ] && ! .venv/bin/python -c 'pass' >/dev/null 2>&1; then
    if [ -d .venv/Scripts ]; then
        detail 'rebuilding .venv: it was built for Windows, before Windows moved to .venv-win'
    else
        detail "rebuilding .venv: it exists but cannot run on this platform"
    fi
    if [ -n "$verbose" ] && [ -f .venv/pyvenv.cfg ]; then
        grep -E '^[[:space:]]*home[[:space:]]*=' .venv/pyvenv.cfg | sed 's/^/  /' || true
    fi
    rm -rf .venv || die "could not remove .venv"
fi

if [ ! -d .venv ]; then
    detail "creating .venv"
    "$python" -m venv .venv || die "could not create .venv; on Debian or Ubuntu run: sudo apt install python3-venv"
fi

say "Installing watch-smthn..."
detail "installing watch-smthn and its dependencies"
./.venv/bin/python -m pip install --quiet -e . || die "pip install -e . failed"

# Put the command where this shell and future ones can find it, unless it is
# already reachable some other way (an entry for .venv/bin on PATH does the
# same job and is left alone).  The link is recreated when it points somewhere
# else, so moving the repository does not strand an old copy.
if [ "$(command -v watch-smthn || true)" != "$ours" ]; then
    if [ -L "$link" ] && [ "$(readlink "$link")" = "$ours" ]; then
        :
    else
        mkdir -p "$HOME/.local/bin" || die "could not create $HOME/.local/bin"
        if [ -e "$link" ] || [ -L "$link" ]; then
            rm -f "$link" || die "could not replace $link"
        fi
        ln -sfn "$ours" "$link" || die "could not link $link to $ours"
        detail "linked $link -> $ours"
    fi
fi

# The setup wizard, for picking players to install: only in a real terminal,
# never in CI, during watch-smthn --update (it sets WATCH_SMTHN_NO_SETUP) or
# when that is set by hand. It reads the keyboard from /dev/tty, because stdin
# is /dev/null under the one-liner.
if [ -z "${WATCH_SMTHN_NO_SETUP:-}" ] && [ -z "${CI:-}" ] && [ -t 1 ] \
        && { : </dev/tty; } 2>/dev/null; then
    ./.venv/bin/python -m watch_smthn --setup </dev/tty || true
fi

set +e
report="$(./.venv/bin/python -m watch_smthn --doctor 2>&1)"
doctor_status=$?
set -e
if [ -n "$verbose" ]; then
    printf '%s\n' "$report"
fi

installer="install"
for pair in "apt-get:sudo apt install" "dnf:sudo dnf install" \
            "pacman:sudo pacman -S" "zypper:sudo zypper install"; do
    tool=${pair%%:*}
    if command -v "$tool" >/dev/null 2>&1; then
        installer=${pair#*:}
        break
    fi
done

say ""
if printf '%s\n' "$report" | grep -q '^missing player'; then
    say "Not ready yet. Install a player, then run this script again:"
    say "  media player: watch-smthn --setup    (picks and installs one for you)"
    say "                or: $installer mpv    (or vlc, or ffplay from ffmpeg)"
fi
if printf '%s\n' "$report" | grep -q '^warning .*opener'; then
    if [ -n "${WSL_DISTRO_NAME:-}" ] || grep -qi microsoft /proc/version 2>/dev/null; then
        say "  browser opener: $installer wslu    (gives you wslview)"
    else
        say "  browser opener: $installer xdg-utils"
    fi
fi
if printf '%s\n' "$report" | grep -q '^warning .*streamlink'; then
    say "  optional:       $installer streamlink    (only for custom streamlink sources)"
fi
shadow="$(printf '%s\n' "$report" | sed -n 's/^warning another watch-smthn comes first on PATH: //p')"
if [ -n "$shadow" ]; then
    say "  PATH:            $shadow runs instead of this install"
    say "                   remove that copy, or put ~/.local/bin earlier on your PATH"
fi
if printf '%s\n' "$report" | grep -q '^warning .*launcher'; then
    case "${SHELL:-}" in
        */fish) say "  PATH:            fish_add_path ~/.local/bin    then open a new shell" ;;
        *)      say '  PATH:            export PATH="$HOME/.local/bin:$PATH"    then open a new shell' ;;
    esac
    say "                   until then, run $link"
fi

if [ "$doctor_status" -eq 0 ]; then
    if [ "$(command -v watch-smthn || true)" = "$ours" ]; then
        say "Ready. Run it with:  watch-smthn"
    else
        say "Ready. Run it with:  $link"
    fi
fi

exit "$doctor_status"
