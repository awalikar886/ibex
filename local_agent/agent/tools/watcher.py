from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from agent.security import PathSandbox
from agent.tools.files import IGNORED_DIRS


class _DebounceHandler(FileSystemEventHandler):
    def __init__(
        self,
        root: Path,
        workspace_id: str,
        loop: asyncio.AbstractEventLoop,
        callback: Callable[[dict[str, Any]], Any],
    ) -> None:
        self.root = root
        self.workspace_id = workspace_id
        self.loop = loop
        self.callback = callback

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        src = Path(str(event.src_path))
        if src.is_symlink() or any(part in IGNORED_DIRS for part in src.parts):
            return
        try:
            rel = src.resolve().relative_to(self.root).as_posix()
        except Exception:
            return
        payload = {
            "type": "file_event",
            "workspace_id": self.workspace_id,
            "event": event.event_type,
            "path": rel,
        }
        self.loop.call_soon_threadsafe(
            lambda: asyncio.create_task(self.callback(payload))
        )


class WorkspaceWatcherManager:
    def __init__(self) -> None:
        self._observers: dict[str, Observer] = {}

    def start_watching(
        self,
        sandbox: PathSandbox,
        root_path: str,
        workspace_id: str,
        loop: asyncio.AbstractEventLoop,
        callback: Callable[[dict[str, Any]], Any],
    ) -> dict[str, Any]:
        root = sandbox.verify_workspace_root(root_path)
        key = str(root)
        if key in self._observers:
            return {"watching": True, "root": key, "workspace_id": workspace_id}

        observer = Observer()
        handler = _DebounceHandler(root, workspace_id, loop, callback)
        observer.schedule(handler, key, recursive=True)
        observer.start()
        self._observers[key] = observer
        return {"watching": True, "root": key, "workspace_id": workspace_id}

    def stop_all(self) -> None:
        for obs in self._observers.values():
            obs.stop()
            obs.join(timeout=2)
        self._observers.clear()
