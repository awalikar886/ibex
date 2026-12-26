from __future__ import annotations

import numpy as np
from typing import Any
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeChunkRecord
from hermes.intelligence.indexer import IndexedChunk


class VectorStoreService:
    """Workspace-isolated vector database service supporting pgvector (Postgres) and numpy fallback (SQLite)."""

    async def upsert_chunks(
        self,
        db: AsyncSession,
        *,
        workspace_id: str,
        user_id: str,
        chunks: list[IndexedChunk],
        embedding_model: str,
        embedding_version: str = "1",
        removed_files: list[str] | None = None,
    ) -> dict[str, int]:
        deleted = 0
        if removed_files:
            res = await db.execute(
                delete(CodeChunkRecord).where(
                    CodeChunkRecord.workspace_id == workspace_id,
                    CodeChunkRecord.file_path.in_(removed_files),
                )
            )
            deleted += int(res.rowcount or 0)

        if not chunks:
            await db.commit()
            return {"upserted": 0, "deleted": deleted}

        # Clear stale chunks from files being updated for this (workspace_id, embedding_model)
        updated_files = sorted({c.file_path for c in chunks})
        if updated_files:
            res = await db.execute(
                delete(CodeChunkRecord).where(
                    CodeChunkRecord.workspace_id == workspace_id,
                    CodeChunkRecord.embedding_model == embedding_model,
                    CodeChunkRecord.file_path.in_(updated_files),
                )
            )
            deleted += int(res.rowcount or 0)

        seen_keys: set[str] = set()
        upserted = 0
        for ch in chunks:
            if ch.chunk_id in seen_keys:
                continue
            seen_keys.add(ch.chunk_id)
            vec = ch.dense_vector if ch.dense_vector is not None else ch.vector
            db.add(
                CodeChunkRecord(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    repo_id=ch.repo_id or "default",
                    chunk_id=ch.chunk_id,
                    file_path=ch.file_path,
                    language=ch.language,
                    symbol_name=ch.symbol_name,
                    symbol_type=ch.symbol_type,
                    parent_symbol=ch.parent_symbol,
                    start_line=ch.start_line,
                    end_line=ch.end_line,
                    content_hash=ch.content_hash,
                    index_version=ch.index_version,
                    embedding_model=embedding_model,
                    embedding_version=embedding_version,
                    embedding_dim=len(vec),
                    imports_json=list(ch.imports),
                    calls_json=list(ch.calls),
                    snippet=ch.text,
                    embedding=vec,
                )
            )
            upserted += 1

        await db.commit()
        return {"upserted": upserted, "deleted": deleted}

    async def delete_stale_model_vectors(
        self,
        db: AsyncSession,
        *,
        workspace_id: str,
        keep_model: str,
    ) -> int:
        res = await db.execute(
            delete(CodeChunkRecord).where(
                CodeChunkRecord.workspace_id == workspace_id,
                CodeChunkRecord.embedding_model != keep_model,
            )
        )
        await db.commit()
        return int(res.rowcount or 0)

    async def similarity_search(
        self,
        db: AsyncSession,
        *,
        workspace_id: str,
        query_vector: list[float],
        embedding_model: str,
        top_k: int = 20,
        language: str | None = None,
        symbol_type: str | None = None,
        file_prefix: str | None = None,
    ) -> list[dict[str, Any]]:
        bind = db.get_bind()
        dialect_name = bind.dialect.name if bind is not None else "sqlite"

        # Strict workspace isolation + pgvector native distance query when on PostgreSQL
        if dialect_name == "postgresql" and query_vector:
            dim = len(query_vector)
            vec_literal = "[" + ",".join(f"{float(x):.6f}" for x in query_vector) + "]"
            filters = [
                "workspace_id = :ws_id",
                "embedding_model = :model_id",
                "embedding_dim = :dim",
                "embedding IS NOT NULL",
            ]
            params: dict[str, Any] = {
                "ws_id": workspace_id,
                "model_id": embedding_model,
                "dim": dim,
                "qvec": vec_literal,
                "lim": top_k,
            }
            if language:
                filters.append("language = :lang")
                params["lang"] = language
            if symbol_type:
                filters.append("symbol_type = :stype")
                params["stype"] = symbol_type
            if file_prefix:
                filters.append("file_path LIKE :fprefix")
                params["fprefix"] = f"{file_prefix}%"

            dim = int(dim)
            try:
                await db.execute(text("SET LOCAL hnsw.ef_search = 64"))
            except Exception:
                pass
            sql = text(
                f"SELECT chunk_id, file_path, language, symbol_name, symbol_type, parent_symbol, "  # noqa: S608
                f"start_line, end_line, snippet, "
                f"1.0 - ((embedding::vector({dim})) <=> (:qvec::vector({dim}))) AS score "
                f"FROM ide_code_chunks WHERE {' AND '.join(filters)} "
                f"ORDER BY (embedding::vector({dim})) <=> (:qvec::vector({dim})) ASC LIMIT :lim"
            )
            rows = (await db.execute(sql, params)).mappings().all()
            return [
                {
                    "chunk_id": r["chunk_id"],
                    "file_path": r["file_path"],
                    "language": r["language"],
                    "symbol_name": r["symbol_name"],
                    "symbol_type": r["symbol_type"],
                    "parent_symbol": r["parent_symbol"],
                    "start_line": int(r["start_line"]),
                    "end_line": int(r["end_line"]),
                    "snippet": r["snippet"],
                    "score": round(max(0.0, min(1.0, float(r["score"] or 0.0))), 4),
                    "backend": "pgvector",
                }
                for r in rows
            ]

        # SQLite / portable fallback with strict workspace isolation & numpy vectorized dot product
        stmt = select(CodeChunkRecord).where(
            CodeChunkRecord.workspace_id == workspace_id,
            CodeChunkRecord.embedding_model == embedding_model,
            CodeChunkRecord.embedding_dim == len(query_vector),
        )
        if language:
            stmt = stmt.where(CodeChunkRecord.language == language)
        if symbol_type:
            stmt = stmt.where(CodeChunkRecord.symbol_type == symbol_type)
        if file_prefix:
            stmt = stmt.where(CodeChunkRecord.file_path.startswith(file_prefix))

        rows = (await db.scalars(stmt)).all()
        valid_rows = [r for r in rows if r.embedding and len(r.embedding) == len(query_vector)]
        if not valid_rows:
            return []

        q = np.asarray(query_vector, dtype=np.float32)
        mat = np.asarray([r.embedding for r in valid_rows], dtype=np.float32)
        sims = (mat @ q).tolist()
        ranked = sorted(zip(valid_rows, sims, strict=False), key=lambda item: item[1], reverse=True)[:top_k]
        return [
            {
                "chunk_id": r.chunk_id,
                "file_path": r.file_path,
                "language": r.language,
                "symbol_name": r.symbol_name,
                "symbol_type": r.symbol_type,
                "parent_symbol": r.parent_symbol,
                "start_line": r.start_line,
                "end_line": r.end_line,
                "snippet": r.snippet,
                "score": round(max(0.0, min(1.0, float(s))), 4),
                "backend": "sqlite-numpy",
            }
            for r, s in ranked
        ]


vector_store = VectorStoreService()
