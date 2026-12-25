from __future__ import annotations

from pathlib import Path
from hermes.intelligence import (
    CodebaseIndex,
    HybridRetriever,
    find_circular_dependencies,
    onboard_project,
)


def test_project_onboarding_and_incremental_fingerprint(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(
        '{"name": "shop-mern", "dependencies": {"express": "^4.19.0", "mongoose": "^8.0.0", "react": "^19.0.0"}, "devDependencies": {"vitest": "^3.0.0"}, "scripts": {"test": "vitest run", "build": "vite build"}}',
        encoding="utf-8",
    )
    (tmp_path / "server").mkdir()
    (tmp_path / "server" / "routes.js").write_text(
        'app.get("/api/products", listProducts);\napp.post("/api/wishlist", addToWishlist);\nconst Product = mongoose.model("Product", productSchema);\n',
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("SECRET_KEY=super_secret_do_not_read", encoding="utf-8")

    report = onboard_project(tmp_path)
    assert report["incremental_hit"] is False
    assert "Express.js" in report["frameworks"]
    assert "Mongoose" in report["frameworks"]
    assert "Vitest" in report["test_frameworks"]
    assert any(ep["path"] == "/api/wishlist" and ep["method"] == "POST" for ep in report["api_endpoints"])
    assert any(m["name"] == "Product" for m in report["database_schemas"])
    assert ".env" not in report["file_hashes"]

    # Unchanged project re-uses cached fingerprint cleanly
    cached = onboard_project(tmp_path, previous_snapshot={"fingerprint": report["fingerprint"], "overview": report})
    assert cached["incremental_hit"] is True


def test_ast_indexer_circular_deps_and_hybrid_retrieval(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(
        'import b\n\ndef authenticate_user(token: str) -> bool:\n    """Validate user token."""\n    return bool(token)\n',
        encoding="utf-8",
    )
    (tmp_path / "b.py").write_text(
        'import a\n\ndef compute_invoice_total(items: list[float]) -> float:\n    return sum(items)\n',
        encoding="utf-8",
    )
    (tmp_path / "c.ts").write_text(
        'import { helper } from "./d";\nexport function renderDashboardHeader() { return helper(); }\n',
        encoding="utf-8",
    )
    (tmp_path / "d.ts").write_text(
        'export function helper() { return "Fox IDE"; }\n',
        encoding="utf-8",
    )

    idx = CodebaseIndex(tmp_path)
    stats = idx.update_incremental()
    assert stats["updated"] == 4
    assert ["a.py", "b.py"] in idx.circular_dependencies
    assert "d.ts" in idx.edges["c.ts"]

    cycles = find_circular_dependencies({"x": ["y"], "y": ["z"], "z": ["x"]})
    assert cycles == [["x", "y", "z"]]

    retriever = HybridRetriever(idx)
    res = retriever.search("authenticate_user validate token", token_budget=2000)
    assert res["hits"]
    assert res["hits"][0]["file_path"] == "a.py"
    assert res["tokens_used"] <= 2000
