"""Snapshot-based undo and redo for slides, zones, color settings and the fixture patch."""

from __future__ import annotations

import copy

from ..models import ProjectConfig

UNDOABLE_KEYS = ("slides", "zones", "look", "fixtures")


def snapshot(project: ProjectConfig) -> dict:
    data = project.to_dict()
    return {key: data[key] for key in UNDOABLE_KEYS}


class History:
    def __init__(self, project: ProjectConfig, limit: int = 50) -> None:
        self._limit = limit
        self._current = snapshot(project)
        self._past: list[dict] = []
        self._future: list[dict] = []

    def record(self, project: ProjectConfig) -> None:
        """Remember the previous state if anything undoable changed."""
        state = snapshot(project)
        if state != self._current:
            self._past.append(self._current)
            del self._past[: -self._limit]
            self._current = state
            self._future.clear()  # a new edit replaces whatever could be redone

    def undo(self) -> dict | None:
        if not self._past:
            return None
        self._future.append(self._current)
        self._current = self._past.pop()
        return copy.deepcopy(self._current)

    def redo(self) -> dict | None:
        if not self._future:
            return None
        self._past.append(self._current)
        self._current = self._future.pop()
        return copy.deepcopy(self._current)
