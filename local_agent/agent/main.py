from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys

from agent.config import default_config_path, load_config, save_config
from agent.policy import LocalPolicyGate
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
    sub.add_parser("pending", help="List parked high-risk confirmations awaiting local approval")

    confirm_p = sub.add_parser("confirm", help="Confirm a parked high-risk operation by nonce")
    confirm_p.add_argument("nonce")
    confirm_p.add_argument("--yes", "-y", action="store_true", help="Confirm without interactive prompt")

    deny_p = sub.add_parser("deny", help="Deny/revoke a parked high-risk operation by nonce")
    deny_p.add_argument("nonce")

    sub.add_parser("start", help="Connect Windows Local Agent to backend")

    args = parser.parse_args()
    effective_cfg_path = args.config or default_config_path()
    cfg = load_config(effective_cfg_path)
    gate = LocalPolicyGate(store_path=Path(effective_cfg_path).with_name("pending_confirmations.json"))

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

    if args.command == "pending":
        pending = gate.list_pending()
        if not pending:
            print("No pending high-risk confirmations.")
            return
        for op in pending:
            print(
                f"nonce={op.nonce} tool={op.tool_name} confirmed={op.confirmed} "
                f"hash={op.call_hash[:12]} args={json.dumps(op.args, sort_keys=True)}"
            )
        return

    if args.command == "confirm":
        if not args.yes:
            matches = [op for op in gate.list_pending() if op.nonce == args.nonce]
            if matches:
                op = matches[0]
                print(
                    f"Parked operation:\n"
                    f"  Tool: {op.tool_name}\n"
                    f"  Hash: {op.call_hash}\n"
                    f"  Reason: {op.reason}\n"
                    f"  Args: {json.dumps(op.args, indent=2, sort_keys=True)}"
                )
            answer = input("Approve local execution? [y/N]: ").strip().lower()
            if answer not in ("y", "yes"):
                print("Confirmation aborted.")
                return
        confirmed = gate.confirm_local(args.nonce)
        print(f"Confirmed nonce={confirmed.nonce} tool={confirmed.tool_name} hash={confirmed.call_hash[:12]}")
        return

    if args.command == "deny":
        denied = gate.deny_local(args.nonce)
        print(f"Denied nonce={denied.nonce} tool={denied.tool_name}")
        return

    if args.command == "start":
        client = LocalAgentClient(cfg, config_path=effective_cfg_path)

        async def _interactive_confirm_loop() -> None:
            if not sys.stdin or not sys.stdin.isatty():
                return
            loop = asyncio.get_running_loop()
            while True:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break
                parts = line.strip().split()
                if not parts:
                    continue
                cmd = parts[0].lower()
                if cmd == "pending":
                    for op in client.policy_gate.list_pending():
                        print(f"nonce={op.nonce} tool={op.tool_name} confirmed={op.confirmed}")
                elif cmd == "confirm" and len(parts) == 2:
                    try:
                        op = client.policy_gate.confirm_local(parts[1])
                        print(f"Locally confirmed nonce={op.nonce} ({op.tool_name})")
                    except Exception as exc:
                        print(f"Confirm failed: {exc}")
                elif cmd == "deny" and len(parts) == 2:
                    try:
                        op = client.policy_gate.deny_local(parts[1])
                        print(f"Locally denied nonce={op.nonce}")
                    except Exception as exc:
                        print(f"Deny failed: {exc}")

        async def _run_start() -> None:
            prompt_task = asyncio.create_task(_interactive_confirm_loop())
            try:
                await client.run_forever()
            finally:
                prompt_task.cancel()

        asyncio.run(_run_start())


if __name__ == "__main__":
    cli()
