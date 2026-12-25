from __future__ import annotations

import os
import string
from pathlib import Path
from typing import Any

SKIP_DIR_NAMES = {
    "$Recycle.Bin",
    "System Volume Information",
    "Recovery",
    "Config.Msi",
    "node_modules",
    ".git",
}


def list_windows_drives() -> list[dict[str, str]]:
    drives: list[dict[str, str]] = []
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            root = Path(f"{letter}:\\")
            if root.exists():
                drives.append({"name": f"{letter}:\\", "path": str(root), "type": "drive"})
    else:
        drives.append({"name": "/", "path": "/", "type": "drive"})

    home = Path.home()
    if home.exists():
        drives.insert(0, {"name": f"Home ({home.name})", "path": str(home), "type": "home"})
    return drives


def browse_directories(path: str = "") -> dict[str, Any]:
    clean = path.strip()
    if not clean:
        return {
            "current_path": "",
            "parent_path": None,
            "entries": list_windows_drives(),
        }

    target = Path(clean).expanduser().resolve()
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError(f"Directory does not exist: {target}")

    entries: list[dict[str, str]] = []
    try:
        children = sorted(target.iterdir(), key=lambda p: p.name.lower())
    except PermissionError as exc:
        raise PermissionError(f"Access denied to {target}") from exc

    for child in children:
        if child.name in SKIP_DIR_NAMES or child.name.startswith("$"):
            continue
        try:
            if child.is_dir():
                entries.append(
                    {
                        "name": child.name,
                        "path": str(child),
                        "type": "dir",
                    }
                )
        except OSError:
            continue

    parent = str(target.parent) if target.parent != target else ""
    return {
        "current_path": str(target),
        "parent_path": parent,
        "entries": entries[:300],
    }


def pick_folder_native() -> dict[str, Any]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(title="Select Project Folder for Hermes AI IDE")
        root.destroy()
        if not selected:
            return {"cancelled": True, "path": None}
        resolved = str(Path(selected).expanduser().resolve())
        return {"cancelled": False, "path": resolved}
    except Exception as exc:
        raise RuntimeError(f"Native Windows folder picker unavailable: {exc}") from exc
