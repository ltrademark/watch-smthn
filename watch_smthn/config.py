"""Configuration: finding the file, reading it, normalizing sources, writing back.

The user's file is optional. Without one the bundled default applies, and the
bundled ``iptv`` source is always present either way; ``add-iptv-urls`` is the
one way a user file reaches into it.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import warnings
from pathlib import Path
from typing import Any

import yaml

from .debug import dbg
from .models import Channel, ContentType, EntryMeta, Player, PlayerType

CONFIG_DIRS = [
    Path.home() / ".config" / "watch-smthn",
    Path.home() / ".watch-smthn",
]
CONFIG_FILE_NAMES = ["config.yaml", "config.yml", "config.json"]

BUNDLED_CONFIG = Path(__file__).parent / "data" / "default_config.yaml"

IPTV_SOURCE = "iptv"
RESERVED_SOURCE_NAMES = {IPTV_SOURCE}

PLATFORM_URLS: dict[str, str] = {
    "twitch": "https://www.twitch.tv/{name}",
    "youtube": "https://www.youtube.com/watch?v={name}",
    "bilibili": "https://www.bilibili.com/video/{name}",
    "dailymotion": "https://www.dailymotion.com/video/{name}",
    "afreecatv": "https://www.afreecatv.com/{name}",
}


class ConfigError(ValueError):
    """The user's config file exists but cannot be used as written."""


def find_config() -> Path | None:
    """The user's config file, first match by directory then by file name."""
    for directory in CONFIG_DIRS:
        for name in CONFIG_FILE_NAMES:
            path = directory / name
            if path.exists():
                return path
    return None


def default_config_path() -> Path:
    """Where a new user config goes when there is none yet."""
    return CONFIG_DIRS[0] / "config.yaml"


def _load_config_file(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
        data = (yaml.safe_load(text) if path.suffix in (".yaml", ".yml")
                else json.loads(text))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: the top level must be a mapping, "
                          f"not a {type(data).__name__}")
    return data


def load_config() -> dict[str, Any]:
    """The user's config, or the bundled default when there is none.

    Raises :class:`ConfigError` when the user's file cannot be parsed, so the
    caller can say so instead of silently running on defaults.
    """
    path = find_config()
    if path is None:
        if not BUNDLED_CONFIG.exists():
            dbg("config: no user file and no bundled default")
            return {}
        path = BUNDLED_CONFIG
        dbg(f"config: no user file, bundled {path}")
    else:
        dbg(f"config: read {path}")
    config = _load_config_file(path)
    dbg(f"config keys: {sorted(str(k) for k in config)}")
    return config


def get_custom_players(config: dict[str, Any]) -> list[Player]:
    players = []
    for entry in config.get("players") or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name", "Custom"))
        kind = entry.get("type", "custom")
        try:
            player_type = PlayerType(kind)
        except ValueError:
            warnings.warn(f"Player {name!r} has unknown type {kind!r}; "
                          f"treating it as custom.", UserWarning, stacklevel=2)
            player_type = PlayerType.CUSTOM
        players.append(Player(
            name=name,
            player_type=player_type,
            command=[str(c) for c in entry.get("command") or []],
            args=[str(a) for a in entry.get("args") or []],
            is_default=bool(entry.get("default", False)),
        ))
    return players


def get_player_paths(config: dict[str, Any]) -> dict[str, str]:
    raw = config.get("player_paths")
    if not isinstance(raw, dict):
        return {}
    paths: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key).strip()
        target = "" if value is None else str(value).strip()
        if name and target:
            paths[name] = target
    return paths


def get_editor(config: dict[str, Any]) -> str | None:
    value = config.get("editor")
    if value is None:
        return None
    return str(value).strip() or None


def update_check_enabled(config: dict[str, Any]) -> bool:
    """``update-check: false`` in the config turns the launch-time check off."""
    return config.get("update-check", True) is not False


