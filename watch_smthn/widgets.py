"""Small widgets and drawing helpers the main screen is built from."""

from __future__ import annotations

import time
from typing import Any

from textual.binding import Binding
from textual.events import Click
from textual.widgets import DataTable

DOUBLE_CLICK_SECONDS = 0.4


class PlayableDataTable(DataTable):
    """The channel table: enter or a double click plays the highlighted row.

    DataTable binds enter to its own row selection, so the binding is replaced
    here rather than intercepted app-wide.
    """

    BINDINGS = [Binding("enter", "play", "Play", show=False)]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._last_click_time = 0.0
        self._last_click_y = -1

    def action_play(self) -> None:
        self.app.action_play_selected()

    def on_click(self, event: Click) -> None:
        now = time.monotonic()
        if event.y == self._last_click_y and now - self._last_click_time < DOUBLE_CLICK_SECONDS:
            self._last_click_time, self._last_click_y = 0.0, -1
            self.app.action_play_selected()
        else:
            self._last_click_time, self._last_click_y = now, event.y


def edge_top(title: str, width: int) -> str:
    """A rounded panel top border with a title, fitted to width."""
    label = f"─ {title} "
    pad = width - 2 - len(label)
    if pad < 0:
        label = label[: max(1, width - 3)]
        pad = max(0, width - 2 - len(label))
    return f"╭{label}{'─' * pad}╮"


def edge_bottom(width: int) -> str:
    return f"╰{'─' * max(0, width - 2)}╯"


def edge_divider(width: int) -> str:
    return f"├{'─' * max(0, width - 2)}┤"
