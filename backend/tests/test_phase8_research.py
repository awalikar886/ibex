from __future__ import annotations

import base64
from pathlib import Path
import zlib
from alembic import command
from alembic.config import Config as AlembicConfig
import pytest

from hermes.agents.contracts import is_tool_authorized_for_role
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.retrieval import HybridRetriever
from hermes.research import (
    ResearchSource,
    analyze_research_paper,
    build_research_foundation_brief,
    classify_research_request,
    extract_pdf_text,
    validate_claim_against_sources,
)
from tests.conftest import signed_headers


def _make_minimal_compressed_pdf(text_line: str) -> bytes:
    """Constructs a minimal valid %PDF-1.4 payload with a zlib FlateDecode text stream."""
    content_stream = f"BT /F1 12 Tf 72 720 Td ({text_line}) Tj ET".encode("latin-1")
    comp = zlib.compress(content_stream)
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Length " + str(len(comp)).encode("ascii") + b" /Filter /FlateDecode >>\n"
        b"stream\n" + comp + b"\nendstream\nendobj\n%%EOF\n"
    )


def test_milestone81_classification_pdf_extraction_and_citation_grounding():
    assert is_tool_authorized_for_role("literature_reviewer", "write_file") is False
    cat, agents = classify_research_request("Investigate shortest path graph traversal algorithms")
    assert cat == "graph_traversal"
    assert "algorithm_researcher" in agents

    # Valid compressed PDF decoding
    pdf_bytes = _make_minimal_compressed_pdf("Abstract: Sublinear Graph Indexing Algorithm 1 O(log n) arXiv:2401.12345")
    extracted = extract_pdf_text(pdf_bytes)
    assert "Graph Indexing" in extracted
    assert "arXiv:2401.12345" in extracted

    # Invalid PDF header rejected
    with pytest.raises(ValueError):
        extract_pdf_text(b"MZ_NOT_A_PDF_EXECUTABLE")

    paper_txt = (
        "Abstract\nWe address slow vector retrieval in large repositories.\n\n"
        "Methodology\nWe combine HNSW dense vectors with AST symbol anchors.\n\n"
        "Results\nEvaluated on SWE-bench showing Recall@5=0.92 and arXiv:2401.12345 comparison.\n\n"
        "Limitations\nRequires PyTorch embeddings or pre-exported ONNX weights.\n"
    )
    parsed = analyze_research_paper(title="Hybrid AST-Vector Retrieval", raw_text=paper_txt, authors="Doe et al.", publication_date="2025")
    kinds = {c["claim_kind"] for c in parsed["claims"]}
    assert "extracted_fact" in kinds
    assert "inferred_hypothesis" in kinds
    assert "arXiv:2401.12345" in parsed["structured_summary"]["citations"]
    assert "SWE-bench" in parsed["structured_summary"]["datasets"]

    # Anti-fabrication verifier rejects ungrounded claims and accepts grounded claims
    src = ResearchSource(
        source_id=parsed["source"]["source_id"],
        source_type="research_paper",
        title="Hybrid AST-Vector Retrieval",
        source_ref="paper.pdf",
        citation="Doe et al. (2025)",
        passages=parsed["source"]["passages"],
    )
    ok_check = validate_claim_against_sources("HNSW dense vectors combined with AST symbol anchors improved Recall@5", [src])
    assert ok_check["verified_grounded"] is True
    bad_check = validate_claim_against_sources("Quantum blockchain compiler achieved zero energy loss", [src])
    assert bad_check["verified_grounded"] is False


def test_milestone81_alembic_0005_and_research_api_routes(client, tmp_path: Path):
    db_file = tmp_path / "alembic_m81.db"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "head")

    # Seed workspace doc
    (tmp_path / "indexing_notes.md").write_text(
        "# Indexing\nHybrid retrieval fuses dense cosine vectors with AST symbol lookup.\n",
        encoding="utf-8",
    )
    ws_res = client.post(
        "/ide/workspaces",
        headers=signed_headers("user-1"),
        json={"name": "m81-ws", "root_path": str(tmp_path)},
    )
    assert ws_res.status_code == 200
    ws_id = ws_res.json()["id"]

    # Ownership check
    assert client.get(f"/ide/workspaces/{ws_id}/research/tasks", headers=signed_headers("user-2")).status_code == 404

    # Create grounded research brief using workspace RAG
    t_res = client.post(
        f"/ide/workspaces/{ws_id}/research/tasks",
        headers=signed_headers("user-1"),
        json={"query": "Research best database and AST hybrid indexing strategies"},
    )
    assert t_res.status_code == 200
    task_id = t_res.json()["id"]
    assert t_res.json()["sources"]

    # Upload base64 PDF paper for analysis
    pdf_b64 = base64.b64encode(_make_minimal_compressed_pdf("Abstract: Fast Cache Algorithms arXiv:2501.00001")).decode("ascii")
    p_res = client.post(
        f"/ide/workspaces/{ws_id}/research/papers/analyze",
        headers=signed_headers("user-1"),
        json={"title": "Fast Cache Algorithms", "pdf_base64": pdf_b64, "research_task_id": task_id},
    )
    assert p_res.status_code == 200
    assert "arXiv:2501.00001" in p_res.json()["structured_summary"]["citations"]

    # Path traversal blocked on workspace_relative_path
    trav = client.post(
        f"/ide/workspaces/{ws_id}/research/papers/analyze",
        headers=signed_headers("user-1"),
        json={"title": "Escape", "workspace_relative_path": "../../etc/passwd"},
    )
    assert trav.status_code == 400

    # Grounding check via API
    ver = client.post(
        f"/ide/workspaces/{ws_id}/research/sources/verify-claim",
        headers=signed_headers("user-1"),
        json={"claim_text": "Fast Cache Algorithms cites arXiv:2501.00001"},
    )
    assert ver.status_code == 200
    assert ver.json()["verified_grounded"] is True

    detail = client.get(f"/ide/workspaces/{ws_id}/research/tasks/{task_id}", headers=signed_headers("user-1"))
    assert detail.status_code == 200
    assert len(detail.json()["sources"]) >= 2
