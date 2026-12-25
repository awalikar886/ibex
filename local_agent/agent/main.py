from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from agent.config import load_config, save_config
from agent.ws_client import LocalAgentClient


def pick_folder_dialog() -> str | None:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        selected = filedialog.askdirectory(title="Authorize Project Folder for Hermes IDE")
        root.destroy()
        return selected or None
    except Exception:
        return None


def cli() -> None:
    parser = argparse.ArgumentParser(prog="hermes-local-agent")
    parser.add_argument("--config", type=Path, default=None, help="Path to config JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    pair_p = sub.add_parser("pair", help="Save pairing token and backend WebSocket URL")
    pair_p.add_argument("--token", required=True)
    pair_p.add_argument("--url", default="ws://localhost:8000/ws/agent")
    pair_p.add_argument("--folder", action="append", default=[])

    add_p = sub.add_parser("add-folder", help="Authorize a local folder")
    add_p.add_argument("folder", nargs="?")

    sub.add_parser("list-folders", help="List authorized local folders")
    sub.add_parser("start", help="Connect Windows Local Agent to backend")

    args = parser.parse_args()
    cfg = load_config(args.config)

    if args.command == "pair":
        cfg.token = args.token.strip()
        cfg.backend_ws_url = args.url.strip()
        for folder in args.folder:
            resolved = str(Path(folder).expanduser().resolve())
            if resolved not in cfg.authorized_folders:
                cfg.authorized_folders.append(resolved)
        saved = save_config(cfg, args.config)
        print(f"Saved agent config to {saved}")
        return

    if args.command == "add-folder":
        target = args.folder or pick_folder_dialog()
        if not target:
            print("No folder selected.")
            return
        resolved = str(Path(target).expanduser().resolve())
        if resolved not in cfg.authorized_folders:
            cfg.authorized_folders.append(resolved)
            save_config(cfg, args.config)
        print(f"Authorized folder: {resolved}")
        return

    if args.command == "list-folders":
        for folder in cfg.authorized_folders:
            print(folder)
        return

    if args.command == "start":
        client = LocalAgentClient(cfg, config_path=args.config)
        asyncio.run(client.run_forever())


if __name__ == "__main__":
    cli()
