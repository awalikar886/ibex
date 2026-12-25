from __future__ import annotations

import asyncio
import platform
import socket
from typing import Any
from pathlib import Path
import websockets

from agent.config import AgentConfig, save_config
from agent.security import PathSandbox
from agent.tools.browser import browse_directories, pick_folder_native
from agent.tools.files import apply_patch, delete_file, list_files, read_file, write_file
from agent.tools.git_tools import git_commit, git_diff, git_rollback, git_status
from agent.tools.search import search_code
from agent.tools.shell import run_command, run_tests
from agent.tools.watcher import WorkspaceWatcherManager
from agent.tools.web_tester import run_browser_verification


class LocalAgentClient:
    def __init__(self, config: AgentConfig, config_path: Path | None = None) -> None:
        self.config = config
        self.config_path = config_path
        self.sandbox = PathSandbox(config.authorized_folders)
        self.watcher = WorkspaceWatcherManager()
        self._ws: Any = None

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if self._ws is not None:
            import json
            await self._ws.send(json.dumps(payload))

    async def dispatch_tool(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "browse_directories":
            return browse_directories(path=str(args.get("path") or ""))
        if tool_name == "pick_folder":
            return await asyncio.to_thread(pick_folder_native)
        if tool_name == "authorize_folder":
            folder = str(args.get("folder") or "").strip()
            if not folder:
                raise ValueError("Folder path is required")
            resolved_path = Path(folder).expanduser().resolve()
            if not resolved_path.exists() or not resolved_path.is_dir():
                raise FileNotFoundError(f"Folder does not exist: {resolved_path}")
            resolved = str(resolved_path)
            if resolved not in self.config.authorized_folders:
                self.config.authorized_folders.append(resolved)
                self.sandbox = PathSandbox(self.config.authorized_folders)
                save_config(self.config, self.config_path)
            return {"authorized_folders": self.config.authorized_folders, "added": resolved}

        root_path = str(args.get("root_path") or "")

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
            )
        if tool_name == "delete_file":
            return delete_file(
                self.sandbox,
                root_path,
                path=str(args["path"]),
            )
        if tool_name == "apply_patch":
            return apply_patch(
                self.sandbox,
                root_path,
                path=str(args["path"]),
                target_text=args.get("target_text"),
                replacement_text=args.get("replacement_text"),
                edits=args.get("edits"),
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
                command=str(args["command"]),
                timeout_seconds=int(args.get("timeout_seconds") or 60),
                on_chunk=on_chunk if (workspace_id or run_id) else None,
            )
        if tool_name == "run_tests":
            return await run_tests(
                self.sandbox,
                root_path,
                command=args.get("command"),
                timeout_seconds=int(args.get("timeout_seconds") or 180),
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
            return await git_rollback(
                self.sandbox,
                root_path,
                paths=args.get("paths"),
                target_ref=str(args.get("target_ref") or "HEAD"),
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
                raise
            except Exception as exc:
                print(f"[local-agent] Connection dropped ({exc}); reconnecting in {backoff}s...")
                self._ws = None
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
            finally:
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
