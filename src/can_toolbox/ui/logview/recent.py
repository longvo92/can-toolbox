"""A short list of recently used files, kept in the settings and shown as a menu."""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path


class RecentFiles:
    def __init__(self, settings, key: str, limit: int) -> None:
        self._settings = settings
        self._key = key
        self._limit = limit

    def paths(self) -> list[str]:
        """Newest first; files that are gone are dropped."""
        raw = self._settings.value(self._key, "[]", type=str)
        try:
            paths = [str(path) for path in json.loads(raw)]
        except (ValueError, TypeError):
            return []
        return [path for path in paths if Path(path).is_file()][:self._limit]

    def remember(self, path: str) -> None:
        recent = [path] + [other for other in self.paths() if other != path]
        self._settings.setValue(self._key, json.dumps(recent[:self._limit]))

    def fill(self, menu, open_file) -> None:
        menu.clear()
        recent = self.paths()
        menu.setEnabled(bool(recent))
        for path in recent:
            action = menu.addAction(Path(path).name)
            action.setToolTip(path)
            action.triggered.connect(partial(open_file, path))
