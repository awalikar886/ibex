# Ibex Phase 2 — Code Intelligence, Semantic Search, Hybrid RAG & GraphRAG Architecture

## 1. Initial Architecture Audit (Pre-Phase 2)

Inspected directly in `hermes/hermes/intelligence/` and `backend/app/models/ide.py`:

- **Scanner (`onboarding.py`)**: Recursive workspace scanner respecting `IGNORED_DIRS`, `SENSITIVE_BASENAMES`, `SENSITIVE_EXTS`, and `BINARY_EXTS`, using `(size, mtime_ns)` caches for incremental scans and extracting coarse regex API endpoints / database schemas / frameworks.
- **Indexer (`indexer.py`)**:
  - Python AST parsing extracting `FunctionDef`, `AsyncFunctionDef`, `ClassDef`, `Import`, `ImportFrom`.
  - Regex-based symbol/import extraction for `.ts/.tsx/.js/.jsx/.mjs/.prisma`.
  - Fixed-cap (`80`-line) symbol chunks plus overlapping `60`-line sliding windows.
  - **`semantic_vector()`**: 128-dim L2-normalized **blake2b hashed identifier + 3-gram vector** — purely lexical/morphological hashing with zero neural or transformer understanding.
  - **Dependency graph**: File-level `edges` + `reverse_edges` + Tarjan SCC `circular_dependencies`. No AST call graph, inheritance graph, API-to-handler edges, DB model edges, or test-to-target edges.
- **Retrieval (`retrieval.py`)**: `HybridRetriever` computing linear weights over normalized keyword overlap, symbol name overlap, 128-dim hashed cosine, 1-hop dependency neighbors, and file mtime recency, plus a `128`-entry `_query_cache`. No cross-encoder reranking, no Reciprocal Rank Fusion (RRF), no query classification, and no GraphRAG multi-hop impact expansion.
- **Storage (`backend/app/models/ide.py`)**: Only `ProjectSnapshot` (coarse workspace JSON) and `MemoryEntry` (text rows). No vector store (`pgvector`), no symbol/chunk persistence, no persisted knowledge graph entities/edges, and no durable background indexing status table.

---

## 2. Embedding & Reranker Model Evaluation

Evaluated locally on Windows 11 (Python 3.12, CPU + NVIDIA RTX 2050, Application Control policy verification):

> Note: `fastembed` failed to import on this host due to Windows Application Control blocking its unsigned native `py_rust_stemmers` dependency. Direct `onnxruntime` (`1.32.0`) + `tokenizers` (`0.23.3`) + `huggingface-hub` (`2.8.0`) passed Windows DLL policy and runs zero-cost local ONNX inference.

| Candidate | Kind | Context | Dim | Size / Runtime | Languages / Domain | Verdict |
|---|---|---:|---:|---|---|---|
| `jinaai/jina-embeddings-v2-base-code` (INT8 ONNX) | Bi-Encoder (ALiBi BERT) | 8192 | 768 | ~162 MB (`onnx/model_quantized.onnx`) | 30 programming languages + NL-to-code Q&A | **Primary Code Embedding Model** |
| `Xenova/bge-small-en-v1.5` (Quantized ONNX) | Bi-Encoder | 512 | 384 | ~34 MB (`onnx/model_quantized.onnx`) | Lightweight fast NL & mixed text | **Fast / Compact Embedding Option** |
| `microsoft/codebert-base` | Encoder | 512 | 768 | PyTorch / 499 MB, not zero-shot sentence pooled | 6 languages; poor NL query alignment out-of-box | Not selected |
| `microsoft/graphcodebert-base` | Data-flow Encoder | 512 | 768 | PyTorch / DFG preprocessing | Code-to-code search; heavy runtime | Not selected |
| `microsoft/unixcoder-base` | Cross-modal AST Encoder | 1024 | 768 | PyTorch runtime | Good zero-shot code search; heavier PyTorch dep | Not selected |
| `Xenova/ms-marco-MiniLM-L-6-v2` (Quantized ONNX) | Cross-Encoder | 512 | logit | ~23 MB (`onnx/model_quantized.onnx`) | Query-document relevance scoring | **Primary Cross-Encoder Reranker** |
| Free Remote / Local Ollama (`nomic-embed-text`, Gemini `gemini-embedding-001`) | API Bi-Encoder | varies | 768–3072 | Remote / Local HTTP | Optional adapter when user configures free API/Ollama | **Optional Adapter** |
| Hashed Identifier 3-gram (`128d`) | Lexical Hash | ∞ | 128 | 0 MB / sub-ms pure Python | Exact/morphological fallback only | **Lexical Fallback Only** |

---

## 3. Upgraded Phase 2 Architecture

1. **Module 1 (`hermes/intelligence/indexer.py`)**: Semantic-boundary AST chunking preserving `workspace_id`, `repo_id`, `language`, `symbol_name`, `symbol_type`, `parent_symbol`, `imports`, `calls`, `inherits`, `content_hash`, `index_version`, `embedding_model`, `embedding_version`, plus deleted/renamed file detection (content-hash matching) across Python, TypeScript/JS/TSX, Prisma, SQL, and Markdown, with extensible language parser registry.
2. **Module 2 (`hermes/intelligence/embeddings.py`)**: Unified `EmbeddingBackend` (`jina-embeddings-v2-base-code` ONNX primary, `bge-small-en-v1.5` ONNX compact, optional free Ollama/Gemini embedding adapters, lexical-hash fallback flagged explicitly as non-neural when offline) with batched encoding, metadata filtering, and search explanations.
3. **Module 3 (`backend/app/models/ide.py`, `backend/app/services/vector_store.py`)**: PostgreSQL + `pgvector` HNSW/IVFFlat vector storage (`ide_code_chunks`, `ide_kg_nodes`, `ide_kg_edges`, `ide_indexing_jobs`) via `pgvector.sqlalchemy.Vector` + backward-compatible SQLite JSON float-array fallback in local dev/test environments + Alembic migration `0002_phase2_rag_and_graph.py`.
4. **Modules 4, 5, 6, 7 (`hermes/intelligence/retrieval.py`, `reranker.py`, `knowledge_graph.py`)**:
   - Query classifier -> Parallel multi-signal retrieval (Lexical BM25/keyword, Symbol AST, Dense Vector cosine, Dependency/Import, Knowledge Graph traversal) -> Reciprocal Rank Fusion (RRF) -> ONNX Cross-Encoder reranking (`ms-marco-MiniLM-L-6-v2`, configurable toggle + benchmarked delta) -> GraphRAG impact & test discovery distinguishing **direct** vs **inferred** edges.
5. **Modules 8, 9, 10, 12**:
   - Incremental workspace sync (`hermes/intelligence/sync.py`, `backend/app/services/indexing_service.py`), Context Engineering engine (`hermes/intelligence/context_engine.py`), Retrieval Evaluation harness (`hermes/intelligence/evaluation.py`, `backend/benchmarks/benchmark_phase2_retrieval.py`), and typed Hermes tool integration (`semantic_search`, `graph_impact`, `explain_retrieval`, `build_context_package`).
