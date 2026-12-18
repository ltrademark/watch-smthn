"""Modal screens: picking a player, and adding a source."""

from __future__ import annotations

from typing import Any, Optional

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.events import Click
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, ListItem, ListView, Static

from .config import PLATFORM_URLS, RESERVED_SOURCE_NAMES
from .models import Player


class PlayerSelectScreen(ModalScreen[Optional[Player]]):
    """Pick which player opens a channel; dismisses with the player or None."""

    DEFAULT_CSS = """
    PlayerSelectScreen {
        align: center middle;
    }
    #player-dialog {
        width: 50;
        height: auto;
        max-height: 80%;
        border: round $primary;
        background: #0a0a0a;
        padding: 1 2;
    }
    #player-dialog Label {
        text-align: center;
        width: 100%;
        margin-bottom: 1;
        color: white;
    }
    #player-list {
        height: auto;
        max-height: 40;
    }
    #player-list > ListItem {
        padding: 0 2;
    }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, players: list[Player], channel_name: str) -> None:
        super().__init__()
        self.players = players
        self.channel_name = channel_name

    def compose(self) -> ComposeResult:
        with Vertical(id="player-dialog"):
            yield Label(f"Play [b]{self.channel_name}[/b] with:")
            with ListView(id="player-list"):
                for player in self.players:
                    yield ListItem(Label(player.name))

    @on(ListView.Selected)
    def on_player_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None and 0 <= index < len(self.players):
            self.dismiss(self.players[index])

    def action_cancel(self) -> None:
        self.dismiss(None)


class AddSourceScreen(ModalScreen[Optional[dict[str, Any]]]):
    """Add streamlink handles or a custom playlist source.

    Dismisses with ``{"platform", "handles"}`` for a streamlink platform,
    ``{"name", "type": "tv", "urls"}`` for a custom source, or None.
    ``existing`` maps each current source's case-folded name to its type, so
    a name the config would skip on load is refused here, with the dialog
    still open, instead of being saved and silently never shown.
    """

    DEFAULT_CSS = """
    AddSourceScreen {
        align: center middle;
        background: #000000cc;
    }
    #add-source-dialog {
        width: 54;
        height: auto;
        max-height: 90%;
        border: round $primary;
        background: #0a0a0a;
        padding: 1 2;
    }
    #add-source-title {
        width: 100%;
        text-align: center;
        text-style: bold;
        color: white;
        margin-bottom: 1;
    }
    #add-source-dialog Label {
        width: 100%;
        color: $text-muted;
        margin-bottom: 1;
    }
    #platform-grid {
        height: auto;
        margin-bottom: 2;
    }
    #platform-grid Horizontal {
        height: 3;
        margin-bottom: 1;
    }
    #platform-grid Static {
        width: 1fr;
        height: 3;
        content-align: center middle;
        text-align: center;
        background: #1a1a1a;
        color: $text-muted;
        border: none;
        margin-right: 1;
    }
    #platform-grid Static.-selected {
        background: $primary;
        color: white;
    }
    #add-source-dialog Input {
        background: #1a1a1a;
        border: none;
        color: white;
        height: 3;
        padding: 1 2;
    }
    #add-source-dialog Input:focus {
        background: #1a1a1a;
        border: none;
    }
    #source-name-input {
        margin-bottom: 1;
    }
    .row-list, #streamlink-fields, #custom-fields {
        height: auto;
    }
    .row-list {
        margin-bottom: 1;
    }
    .entry-row {
        height: 3;
        margin-bottom: 1;
    }
    .entry-row Input {
        width: 1fr;
        margin-right: 1;
    }
    .entry-row Button {
        width: 5;
        min-width: 5;
        height: 3;
        border: none;
        background: #2a2a2a;
        color: $text-muted;
        padding: 0;
        content-align: center middle;
    }
    .add-row-btn {
        width: 100%;
        height: 3;
        border: none;
        background: #1a1a1a;
        color: $text-muted;
        margin-bottom: 1;
    }
    #add-source-body {
        height: auto;
    }
    #add-source-buttons {
        height: 3;
        margin-top: 1;
        width: 100%;
    }
    #add-source-buttons Button {
        width: 1fr;
        height: 3;
        margin-right: 1;
        border: none;
    }
    #add-source-buttons Button:last-child {
        margin-right: 0;
    }
    #cancel-btn {
        background: #1a1a1a;
    }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    STREAMLINK_PLATFORMS = list(PLATFORM_URLS)
    PLATFORMS = STREAMLINK_PLATFORMS + ["custom"]
    _PLACEHOLDERS = {
        "handle-list": "Handle / Username",
        "url-list": "https://example.com/playlist.m3u",
    }

    def __init__(self, existing: Optional[dict[str, str]] = None) -> None:
        super().__init__()
        self.selected_platform = self.PLATFORMS[0]
        self.existing = existing or {}

    @classmethod
    def _entry_row(cls, list_id: str) -> Horizontal:
        return Horizontal(
            Input(placeholder=cls._PLACEHOLDERS[list_id], classes="entry-input"),
            Button("×", classes="remove-row-btn"),
            classes="entry-row",
        )

    def compose(self) -> ComposeResult:
        with Vertical(id="add-source-dialog"):
            yield Label("Add Source", id="add-source-title")
            # The form scrolls when the window is short; the title and the
            # Save / Cancel buttons stay in view outside it.
            with VerticalScroll(id="add-source-body"):
                yield Label("Platform:")
                with Vertical(id="platform-grid"):
                    for start in range(0, len(self.PLATFORMS), 3):
                        with Horizontal():
                            for platform in self.PLATFORMS[start:start + 3]:
                                yield Static(platform, id=f"plat-{platform}")
                with Vertical(id="streamlink-fields"):
                    yield Vertical(self._entry_row("handle-list"), id="handle-list",
                                   classes="row-list")
                    yield Button("+ Add handle", classes="add-row-btn",
                                 name="handle-list")
                with Vertical(id="custom-fields"):
                    yield Label("Source Name:")
                    yield Input(placeholder="e.g. My IPTV", id="source-name-input")
                    yield Label("URLs:")
                    yield Vertical(self._entry_row("url-list"), id="url-list",
                                   classes="row-list")
                    yield Button("+ Add URL", classes="add-row-btn", name="url-list")
            with Horizontal(id="add-source-buttons"):
                yield Button("Save", id="save-btn", variant="primary")
                yield Button("Cancel", id="cancel-btn", variant="default")

    def on_mount(self) -> None:
        self._show_platform()
        self.call_after_refresh(self._fit_to_window)

    def on_resize(self) -> None:
        self.call_after_refresh(self._fit_to_window)

    def _fit_to_window(self) -> None:
        """Cap the form at the room the window leaves, so it scrolls instead
        of pushing Save and Cancel out of view. Below the cap the dialog
        stays as short as its content."""
        try:
            dialog = self.query_one("#add-source-dialog")
            title = self.query_one("#add-source-title")
            buttons = self.query_one("#add-source-buttons")
        except NoMatches:
            return
        def taken(widget) -> int:  # rows it uses, margins included
            return widget.outer_size.height + widget.styles.margin.height

        room = (int(self.size.height * 0.9) - dialog.styles.gutter.height
                - taken(title) - taken(buttons))
        self.query_one("#add-source-body").styles.max_height = max(1, room)

    def _show_platform(self) -> None:
        for platform in self.PLATFORMS:
            self.query_one(f"#plat-{platform}", Static).set_class(
                platform == self.selected_platform, "-selected")
        is_custom = self.selected_platform == "custom"
        self.query_one("#streamlink-fields").display = not is_custom
        self.query_one("#custom-fields").display = is_custom

    def on_click(self, event: Click) -> None:
        target = event.widget
        if isinstance(target, Static) and target.id and target.id.startswith("plat-"):
            platform = target.id.removeprefix("plat-")
            if platform in self.PLATFORMS:
                self.selected_platform = platform
                self._show_platform()

    @on(Button.Pressed, ".add-row-btn")
    def on_add_row(self, event: Button.Pressed) -> None:
        list_id = event.button.name or ""
        self.query_one(f"#{list_id}").mount(self._entry_row(list_id))

    @on(Button.Pressed, ".remove-row-btn")
    def on_remove_row(self, event: Button.Pressed) -> None:
        row = event.button.parent
        row_list = row.parent if row is not None else None
        # The last row stays, so there is always somewhere to type.
        if row_list is not None and len(row_list.children) > 1:
            row.remove()

    def _values(self, list_id: str) -> list[str]:
        return [value for field in self.query(f"#{list_id} .entry-input")
                if (value := field.value.strip())]

    @on(Button.Pressed, "#save-btn")
    def on_save(self) -> None:
        if self.selected_platform != "custom":
            handles = self._values("handle-list")
            taken_by = self.existing.get(self.selected_platform)
            if not handles:
                self.notify("At least one handle is required", severity="error")
                return
            if taken_by not in (None, "st"):
                self.notify(f"A playlist source is already named "
                            f"{self.selected_platform!r}; rename it to add handles",
                            severity="error")
                return
            self.dismiss({"platform": self.selected_platform, "handles": handles})
            return
        name = self.query_one("#source-name-input", Input).value.strip()
        urls = self._values("url-list")
        if not name:
            self.notify("Source name is required", severity="error")
        elif name.casefold() in RESERVED_SOURCE_NAMES or name.casefold() in self.existing:
            self.notify(f"A source named {name!r} already exists", severity="error")
        elif not urls:
            self.notify("At least one URL is required", severity="error")
        else:
            self.dismiss({"name": name, "type": "tv", "urls": urls})

    @on(Button.Pressed, "#cancel-btn")
    def action_cancel(self) -> None:
        self.dismiss(None)
