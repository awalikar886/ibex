from __future__ import annotations

import asyncio
import platform
import socket
from typing import Any
from pathlib import Path
import websockets

from agent.config import AgentConfig, save_config
from agent.policy import LocalPolicyGate
from agent.security import PathSandbox
from agent.tools.browser import browse_directories, pick_folder_native
from agent.tools.files import (
    AgentSnapshotStore,
    apply_patch,
    delete_file,
    list_files,
    read_file,
    read_files_batch,
    rollback_snapshot,
    scan_manifest,
    write_file,
)
from agent.tools.git_tools import (
    git_commit,
    git_diff,
    git_rollback,
    git_status,
    git_worktree_cleanup,
    git_worktree_create,
    git_worktree_diff,
    validate_git_rollback_args,
)
from agent.tools.search import search_code
from agent.tools.shell import detect_test_command, evaluate_shell_command, run_command, run_tests
from agent.tools.watcher import WorkspaceWatcherManager
from agent.tools.web_tester import run_browser_verification


class LocalAgentClient:
    def __init__(self, config: AgentConfig, config_path: Path | None = None) -> None:
        self.config = config
        self.config_path = config_path
        self.sandbox = PathSandbox(config.authorized_folders)
        self.watcher = WorkspaceWatcherManager()
        store_path = (
            Path(config_path).with_name("pending_confirmations.json")
            if config_path is not None
            else None
        )
        snap_path = (
            Path(config_path).with_name("file_snapshots.json")
            if config_path is not None
            else None
        )
        self.policy_gate = LocalPolicyGate(store_path=store_path)
        self.snapshots = AgentSnapshotStore(store_path=snap_path)
        self._ws: Any = None
        self._connected: bool = False

    def on_disconnect(self) -> int:
        self._ws = None
        self._connected = False
        return self.policy_gate.revoke_on_disconnect()

    def _check_or_park_risky(
        self,
        tool_name: str,
        args: dict[str, Any],
        reason: str,
    ) -> dict[str, Any] | None:
        nonce = str(args.get("confirmation_nonce") or "").strip()
        if not nonce:
            op = self.policy_gate.park_call(tool_name, args, reason=reason)
            print(
                f"[local-agent] Confirmation required for '{tool_name}': "
                f"nonce={op.nonce} hash={op.call_hash[:12]}... (expires in {self.policy_gate.ttl_seconds}s). "
                f"Confirm locally via `confirm {op.nonce}`."
            )
            return {
                "status": "confirmation_required",
                "confirmation_required": True,
                "nonce": op.nonce,
                "call_hash": op.call_hash,
                "tool": tool_name,
                "reason": reason,
                "expires_at": op.expires_at,
                "expires_in_seconds": self.policy_gate.ttl_seconds,
            }
        self.policy_gate.consume_confirmed(nonce, tool_name, args)
        return None

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if self._ws is not None:
            import json
            await self._ws.send(json.dumps(payload))

    async def dispatch_tool(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "browse_directories":
            return browse_directories(path=str(args.get("path") or ""))
        if tool_name == "pick_folder":
            result = await asyncio.to_thread(pick_folder_native)
            picked = str(result.get("path") or "").strip() if not result.get("cancelled") else ""
            if picked:
                resolved_path = Path(picked).expanduser().resolve()
                if resolved_path.exists() and resolved_path.is_dir():
                    resolved = str(resolved_path)
                    if resolved not in self.config.authorized_folders:
                        self.config.authorized_folders.append(resolved)
                        self.sandbox = PathSandbox(self.config.authorized_folders)
                        save_config(self.config, self.config_path)
                    result["path"] = resolved
                    result["authorized_folders"] = list(self.config.authorized_folders)
            return result

        root_path = str(args.get("root_path") or "")

        if tool_name == "scan_manifest":
            return scan_manifest(
                self.sandbox,
                root_path,
                known_hashes=args.get("known_hashes"),
                max_files=int(args.get("max_files") or 5000),
            )
        if tool_name == "read_files_batch":
            return read_files_batch(
                self.sandbox,
                root_path,
                paths=[str(p) for p in (args.get("paths") or [])],
                max_total_bytes=int(args.get("max_total_bytes") or 2_000_000),
            )
        if tool_name == "list_files":
            return list_files(
                self.sandbox,
                root_path,
                subpath=str(args.get("subpath") or ""),
                max_depth=int(args.get("max_depth") or 4),
            )
        if tool_name == "read_file":
            return read_file(
                self.sandbox,
                root_path,
                path=str(args["path"]),
                start_line=args.get("start_line"),
                end_line=args.get("end_line"),
            )
        if tool_name == "write_file":
            return write_file(
                self.sandbox,
                root_path,
                path=str(args["path"]),
                content=str(args["content"]),
                expected_sha256=args.get("expected_sha256"),
                snapshot_store=self.snapshots,
            )
        if tool_name == "delete_file":
            rel_path = str(args["path"])
            self.sandbox.resolve_in_workspace(root_path, rel_path, for_write=True)
            parked = self._check_or_park_risky(
                "delete_file",
                args,
                f"Deleting file '{rel_path}' requires local confirmation.",
            )
            if parked is not None:
                return parked
            return delete_file(
                self.sandbox,
                root_path,
                path=rel_path,
                snapshot_store=self.snapshots,
            )
        if tool_name == "apply_patch":
            return apply_patch(
                self.sandbox,
                root_path,
                path=str(args["path"]),
                target_text=args.get("target_text"),
                replacement_text=args.get("replacement_text"),
                edits=args.get("edits"),
                expected_sha256=args.get("expected_sha256"),
                snapshot_store=self.snapshots,
            )
        if tool_name == "rollback_snapshot":
            return rollback_snapshot(
                self.sandbox,
                root_path,
                snapshot_id=args.get("snapshot_id"),
                path=args.get("path"),
                snapshot_store=self.snapshots,
            )
        if tool_name == "search_code":
            return search_code(
                self.sandbox,
                root_path,
                query=str(args["query"]),
                glob=args.get("glob"),
                max_results=int(args.get("max_results") or 100),
            )
        if tool_name == "run_command":
            command = str(args["command"])
            self.sandbox.verify_workspace_root(root_path)
            decision = evaluate_shell_command(command)
            if not decision.allowed or decision.tier == "blocked":
                raise PermissionError(decision.reason)
            allow_risk = False
            if decision.requires_approval:
                parked = self._check_or_park_risky("run_command", args, decision.reason)
                if parked is not None:
                    return parked
                allow_risk = True

            workspace_id = args.get("workspace_id")
            run_id = args.get("run_id")

            async def on_chunk(stream_name: str, text: str) -> None:
                await self._send_json(
                    {
                        "type": "terminal_chunk",
                        "workspace_id": workspace_id,
                        "run_id": run_id,
                        "stream": stream_name,
                        "text": text,
                    }
                )

            return await run_command(
                self.sandbox,
                root_path,
                command=command,
                timeout_seconds=int(args.get("timeout_seconds") or 60),
                on_chunk=on_chunk if (workspace_id or run_id) else None,
                allow_high_risk=allow_risk,
            )
        if tool_name == "run_tests":
            root = self.sandbox.verify_workspace_root(root_path)
            raw_cmd = args.get("command")
            effective_cmd = str(raw_cmd).strip() if raw_cmd and str(raw_cmd).strip() else detect_test_command(root)
            decision = evaluate_shell_command(effective_cmd)
            if not decision.allowed or decision.tier == "blocked":
                raise PermissionError(decision.reason)
            allow_risk = False
            if decision.requires_approval:
                parked = self._check_or_park_risky("run_tests", args, decision.reason)
                if parked is not None:
                    return parked
                allow_risk = True
            return await run_tests(
                self.sandbox,
                root_path,
                command=raw_cmd,
                timeout_seconds=int(args.get("timeout_seconds") or 180),
                allow_high_risk=allow_risk,
            )
        if tool_name == "git_status":
            return await git_status(self.sandbox, root_path)
        if tool_name == "git_diff":
            return await git_diff(
                self.sandbox,
                root_path,
                staged=bool(args.get("staged", False)),
                path=args.get("path"),
            )
        if tool_name == "git_commit":
            return await git_commit(
                self.sandbox,
                root_path,
                message=str(args["message"]),
                paths=args.get("paths"),
            )
        if tool_name == "git_rollback":
            paths = args.get("paths")
            target_ref = str(args.get("target_ref") or "HEAD")
            validate_git_rollback_args(
                self.sandbox,
                root_path,
                paths=paths,
                target_ref=target_ref,
            )
            parked = self._check_or_park_risky(
                "git_rollback",
                args,
                f"Git rollback to '{target_ref}' on paths {paths} requires local confirmation.",
            )
            if parked is not None:
                return parked
            return await git_rollback(
                self.sandbox,
                root_path,
                paths=paths,
                target_ref=target_ref,
            )
        if tool_name == "git_worktree_create":
            return await git_worktree_create(
                self.sandbox,
                root_path,
                task_id=str(args.get("task_id") or "task"),
            )
        if tool_name == "git_worktree_diff":
            return await git_worktree_diff(
                self.sandbox,
                root_path,
                worktree_path=str(args["worktree_path"]),
            )
        if tool_name == "git_worktree_cleanup":
            return await git_worktree_cleanup(
                self.sandbox,
                root_path,
                worktree_path=str(args["worktree_path"]),
                branch_name=args.get("branch_name"),
            )
        if tool_name == "watch_files":
            loop = asyncio.get_running_loop()
            return self.watcher.start_watching(
                self.sandbox,
                root_path,
                workspace_id=str(args.get("workspace_id") or ""),
                loop=loop,
                callback=self._send_json,
            )
        if tool_name == "browser_test":
            return await run_browser_verification(
                url=str(args["url"]),
                routes=args.get("routes"),
                actions=args.get("actions"),
                check_mobile=bool(args.get("check_mobile", True)),
                timeout_seconds=int(args.get("timeout_seconds") or 45),
            )
        raise ValueError(f"Unknown local agent tool: {tool_name}")

    async def run_forever(self) -> None:
        import json

        if not self.config.token:
            raise RuntimeError("Missing pairing token. Run `pair --token <TOKEN>` first.")

        backoff = 1
        while True:
            try:
                headers = {"Authorization": f"Bearer {self.config.token}"}
                async with websockets.connect(
                    self.config.backend_ws_url,
                    additional_headers=headers,
                    ping_interval=20,
                    ping_timeout=20,
                ) as ws:
                    self._ws = ws
                    self._connected = True
                    backoff = 1
                    await ws.send(
                        json.dumps(
                            {
                                "type": "hello",
                                "hostname": socket.gethostname(),
                                "os_info": f"{platform.system()} {platform.release()}",
                                "authorized_folders": self.config.authorized_folders,
                            }
                        )
                    )
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("type") == "rpc_request":
                            asyncio.create_task(self._handle_rpc(msg))
            except asyncio.CancelledError:
                self.on_disconnect()
                raise
            except Exception as exc:
                self.on_disconnect()
                print(f"[local-agent] Connection dropped ({exc}); reconnecting in {backoff}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
            finally:
                self.on_disconnect()
                self.watcher.stop_all()

    async def _handle_rpc(self, msg: dict[str, Any]) -> None:
        req_id = msg.get("request_id")
        tool = str(msg.get("tool") or "")
        args = msg.get("arguments") or {}
        try:
            result = await self.dispatch_tool(tool, args)
            await self._send_json(
                {"type": "rpc_response", "request_id": req_id, "ok": True, "result": result}
            )
        except Exception as exc:
            await self._send_json(
                {"type": "rpc_response", "request_id": req_id, "ok": False, "error": str(exc)}
            )
