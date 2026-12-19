"""Small widgets and drawing helpers the main screen is built from."""

from __future__ import annotations

import time
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.events import Click
from textual.message import Message
from textual.widgets import Button, DataTable, Label, Static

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


class UpdateToast(Vertical):
    """Bottom-right notice for a new release, with a button that applies it.

    Stays up until dismissed, unlike a regular toast, since it carries an
    action. The button only shows for installs ``--update`` can replace; a
    git checkout or unmanaged copy gets the hint on what to run instead.
    """

    class Apply(Message):
        """The user asked to install the update now."""

    class Dismissed(Message):
        """The user closed the notice without updating."""

    def compose(self) -> ComposeResult:
        with Horizontal(id="update-toast-title-row"):
            yield Label("Update available", id="update-toast-title")
            # × rather than ✕, which no common terminal font has.
            yield Button("×", id="update-toast-close", compact=True)
        yield Label("", id="update-toast-message")
        yield Button("Reload to apply update", id="update-toast-apply",
                     variant="success", compact=True)

    def show(self, message: str, can_apply: bool) -> None:
        self.query_one("#update-toast-message", Label).update(message)
        self.query_one("#update-toast-apply").display = can_apply
        self.display = True

    def hide(self) -> None:
        self.display = False

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "update-toast-apply":
            self.post_message(self.Apply())
        elif event.button.id == "update-toast-close":
            self.hide()
            self.post_message(self.Dismissed())


class ClickableText(Static):
    """A bit of status-bar text that does something when clicked."""

    class Pressed(Message):
        def __init__(self, text: "ClickableText") -> None:
            super().__init__()
            self.text = text

        @property
        def control(self) -> "ClickableText":
            return self.text

    def on_click(self, event: Click) -> None:
        event.stop()
        self.post_message(self.Pressed(self))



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
