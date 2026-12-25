from __future__ import annotations

from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import os
import statistics
import time
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

_tracer = trace.get_tracer("ibex.control_plane", "0.2.0")


@dataclass
class PerformanceSpan:
    category: str  # backend_http | llm | hermes_stage | agent_exec | rag | db | redis | local_tool | ws | frontend
    name: str
    duration_ms: float
    trace_id: str = "-"
    span_id: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    ts: float = field(default_factory=time.time)
    run_id: str | None = None
    provider_id: str | None = None
    model_id: str | None = None
    ttft_ms: float | None = None
    tokens_per_sec: float | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hit: bool | None = None
    status: str = "ok"
    ok: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.span_id:
            self.span_id = f"{self.category[:3]}-{int(time.time() * 1_000_000) & 0xFFFFFF:06x}"
        if self.status != "ok":
            self.ok = False
        elif not self.ok:
            self.status = "error"
        if not self.provider_id and "provider_id" in self.metadata:
            self.provider_id = str(self.metadata["provider_id"])
        if not self.model_id and "model_id" in self.metadata:
            self.model_id = str(self.metadata["model_id"])
        if self.ttft_ms is None and "ttft_ms" in self.metadata:
            self.ttft_ms = float(self.metadata["ttft_ms"])
        if self.tokens_per_sec is None and "tokens_per_sec" in self.metadata:
            self.tokens_per_sec = float(self.metadata["tokens_per_sec"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "category": self.category,
            "name": self.name,
            "duration_ms": round(self.duration_ms, 2),
            "timestamp": self.timestamp,
            "ts": self.ts,
            "run_id": self.run_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "ttft_ms": round(self.ttft_ms, 2) if self.ttft_ms is not None else None,
            "tokens_per_sec": round(self.tokens_per_sec, 1) if self.tokens_per_sec is not None else None,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cache_hit": self.cache_hit,
            "status": self.status,
            "ok": self.ok,
            "metadata": self.metadata,
        }


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    idx = (len(sorted_vals) - 1) * (p / 100.0)
    lo, hi = math.floor(idx), math.ceil(idx)
    if lo == hi:
        return round(sorted_vals[int(idx)], 2)
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo), 2)


def _summarize(values: list[float]) -> dict[str, Any]:
    s = sorted(values)
    return {
        "count": len(s),
        "avg_ms": round(statistics.fmean(s), 2) if s else 0.0,
        "p50_ms": _pct(s, 50),
        "p95_ms": _pct(s, 95),
        "p99_ms": _pct(s, 99),
        "min_ms": round(s[0], 2) if s else 0.0,
        "max_ms": round(s[-1], 2) if s else 0.0,
    }


def _read_rss_mb() -> float | None:
    try:
        import ctypes
        from ctypes import wintypes

        if os.name == "nt":
            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return round(pmc.WorkingSetSize / (1024 * 1024), 2)
    except Exception:
        return None
    return None