def _entry_meta(item: dict[str, Any]) -> EntryMeta:
    """Build an :class:`EntryMeta` from a ``urls`` mapping, blanks meaning absent."""
    def opt(key: str) -> str | None:
        return str(item.get(key, "") or "").strip() or None

    return EntryMeta(title=opt("title"), group=opt("group"), country=opt("country"))


def _normalize_entries(items: Any) -> list[dict[str, Any]]:
    """``urls`` items, strings or ``{url, title, group, country}`` mappings,
    as ``{"url", "meta"}`` entries with blanks dropped."""
    entries: list[dict[str, Any]] = []
    for item in items or []:
        if isinstance(item, dict):
            url = str(item.get("url", "")).strip()
            meta = _entry_meta(item)
        else:
            url = str(item).strip()
            meta = EntryMeta()
        if url:
            entries.append({"url": url, "meta": meta})
    return entries


def _set_entries(source: dict[str, Any], entries: list[dict[str, Any]]) -> None:
    """Store entries and their flat ``urls`` projection together.

    ``entries`` is what loading reads; ``urls`` is the plain string list the
    rest of the code treats as the source's locations. They must never drift
    apart, which is why nothing assigns either one directly.
    """
    source["entries"] = entries
    source["urls"] = [e["url"] for e in entries]


def _normalize_source(entry: dict[str, Any]) -> dict[str, Any]:
    """A source entry in the one shape the rest of the app reads.

    Folds the legacy single ``source`` URL and the legacy ``streamers`` handle
    list into ``urls``, then splits ``urls`` into ``entries`` (with per-entry
    :class:`EntryMeta`) and a flat string ``urls`` list.
    """
    source_type = entry.get("type", "tv")
    urls = list(entry.get("urls") or [])
    if not urls and entry.get("source"):
        urls = [entry["source"]]
    if source_type == "st" and not urls:
        for streamer in entry.get("streamers") or []:
            urls.append(streamer.get("name", "") if isinstance(streamer, dict) else streamer)
    source = {
        "name": str(entry.get("name", "unknown")),
        "type": source_type,
        "categories": bool(entry.get("categories", source_type == "tv")),
    }
    _set_entries(source, _normalize_entries(urls))
    return source


def _merge_iptv_urls(sources: list[dict[str, Any]], user_add: Any) -> list[dict[str, Any]]:
    """Apply ``add-iptv-urls`` to the built-in iptv source.

    A list appends and skips URLs already present; ``{override: true, urls}``
    replaces the built-in list. Items may be strings or the same mappings
    ``urls`` takes.
    """
    if not user_add:
        return sources
    override = False
    items: Any = user_add
    if isinstance(user_add, dict):
        override = user_add.get("override", False) is True
        items = user_add.get("urls") or []
    added = _normalize_entries(items if isinstance(items, list) else [items])
    for source in sources:
        if source["name"] != IPTV_SOURCE:
            continue
        if override:
            entries = added
        else:
            entries = list(source["entries"])
            seen = {e["url"] for e in entries}
            for entry in added:
                if entry["url"] not in seen:
                    entries.append(entry)
                    seen.add(entry["url"])
        _set_entries(source, entries)
        break
    return sources


