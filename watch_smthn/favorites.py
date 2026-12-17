"""Favorites persistence: a JSON list of stream URLs the app writes itself."""

from __future__ import annotations

import json
from pathlib import Path

from .config import write_atomic

FAVORITES_FILE = Path.home() / ".config" / "watch-smthn" / "favorites.json"


def load_favorites() -> set[str]:
    try:
        data = json.loads(FAVORITES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(url) for url in data} if isinstance(data, list) else set()


def save_favorites(favorites: set[str]) -> None:
    FAVORITES_FILE.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(FAVORITES_FILE, json.dumps(sorted(favorites), indent=2))


def toggle_favorite(favorites: set[str], url: str) -> bool:
    """Flip url in favorites, persist, and return whether it is now a favorite."""
    if url in favorites:
        favorites.remove(url)
    else:
        favorites.add(url)
    save_favorites(favorites)
    return url in favorites
