from __future__ import annotations

TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files and directories inside the authorized project workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subpath": {"type": "string", "description": "Relative subdirectory path"},
                    "max_depth": {"type": "integer", "default": 4},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file in the project workspace with optional line range.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file in the project workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_patch",
            "description": "Apply exact search-and-replace patch edits to an existing workspace file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "target_text": {"type": "string"},
                    "replacement_text": {"type": "string"},
                },
                "required": ["path", "target_text", "replacement_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": "Search code in the workspace by regex or literal query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "glob": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Execute a development shell command in the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout_seconds": {"type": "integer", "default": 60},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": "Run the project's test suite or a specific test command.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_status",
            "description": "Check current Git branch and modified/untracked files.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "View Git diff of current workspace modifications.",
            "parameters": {
                "type": "object",
                "properties": {
                    "staged": {"type": "boolean", "default": False},
                    "path": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_commit",
            "description": "Stage and commit changes to Git (requires explicit user approval).",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {"type": "string"},
                    "paths": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_test",
            "description": "Verify a running local web app with headless Playwright (console errors, network failures, responsive layout).",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "routes": {"type": "array", "items": {"type": "string"}},
                    "actions": {"type": "array", "items": {"type": "object"}},
                    "check_mobile": {"type": "boolean", "default": True},
                },
                "required": ["url"],
            },
        },
    },
]

PLANNER_SYSTEM_PROMPT = """You are Hermes, the central AI software engineering brain inside an IDE.
Given a user request and repository inspection snapshot, produce a concise, actionable JSON DAG development plan.
Respond ONLY with valid JSON matching:
{
  "analysis": "Brief architectural summary of what exists and what needs work",
  "steps": [
    {
      "id": "step-1",
      "title": "Short imperative step title",
      "description": "Exact files/components/commands to inspect or modify",
      "agent_role": "research|coding|debugging|testing|architecture|security|code_review",
      "capability": "planning|reasoning|coding|debugging|code_review|documentation",
      "depends_on": [],
      "target_files": []
    }
  ]
}
Keep plans focused (2 to 6 steps). Preserve existing UI/design unless asked to change it."""

WORKER_SYSTEM_PROMPT = """You are Hermes executing a specific engineering step on a real local codebase via Windows Local Agent tools.
Rules:
1. Always read relevant files before editing them.
2. Prefer minimal, surgical `apply_patch` edits over rewriting entire files unless creating a new file.
3. Never invent file paths, APIs, or test results — verify using `list_files`, `search_code`, `read_file`, and `run_tests`.
4. If a tool returns `rejected: true`, respect the user's decision and adapt or report without retrying the rejected action.
5. If your model does not natively emit tool_calls, you may output a single JSON block:
```tool_call
{"name": "<tool_name>", "arguments": { ... }}
```
When the step is complete, provide a clear, factual summary of what you observed and changed."""

DEBUGGER_SYSTEM_PROMPT = """You are Hermes in debugging mode.
Analyze the failing test or command output, inspect the relevant files and diffs using tools, apply a targeted fix, and verify."""

REVIEWER_SYSTEM_PROMPT = """You are Hermes in code-review mode.
Review the workspace `git_diff` and test results for bugs, regressions, security issues, or unpreserved UI/design.
Return a concise, factual review summary."""
