"""Data models for channels, playlists and players."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class PlayerType(Enum):
    MPV = "mpv"
    VLC = "vlc"
    FFPLAY = "ffplay"
    IPTV = "iptv"
    SLING = "sling"
    PLEX = "plex"
    WEB = "web"
    CUSTOM = "custom"


class ContentType(Enum):
    LIVE_TV = "Live TV"
    MOVIES = "Movies"
    SERIES = "Series"
    SPORTS = "Sports"
    NEWS = "News"
    MUSIC = "Music"
    KIDS = "Kids"
    DOCUMENTARY = "Documentary"
    EDUCATION = "Education"
    COMEDY = "Comedy"
    CULTURE = "Culture"
    RELAX = "Relax"
    RELIGIOUS = "Religious"
    LIFESTYLE = "Lifestyle"
    OTHER = "Other"


@dataclass
class Player:
    name: str
    player_type: PlayerType
    command: list[str] = field(default_factory=list)
    args: list[str] = field(default_factory=list)
    is_default: bool = False

    def build_command(self, url: str) -> list[str]:
        """The argv that plays url, or [] for the browser, which has none.

        ``command`` is the executable plus any fixed leading arguments and
        ``args`` go between it and the URL, for every type alike. An empty
        ``command`` falls back to the type's own name as the executable.
        """
        if self.player_type == PlayerType.WEB:
            return []
        command = self.command or [self.player_type.value]
        return [*command, *self.args, url]


@dataclass(frozen=True)
class EntryMeta:
    """User-supplied row metadata for one entry of a source's ``urls``.

    One field per table column (Name / Group / Country). ``None`` means "no
    override", so the parser keeps whatever the file itself supplied.
    ``country`` is stored verbatim -- ``tvg-country`` is not always a code --
    and the ``country:`` search param matches exactly, so callers should pass
    codes such as ``PH`` rather than country names.
    """

    title: str | None = None
    group: str | None = None
    country: str | None = None


@dataclass
class Channel:
    name: str
    url: str
    logo: str = ""
    group: str = ""
    content_type: ContentType = ContentType.OTHER
    country: str = ""
    language: str = ""
    tvg_id: str = ""
    tvg_name: str = ""
    favorite: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def is_streamlink(self) -> bool:
        return bool(self.extra.get("streamlink"))


@dataclass
class Playlist:
    name: str
    source: str  # file path or URL
    channels: list[Channel] = field(default_factory=list)
