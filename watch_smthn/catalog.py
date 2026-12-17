"""What the channel table shows: loading a source, then filtering and ordering it.

Everything here is plain data in, plain data out, with no Textual import, so the
app only decides *when* to call these and the rules themselves can be tested
without a running TUI.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Optional

from .debug import dbg_error
from .m3u_parser import direct_channel, load_playlist_auto
from .models import Channel, ContentType, EntryMeta

ALL = "All"
FAVORITES = "★ Favorites"
HEADER_NAMES = ("Name", "Group", "Country")

_SEARCH_PARAM_RE = re.compile(r"^(country|lang|group)\s*[:=]\s*(\S.*)$", re.IGNORECASE)
_SORT_FIELDS: tuple[Callable[[Channel], str], ...] = (
    lambda c: c.name,
    lambda c: c.group,
    lambda c: c.country,
)


def load_source_channels(source: dict[str, Any],
                         cancelled: Callable[[], bool] = lambda: False) -> list[Channel]:
    """Fetch and parse every entry of a ``tv`` source, in order.

    An entry that fails to load, or loads but holds no channels, still yields
    one direct row for its URL, since a bare stream link is a valid entry.
    ``cancelled`` is checked between entries so an abandoned load stops early.
    """
    name = source.get("name", "unknown")
    entries = source.get("entries")
    if entries is None:
        entries = [{"url": u, "meta": EntryMeta()} for u in source.get("urls", [])]
    channels: list[Channel] = []
    for entry in entries:
        if cancelled():
            break
        url = entry["url"]
        meta = entry.get("meta") or EntryMeta()
        try:
            playlist = load_playlist_auto(url, name=name, meta=meta)
        except Exception as exc:  # network, decoding, missing file: all mean "no list"
            dbg_error(f"load {url!r} failed, using a direct row", exc)
            channels.append(direct_channel(url, name, meta))
            continue
        if playlist.channels:
            channels.extend(playlist.channels)
        else:
            channels.append(direct_channel(url, name, meta))
    return channels


def mark_favorites(channels: list[Channel], favorite_urls: set[str]) -> None:
    for channel in channels:
        channel.favorite = channel.url in favorite_urls


def categories(channels: list[Channel]) -> list[str]:
    """Sidebar categories: Favorites and All pinned, then one A-Z block.

    The block merges the files' own group titles with the content types the
    parser guessed, without repeating a name that appears as both.
    """
    pinned = [FAVORITES] if any(c.favorite for c in channels) else []
    pinned.append(ALL)
    seen: set[str] = set()
    for channel in channels:
        if channel.group:
            seen.add(channel.group)
    types = {c.content_type for c in channels}
    for content_type in ContentType:
        if content_type in types:
            seen.add(content_type.value)
    # The tiebreak keeps names that differ only in case in a stable order.
    return pinned + sorted(seen, key=lambda name: (name.casefold(), name))


def _matches_search(channel: Channel, search: str) -> bool:
    param = _SEARCH_PARAM_RE.match(search)
    if param:
        key, value = param.group(1).lower(), param.group(2).lower()
        if key == "country":
            return channel.country.lower() == value
        if key == "lang":
            return value in channel.language.lower()
        return value in channel.group.lower()
    query = search.lower()
    return any(query in text.lower() for text in (
        channel.name, channel.group, channel.content_type.value,
        channel.country, channel.language))


def filter_channels(channels: list[Channel], category: str, search: str) -> list[Channel]:
    """Rows in the chosen category that match the search box, in file order.

    Search accepts ``country:XX`` (exact), ``lang:x`` and ``group:x``
    (substring); anything else is a substring match over every visible field.
    """
    if category == FAVORITES:
        channels = [c for c in channels if c.favorite]
    elif category != ALL:
        channels = [c for c in channels
                    if c.group == category or c.content_type.value == category]
    search = search.strip()
    if search:
        channels = [c for c in channels if _matches_search(c, search)]
    return channels


def order_channels(channels: list[Channel], column: Optional[int] = None,
                   descending: bool = False) -> list[Channel]:
    """A-Z by name by default; a header sort on ``column`` overrides it.

    Python's sort is stable in both directions, so equal keys keep their
    incoming (file) order instead of shuffling.
    """
    if column is None:
        return sorted(channels, key=lambda c: c.name.casefold())
    field = _SORT_FIELDS[column]
    return sorted(channels, key=lambda c: field(c).casefold(), reverse=descending)
