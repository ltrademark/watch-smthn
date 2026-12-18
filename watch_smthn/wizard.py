"""The setup and uninstall wizards: checklists that only collect choices.

Neither installs or removes anything itself. They return what was picked and
exit, so package managers run afterwards in the plain terminal, where sudo can
ask for a password and their output stays readable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Label, RadioButton, RadioSet, SelectionList, Static
from textual.widgets.selection_list import Selection

from .deps import MANAGER_NAMES, PLAYER_KEYS, Dep, Installed, needs_admin
from .theme import THEME_NAME, WATCH_SMTHN_THEME

WIZARD_CSS = """
Screen {
    align: center middle;
    background: #000000;
}
#wizard {
    width: 90;
    max-width: 100%;
    height: auto;
    max-height: 100%;
    border: round $primary;
    border-title-color: $primary;
    border-title-style: bold;
    background: #0a0a0a;
    padding: 1 2;
}
.intro {
    color: $text-muted;
    margin-bottom: 1;
}
.heading {
    margin-top: 1;
    color: $text;
    text-style: bold;
}
.note {
    color: $text-muted;
}
.found {
    color: $success;
}
SelectionList {
    height: auto;
    max-height: 12;
    border: none;
    background: #0a0a0a;
    padding: 0;
}
RadioSet {
    border: none;
    background: #0a0a0a;
    height: auto;
    layout: horizontal;
    margin-bottom: 1;
}
#buttons {
    height: auto;
    margin-top: 1;
    align-horizontal: right;
}
#buttons Button {
    margin-left: 2;
}
.danger {
    color: $error;
    margin-top: 1;
}
.lead {
    text-style: bold;
}
.item {
    height: auto;
}
.bullet {
    width: 4;
    padding-left: 2;
}
.item-text {
    width: 1fr;
}
"""


class _WizardApp(App):
    CSS = WIZARD_CSS
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def on_mount(self) -> None:
        self.register_theme(WATCH_SMTHN_THEME)
        self.theme = THEME_NAME

    def action_cancel(self) -> None:
        self.exit(None)


# -- setup ------------------------------------------------------------------------------

@dataclass
class SetupChoice:
    manager: Optional[str]
    keys: list[str]


class SetupApp(_WizardApp):
    """Tick the players and tools to install; returns a SetupChoice or None."""

    TITLE = "watch-smthn setup"

    def __init__(self, statuses: list[tuple[Dep, Optional[str]]], managers: list[str]) -> None:
        super().__init__()
        self.statuses = statuses
        self.managers = managers
        self.manager: Optional[str] = managers[0] if managers else None

    def _missing(self) -> list[Dep]:
        return [dep for dep, where in self.statuses if not where]

    def _installable(self) -> list[Dep]:
        return [d for d in self._missing()
                if d.pip or (self.manager and d.package_for(self.manager))]

    def _selections(self) -> list[Selection]:
        no_player = not any(where for dep, where in self.statuses if dep.key in PLAYER_KEYS)
        def prompt(dep: Dep) -> str:
            admin = "  [$warning]asks for admin[/]" if needs_admin(dep, self.manager) else ""
            return f"{dep.name}  [dim]{dep.blurb}[/dim]{admin}"

        return [Selection(prompt(dep), dep.key, no_player and dep.key == "mpv")
                for dep in self._installable()]

    def _unavailable_text(self) -> str:
        names = [d.name for d in self._missing() if d not in self._installable()]
        if not names:
            return ""
        how = (f"with {MANAGER_NAMES.get(self.manager, self.manager)}" if self.manager
               else "without a package manager (apt, dnf, pacman, zypper, winget or choco)")
        return f"Can't install {how}: {', '.join(names)}"

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="wizard"):
            yield Static("Pick anything you'd like installed. You can come back to this any "
                         "time with [b]watch-smthn --setup[/b].", classes="intro")
            if len(self.managers) > 1:
                yield Label("Install with", classes="heading")
                with RadioSet(id="manager"):
                    for i, manager in enumerate(self.managers):
                        yield RadioButton(MANAGER_NAMES.get(manager, manager), value=i == 0,
                                          id=f"manager-{manager}")
            yield Label("Install", id="install-heading", classes="lead")
            yield SelectionList[str](*self._selections(), id="deps")
            yield Static(self._unavailable_text(), id="unavailable", classes="note")
            found = [(dep, where) for dep, where in self.statuses if where]
            if found:
                yield Label("Already installed", classes="heading")
                for dep, where in found:
                    yield Static(f"[b]✓[/b] {dep.name}  [dim]{where}[/dim]", classes="found")
            with Horizontal(id="buttons"):
                yield Button("Skip", id="skip")
                yield Button("Install selected", id="install", variant="primary")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#wizard").border_title = "watch-smthn setup"
        self._sync()
        self.query_one("#deps").focus()

    def _sync(self) -> None:
        deps = self.query_one("#deps", SelectionList)
        deps.display = bool(self._installable())
        self.query_one("#install-heading").display = deps.display
        text = self._unavailable_text()
        if not self._missing():
            text = "Everything watch-smthn can install is already here."
        note = self.query_one("#unavailable", Static)
        note.update(text)
        note.display = bool(text)

    @on(RadioSet.Changed, "#manager")
    def _manager_changed(self, event: RadioSet.Changed) -> None:
        self.manager = (event.pressed.id or "").removeprefix("manager-")
        deps = self.query_one("#deps", SelectionList)
        keep = set(deps.selected)
        deps.clear_options()
        deps.add_options([Selection(s.prompt, s.value, s.value in keep)
                          for s in self._selections()])
        deps.refresh()
        self._sync()

    @on(Button.Pressed, "#skip")
    def _skip(self) -> None:
        self.exit(None)

    @on(Button.Pressed, "#install")
    def _install(self) -> None:
        keys = list(self.query_one("#deps", SelectionList).selected)
        if not keys and self._installable():
            self.notify("Tick something to install, or Skip.", severity="warning")
            return
        self.exit(SetupChoice(self.manager, keys) if keys else None)


# -- uninstall --------------------------------------------------------------------------

ALL, APP, SETTINGS, PACKAGES = "all", "app", "settings", "packages"


@dataclass
class UninstallChoice:
    app: bool = False
    settings: bool = False
    packages: list[Installed] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.app or self.settings or self.packages)


class _ConfirmScreen(Screen):
    BINDINGS = [Binding("escape", "back", "Back")]

    def __init__(self, lines: list[str]) -> None:
        super().__init__()
        self.lines = lines

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="wizard"):
            yield Static("This removes:", classes="lead")
            for line in self.lines:
                with Horizontal(classes="item"):
                    yield Static("•", classes="bullet")
                    yield Static(line, classes="item-text")
            yield Static("This can't be undone.", classes="danger")
            with Horizontal(id="buttons"):
                yield Button("Back", id="back")
                yield Button("Remove", id="remove", variant="error")

    def on_mount(self) -> None:
        self.query_one("#wizard").border_title = "Uninstall watch-smthn"
        self.query_one("#back").focus()

    def action_back(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#back")
    def _back(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#remove")
    def _remove(self) -> None:
        self.dismiss(True)


class UninstallApp(_WizardApp):
    """Pick what to remove, then confirm; returns an UninstallChoice or None.

    ``app_note`` describes what removing watch-smthn itself means for this
    install, or is None when it can't remove itself (a pip install).
    ``describe`` turns a choice into the exact lines the confirm step lists.
    """

    TITLE = "Uninstall watch-smthn"

    def __init__(self, app_note: Optional[str], settings_note: str,
                 installed: list[Installed], describe) -> None:
        super().__init__()
        self.app_note = app_note
        self.settings_note = settings_note
        self.installed = installed
        self.describe = describe

    def _options(self) -> list[Selection]:
        packages = ", ".join(e.label for e in self.installed)
        return [
            Selection("All", ALL, False),
            Selection(f"watch-smthn  [dim]{self.app_note or 'installed with pip: pip uninstall watch-smthn'}[/dim]",
                      APP, self.app_note is not None, disabled=self.app_note is None),
            Selection(f"Settings & data  [dim]{self.settings_note}[/dim]", SETTINGS, False),
            Selection("Players & tools watch-smthn installed  [dim]"
                      f"{packages or 'none so far'}[/dim]",
                      PACKAGES, False, disabled=not self.installed),
        ]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="wizard"):
            yield Static("Pick what to remove. Players you installed yourself are never "
                         "touched; only ones watch-smthn installed are listed.", classes="intro")
            yield SelectionList[str](*self._options(), id="parts")
            with Horizontal(id="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Continue", id="continue", variant="primary")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#wizard").border_title = "Uninstall watch-smthn"
        self.query_one("#parts").focus()

    def _enabled(self) -> list[str]:
        parts = self.query_one("#parts", SelectionList)
        return [parts.get_option_at_index(i).value for i in range(parts.option_count)
                if not parts.get_option_at_index(i).disabled
                and parts.get_option_at_index(i).value != ALL]

    @on(SelectionList.SelectionToggled, "#parts")
    def _toggled(self, event: SelectionList.SelectionToggled) -> None:
        parts = self.query_one("#parts", SelectionList)
        value = event.selection.value
        if value == ALL:
            for key in self._enabled():
                (parts.select if ALL in parts.selected else parts.deselect)(key)
        elif all(k in parts.selected for k in self._enabled()):
            parts.select(ALL)
        else:
            parts.deselect(ALL)

    def choice(self) -> UninstallChoice:
        picked = set(self.query_one("#parts", SelectionList).selected)
        return UninstallChoice(app=APP in picked, settings=SETTINGS in picked,
                               packages=list(self.installed) if PACKAGES in picked else [])

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.exit(None)

    @on(Button.Pressed, "#continue")
    def _continue(self) -> None:
        choice = self.choice()
        if choice.empty:
            self.notify("Pick something to remove, or Cancel.", severity="warning")
            return

        def done(confirmed: Optional[bool]) -> None:
            if confirmed:
                self.exit(choice)

        self.push_screen(_ConfirmScreen(self.describe(choice)), done)
