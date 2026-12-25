from __future__ import annotations

import hashlib
import os
from typing import Any, Protocol
import numpy as np

from hermes.intelligence.indexer import semantic_vector


class EmbeddingBackend(Protocol):
    model_id: str
    dimensions: int
    version: str
    is_neural: bool

    def embed_queries(self, queries: list[str]) -> list[list[float]]: ...

    def embed_passages(self, passages: list[str]) -> list[list[float]]: ...


class LexicalHashEmbedder:
    """Deterministic local 128d hashed identifier + 3-gram vector (non-neural fallback)."""

    def __init__(self, dimensions: int = 128) -> None:
        self.model_id = f"lexical-hash-{dimensions}d"
        self.dimensions = dimensions
        self.version = "1"
        self.is_neural = False

    def embed_queries(self, queries: list[str]) -> list[list[float]]:
        return [semantic_vector(q, dim=self.dimensions) for q in queries]

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return [semantic_vector(p, dim=self.dimensions) for p in passages]


class LocalOnnxEmbedder:
    """Zero-cost local transformer ONNX embedding backend via onnxruntime + tokenizers."""

    MODEL_SPECS: dict[str, dict[str, Any]] = {
        "jinaai/jina-embeddings-v2-base-code": {
            "onnx_file": "onnx/model_quantized.onnx",
            "dim": 768,
            "max_length": 192,
            "pooling": "mean",
            "query_prefix": "",
        },
        "Xenova/bge-small-en-v1.5": {
            "onnx_file": "onnx/model_quantized.onnx",
            "dim": 384,
            "max_length": 160,
            "pooling": "cls",
            "query_prefix": "Represent this sentence for searching relevant passages: ",
        },
    }

    def __init__(
        self,
        model_id: str = "Xenova/bge-small-en-v1.5",
        *,
        max_length: int | None = None,
        local_files_only: bool | None = None,
    ) -> None:
        if model_id not in self.MODEL_SPECS:
            raise ValueError(f"Unsupported ONNX embedding model: {model_id}")
        spec = self.MODEL_SPECS[model_id]
        self.model_id = model_id
        self.dimensions = int(spec["dim"])
        self.version = "1-int8"
        self.is_neural = True
        self._pooling = str(spec["pooling"])
        self._query_prefix = str(spec["query_prefix"])
        self._max_length = max_length or int(spec["max_length"])

        from huggingface_hub import hf_hub_download
        import onnxruntime as ort
        from tokenizers import Tokenizer

        # Prefer local cached files by default so offline/sandbox runs never fail unexpectedly
        use_local = True if local_files_only is None else local_files_only
        try:
            model_path = hf_hub_download(model_id, spec["onnx_file"], local_files_only=use_local)
            tok_path = hf_hub_download(model_id, "tokenizer.json", local_files_only=use_local)
        except Exception:
            if local_files_only is True:
                raise
            model_path = hf_hub_download(model_id, spec["onnx_file"], local_files_only=False)
            tok_path = hf_hub_download(model_id, "tokenizer.json", local_files_only=False)

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2)))
        self._session = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
        self._input_names = {inp.name for inp in self._session.get_inputs()}
        self._tokenizer = Tokenizer.from_file(tok_path)
        self._tokenizer.enable_truncation(max_length=self._max_length)
        self._tokenizer.enable_padding(length=None, pad_id=0, pad_token="[PAD]")

    def _encode_batch(self, texts: list[str], batch_size: int = 32) -> list[list[float]]:
        if not texts:
            return []
        out_vecs: list[list[float]] = [[] for _ in texts]
        uncached: list[tuple[int, str, str]] = []
        for idx, raw in enumerate(texts):
            norm = raw[:2000] if raw else " "
            hkey = f"{self.model_id}:{hashlib.sha256(norm.encode('utf-8', errors='ignore')).hexdigest()[:24]}"
            cached = _TEXT_VEC_CACHE.get(hkey)
            if cached is not None:
                out_vecs[idx] = cached
            else:
                uncached.append((idx, hkey, norm))

        if not uncached:
            return out_vecs

        # Sort uncached items by length to minimize quadratic attention padding FLOPs
        uncached.sort(key=lambda item: len(item[2]))
        for start in range(0, len(uncached), batch_size):
            slice_items = uncached[start : start + batch_size]
            batch = [txt for _idx, _hk, txt in slice_items]
            encs = self._tokenizer.encode_batch(batch)
            input_ids = np.array([e.ids for e in encs], dtype=np.int64)
            attention_mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
            feeds: dict[str, Any] = {"input_ids": input_ids, "attention_mask": attention_mask}
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)

            outputs = self._session.run(None, feeds)
            hidden = outputs[0]

            if self._pooling == "cls":
                pooled = hidden[:, 0, :]
            else:
                mask = attention_mask[:, :, None].astype(np.float32)
                summed = np.sum(hidden * mask, axis=1)
                denom = np.clip(np.sum(mask, axis=1), a_min=1e-9, a_max=None)
                pooled = summed / denom

            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            normalized = (pooled / np.clip(norms, a_min=1e-9, a_max=None)).astype(np.float32).tolist()
            for (orig_idx, hkey, _), vec in zip(slice_items, normalized, strict=False):
                out_vecs[orig_idx] = vec
                if len(_TEXT_VEC_CACHE) < 16384:
                    _TEXT_VEC_CACHE[hkey] = vec
        return out_vecs

    def embed_queries(self, queries: list[str]) -> list[list[float]]:
        prefixed = [f"{self._query_prefix}{q}" for q in queries]
        return self._encode_batch(prefixed)

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return self._encode_batch(passages)


def cosine_scores_matrix(query_vec: list[float], candidate_vecs: list[list[float]]) -> list[float]:
    """Fast numpy cosine similarity between normalized query vector and normalized matrix."""
    if not query_vec or not candidate_vecs:
        return [0.0] * len(candidate_vecs)
    q = np.asarray(query_vec, dtype=np.float32)
    mat = np.asarray(candidate_vecs, dtype=np.float32)
    if mat.ndim != 2 or mat.shape[1] != q.shape[0]:
        return [0.0] * len(candidate_vecs)
    dots = mat @ q
    # Map [-1, 1] -> [0, 1] softly or clamp cosine similarity to [0, 1]
    return [float(max(0.0, min(1.0, v))) for v in dots.tolist()]


_EMBEDDER_CACHE: dict[str, EmbeddingBackend] = {}
_TEXT_VEC_CACHE: dict[str, list[float]] = {}


def get_embedding_backend(
    preferred_model: str = "Xenova/bge-small-en-v1.5",
    *,
    allow_lexical_fallback: bool = True,
) -> EmbeddingBackend:
    """Returns cached neural ONNX embedder when available locally, or lexical fallback."""
    if preferred_model in _EMBEDDER_CACHE:
        return _EMBEDDER_CACHE[preferred_model]
    if preferred_model.startswith("lexical"):
        backend: EmbeddingBackend = LexicalHashEmbedder()
        _EMBEDDER_CACHE[preferred_model] = backend
        return backend
    try:
        backend = LocalOnnxEmbedder(preferred_model, local_files_only=True)
        _EMBEDDER_CACHE[preferred_model] = backend
        return backend
    except Exception:
        if not allow_lexical_fallback:
            raise
        fallback = LexicalHashEmbedder()
        _EMBEDDER_CACHE["lexical"] = fallback
        return fallback


def compute_content_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()
