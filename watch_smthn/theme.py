"""The app's colour theme."""

from textual.theme import Theme

THEME_NAME = "ltm_xx"

WATCH_SMTHN_THEME = Theme(
    name=THEME_NAME,
    primary="#1155ee",
    secondary="#0d47a1",
    warning="#ffa62b",
    error="#ba3c5b",
    success="#4EBF71",
    accent="#1155ee",
    foreground="#e0e0e0",
    background="#000000",
    surface="#000000",
    panel="#0a0a0a",
    dark=True,
)