class TelemetryStore:
    """OpenTelemetry-integrated performance & distributed trace store (bounded memory)."""

    def __init__(self, max_spans: int = 2000) -> None:
        self._spans: deque[PerformanceSpan] = deque(maxlen=max_spans)
        self._run_spans: dict[str, deque[PerformanceSpan]] = defaultdict(lambda: deque(maxlen=250))
        self._cache_hits = 0
        self._cache_misses = 0
        self._started_at = time.time()

    def record_cache(self, hit: bool) -> None:
        if hit:
            self._cache_hits += 1
        else:
            self._cache_misses += 1

    def record_span(self, span: PerformanceSpan) -> PerformanceSpan:
        if span.cache_hit is True:
            self._cache_hits += 1
        elif span.cache_hit is False:
            self._cache_misses += 1

        self._spans.append(span)
        if span.run_id:
            self._run_spans[span.run_id].append(span)

        with _tracer.start_as_current_span(f"{span.category}.{span.name}") as ot_span:
            ot_span.set_attribute("ibex.trace_id", span.trace_id)
            ot_span.set_attribute("ibex.category", span.category)
            ot_span.set_attribute("ibex.duration_ms", span.duration_ms)
            if span.run_id:
                ot_span.set_attribute("ibex.run_id", span.run_id)
            if span.provider_id:
                ot_span.set_attribute("ibex.provider_id", span.provider_id)
            if span.model_id:
                ot_span.set_attribute("ibex.model_id", span.model_id)
            if span.ttft_ms is not None:
                ot_span.set_attribute("ibex.ttft_ms", span.ttft_ms)
            if not span.ok:
                ot_span.set_status(Status(StatusCode.ERROR))
        return span

    @contextmanager
    def measure(
        self,
        category: str,
        name: str,
        *,
        trace_id: str = "-",
        run_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        bag: dict[str, Any] = dict(metadata or {})
        started = time.perf_counter()
        ok = True
        try:
            yield bag
        except Exception:
            ok = False
            raise
        finally:
            dur_ms = (time.perf_counter() - started) * 1000.0
            self.record_span(
                PerformanceSpan(
                    category=category,
                    name=name,
                    duration_ms=dur_ms,
                    trace_id=trace_id,
                    run_id=run_id,
                    ok=ok,
                    status="ok" if ok else "error",
                    cache_hit=bag.pop("cache_hit", None),
                    metadata=bag,
                )
            )

    def get_run_timeline(self, run_id: str) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self._run_spans.get(run_id, ())]

    def summary(self) -> dict[str, Any]:
        by_cat: dict[str, list[float]] = defaultdict(list)
        ttft_vals: list[float] = []
        tps_vals: list[float] = []
        llm_calls = 0
        llm_failures = 0
        provider_stats: dict[str, dict[str, Any]] = {}

        for sp in self._spans:
            by_cat[sp.category].append(sp.duration_ms)
            if sp.category == "llm":
                llm_calls += 1
                if not sp.ok:
                    llm_failures += 1
            if sp.ttft_ms is not None:
                ttft_vals.append(sp.ttft_ms)
            if sp.tokens_per_sec is not None:
                tps_vals.append(sp.tokens_per_sec)
            if sp.provider_id:
                p = provider_stats.setdefault(
                    sp.provider_id,
                    {
                        "calls": 0,
                        "failures": 0,
                        "latencies": [],
                        "ttfts": [],
                        "tps": [],
                    },
                )
                p["calls"] += 1
                if not sp.ok:
                    p["failures"] += 1
                p["latencies"].append(sp.duration_ms)
                if sp.ttft_ms is not None:
                    p["ttfts"].append(sp.ttft_ms)
                if sp.tokens_per_sec is not None:
                    p["tps"].append(sp.tokens_per_sec)

        providers_out: list[dict[str, Any]] = []
        by_provider: dict[str, dict[str, Any]] = {}
        for pid, p in sorted(provider_stats.items()):
            lat_sum = _summarize(p["latencies"])
            ttft_avg = round(statistics.fmean(p["ttfts"]), 2) if p["ttfts"] else 0.0
            fail_rate = round(p["failures"] / max(1, p["calls"]), 4)
            providers_out.append(
                {
                    "provider_id": pid,
                    "calls": p["calls"],
                    "failures": p["failures"],
                    "failure_rate": fail_rate,
                    "latency": lat_sum,
                    "ttft_avg_ms": ttft_avg,
                    "tokens_per_sec_avg": round(statistics.fmean(p["tps"]), 1) if p["tps"] else 0.0,
                }
            )
            by_provider[pid] = {
                "calls": p["calls"],
                "failures": p["failures"],
                "failure_rate": fail_rate,
                "avg_ms": lat_sum["avg_ms"],
                "p95_ms": lat_sum["p95_ms"],
                "ttft_avg_ms": ttft_avg,
            }

        total_cache = self._cache_hits + self._cache_misses
        cache_hit_rate = round(self._cache_hits / total_cache, 4) if total_cache else 0.0
        mem_rss_mb = _read_rss_mb()
        cat_map = {cat: _summarize(vals) for cat, vals in sorted(by_cat.items())}
        ttft_sum = _summarize(ttft_vals)
        avg_tps = round(statistics.fmean(tps_vals), 1) if tps_vals else 0.0

        return {
            "uptime_seconds": round(time.time() - self._started_at, 1),
            "process_rss_mb": mem_rss_mb,
            "total_spans": len(self._spans),
            "total_spans_recorded": len(self._spans),
            "cache": {
                "hits": self._cache_hits,
                "misses": self._cache_misses,
                "hit_rate": cache_hit_rate,
            },
            "llm": {
                "calls": llm_calls,
                "failures": llm_failures,
                "failure_rate": round(llm_failures / max(1, llm_calls), 4) if llm_calls else 0.0,
                "ttft_avg_ms": ttft_sum["avg_ms"],
                "ttft_p95_ms": ttft_sum["p95_ms"],
                "tokens_per_sec_avg": avg_tps,
            },
            "by_category": cat_map,
            "categories": cat_map,
            "by_provider": by_provider,
            "providers": providers_out,
            "llm_stream": {
                "ttft": ttft_sum,
                "avg_tokens_per_sec": avg_tps,
            },
            "resources": {
                "pid": os.getpid(),
                "memory_rss_mb": mem_rss_mb,
                "cpu_count": os.cpu_count(),
            },
            "recent_run_ids": list(self._run_spans.keys())[-20:],
        }


telemetry_store = TelemetryStore()
