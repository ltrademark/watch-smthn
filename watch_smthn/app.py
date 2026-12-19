"""The main screen: sources and categories on the left, channels on the right.

This module wires widgets to the rules in :mod:`catalog` and to the launch
helpers. Loading a remote playlist runs in a worker thread; everything that
touches app state runs back on the UI thread.
"""

from __future__ import annotations

from typing import Any, Optional

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.events import Resize
from textual.timer import Timer
from textual.widgets import (Button, DataTable, Footer, Header, Input, Label,
                             ListItem, ListView, Static)
from textual.worker import get_current_worker

from . import __version__
from . import catalog
from .catalog import ALL, FAVORITES, HEADER_NAMES
from .config import (BUNDLED_CONFIG, ConfigError, default_config_path,
                     find_config, get_custom_players, get_editor,
                     get_player_paths, load_config, load_sources,
                     save_custom_source_to_config, save_handles_to_config,
                     streamer_channels, update_check_enabled)
from .debug import dbg, dbg_error, is_enabled
from .favorites import load_favorites, toggle_favorite
from .launchers import (check_launchable, discard_log, open_in_editor, open_sink,
                        player_log_path, read_tail, resolve_tool, spawn,
                        summarize)
from .models import Channel, Player, PlayerType
from .players import (DEFAULT_PLAYERS, build_streamlink_command,
                      find_available_players, launch_player)
from .screens import AddSourceScreen, PlayerSelectScreen
from .theme import THEME_NAME, WATCH_SMTHN_THEME
from .updater import UpdateInfo, check_for_update, check_now
from .widgets import (ClickableText, PlayableDataTable, UpdateToast, edge_bottom,
                      edge_divider, edge_top)

SETTLE_SECONDS = 1.5
REAP_SECONDS = 5.0
# Every launch checks for updates; an app left open checks again this often.
UPDATE_CHECK_SECONDS = 6 * 60 * 60
# What run() returns when the user picked "Reload to apply update"; main()
# then installs the release and starts the app again.
EXIT_UPDATE = "update"
# Beside the version: click to check for updates now. ↑ is in every common
# terminal font (Cascadia, Consolas, Hack); no circular arrow is.
REFRESH_ICON = "↑"
# Frames of the spinner shown while that check runs.
SPINNER = ("⣷", "⣯", "⣟", "⡿", "⢿", "⣻", "⣽", "⣾")
SPINNER_SECONDS = 0.08
# The picker's entry for "play this streamer row through streamlink".
STREAMLINK_CHOICE = Player(name="streamlink", player_type=PlayerType.CUSTOM)


