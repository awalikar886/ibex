from __future__ import annotations

import math
import os
from typing import Any, Protocol
import numpy as np

from hermes.intelligence.indexer import tokenize_code


class RerankerBackend(Protocol):
    model_id: str
    is_neural: bool

    def score_pairs(self, query: str, passages: list[str]) -> list[float]: ...


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    z = math.exp(x)
    return z / (1.0 + z)


class LexicalOverlapReranker:
    """Fast deterministic query-to-code overlap reranker used only when ONNX model is unavailable."""

    def __init__(self) -> None:
        self.model_id = "lexical-overlap-reranker"
        self.is_neural = False

    def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        q_tokens = set(tokenize_code(query))
        if not q_tokens:
            return [0.0] * len(passages)
        out: list[float] = []
        for p in passages:
            p_tokens = set(tokenize_code(p))
            overlap = len(q_tokens & p_tokens) / max(1, len(q_tokens))
            out.append(float(overlap))
        return out


class OnnxCrossEncoderReranker:
    """Zero-cost local ONNX cross-encoder reranker (`Xenova/ms-marco-MiniLM-L-6-v2`)."""

    def __init__(
        self,
        model_id: str = "Xenova/ms-marco-MiniLM-L-6-v2",
        *,
        max_length: int = 384,
        local_files_only: bool = True,
    ) -> None:
        self.model_id = model_id
        self.is_neural = True
        self._max_length = max_length

        from huggingface_hub import hf_hub_download
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model_path = hf_hub_download(model_id, "onnx/model_quantized.onnx", local_files_only=local_files_only)
        tok_path = hf_hub_download(model_id, "tokenizer.json", local_files_only=local_files_only)

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2)))
        self._session = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
        self._input_names = {inp.name for inp in self._session.get_inputs()}
        self._tokenizer = Tokenizer.from_file(tok_path)
        self._tokenizer.enable_truncation(max_length=self._max_length)
        self._tokenizer.enable_padding(length=None, pad_id=0, pad_token="[PAD]")

    def score_pairs(self, query: str, passages: list[str], batch_size: int = 16) -> list[float]:
        if not passages:
            return []
        scores: list[float] = []
        for start in range(0, len(passages), batch_size):
            batch_pairs = [(query[:500], (p or " ")[:1800]) for p in passages[start : start + batch_size]]
            encs = self._tokenizer.encode_batch(batch_pairs)
            input_ids = np.array([e.ids for e in encs], dtype=np.int64)
            attention_mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
            feeds: dict[str, Any] = {"input_ids": input_ids, "attention_mask": attention_mask}
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = np.array([e.type_ids for e in encs], dtype=np.int64)

            logits = self._session.run(None, feeds)[0]  # (B, 1) or (B,)
            flat = np.asarray(logits, dtype=np.float32).reshape(-1).tolist()
            scores.extend(_sigmoid(float(v)) for v in flat)
        return scores


_RERANKER_CACHE: dict[str, RerankerBackend] = {}


def get_reranker_backend(
    model_id: str = "Xenova/ms-marco-MiniLM-L-6-v2",
    *,
    allow_fallback: bool = True,
) -> RerankerBackend:
    if model_id in _RERANKER_CACHE:
        return _RERANKER_CACHE[model_id]
    try:
        rr: RerankerBackend = OnnxCrossEncoderReranker(model_id, local_files_only=True)
        _RERANKER_CACHE[model_id] = rr
        return rr
    except Exception:
        if not allow_fallback:
            raise
        fb = LexicalOverlapReranker()
        _RERANKER_CACHE["lexical"] = fb
        return fb