def load_sources(config: dict[str, Any]) -> list[dict[str, Any]]:
    """The bundled sources, then the user's, normalized.

    A user source named like a reserved or an earlier source is skipped with
    a warning; names are compared case-insensitively, since a source's name
    also picks its streamlink platform and "Twitch" and "twitch" would both
    show the same handles.
    """
    sources: list[dict[str, Any]] = []
    if BUNDLED_CONFIG.exists():
        bundled = _load_config_file(BUNDLED_CONFIG)
        sources = [_normalize_source(e) for e in bundled.get("sources") or []]
    # The bundled file is also what a new user's config starts as (it's read
    # when there is no user file, and ctrl+e copies it), so its own iptv entry
    # comes back here as a "user" source; that copy is expected, not an error.
    bundled_entries = [copy.deepcopy(s) for s in sources]
    _merge_iptv_urls(sources, config.get("add-iptv-urls"))

    seen = {s["name"].casefold() for s in sources}
    for entry in config.get("sources") or []:
        if not isinstance(entry, dict):
            continue
        source = _normalize_source(entry)
        name = source["name"]
        if name.casefold() in RESERVED_SOURCE_NAMES:
            if source in bundled_entries:
                continue
            warnings.warn(
                f"Source name '{name}' is reserved. Skipping. "
                f"Use 'add-iptv-urls' to add URLs to the built-in iptv source.",
                UserWarning, stacklevel=2)
            continue
        if name.casefold() in seen:
            warnings.warn(f"Duplicate source name '{name}'. Skipping. "
                          f"Please rename this source.", UserWarning, stacklevel=2)
            continue
        seen.add(name.casefold())
        sources.append(source)

    if not sources and config.get("playlists"):  # legacy top-level key
        sources = [_normalize_source(e) for e in config["playlists"]]
    return sources


def streamer_channels(source: dict[str, Any]) -> list[Channel]:
    """Rows for a ``type: st`` source, one per handle, played via streamlink.

    The lowercased source name picks the platform's URL pattern; an unknown
    platform passes the handle to streamlink as written.
    """
    platform = source["name"].lower()
    pattern = PLATFORM_URLS.get(platform)
    channels = []
    for handle in source.get("urls", []):
        handle = str(handle).strip()
        if not handle:
            continue
        channels.append(Channel(
            name=handle,
            url=pattern.format(name=handle) if pattern else handle,
            group=platform.title(),
            content_type=ContentType.OTHER,
            extra={"streamlink": True, "platform": platform, "username": handle},
        ))
    return channels


def _load_or_create_user_config() -> tuple[Path, dict[str, Any]]:
    path = find_config()
    if path is None:
        return default_config_path(), {}
    return path, _load_config_file(path)


def _write_config(path: Path, data: dict[str, Any]) -> None:
    """Rewrite the user's config in its own format, atomically.

    YAML comments do not survive a rewrite, so the first rewrite keeps the
    original next to it as ``<name>.bak``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".json":
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    else:
        text = yaml.safe_dump(data, default_flow_style=False, sort_keys=False,
                              allow_unicode=True)
        backup = path.with_name(path.name + ".bak")
        if path.exists() and not backup.exists():
            backup.write_bytes(path.read_bytes())
    write_atomic(path, text)


def write_atomic(path: Path, text: str) -> None:
    """Replace path's contents so a crash never leaves it half written.

    A symlinked file (a dotfiles repo, say) is written through, never
    replaced by a plain file, and the file keeps its permissions; a new file
    gets the usual umask-based mode rather than mkstemp's private 0600.
    """
    path = path.resolve()
    if path.exists():
        mode = path.stat().st_mode & 0o777
    else:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_handles_to_config(platform: str, handles: list[str]) -> None:
    """Append handles to the user's source for platform, creating it if needed."""
    path, data = _load_or_create_user_config()
    sources = data.setdefault("sources", [])
    target = next((s for s in sources if isinstance(s, dict)
                   and str(s.get("name", "")).casefold() == platform.casefold()), None)
    if target is None:
        target = {"name": platform, "type": "st", "urls": [], "categories": False}
        sources.append(target)
    urls = target.setdefault("urls", [])
    for handle in handles:
        if handle not in urls:
            urls.append(handle)
    _write_config(path, data)


def save_custom_source_to_config(entry: dict[str, Any]) -> None:
    """Append a ``tv`` source to the user's config."""
    path, data = _load_or_create_user_config()
    data.setdefault("sources", []).append({
        "name": entry["name"],
        "type": "tv",
        "urls": entry.get("urls", []),
        "categories": True,
    })
    _write_config(path, data)
