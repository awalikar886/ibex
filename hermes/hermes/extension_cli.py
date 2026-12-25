from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from hermes.extension_sdk import (
    package_extension,
    run_extension_tests_isolated,
    scaffold_extension,
    validate_extension_directory,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ibex", description="Ibex Developer Ecosystem CLI")
    top = parser.add_subparsers(dest="scope", required=True)

    ext_parser = top.add_parser("extension", help="Extension lifecycle commands")
    sub = ext_parser.add_subparsers(dest="action", required=True)

    init_p = sub.add_parser("init", help="Scaffold a new Ibex extension")
    init_p.add_argument("directory", type=Path)
    init_p.add_argument("--id", dest="extension_id", required=True)
    init_p.add_argument("--name", required=True)
    init_p.add_argument("--publisher", default="community-dev")
    init_p.add_argument("--category", default="tool")

    val_p = sub.add_parser("validate", help="Validate ibex.extension.json and source safety")
    val_p.add_argument("directory", type=Path, default=Path("."), nargs="?")

    test_p = sub.add_parser("test", help="Run extension tests in isolated temp sandbox")
    test_p.add_argument("directory", type=Path, default=Path("."), nargs="?")

    pkg_p = sub.add_parser("package", help="Validate and build deterministic .ibexext.zip package")
    pkg_p.add_argument("directory", type=Path, default=Path("."), nargs="?")
    pkg_p.add_argument("--out", type=Path, default=None)

    insp_p = sub.add_parser("inspect", help="Inspect extension risk classification and approvals")
    insp_p.add_argument("directory", type=Path, default=Path("."), nargs="?")

    args = parser.parse_args(argv)
    if args.scope != "extension":
        return 1

    if args.action == "init":
        out = scaffold_extension(
            args.directory,
            extension_id=args.extension_id,
            name=args.name,
            publisher=args.publisher,
            category=args.category,
        )
        print(json.dumps({"scaffolded": str(out)}, indent=2))
        return 0

    if args.action in ("validate", "inspect"):
        res = validate_extension_directory(args.directory)
        print(json.dumps(res, indent=2))
        return 0 if res.get("valid") else 1

    if args.action == "test":
        res = run_extension_tests_isolated(args.directory)
        print(json.dumps(res, indent=2))
        return 0 if res.get("passed") else 1

    if args.action == "package":
        res = package_extension(args.directory, out_dir=args.out)
        print(json.dumps(res, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
