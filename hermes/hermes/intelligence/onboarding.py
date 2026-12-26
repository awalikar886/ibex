from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

IGNORED_DIRS: set[str] = {
    ".git",
    ".ibex-worktrees",
    "node_modules",
    ".next",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
    "coverage",
    ".turbo",
    ".pgdata",
    "generated",
}

SENSITIVE_BASENAMES: tuple[str, ...] = (".env", "id_rsa", "id_ed25519")
SENSITIVE_EXTS: set[str] = {".pem", ".key", ".p12", ".pfx", ".db", ".sqlite", ".sqlite3"}
BINARY_EXTS: set[str] = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".webm",
    ".zip",
    ".tar",
    ".gz",
    ".exe",
    ".dll",
    ".pyd",
    ".node",
    ".pdf",
    ".docx",
}

EXT_TO_LANG: dict[str, str] = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".prisma": "Prisma",
    ".sql": "SQL",
    ".css": "CSS",
    ".scss": "SCSS",
    ".html": "HTML",
    ".json": "JSON",
    ".md": "Markdown",
    ".yml": "YAML",
    ".yaml": "YAML",
    ".toml": "TOML",
}


@dataclass(frozen=True)
class ScannedFile:
    path: str
    size: int
    mtime_ns: int
    sha256: str
    ext: str
    line_count: int


def is_sensitive_file(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    if name in (".env.example", ".env.sample", ".env.template"):
        return False
    if any(name == s or name.startswith(f"{s}.") for s in SENSITIVE_BASENAMES):
        return True
    ext = Path(rel_path).suffix.lower()
    return ext in SENSITIVE_EXTS


def scan_workspace_files(
    root_path: str | Path,
    extra_ignore: set[str] | None = None,
    max_files: int = 5000,
    known_stats: dict[str, tuple[int, int, str, int]] | None = None,
) -> list[ScannedFile]:
    root = Path(root_path).resolve()
    if not root.exists() or not root.is_dir():
        return []
    ignores = IGNORED_DIRS | (extra_ignore or set())
    results: list[ScannedFile] = []

    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in ignores and not d.startswith(".cache"))
        for fname in sorted(filenames):
            fpath = current / fname
            rel = fpath.relative_to(root).as_posix()
            ext = fpath.suffix.lower()
            if ext in BINARY_EXTS or is_sensitive_file(rel):
                continue
            try:
                st = fpath.stat()
            except OSError:
                continue

            # Fast path: skip reading/hashing file bytes if size and mtime_ns match cached stats
            if known_stats and rel in known_stats:
                k_size, k_mtime, k_sha, k_lines = known_stats[rel]
                if k_size == st.st_size and k_mtime == st.st_mtime_ns and k_sha:
                    results.append(
                        ScannedFile(
                            path=rel,
                            size=st.st_size,
                            mtime_ns=st.st_mtime_ns,
                            sha256=k_sha,
                            ext=ext,
                            line_count=k_lines,
                        )
                    )
                    if len(results) >= max_files:
                        return results
                    continue

            sha = ""
            lines = 0
            if st.st_size <= 512_000:
                try:
                    raw = fpath.read_bytes()
                    if b"\x00" in raw[:2048]:
                        continue
                    sha = hashlib.sha256(raw).hexdigest()
                    lines = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)
                except OSError:
                    continue
            results.append(
                ScannedFile(
                    path=rel,
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    sha256=sha,
                    ext=ext,
                    line_count=lines,
                )
            )
            if len(results) >= max_files:
                return results
    return results


def compute_project_fingerprint(files: list[ScannedFile]) -> str:
    h = hashlib.sha256()
    for f in sorted(files, key=lambda x: x.path):
        marker = f.sha256 or f"{f.size}:{f.mtime_ns}"
        h.update(f"{f.path}|{marker}\n".encode("utf-8"))
    return h.hexdigest()


