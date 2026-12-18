#!/usr/bin/env bash
# One-line installer for watch-smthn, no git required.
#
#   curl -fsSL https://raw.githubusercontent.com/ltrademark/watch-smthn/master/watch-smthn.sh | bash
#
# Downloads the source archive from GitHub into a fixed directory and runs the
# project's own install.sh inside it, so the one-liner and a git checkout end
# in the same place. The archive is the newest vX.Y.Z release tag (falling back
# to master if no tag can be found). Re-running it refreshes the source and
# reinstalls; an existing .venv / .venv-win is carried over so updates do not
# rebuild them. `watch-smthn --update` re-runs this script.
#
# Overrides, mostly for testing:
#   WATCH_SMTHN_HOME         install directory (default: ~/.local/share/watch-smthn)
#   WATCH_SMTHN_ARCHIVE_URL  source archive, .tar.gz with a single top directory;
#                            skips the release lookup entirely
set -euo pipefail

repo="ltrademark/watch-smthn"
target="${WATCH_SMTHN_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/watch-smthn}"
target="${target%/}"
archive="${WATCH_SMTHN_ARCHIVE_URL:-}"

say() { printf '%s\n' "$*"; }
# --verbose (bash -s -- --verbose) or WATCH_SMTHN_VERBOSE=1 shows each step;
# exported so install.sh, which this runs, shows its detail too.
for arg in "$@"; do
    case "$arg" in --verbose|-v|--debug) export WATCH_SMTHN_VERBOSE=1 ;; esac
done
verbose="${WATCH_SMTHN_VERBOSE:-${WATCH_SMTHN_DEBUG:-}}"
detail() { if [ -n "$verbose" ]; then say "$*"; fi; }
die() { printf 'watch-smthn.sh: %s\n' "$*" >&2; exit 2; }

# Prints the newest vX.Y.Z tag, or nothing when the API cannot be used.
latest_tag() {
    local json
    if command -v curl >/dev/null 2>&1; then
        json="$(curl -fsSL -H 'Accept: application/vnd.github+json' \
            "https://api.github.com/repos/$repo/tags?per_page=100" 2>/dev/null)" || return 0
    elif command -v wget >/dev/null 2>&1; then
        json="$(wget -qO- --header='Accept: application/vnd.github+json' \
            "https://api.github.com/repos/$repo/tags?per_page=100" 2>/dev/null)" || return 0
    else
        return 0
    fi
    printf '%s\n' "$json" \
        | grep -oE '"name"[[:space:]]*:[[:space:]]*"v[0-9]+\.[0-9]+\.[0-9]+"' \
        | sed -E 's/.*"(v[0-9]+\.[0-9]+\.[0-9]+)"/\1/' \
        | sort -V | tail -n 1
}

command -v tar >/dev/null 2>&1 || die "tar not found; install it first"

if [ -z "$archive" ]; then
    tag="$(latest_tag || true)"
    if [ -n "$tag" ]; then
        detail "installing release $tag"
        archive="https://github.com/$repo/archive/refs/tags/$tag.tar.gz"
    else
        detail "could not find a release tag; falling back to master"
        archive="https://github.com/$repo/archive/refs/heads/master.tar.gz"
    fi
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$archive" -o "$tmp/source.tar.gz"
elif command -v wget >/dev/null 2>&1; then
    wget -qO "$tmp/source.tar.gz" "$archive"
else
    die "need curl or wget to download the source"
fi

mkdir "$tmp/unpacked"
tar -xzf "$tmp/source.tar.gz" -C "$tmp/unpacked"

src=""
for dir in "$tmp/unpacked"/*/; do
    src="${dir%/}"
    break
done
[ -n "$src" ] && [ -f "$src/install.sh" ] || die "the download did not contain install.sh"

if [ -e "$target/.git" ]; then
    say "found a git checkout at $target; leaving its source alone"
    say "  refresh it with: git -C \"$target\" pull"
elif [ -e "$target" ]; then
    detail "refreshing $target"
    # Keep the environments so an update does not rebuild them.
    for venv in .venv .venv-win; do
        if [ -d "$target/$venv" ]; then
            rm -rf "${src:?}/$venv"
            mv "$target/$venv" "$src/$venv"
        fi
    done
    rm -rf "$target"
    mkdir -p "$(dirname "$target")"
    mv "$src" "$target"
else
    mkdir -p "$(dirname "$target")"
    mv "$src" "$target"
    detail "downloaded to $target"
fi

# Marks the directory as one this script manages; `watch-smthn --update`
# refuses to replace a directory without it.
if [ ! -e "$target/.git" ]; then
    printf 'installed by watch-smthn.sh from %s\n' "$archive" > "$target/.watch-smthn-install"
fi

# The outer bash may still be reading this script from the pipe, so the
# installer gets /dev/null for stdin instead of stealing the rest of it. Its
# setup wizard reads the keyboard from /dev/tty instead.
bash "$target/install.sh" </dev/null
