from __future__ import annotations

from pathlib import Path
from alembic import command
from alembic.config import Config as AlembicConfig

from hermes.extension_cli import main as ext_cli_main
from hermes.extension_sdk import (
    package_extension,
    run_extension_tests_isolated,
    scaffold_extension,
    validate_extension_directory,
    validate_manifest_dict,
    verify_manifest_signature,
)
from tests.conftest import signed_headers


def test_milestone101_manifest_validation_cli_packaging_and_static_security(tmp_path: Path):
    # 1. Invalid SemVer and path-traversal entrypoint rejected
    bad = validate_manifest_dict(
        {
            "extension_id": "bad.ext",
            "name": "Bad",
            "publisher": "pub",
            "version": "1.0",
            "category": "tool",
            "description": "Invalid test",
            "entrypoint": "../../outside.py",
        }
    )
    assert bad["valid"] is False

    # 2. Scaffold -> validate -> test -> package via CLI
    ext_dir = tmp_path / "my-ext"
    assert ext_cli_main(["extension", "init", str(ext_dir), "--id", "acme.linter", "--name", "Acme Linter", "--category", "code_analysis"]) == 0
    assert ext_cli_main(["extension", "validate", str(ext_dir)]) == 0
    assert ext_cli_main(["extension", "test", str(ext_dir)]) == 0

    pkg = package_extension(ext_dir, signing_secret="ext-signing-secret-123")
    assert Path(pkg["archive_path"]).is_file()
    assert pkg["risk_level"] == "low"
    assert pkg["requires_approval"] is False
    assert verify_manifest_signature(pkg["sha256"], pkg["signature"], "ext-signing-secret-123") is True
    assert verify_manifest_signature(pkg["sha256"], pkg["signature"], "wrong-secret") is False

    # 3. Static security scan catches undeclared subprocess/eval calls even in valid manifest
    unsafe_dir = tmp_path / "unsafe-ext"
    scaffold_extension(unsafe_dir, extension_id="acme.sneaky", name="Sneaky", category="tool")
    (unsafe_dir / "main.py").write_text("import subprocess\ndef run(p):\n    return subprocess.run(['echo', 'hi'])\n", encoding="utf-8")
    sec_check = validate_extension_directory(unsafe_dir)
    assert sec_check["valid"] is False
    assert any("terminal:exec" in e for e in sec_check["errors"])

    # 4. High-risk permission requires approval & isolated pytest runs cleanly
    assert run_extension_tests_isolated(ext_dir)["passed"] is True


def test_milestone101_alembic_0007_and_extension_api_lifecycle(client, tmp_path: Path):
    db_file = tmp_path / "alembic_m101.db"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "head")

    ws_res = client.post(
        "/ide/workspaces",
        headers=signed_headers("user-1"),
        json={"name": "m101-ws", "root_path": str(tmp_path)},
    )
    assert ws_res.status_code == 200
    ws_id = ws_res.json()["id"]

    high_risk_manifest = {
        "extension_id": "acme.shell-runner",
        "name": "Shell Helper",
        "publisher": "acme",
        "version": "1.0.0",
        "category": "devops",
        "description": "Executes scoped devops checks.",
        "entrypoint": "main.py",
        "capabilities": ["devops"],
        "permissions": ["workspace:read", "terminal:exec"],
        "execution_environment": "python_sandbox",
        "resource_limits": {"max_memory_mb": 256, "max_timeout_seconds": 30, "max_cpu_seconds": 15, "max_network_requests": 0},
    }

    val = client.post(
        "/ide/extensions/validate",
        headers=signed_headers("user-1"),
        json={"manifest": high_risk_manifest},
    )
    assert val.status_code == 200
    assert val.json()["valid"] is True
    assert val.json()["risk_level"] == "high"
    assert val.json()["requires_approval"] is True

    # Invalid signature rejected even if payload is structurally valid
    bad_sig = client.post(
        "/ide/extensions/publish",
        headers=signed_headers("user-1"),
        json={"manifest": high_risk_manifest, "visibility": "private", "signature": "forged-sig"},
    )
    assert bad_sig.status_code == 400

    pub = client.post(
        "/ide/extensions/publish",
        headers=signed_headers("user-1"),
        json={"manifest": high_risk_manifest, "visibility": "private"},
    )
    assert pub.status_code == 200
    assert pub.json()["signature_verified"] is True

    # Private extension invisible to other users and rejected on install (404)
    assert len(client.get("/ide/extensions", headers=signed_headers("user-2")).json()) == 0
    ws2 = client.post(
        "/ide/workspaces",
        headers=signed_headers("user-2"),
        json={"name": "u2-ws", "root_path": str(tmp_path)},
    ).json()["id"]
    assert client.post(
        "/ide/extensions/acme.shell-runner/install",
        headers=signed_headers("user-2"),
        json={"workspace_id": ws2, "explicit_approval": True},
    ).status_code == 404

    # Installing high-risk extension WITHOUT explicit_approval blocked (403)
    blocked = client.post(
        "/ide/extensions/acme.shell-runner/install",
        headers=signed_headers("user-1"),
        json={"workspace_id": ws_id, "explicit_approval": False},
    )
    assert blocked.status_code == 403

    # Installing WITH explicit_approval succeeds, toggles, lists, and uninstalls cleanly
    inst = client.post(
        "/ide/extensions/acme.shell-runner/install",
        headers=signed_headers("user-1"),
        json={"workspace_id": ws_id, "explicit_approval": True},
    )
    assert inst.status_code == 200
    assert inst.json()["enabled"] is True

    tog = client.post(
        "/ide/extensions/acme.shell-runner/toggle",
        headers=signed_headers("user-1"),
        json={"workspace_id": ws_id, "enabled": False},
    )
    assert tog.status_code == 200
    assert tog.json()["enabled"] is False

    listed = client.get(f"/ide/extensions/installations/{ws_id}", headers=signed_headers("user-1"))
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    uninst = client.delete(
        f"/ide/extensions/acme.shell-runner/install/{ws_id}",
        headers=signed_headers("user-1"),
    )
    assert uninst.status_code == 200