def _safe_read_text(path: Path, max_bytes: int = 200_000) -> str:
    try:
        raw = path.read_bytes()[:max_bytes]
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _parse_package_json(text: str, rel_path: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    deps = list((data.get("dependencies") or {}).keys())
    dev_deps = list((data.get("devDependencies") or {}).keys())
    scripts = data.get("scripts") or {}
    return {
        "source": rel_path,
        "name": data.get("name"),
        "dependencies": deps,
        "dev_dependencies": dev_deps,
        "scripts": scripts,
    }


def _parse_python_deps(text: str, rel_path: str) -> dict[str, Any]:
    deps: list[str] = []
    if rel_path.endswith("pyproject.toml"):
        in_deps = False
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("dependencies") and "[" in stripped:
                in_deps = True
                continue
            if in_deps:
                if stripped.startswith("]"):
                    in_deps = False
                    continue
                m = re.match(r'^["\']([A-Za-z0-9_.\-]+)', stripped)
                if m:
                    deps.append(m.group(1))
    else:
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = re.match(r"^([A-Za-z0-9_.\-]+)", stripped)
            if m:
                deps.append(m.group(1))
    return {"source": rel_path, "dependencies": deps}


def _detect_endpoints(rel_path: str, text: str) -> list[dict[str, str]]:
    endpoints: list[dict[str, str]] = []
    # Next.js App Router API routes
    if re.search(r"(^|/)app/api/.+/route\.(ts|tsx|js|jsx)$", rel_path):
        route = "/" + re.sub(r"^.*?/app/", "app/", rel_path)
        route = re.sub(r"^app/", "/", re.sub(r"/route\.(ts|tsx|js|jsx)$", "", route))
        methods = re.findall(r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE)\b", text)
        for method in methods or ["HANDLER"]:
            endpoints.append({"method": method, "path": route, "file": rel_path, "framework": "nextjs"})

    # FastAPI router/app decorators
    for m in re.finditer(
        r'@(?:router|app)\.(get|post|put|patch|delete)\(\s*["\']([^"\']*)["\']',
        text,
    ):
        endpoints.append(
            {
                "method": m.group(1).upper(),
                "path": m.group(2) or "/",
                "file": rel_path,
                "framework": "fastapi",
            }
        )

    # Express routes
    for m in re.finditer(
        r'\b(?:app|router)\.(get|post|put|patch|delete)\(\s*["\']([^"\']+)["\']',
        text,
    ):
        endpoints.append(
            {
                "method": m.group(1).upper(),
                "path": m.group(2),
                "file": rel_path,
                "framework": "express",
            }
        )
    return endpoints


def _detect_db_models(rel_path: str, text: str) -> list[dict[str, Any]]:
    models: list[dict[str, Any]] = []
    if rel_path.endswith(".prisma"):
        for m in re.finditer(r"model\s+([A-Za-z0-9_]+)\s*\{([^}]*)\}", text, re.S):
            fields: list[str] = []
            relations: list[str] = []
            for line in m.group(2).splitlines():
                parts = line.strip().split()
                if parts and not parts[0].startswith("//") and not parts[0].startswith("@@"):
                    fields.append(f"{parts[0]}: {parts[1] if len(parts) > 1 else ''}".strip(": "))
                    if len(parts) > 1 and parts[1].rstrip("[]?")[:1].isupper() and parts[1].rstrip("[]?") not in (
                        "String",
                        "Int",
                        "Float",
                        "Boolean",
                        "DateTime",
                        "Json",
                        "Bytes",
                        "BigInt",
                        "Decimal",
                    ):
                        relations.append(parts[1].rstrip("[]?"))
            models.append(
                {
                    "name": m.group(1),
                    "orm": "prisma",
                    "file": rel_path,
                    "fields": fields[:25],
                    "relations": sorted(set(relations)),
                }
            )
    elif rel_path.endswith(".py"):
        for m in re.finditer(r"class\s+([A-Za-z0-9_]+)\s*\([^)]*Base[^)]*\):", text):
            models.append(
                {
                    "name": m.group(1),
                    "orm": "sqlalchemy",
                    "file": rel_path,
                    "fields": [],
                    "relations": [],
                }
            )
    elif rel_path.endswith((".js", ".ts", ".mjs")):
        for m in re.finditer(r'mongoose\.model\(\s*["\']([A-Za-z0-9_]+)["\']', text):
            models.append(
                {
                    "name": m.group(1),
                    "orm": "mongoose",
                    "file": rel_path,
                    "fields": [],
                    "relations": [],
                }
            )
    return models


def onboard_project(
    root_path: str | Path,
    previous_snapshot: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    root = Path(root_path).resolve()
    files = scan_workspace_files(root)
    fingerprint = compute_project_fingerprint(files)

    if (
        not force
        and previous_snapshot
        and previous_snapshot.get("fingerprint") == fingerprint
        and previous_snapshot.get("overview")
    ):
        cached = dict(previous_snapshot["overview"])
        cached["incremental_hit"] = True
        cached["fingerprint"] = fingerprint
        return cached

    languages: dict[str, dict[str, int]] = {}
    package_managers: set[str] = set()
    dependencies: list[dict[str, Any]] = []
    entry_points: list[str] = []
    api_endpoints: list[dict[str, str]] = []
    database_schemas: list[dict[str, Any]] = []
    frameworks: set[str] = set()
    auth_mechanisms: set[str] = set()
    test_frameworks: set[str] = set()
    build_commands: list[dict[str, str]] = []
    all_pkg_names: set[str] = set()

    entry_names = {
        "main.py",
        "app.py",
        "server.py",
        "index.ts",
        "index.js",
        "server.js",
        "server.ts",
        "page.tsx",
        "layout.tsx",
        "main.tsx",
        "App.tsx",
    }

    for f in files:
        lang = EXT_TO_LANG.get(f.ext)
        if lang:
            bucket = languages.setdefault(lang, {"files": 0, "lines": 0})
            bucket["files"] += 1
            bucket["lines"] += f.line_count

        fname = Path(f.path).name
        if fname == "pnpm-lock.yaml":
            package_managers.add("pnpm")
        elif fname == "package-lock.json":
            package_managers.add("npm")
        elif fname == "yarn.lock":
            package_managers.add("yarn")
        elif fname == "pyproject.toml":
            package_managers.add("python/pyproject")
        elif fname == "requirements.txt":
            package_managers.add("pip")

        if fname in entry_names and f.path.count("/") <= 4:
            entry_points.append(f.path)

        if fname == "package.json":
            parsed = _parse_package_json(_safe_read_text(root / f.path), f.path)
            if parsed:
                dependencies.append(parsed)
                all_pkg_names.update(parsed["dependencies"])
                all_pkg_names.update(parsed["dev_dependencies"])
                for script_name in ("dev", "build", "test", "lint", "typecheck", "start"):
                    if script_name in parsed["scripts"]:
                        build_commands.append(
                            {
                                "source": f.path,
                                "name": script_name,
                                "command": str(parsed["scripts"][script_name]),
                            }
                        )
        elif fname in ("pyproject.toml", "requirements.txt"):
            parsed_py = _parse_python_deps(_safe_read_text(root / f.path), f.path)
            if parsed_py["dependencies"]:
                dependencies.append(parsed_py)
                all_pkg_names.update(d.lower() for d in parsed_py["dependencies"])
            if fname == "pyproject.toml" and "pytest" in _safe_read_text(root / f.path).lower():
                test_frameworks.add("pytest")
                build_commands.append({"source": f.path, "name": "test", "command": "pytest -q"})

        if f.ext in (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".prisma") and f.size <= 180_000:
            text = _safe_read_text(root / f.path, max_bytes=180_000)
            api_endpoints.extend(_detect_endpoints(f.path, text))
            database_schemas.extend(_detect_db_models(f.path, text))
            lower = text.lower()
            if "better-auth" in lower or "betterauth" in lower:
                auth_mechanisms.add("Better Auth")
            if "jsonwebtoken" in lower or "pyjwt" in lower or "jose" in lower:
                auth_mechanisms.add("JWT")
            if "hmac" in lower and "sha256" in lower:
                auth_mechanisms.add("HMAC-SHA256")
            if "passport" in lower:
                auth_mechanisms.add("Passport")

    pkg_lower = {p.lower() for p in all_pkg_names}
    framework_map = {
        "next": "Next.js",
        "react": "React",
        "tailwindcss": "Tailwind CSS",
        "@tailwindcss/postcss": "Tailwind CSS v4",
        "express": "Express.js",
        "fastapi": "FastAPI",
        "sqlalchemy": "SQLAlchemy",
        "prisma": "Prisma",
        "@prisma/client": "Prisma",
        "mongoose": "Mongoose",
        "redis": "Redis",
        "better-auth": "Better Auth",
        "vite": "Vite",
        "django": "Django",
        "flask": "Flask",
        "@nestjs/core": "NestJS",
    }
    for key, label in framework_map.items():
        if key in pkg_lower:
            frameworks.add(label)

    for tf_key, tf_label in (
        ("vitest", "Vitest"),
        ("jest", "Jest"),
        ("@playwright/test", "Playwright"),
        ("playwright", "Playwright"),
        ("pytest", "pytest"),
    ):
        if tf_key in pkg_lower:
            test_frameworks.add(tf_label)

    top_dirs = sorted({f.path.split("/")[0] for f in files if "/" in f.path})
    total_lines = sum(f.line_count for f in files)

    return {
        "root_path": str(root),
        "fingerprint": fingerprint,
        "incremental_hit": False,
        "file_count": len(files),
        "total_lines": total_lines,
        "top_directories": top_dirs,
        "languages": languages,
        "package_managers": sorted(package_managers),
        "frameworks": sorted(frameworks),
        "dependencies": dependencies,
        "entry_points": entry_points[:40],
        "api_endpoints": api_endpoints[:120],
        "database_schemas": database_schemas[:80],
        "auth_mechanisms": sorted(auth_mechanisms),
        "test_frameworks": sorted(test_frameworks),
        "build_commands": build_commands[:30],
        "file_hashes": {f.path: f.sha256 for f in files if f.sha256},
    }