class WatchSmthnApp(App):
    """Browse sources and play a channel in an external player."""

    TITLE = "watch somethin"
    SUB_TITLE = "pick somethin to watch"
    # Textual's command palette: nothing of ours is in it, and its footer
    # marker is a glyph many terminal fonts lack.
    ENABLE_COMMAND_PALETTE = False
    CSS_PATH = "app.tcss"

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("ctrl+c", "quit", "Quit"),
        Binding("escape", "clear_search", "Clear"),
        Binding("slash", "focus_search", "Search"),
        Binding("enter", "play_selected", "Play"),
        Binding("p", "play_with_select", "Player"),
        Binding("f", "toggle_favorite", "Fav"),
        Binding("ctrl+e", "edit_config", "Config"),
        Binding("ctrl+r", "reload_config", "Reload"),
        Binding("left", "focus_sidebar", "Categories", priority=True),
        Binding("right", "focus_table", "Channels", priority=True),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.config: dict[str, Any] = {}
        self.sources: list[dict[str, Any]] = []
        self.source_idx = 0
        self.available_players: list[Player] = []
        self.favorite_urls: set[str] = set()
        self.all_channels: list[Channel] = []
        self.filtered_channels: list[Channel] = []
        self.categories: list[str] = []
        self.current_category = ALL
        self.current_search = ""
        self._sort: Optional[int] = None
        self._sort_desc = False
        # Bumped on every source switch; a load that finishes under an older
        # value belongs to a source the user already left and is dropped.
        self._load_generation = 0
        self._children: list[Any] = []
        self.update_info: Optional[UpdateInfo] = None
        self._spinner: Optional[Timer] = None
        self._spinner_frame = 0

    # -- layout -------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            with Vertical(id="sidebar"):
                with Vertical(id="sources-panel"):
                    yield Static("", classes="panel-edge", id="sources-top")
                    with Vertical(classes="panel-body"):
                        yield ListView(id="source-list", classes="sidebar-list")
                    yield Static("", classes="panel-edge", id="sidebar-divider")
                    with Vertical(classes="panel-row"):
                        yield Button("+ Add Source", id="add-source-btn")
                    yield Static("", classes="panel-edge", id="sources-bottom")
                with Vertical(id="categories-panel"):
                    yield Static("", classes="panel-edge", id="categories-top")
                    with Vertical(classes="panel-body"):
                        yield ListView(id="category-list", classes="sidebar-list")
                    yield Static("", classes="panel-edge", id="categories-bottom")
            with Vertical(id="main"):
                yield Input(placeholder="Search... (country:PH, group:news, lang:english)",
                            id="search-bar")
                yield PlayableDataTable(id="channel-table")
        with Vertical(id="bottom-bar"):
            yield Footer()
            with Horizontal(id="status-row"):
                yield Label(id="status-bar")
                yield ClickableText("✓ Update available", id="update-flag")
                yield ClickableText(REFRESH_ICON, id="update-refresh")
                yield Label(f"v{__version__}", id="version-badge")
        yield UpdateToast(id="update-toast")

    def on_mount(self) -> None:
        self.register_theme(WATCH_SMTHN_THEME)
        self.theme = THEME_NAME
        self._rebuild_headers()
        self._reload()
        self.query_one("#channel-table", DataTable).focus()
        self.set_interval(REAP_SECONDS, self._reap_children)
        self.call_after_refresh(self._update_sidebar_geometry)
        self.query_one("#update-refresh").tooltip = "Check for updates"
        self.query_one("#update-flag").tooltip = "Show the update"
        if update_check_enabled(self.config):
            self._check_for_update()
            self.set_interval(UPDATE_CHECK_SECONDS, self._check_for_update)

    def on_resize(self, event: Resize) -> None:
        self._update_sidebar_geometry()
        self._place_update_toast()

    def _update_sidebar_geometry(self) -> None:
        """Redraw the hand-drawn panel borders to fit the sidebar's width."""
        try:
            sidebar = self.query_one("#sidebar")
            sources = self.query_one("#sources-panel")
            cats = self.query_one("#categories-panel")
            sources_body = self.query_one("#sources-panel .panel-body")
        except NoMatches:
            return
        width = sources.region.width
        if width > 2:
            self.query_one("#sources-top", Static).update(edge_top("Sources", width))
            self.query_one("#sidebar-divider", Static).update(edge_divider(width))
            self.query_one("#sources-bottom", Static).update(edge_bottom(width))
        width = cats.region.width
        if width > 2:
            self.query_one("#categories-top", Static).update(edge_top("Categories", width))
            self.query_one("#categories-bottom", Static).update(edge_bottom(width))
        height = sidebar.region.height
        if height > 0:
            # The sources panel may take 45% of the sidebar; 4 rows of that
            # are its own borders and the Add Source row.
            sources_body.styles.max_height = max(1, int(height * 0.45) - 4)

    # -- config and sources -------------------------------------------------

    def _read_config(self) -> dict[str, Any]:
        try:
            return load_config()
        except ConfigError as exc:
            dbg_error("config unreadable", exc)
            self.notify(f"Config not loaded, using defaults: {exc}",
                        severity="error", timeout=15)
            return {}

    def _reload(self) -> None:
        """Read config, players, sources and favorites, then show a source.

        The source being viewed stays selected when it still exists.
        """
        current = self.current_source_label
        self.config = self._read_config()
        self.favorite_urls = load_favorites()
        self.available_players = find_available_players(
            DEFAULT_PLAYERS + get_custom_players(self.config),
            get_player_paths(self.config))
        self.sources = load_sources(self.config)
        names = [s["name"] for s in self.sources]
        self.select_source(names.index(current) if current in names else 0)
        dbg(f"reload: {len(self.sources)} sources, "
            f"players={[p.name for p in self.available_players]}")

    @property
    def current_source(self) -> Optional[dict[str, Any]]:
        if 0 <= self.source_idx < len(self.sources):
            return self.sources[self.source_idx]
        return None

    @property
    def current_source_label(self) -> str:
        source = self.current_source
        return source["name"] if source else ""

    def select_source(self, idx: int) -> None:
        """Show source idx: streamer handles at once, playlists via a worker."""
        self._load_generation += 1
        if not 0 <= idx < len(self.sources):
            self.source_idx = 0
            self._show_channels([])
            return
        self.source_idx = idx
        source = self.sources[idx]
        if source.get("type") == "st":
            self._show_channels(streamer_channels(source))
        elif not source.get("urls"):
            self._show_channels([])
        else:
            # Clear the previous source's rows so nothing stale can be played
            # while the new list downloads.
            self._show_channels([])
            self.notify(f"Loading {source['name']}...")
            self._load_tv_source(source, self._load_generation)

    @work(exclusive=True, group="playlist-loader", thread=True)
    def _load_tv_source(self, source: dict[str, Any], generation: int) -> None:
        worker = get_current_worker()
        channels = catalog.load_source_channels(
            source, cancelled=lambda: worker.is_cancelled)
        if not worker.is_cancelled:
            self.call_from_thread(self._show_channels, channels, generation)

    def _show_channels(self, channels: list[Channel],
                       generation: Optional[int] = None) -> None:
        """Make channels the current source's rows; UI thread only."""
        if generation is not None and generation != self._load_generation:
            dbg(f"dropping a stale load ({len(channels)} rows)")
            return
        self.all_channels = channels
        self._mark_favorites()
        self.current_category = ALL
        self._filter_channels()
        self.call_later(self._build_sidebar)

    def _mark_favorites(self) -> None:
        catalog.mark_favorites(self.all_channels, self.favorite_urls)

    # -- sidebar --------------------------------------------------------------

    async def _build_sidebar(self) -> None:
        source = self.current_source
        show_categories = source is None or source.get("categories", True)
        self.categories = catalog.categories(self.all_channels) if show_categories else []

        source_list = self.query_one("#source-list", ListView)
        category_list = self.query_one("#category-list", ListView)
        await source_list.clear()
        await category_list.clear()
        await source_list.extend(
            ListItem(Label(s["name"]), classes="-source-item") for s in self.sources)
        await category_list.extend(
            ListItem(Label("[#ffa62b]★[/] Favorites" if name == FAVORITES else name))
            for name in self.categories)
        self._highlight_active()

    def _highlight_active(self) -> None:
        for i, row in enumerate(self.query_one("#source-list", ListView).children):
            row.set_class(i == self.source_idx, "-active")
        for name, row in zip(self.categories,
                             self.query_one("#category-list", ListView).children):
            row.set_class(name == self.current_category, "-active")

    @on(ListView.Selected, "#source-list")
    def on_source_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is not None:
            self.select_source(idx)

    @on(ListView.Selected, "#category-list")
    def on_category_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is not None and 0 <= idx < len(self.categories):
            self.current_category = self.categories[idx]
            self._filter_channels()
            self._highlight_active()

    # -- table ------------------------------------------------------------------

    def _rebuild_headers(self) -> None:
        mark = "▼" if self._sort_desc else "▲"
        labels = [name + (f" {mark}" if i == self._sort else "")
                  for i, name in enumerate(HEADER_NAMES)]
        table = self.query_one("#channel-table", DataTable)
        table.clear(columns=True)
        table.add_columns(*labels)
        table.cursor_type = "row"

    @on(DataTable.HeaderSelected)
    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        """Each header cycles ascending, descending, then back to the default."""
        idx = event.column_index
        if idx not in range(len(HEADER_NAMES)):
            return
        if self._sort != idx:
            self._sort, self._sort_desc = idx, False
        elif not self._sort_desc:
            self._sort_desc = True
        else:
            self._sort, self._sort_desc = None, False
        self._rebuild_headers()
        self._filter_channels()

    def _filter_channels(self) -> None:
        rows = catalog.filter_channels(self.all_channels, self.current_category,
                                       self.current_search)
        self.filtered_channels = catalog.order_channels(rows, self._sort, self._sort_desc)
        self._populate_table()
        self._update_status()

    def _populate_table(self) -> None:
        table = self.query_one("#channel-table", DataTable)
        saved_row = table.cursor_row if table.row_count else 0
        table.clear()
        for channel in self.filtered_channels:
            name = f"[#ffa62b]★[/] {channel.name}" if channel.favorite else channel.name
            table.add_row(name, channel.group or "-", channel.country or "-")
        if self.filtered_channels:
            table.move_cursor(row=min(saved_row, len(self.filtered_channels) - 1))

    def _update_status(self) -> None:
        # How many rows the current selection shows: the whole source, a
        # category, or what a search matched.
        count = len(self.filtered_channels)
        parts = [f" {count:,} channel{'' if count == 1 else 's'}"]
        if self.current_source_label:
            parts.append(self.current_source_label)
        if self.current_category != ALL:
            parts.append(self.current_category)
        if self.current_search:
            parts.append(f'"{self.current_search}"')
        self.query_one("#status-bar", Label).update(" | ".join(parts))

    def _selected_channel(self) -> Optional[Channel]:
        row = self.query_one("#channel-table", DataTable).cursor_row
        if row is not None and 0 <= row < len(self.filtered_channels):
            return self.filtered_channels[row]
        return None

    # -- search and focus ---------------------------------------------------------

    @on(Input.Changed, "#search-bar")
    def on_search_changed(self, event: Input.Changed) -> None:
        self.current_search = event.value
        self._filter_channels()

    @on(Input.Submitted, "#search-bar")
    def on_search_submitted(self) -> None:
        self.query_one("#channel-table", DataTable).focus()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # left and right are priority bindings so they work over the lists,
        # which means the search box would never see them; give them back
        # there so its cursor still moves.
        if action in ("focus_sidebar", "focus_table"):
            focused = self.focused
            return not (focused is not None and focused.id == "search-bar")
        return True

    def _focused_id(self) -> Optional[str]:
        return self.focused.id if self.focused is not None else None

    def _focus_list(self, list_id: str) -> None:
        """Focus a sidebar list with its cursor on the active row."""
        list_view = self.query_one(f"#{list_id}", ListView)
        if list_id == "source-list":
            list_view.index = self.source_idx
        elif self.current_category in self.categories:
            list_view.index = self.categories.index(self.current_category)
        list_view.focus()

    def action_focus_sidebar(self) -> None:
        """left: table to categories, then between categories and sources."""
        if self._focused_id() == "category-list" or not self.categories:
            self._focus_list("source-list")
        else:
            self._focus_list("category-list")

    def action_focus_table(self) -> None:
        """right: sources to categories, then to the table."""
        if self._focused_id() == "source-list" and self.categories:
            self._focus_list("category-list")
            return
        table = self.query_one("#channel-table", DataTable)
        if self._focused_id() != "channel-table" and table.row_count:
            table.move_cursor(row=0)
        table.focus()

    def action_focus_search(self) -> None:
        self.query_one("#search-bar", Input).focus()

    def action_clear_search(self) -> None:
        self.query_one("#search-bar", Input).value = ""
        self.current_search = ""
        self._filter_channels()
        self.query_one("#channel-table", DataTable).focus()

    # -- adding sources, favorites, config ------------------------------------------

    @on(Button.Pressed, "#add-source-btn")
    def on_add_source_pressed(self) -> None:
        existing = {s["name"].casefold(): s.get("type", "tv") for s in self.sources}
        self.push_screen(AddSourceScreen(existing), self._on_add_source)

    def _on_add_source(self, entry: Optional[dict[str, Any]]) -> None:
        if not entry:
            return
        try:
            if entry.get("type") == "tv":
                save_custom_source_to_config(entry)
                message = f"Added source: {entry['name']}"
            else:
                platform = entry["platform"].title()
                save_handles_to_config(platform, entry["handles"])
                count = len(entry["handles"])
                message = f"Added {count} handle{'s' if count > 1 else ''} to {platform}"
        except (OSError, ConfigError) as exc:
            dbg_error("saving the new source failed", exc)
            self.notify(f"Could not save to the config: {exc}", severity="error")
            return
        self.notify(message)

        current = self.current_source_label
        self.config = self._read_config()
        self.sources = load_sources(self.config)
        names = [s["name"] for s in self.sources]
        if current not in names:
            self.select_source(0)
            return
        self.source_idx = names.index(current)
        if self.sources[self.source_idx].get("type") == "st":
            # The handles just added may belong to the source on screen.
            self.select_source(self.source_idx)
        else:
            self.call_later(self._build_sidebar)

    def action_toggle_favorite(self) -> None:
        channel = self._selected_channel()
        if not channel:
            return
        try:
            channel.favorite = toggle_favorite(self.favorite_urls, channel.url)
        except OSError as exc:
            self.notify(f"Could not save favorites: {exc}", severity="error")
            return
        label = "★ Added to" if channel.favorite else "☆ Removed from"
        self.notify(f"{label} favorites: {channel.name}")
        self.call_later(self._build_sidebar)
        self._populate_table()

    def action_edit_config(self) -> None:
        path = find_config()
        try:
            if path is None:
                path = default_config_path()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(BUNDLED_CONFIG.read_text(encoding="utf-8"),
                                encoding="utf-8")
            editor = get_editor(self.config)
            dbg(f"edit config: editor={editor!r} path={path}")
            self._track(open_in_editor(path, editor))
        except Exception as exc:
            dbg_error("edit config failed", exc)
            self.notify(f"Failed to open editor: {exc}", severity="error")
            return
        self.notify(f"Opened {path}")

    def action_reload_config(self) -> None:
        self._reload()
        self.notify("Config reloaded")

    # -- playing ------------------------------------------------------------------------

    def _players_for(self, channel: Channel) -> list[Player]:
        """The picker's choices for a row.

        A streamer row (Twitch, YouTube, ...) plays through streamlink or opens
        its page in the browser. A TV row is a raw stream URL a browser can't
        play, so it only gets real players.
        """
        browsers = [p for p in self.available_players
                    if p.player_type == PlayerType.WEB]
        if channel.is_streamlink:
            return [STREAMLINK_CHOICE, *browsers]
        return [p for p in self.available_players if p.player_type != PlayerType.WEB]

    def action_play_selected(self) -> None:
        channel = self._selected_channel()
        if not channel:
            return
        if channel.is_streamlink:
            self._launch(channel, None)
            return
        default = next((p for p in self._players_for(channel) if p.is_default), None)
        if default:
            self._launch(channel, default)
        else:
            self._show_player_select(channel)

    def action_play_with_select(self) -> None:
        channel = self._selected_channel()
        if channel:
            self._show_player_select(channel)

    def _show_player_select(self, channel: Channel) -> None:
        players = self._players_for(channel)
        if not players:
            self.notify("No players found! Run watch-smthn --doctor to see why.",
                        severity="error")
            return

        def picked(player: Optional[Player]) -> None:
            if player is not None:
                self._launch(channel, None if player is STREAMLINK_CHOICE else player)

        self.push_screen(PlayerSelectScreen(players, channel.name), picked)

    def _launch(self, channel: Channel, player: Optional[Player]) -> None:
        """Start channel in player. A streamer row goes through streamlink
        unless the browser was picked."""
        use_streamlink = channel.is_streamlink and (
            player is None or player.player_type != PlayerType.WEB)
        via = "streamlink" if use_streamlink else getattr(player, "name", None)
        dbg(f"launch: {channel.name!r} via {via!r} url={channel.url!r}")
        problem = check_launchable(channel.url)
        if problem:
            dbg(f"launch refused: {problem}")
            self.notify(f"Cannot play {channel.name}: {problem}", severity="error")
            return

        sink = open_sink()
        log_path: Optional[str] = None
        if use_streamlink:
            label = channel.extra.get("platform", "streamlink")
            success = f"Playing {channel.name} via {label}"
            exe = resolve_tool("streamlink", get_player_paths(self.config))
            command = build_streamlink_command(
                channel.url, channel.extra.get("quality", "best"), exe or "streamlink")
            start = lambda: spawn(command, stderr=sink, detach=True)  # noqa: E731
        elif player is not None:
            label = player.name
            success = f"Playing {channel.name} in {player.name}"
            log_path = player_log_path() if is_enabled() else None
            start = lambda: launch_player(player, channel.url, sink=sink,  # noqa: E731
                                          detach=True, log_file=log_path)
        else:
            sink.close()
            return

        try:
            proc = start()
        except (OSError, ValueError) as exc:
            sink.close()
            discard_log(log_path)
            dbg_error(f"{label} launch failed", exc)
            if isinstance(exc, FileNotFoundError):
                missing = exc.filename or label
                self.notify(f"{missing} not found — is it installed and on PATH?",
                            severity="error")
            else:
                self.notify(f"Failed to launch {label}: {exc}", severity="error")
            return
        self.notify(success)
        self._watch_launch(label, proc, sink, log_path=log_path)

    def _watch_launch(self, label: str, proc, sink, delay: float = SETTLE_SECONDS,
                      log_path: Optional[str] = None) -> None:
        """Report a player that dies right after starting, rather than guessing.

        A player still alive when the delay elapses is treated as healthy: its
        own copy of the stderr handle keeps working after we close ours. A
        player logging to a file of its own is read from there instead, since
        --no-terminal keeps it away from the stderr handle entirely.
        """
        if proc is None:
            sink.close()
            discard_log(log_path)
            return
        self._track(proc)

        def settle() -> None:
            try:
                code = proc.poll()
                tail = read_tail(sink)
                if log_path:
                    tail = read_tail(log_path, limit=4000) or tail
                if tail:
                    dbg(f"{label} output: {tail}")
                if not code:
                    dbg(f"{label} survived the settle window")
                    return
                dbg(f"{label} exited with code {code}")
                summary = summarize(tail)
                if summary:
                    message = f"{label} exited: {summary}"
                elif code > 0:
                    message = f"{label} exited with code {code}"
                else:
                    message = f"{label} exited"
                self.notify(message, severity="error")
            finally:
                sink.close()
                discard_log(log_path)

        self.set_timer(delay, settle)

    def _track(self, proc) -> None:
        """Hold a spawned process so it gets reaped once it exits."""
        if proc is not None:
            self._children.append(proc)

    def _reap_children(self) -> None:
        """Poll tracked players so exited ones do not linger as zombies.

        _watch_launch polls only inside the settle window, while a player
        normally outlives it by hours, so the child would otherwise stay
        <defunct> until the app itself exits.
        """
        alive = []
        for child in self._children:
            try:
                if child.poll() is None:
                    alive.append(child)
            except Exception as exc:
                dbg_error("reap poll failed", exc)
        self._children = alive

    # -- updates ------------------------------------------------------------------------

    @work(thread=True, exclusive=True, group="update-check")
    def _check_for_update(self) -> None:
        """Look for a newer release tag, off the UI thread."""
        info = check_for_update()
        if info:
            self.call_from_thread(self._update_found, info)

    def _update_found(self, info: UpdateInfo) -> None:
        # A later check finding the same release leaves a closed notice closed.
        if self.update_info and self.update_info.latest == info.latest:
            return
        self.update_info = info
        self.action_show_update()

    def action_show_update(self) -> None:
        info = self.update_info
        if info is None:
            return
        can_apply = info.kind == "archive"
        message = f"watch-smthn {info.latest} is out."
        if not can_apply:
            message += f" To update, {info.hint}."
        self._show_update_marks(flag=False)
        self.query_one("#update-toast", UpdateToast).show(message, can_apply)
        self.call_after_refresh(self._place_update_toast)

    def _place_update_toast(self) -> None:
        """Pin the update notice to the bottom right, inside the channel table."""
        try:
            toast = self.query_one("#update-toast", UpdateToast)
            bar = self.query_one("#bottom-bar")
        except NoMatches:
            return
        if not toast.display:
            return
        size = self.screen.size
        # Two columns and a row clear of the edges, so the table's border shows.
        x = max(0, size.width - toast.outer_size.width - 2)
        y = max(0, size.height - bar.outer_size.height - toast.outer_size.height - 1)
        toast.styles.offset = (x, y)

    def _show_update_marks(self, flag: bool) -> None:
        """Beside the version: the refresh arrow, or the green flag once an
        update is known and its notice is closed, or neither while it's open."""
        self.query_one("#update-flag").display = flag
        self.query_one("#update-refresh").display = self.update_info is None

    def on_update_toast_dismissed(self, event: UpdateToast.Dismissed) -> None:
        self._show_update_marks(flag=self.update_info is not None)

    @on(ClickableText.Pressed, "#update-flag")
    def _flag_pressed(self) -> None:
        self.action_show_update()

    @on(ClickableText.Pressed, "#update-refresh")
    def _refresh_pressed(self) -> None:
        refresh = self.query_one("#update-refresh", ClickableText)
        if refresh.has_class("-checking"):
            return
        refresh.add_class("-checking")
        self._spinner_frame = 0
        self._spin()
        self._spinner = self.set_interval(SPINNER_SECONDS, self._spin)
        self._check_now()

    def _spin(self) -> None:
        frame = SPINNER[self._spinner_frame % len(SPINNER)]
        self._spinner_frame += 1
        self.query_one("#update-refresh", ClickableText).update(
            f"Checking for updates {frame}")

    @work(thread=True, exclusive=True, group="update-check")
    def _check_now(self) -> None:
        """The refresh arrow: ask GitHub now, even with automatic checks off."""
        reached, info = check_now()
        self.call_from_thread(self._check_now_done, reached, info)

    def _check_now_done(self, reached: bool, info: Optional[UpdateInfo]) -> None:
        if self._spinner is not None:
            self._spinner.stop()
            self._spinner = None
        refresh = self.query_one("#update-refresh", ClickableText)
        refresh.remove_class("-checking")
        refresh.update(REFRESH_ICON)
        if info:
            self._update_found(info)
        elif reached:
            self.notify(f"watch-smthn v{__version__} is the latest version")
        else:
            self.notify("Couldn't reach GitHub to check for updates",
                        severity="warning")

    def on_update_toast_apply(self, event: UpdateToast.Apply) -> None:
        dbg(f"update: reload requested for {getattr(self.update_info, 'latest', None)}")
        self.exit(EXIT_UPDATE)
