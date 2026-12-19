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
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Label, RadioButton, RadioSet, Static

from .deps import (DEPS_BY_KEY, MANAGER_NAMES, PIP, PLAYER_KEYS, SECTIONS, TOOLS, Dep,
                   Installed, needs_admin)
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
RadioSet {
    border: none;
    background: #0a0a0a;
    height: auto;
    layout: horizontal;
    margin-bottom: 1;
}
#wizard-body {
    height: auto;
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
.section {
    margin-top: 1;
    color: $primary;
    text-style: bold;
}
.section-note {
    color: $text-muted;
    padding-left: 2;
}
Checkbox {
    border: none;
    background: #0a0a0a;
    padding: 0;
    width: 100%;
}
Checkbox:focus > .toggle--label {
    text-style: bold underline;
}
.about {
    color: $text-muted;
    padding-left: 4;
}
#all {
    margin-top: 1;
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


def _fit_wizard(screen) -> None:
    """Cap the scrolling part at the room the window leaves, so the buttons
    under it never end up below the bottom edge."""
    try:
        box = screen.query_one("#wizard")
        body = screen.query_one("#wizard-body")
        buttons = screen.query_one("#buttons")
    except NoMatches:
        return
    room = (screen.size.height - box.styles.gutter.height
            - buttons.outer_size.height - buttons.styles.margin.height)
    body.styles.max_height = max(1, room)


class _WizardApp(App):
    CSS = WIZARD_CSS
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def on_mount(self) -> None:
        self.register_theme(WATCH_SMTHN_THEME)
        self.theme = THEME_NAME
        self.call_after_refresh(lambda: _fit_wizard(self.screen))

    def on_resize(self) -> None:
        self.call_after_refresh(lambda: _fit_wizard(self.screen))

    def action_cancel(self) -> None:
        self.exit(None)


# -- setup ------------------------------------------------------------------------------

@dataclass
class SetupChoice:
    manager: Optional[str]
    keys: list[str]


def _row(box: Checkbox, about: str, key: str) -> ComposeResult:
    """A checklist row: the checkbox, then what it is on the line below."""
    yield box
    yield Static(about, id=f"about-{key}", classes="about")


class SetupApp(_WizardApp):
    """Tick the players and tools to install; returns a SetupChoice or None.

    Each section (video players, other tools) lists what can be installed,
    each with a line saying what it is, and names what's already there
    instead of offering it again.
    """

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

    def _sections(self) -> list[tuple[str, str]]:
        present = {dep.section for dep, _ in self.statuses}
        return [(key, title) for key, title in SECTIONS if key in present]

    def _label(self, dep: Dep) -> str:
        admin = "  [$warning]asks for admin[/]" if needs_admin(dep, self.manager) else ""
        return f"[b]{dep.name}[/b]{admin}"

    def _section_note(self, section: str) -> str:
        found = [dep.name for dep, where in self.statuses if where and dep.section == section]
        cant = [d.name for d in self._missing() if d.section == section and d not in self._installable()]
        lines = []
        if found:
            lines.append(f"✓ Already installed: {', '.join(found)}")
        if cant:
            how = (f"with {MANAGER_NAMES.get(self.manager, self.manager)}" if self.manager
                   else "without a package manager")
            lines.append(f"Can't install {how}: {', '.join(cant)}")
        return "\n".join(lines)

    def compose(self) -> ComposeResult:
        no_player = not any(where for dep, where in self.statuses if dep.key in PLAYER_KEYS)
        with Vertical(id="wizard"):
            # The content scrolls when the window is short; the buttons below
            # it stay on screen.
            with VerticalScroll(id="wizard-body"):
                yield Static("Tick what you'd like installed, then press [b]Install selected[/b]. "
                             "You can come back to this any time with [b]watch-smthn --setup[/b].",
                             classes="intro")
                if len(self.managers) > 1:
                    yield Label("Install with", classes="lead")
                    with RadioSet(id="manager"):
                        for i, manager in enumerate(self.managers):
                            yield RadioButton(MANAGER_NAMES.get(manager, manager), value=i == 0,
                                              id=f"manager-{manager}")
                for section, title in self._sections():
                    yield Label(title, classes="section")
                    for dep in self._missing():
                        if dep.section == section:
                            box = Checkbox(self._label(dep), no_player and dep.key == "mpv",
                                           id=f"dep-{dep.key}", classes="dep")
                            yield from _row(box, dep.about, dep.key)
                    yield Static("", id=f"note-{section}", classes="section-note")
            with Horizontal(id="buttons"):
                yield Button("Skip", id="skip")
                yield Button("Install selected", id="install", variant="primary")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#wizard").border_title = "watch-smthn setup"
        self._sync()
        boxes = [b for b in self.query(".dep") if b.display]
        (boxes[0] if boxes else self.query_one("#install")).focus()

    def _sync(self) -> None:
        """Show what the chosen manager can install, and its admin hints."""
        installable = self._installable()
        for dep in self._missing():
            box = self.query_one(f"#dep-{dep.key}", Checkbox)
            box.display = dep in installable
            self.query_one(f"#about-{dep.key}").display = box.display
            box.label = self._label(dep)
            if not box.display:
                box.value = False
        for section, _ in self._sections():
            note = self.query_one(f"#note-{section}", Static)
            note.update(self._section_note(section))
            note.display = bool(self._section_note(section))

    @on(RadioSet.Changed, "#manager")
    def _manager_changed(self, event: RadioSet.Changed) -> None:
        self.manager = (event.pressed.id or "").removeprefix("manager-")
        self._sync()

    def selected(self) -> list[str]:
        return [b.id.removeprefix("dep-") for b in self.query(".dep").results(Checkbox)
                if b.value and b.display]

    @on(Button.Pressed, "#skip")
    def _skip(self) -> None:
        self.exit(None)

    @on(Button.Pressed, "#install")
    def _install(self) -> None:
        keys = self.selected()
        if not keys and self._installable():
            self.notify("Tick something to install, or Skip.", severity="warning")
            return
        self.exit(SetupChoice(self.manager, keys) if keys else None)


