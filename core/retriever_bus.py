# -*- coding: utf-8 -*-
"""
core.retriever_bus — Haystack 2.x 风格插件化检索总线 + HippoRAG 启发轻量 CPU PPR 多跳图扩散。

核心架构模式：
  1. RetrieverCapability + BaseRetriever SPI：所有检索通道（L1 Neo4j / L1b PPR / L2 ES /
     L2 本地块+热池 / L3 CLIP+VLM / 未来 SQL 或 API 检索器）实现同一协议，按 tier/modality 声明式注册；
  2. Personalized PageRank (PPRGraphRetriever)：对标 HippoRAG (NeurIPS 2024)，
     用纯 Python 稀疏幂迭代在毫秒级完成多跳实体与证据扩散激活，无需多轮 LLM 迭代检索。
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Sequence, Set, Tuple, runtime_checkable


@dataclass(frozen=True)
class RetrieverCapability:
    name: str
    tier: str  # L1 | L1_PPR | L2 | L3 | Ln
    modalities: Tuple[str, ...] = ("text",)  # graph | text | table | image | sql
    estimated_cost_ms: float = 50.0
    supports_fga_pushdown: bool = False
    description: str = ""


@dataclass
class RetrievalHit:
    tier: str
    retriever: str
    source_id: str = ""
    page: int = 0
    chunk_id: str = ""
    text: str = ""
    score: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def dedup_key(self) -> Tuple[str, str, int, str]:
        return (self.tier, self.source_id, int(self.page or 0), self.chunk_id or self.text[:60])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tier": self.tier,
            "retriever": self.retriever,
            "source_id": self.source_id,
            "page": self.page,
            "chunk_id": self.chunk_id,
            "text": self.text,
            "score": round(float(self.score), 4),
            "metadata": self.metadata,
        }


@dataclass
class RetrievalResult:
    retriever: str
    tier: str
    hits: List[RetrievalHit] = field(default_factory=list)
    latency_s: float = 0.0
    error: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class BaseRetriever(Protocol):
    capability: RetrieverCapability

    def retrieve(
        self,
        query: str,
        keywords: Optional[List[str]] = None,
        top_k: int = 8,
        identity: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> RetrievalResult:
        ...


class RetrieverBus:
    """按能力元数据与层级（L1/L2/L3/Ln）管理可插拔检索器的统一注册总线。"""

    def __init__(self) -> None:
        self._retrievers: Dict[str, BaseRetriever] = {}

    def register(self, retriever: BaseRetriever) -> None:
        self._retrievers[retriever.capability.name] = retriever

    def unregister(self, name: str) -> None:
        self._retrievers.pop(name, None)

    def get(self, name: str) -> Optional[BaseRetriever]:
        return self._retrievers.get(name)

    def by_tier(self, tier: str) -> List[BaseRetriever]:
        return sorted(
            [r for r in self._retrievers.values() if r.capability.tier == tier],
            key=lambda r: r.capability.estimated_cost_ms,
        )

    def by_modality(self, modality: str) -> List[BaseRetriever]:
        return sorted(
            [r for r in self._retrievers.values() if modality in r.capability.modalities],
            key=lambda r: r.capability.estimated_cost_ms,
        )

    def list_capabilities(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": r.capability.name,
                "tier": r.capability.tier,
                "modalities": list(r.capability.modalities),
                "estimated_cost_ms": r.capability.estimated_cost_ms,
                "supports_fga_pushdown": r.capability.supports_fga_pushdown,
                "description": r.capability.description,
            }
            for r in self._retrievers.values()
        ]

    def retrieve_tier(
        self,
        tier: str,
        query: str,
        keywords: Optional[List[str]] = None,
        top_k: int = 8,
        identity: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> List[RetrievalResult]:
        out: List[RetrievalResult] = []
        for r in self.by_tier(tier):
            out.append(r.retrieve(query=query, keywords=keywords, top_k=top_k, identity=identity, **kwargs))
        return out


class LocalChunkRetriever:
    """通用本地 JSONL 原文块检索器（实现 BaseRetriever，按 Domain Pack 词表做长度归一评分）。"""

    def __init__(
        self,
        chunks_path: Optional[Path] = None,
        chunks: Optional[List[Dict[str, Any]]] = None,
        name: str = "l2_local_chunks",
        term_extractor: Optional[Any] = None,
    ):
        self.capability = RetrieverCapability(
            name=name,
            tier="L2",
            modalities=("text",),
            estimated_cost_ms=15.0,
            supports_fga_pushdown=False,
            description="本地 JSONL 长度归一关键词检索器",
        )
        self._chunks_path = chunks_path
        self._chunks: Optional[List[Dict[str, Any]]] = list(chunks) if chunks is not None else None
        self._term_extractor = term_extractor

    def _load(self) -> List[Dict[str, Any]]:
        if self._chunks is None:
            rows: List[Dict[str, Any]] = []
            if self._chunks_path and self._chunks_path.exists():
                for ln in self._chunks_path.read_text(encoding="utf-8").splitlines():
                    if ln.strip():
                        try:
                            rows.append(json.loads(ln))
                        except Exception:
                            continue
            self._chunks = rows
        return self._chunks

    def retrieve(
        self,
        query: str,
        keywords: Optional[List[str]] = None,
        top_k: int = 8,
        identity: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> RetrievalResult:
        t0 = time.perf_counter()
        kws = list(keywords or [])
        if not kws and self._term_extractor is not None:
            kws = list(self._term_extractor(query))
        if not kws:
            kws = [w for w in (query or "").split() if len(w) >= 2] or [query]

        scored: List[Tuple[float, Dict[str, Any]]] = []
        for c in self._load():
            txt = c.get("text") or ""
            if len(txt) < 15:
                continue
            raw_hits = sum(txt.count(k) for k in kws if k)
            if raw_hits <= 0:
                continue
            uniq_hits = sum(1 for k in kws if k and k in txt)
            # 长度归一（遵循项目 eval_utils 教训，避免长学术块压顶）
            score = (uniq_hits * 2.0 + math.log1p(raw_hits)) / (1.0 + math.log1p(len(txt) / 250.0))
            scored.append((score, c))

        scored.sort(key=lambda x: -x[0])
        hits = [
            RetrievalHit(
                tier="L2",
                retriever=self.capability.name,
                source_id=str(c.get("source_id") or ""),
                page=int(c.get("page") or 0),
                chunk_id=str(c.get("chunk_id") or ""),
                text=str(c.get("text") or ""),
                score=sc,
                metadata={"section_no": c.get("section_no", ""), "title": c.get("title", "")},
            )
            for sc, c in scored[:top_k]
        ]
        return RetrievalResult(
            retriever=self.capability.name,
            tier="L2",
            hits=hits,
            latency_s=round(time.perf_counter() - t0, 4),
            extra={"keywords": kws},
        )


class PPRGraphRetriever:
    """
    HippoRAG (NeurIPS 2024) 启发的轻量 CPU Personalized PageRank 多跳图扩散检索器。

    特点：
      - 零 GPU、零额外 LLM 轮次，对数百至数万节点图在毫秒级完成单步多跳激活；
      - 边可绑定 evidence_chunk_id / quote / source_id，自动把图扩散激活值反哺到实体与证据片段；
      - 完全领域无关，任何行业只要加载三元组列表 (src, rel, dst, meta) 即可使用。
    """

    def __init__(
        self,
        triples: Optional[Sequence[Dict[str, Any]]] = None,
        damping: float = 0.85,
        max_iter: int = 25,
        tol: float = 1e-6,
        name: str = "l1_ppr_multihop",
    ):
        self.capability = RetrieverCapability(
            name=name,
            tier="L1_PPR",
            modalities=("graph",),
            estimated_cost_ms=8.0,
            supports_fga_pushdown=False,
            description="HippoRAG 风格轻量 CPU PPR 单步多跳图扩散检索器",
        )
        self.damping = damping
        self.max_iter = max_iter
        self.tol = tol
        self.adj: Dict[str, List[Tuple[str, float, Dict[str, Any]]]] = {}
        self.node_meta: Dict[str, Dict[str, Any]] = {}
        if triples:
            self.load_triples(triples)

    def load_triples(self, triples: Sequence[Dict[str, Any]]) -> None:
        self.adj.clear()
        self.node_meta.clear()
        for t in triples:
            src = str(t.get("from") or t.get("from_name") or "").strip()
            dst = str(t.get("to") or t.get("to_name") or "").strip()
            rel = str(t.get("rel") or t.get("relation") or "RELATED").strip()
            if not src or not dst:
                continue
            w = float(t.get("weight", 1.0) or 1.0)
            edge_info = {
                "from": src,
                "from_cls": str(t.get("from_cls") or ""),
                "rel": rel,
                "to": dst,
                "to_cls": str(t.get("to_cls") or ""),
                "source_id": str(t.get("source_id") or ""),
                "page": int(t.get("page") or 0),
                "chunk_id": str(t.get("chunk_id") or ""),
                "quote": str(t.get("quote") or ""),
            }
            # 双向建边（正向权重 1.0，反向 0.7，保证多跳上下文扩散双向可达）
            self.adj.setdefault(src, []).append((dst, w, edge_info))
            self.adj.setdefault(dst, []).append((src, w * 0.7, edge_info))
            self.node_meta.setdefault(src, {"cls": edge_info["from_cls"]})
            self.node_meta.setdefault(dst, {"cls": edge_info["to_cls"]})

    def _find_seeds(self, query: str, keywords: List[str]) -> Dict[str, float]:
        q = (query or "").strip()
        kws = [k.strip() for k in keywords if k and len(k.strip()) >= 2]
        if not kws and q:
            kws = [q]
        raw_scores: Dict[str, float] = {}
        for node in self.adj.keys():
            sc = 0.0
            for kw in kws:
                if kw == node:
                    sc += 3.0
                elif kw in node or node in kw:
                    sc += 1.5
            if sc > 0:
                raw_scores[node] = sc
        total = sum(raw_scores.values())
        if total <= 0:
            return {}
        return {k: v / total for k, v in raw_scores.items()}

    def run_ppr(self, seeds: Dict[str, float]) -> Dict[str, float]:
        if not seeds or not self.adj:
            return {}
        nodes = list(self.adj.keys())
        scores: Dict[str, float] = {n: seeds.get(n, 0.0) for n in nodes}
        out_weight_sum: Dict[str, float] = {
            n: sum(w for _, w, _ in nbrs) for n, nbrs in self.adj.items()
        }
        d = self.damping
        for _ in range(self.max_iter):
            new_scores: Dict[str, float] = {n: (1.0 - d) * seeds.get(n, 0.0) for n in nodes}
            dangling = 0.0
            for u, s_u in scores.items():
                if s_u <= 0.0:
                    continue
                w_sum = out_weight_sum.get(u, 0.0)
                if w_sum <= 0.0:
                    dangling += s_u
                    continue
                for v, w_uv, _ in self.adj[u]:
                    new_scores[v] += d * s_u * (w_uv / w_sum)
            if dangling > 0.0:
                for s_node, p_seed in seeds.items():
                    new_scores[s_node] += d * dangling * p_seed
            diff = sum(abs(new_scores[n] - scores[n]) for n in nodes)
            scores = new_scores
            if diff < self.tol:
                break
        return scores

    def retrieve(
        self,
        query: str,
        keywords: Optional[List[str]] = None,
        top_k: int = 8,
        identity: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> RetrievalResult:
        t0 = time.perf_counter()
        kws = list(keywords or [])
        seeds = self._find_seeds(query, kws)
        if not seeds:
            return RetrievalResult(
                retriever=self.capability.name,
                tier="L1_PPR",
                hits=[],
                latency_s=round(time.perf_counter() - t0, 4),
                extra={"seeds": []},
            )
        ppr = self.run_ppr(seeds)
        # 按激活分聚合最相关边（优先保留种子 1~2 跳扩展出的新邻居证据）
        edge_scored: List[Tuple[float, Dict[str, Any]]] = []
        seen_edges: Set[Tuple[str, str, str]] = set()
        for u, nbrs in self.adj.items():
            for v, _, info in nbrs:
                ek = (info["from"], info["rel"], info["to"])
                if ek in seen_edges:
                    continue
                seen_edges.add(ek)
                sc = ppr.get(info["from"], 0.0) + ppr.get(info["to"], 0.0)
                if sc > 0:
                    edge_scored.append((sc, info))
        edge_scored.sort(key=lambda x: -x[0])
        hits = [
            RetrievalHit(
                tier="L1_PPR",
                retriever=self.capability.name,
                source_id=info["source_id"],
                page=info["page"],
                chunk_id=info["chunk_id"],
                text=(
                    f"({info['from']}:{info['from_cls']}) -[{info['rel']}]-> "
                    f"({info['to']}:{info['to_cls']}) {info['quote']}"
                ).strip(),
                score=sc,
                metadata={
                    "from": info["from"],
                    "from_cls": info["from_cls"],
                    "rel": info["rel"],
                    "to": info["to"],
                    "to_cls": info["to_cls"],
                    "quote": info["quote"],
                    "is_seed_hop": (info["from"] in seeds or info["to"] in seeds),
                },
            )
            for sc, info in edge_scored[:top_k]
        ]
        top_nodes = sorted(ppr.items(), key=lambda x: -x[1])[:top_k]
        return RetrievalResult(
            retriever=self.capability.name,
            tier="L1_PPR",
            hits=hits,
            latency_s=round(time.perf_counter() - t0, 4),
            extra={
                "seeds": sorted(seeds.keys()),
                "top_activated_nodes": [{"node": n, "score": round(s, 4)} for n, s in top_nodes],
            },
        )