# -- uninstall --------------------------------------------------------------------------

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
        with Vertical(id="wizard"):
            # The content scrolls when the window is short; the buttons below
            # it stay on screen.
            with VerticalScroll(id="wizard-body"):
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
        self.call_after_refresh(lambda: _fit_wizard(self))

    def on_resize(self) -> None:
        self.call_after_refresh(lambda: _fit_wizard(self))

    def action_back(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#back")
    def _back(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#remove")
    def _remove(self) -> None:
        self.dismiss(True)


class UninstallApp(_WizardApp):
    """watch-smthn itself always goes; pick what else to remove, then confirm.

    ``app_note`` says what removing watch-smthn means for this install, or is
    None when it can't remove itself (a pip install), in which case only the
    extras below are on offer. Players and tools come from watch-smthn's own
    record of what it installed, one row each. ``describe`` turns a choice
    into the exact lines the confirm step lists. Returns an UninstallChoice,
    or None when cancelled.
    """

    TITLE = "Uninstall watch-smthn"

    def __init__(self, app_note: Optional[str], settings_note: str,
                 installed: list[Installed], describe) -> None:
        super().__init__()
        self.app_note = app_note
        self.settings_note = settings_note
        self.installed = installed
        self.describe = describe

    def _goes_with_app(self, entry: Installed) -> bool:
        """pip installs live in watch-smthn's own venv and leave with it."""
        return entry.manager == PIP and self.app_note is not None

    def _section_of(self, entry: Installed) -> str:
        dep = DEPS_BY_KEY.get(entry.key)
        return dep.section if dep else TOOLS

    def _entries(self, section: str) -> list[tuple[int, Installed]]:
        return [(i, e) for i, e in enumerate(self.installed)
                if self._section_of(e) == section and not self._goes_with_app(e)]

    def _note(self, section: str) -> str:
        riders = [DEPS_BY_KEY[e.key].name if e.key in DEPS_BY_KEY else e.key
                  for e in self.installed
                  if self._section_of(e) == section and self._goes_with_app(e)]
        if riders:
            return f"{', '.join(riders)} lives inside watch-smthn, so it goes with it."
        if not self._entries(section):
            return "None installed by watch-smthn."
        return ""

    def compose(self) -> ComposeResult:
        with Vertical(id="wizard"):
            # The content scrolls when the window is short; the buttons below
            # it stay on screen.
            with VerticalScroll(id="wizard-body"):
                if self.app_note:
                    yield Static(f"This removes watch-smthn: {self.app_note}.", classes="intro")
                else:
                    yield Static("watch-smthn was installed with pip, so remove it with "
                                 "[b]pip uninstall watch-smthn[/b]. You can still remove "
                                 "the items below.", classes="intro")
                yield Static("Also remove (players you installed yourself are never listed):",
                             classes="lead")
                yield Checkbox("Everything below", id="all")
                yield Label("Settings & data", classes="section")
                yield from _row(Checkbox("[b]Your settings[/b]", id="rm-settings", classes="part"),
                                self.settings_note, "settings")
                for section, title in SECTIONS:
                    yield Label(title, classes="section")
                    for i, entry in self._entries(section):
                        dep = DEPS_BY_KEY.get(entry.key)
                        how = MANAGER_NAMES.get(entry.manager, entry.manager)
                        box = Checkbox(f"[b]{dep.name if dep else entry.key}[/b]",
                                       id=f"rm-pkg-{i}", classes="part")
                        yield from _row(box, f"installed by watch-smthn with {how}", f"pkg-{i}")
                    note = self._note(section)
                    if note:
                        yield Static(note, classes="section-note")
            with Horizontal(id="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Continue", id="continue", variant="primary")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#wizard").border_title = "Uninstall watch-smthn"
        self.query_one("#all").focus()

    def _parts(self) -> list[Checkbox]:
        return list(self.query(".part").results(Checkbox))

    @on(Checkbox.Changed)
    def _changed(self, event: Checkbox.Changed) -> None:
        box = self.query_one("#all", Checkbox)
        if event.checkbox is box:
            for part in self._parts():
                if part.value != event.value:
                    with part.prevent(Checkbox.Changed):
                        part.value = event.value
            return
        ticked = all(p.value for p in self._parts())
        if box.value != ticked:
            with box.prevent(Checkbox.Changed):
                box.value = ticked

    def choice(self) -> UninstallChoice:
        picked = {int(p.id.removeprefix("rm-pkg-")) for p in self._parts()
                  if p.value and p.id.startswith("rm-pkg-")}
        packages = [e for i, e in enumerate(self.installed)
                    if i in picked or self._goes_with_app(e)]
        return UninstallChoice(app=self.app_note is not None,
                               settings=self.query_one("#rm-settings", Checkbox).value,
                               packages=packages)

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
