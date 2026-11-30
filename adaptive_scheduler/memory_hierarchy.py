# -*- coding: utf-8 -*-
"""
模块 3：OS 三级知识存储总线（L1 Neo4j 图谱 / L2 ES与文本热存 / L3 CLIP+PTE页表+按需VLM）。

核心工程创新：
  1. L1 毫秒级本体骨架检索：直连 FastMCP :8300 的 search_graph 白名单模板（带自动 session 保活与降级）；
  2. L2 主存统一视图：支持 local_bench（与原 CRAG 同口径严格对照）与 es_live（只读直连 Nexent ES），
     并自动融合“读后晋升热池（hot_promoted_store.jsonl）”；
  3. L3 三信号混合定页 + 双副本去重：
     - 调真实 Chinese-CLIP (:8322) 视觉初筛 top_k=8；
     - 按 DOC_TO_PARSE_SOURCE 合并物理同源双副本（彻底治好 DOC-002/005S 双副本影子效应）；
     - 结合 OS 页表项（PTE，每页仅存 <90 字页首标题/表题摘要，非全文）做 RRF 融合重排，
       根治纯 CLIP 单向量 0.4x 扎堆导致“肉类表定位到蔬菜表（SRC-002 P7 vs P9）”的错页缺陷。
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.domain_pack import DomainPack, load_domain_pack  # noqa: E402
from core.retriever_bus import (  # noqa: E402
    PPRGraphRetriever,
    RetrievalHit,
    RetrievalResult,
    RetrieverBus,
    RetrieverCapability,
)

from .config import (  # noqa: E402
    DOC_TO_PARSE_SOURCE,
    SOURCE_TITLES,
    SchedulerConfig,
    read_env_value,
)

_DEFAULT_PACK = load_domain_pack("medical_htn")


def _extract_query_terms(query: str, domain_pack: Optional[DomainPack] = None) -> List[str]:
    """从自然语言问题自动提取高信息量检索词（由 DomainPack 编译词表与同义扩展表驱动，零行业硬编码）。"""
    pack = domain_pack or _DEFAULT_PACK
    return pack.extract_query_terms(query)


def _zh_and_digit_stats(text: str) -> Tuple[float, int]:
    """复用 E4 v1.1 乱码检测口径：计算非空白字符中文占比与数字个数。"""
    t = re.sub(r"\s+", "", text or "")
    if not t:
        return 0.0, 0
    zh = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
    digits = sum(1 for ch in t if ch.isdigit())
    return round(zh / len(t), 3), digits


class MCPClient:
    """FastMCP HTTP/SSE 客户端（严格 trust_env=False + 显式 UTF-8 解码 + 断线自重连）。"""

    def __init__(self, url: str):
        self.url = url
        self.session_id: Optional[str] = None
        self.http = requests.Session()
        self.http.trust_env = False

    @staticmethod
    def _parse_sse_json(raw: str) -> Dict:
        for event in raw.split("\n\n"):
            data_lines = [ln[5:].strip() for ln in event.splitlines() if ln.startswith("data:")]
            if not data_lines:
                continue
            try:
                return json.loads("\n".join(data_lines))
            except Exception:
                continue
        raise RuntimeError("MCP SSE 响应中未找到合法 JSON: " + raw[:180])

    def _ensure_session(self) -> None:
        if self.session_id is not None:
            return
        r = self.http.post(
            self.url,
            headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "os-memrag-scheduler", "version": "2.0"},
                },
            },
            timeout=15,
        )
        r.raise_for_status()
        self.session_id = r.headers.get("mcp-session-id")
        self.http.post(
            self.url,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Mcp-Session-Id": self.session_id or "",
            },
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            timeout=10,
        )

    def call_tool(self, name: str, arguments: Dict, timeout: int = 60) -> Dict:
        for attempt in range(2):
            try:
                self._ensure_session()
                r = self.http.post(
                    self.url,
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "application/json, text/event-stream",
                        "Mcp-Session-Id": self.session_id or "",
                    },
                    json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
                    timeout=timeout,
                )
                if r.status_code in (400, 404) and attempt == 0:
                    self.session_id = None
                    continue
                r.raise_for_status()
                raw = r.content.decode("utf-8")
                payload = json.loads(raw) if raw.lstrip().startswith("{") else self._parse_sse_json(raw)
                text = "".join(
                    c.get("text", "") for c in payload.get("result", {}).get("content", []) if c.get("type") == "text"
                )
                return json.loads(text) if text.lstrip().startswith("{") else {"raw_text": text}
            except Exception as exc:
                if attempt == 0:
                    self.session_id = None
                    continue
                return {"error": f"{type(exc).__name__}: {str(exc)[:180]}"}
        return {"error": "mcp_call_failed"}


class OSMemoryHierarchy:
    """
    OS 三级知识存储总线：
      - L1：Neo4j 本体图谱（经 FastMCP :8300）
      - L2：文本主存（local_bench 551 chunks 或 es_live Nexent ES）+ 读后晋升热池
      - L3：Chinese-CLIP (:8322) + OS 页表项（PTE 轻量表头）去重重排 + 按需 VLM 细读
    """

    def __init__(self, cfg: SchedulerConfig, domain_pack: Optional[DomainPack] = None):
        self.cfg = cfg
        self.pack: DomainPack = domain_pack or load_domain_pack(cfg.domain_id, project_root=cfg.project_root)
        self.mcp = MCPClient(cfg.mcp_url)
        self.http = requests.Session()
        self.http.trust_env = False
        self._chunks_cache: Optional[List[Dict]] = None
        self._pte_table: Optional[Dict[Tuple[str, int], Dict]] = None

    # ---- L1: Neo4j 领域本体图谱（毫秒级骨架缓存，支持 FGA 身份透传） ----
    def fetch_l1_graph(
        self,
        query: str,
        keywords: Optional[List[str]] = None,
        identity: Optional[Dict[str, Any]] = None,
    ) -> Dict:
        t0 = time.time()
        kws = keywords or _extract_query_terms(query, self.pack)
        topic = " ".join(kws[:4]) if kws else query[:16]
        args: Dict[str, Any] = {"topic": topic, "limit": self.cfg.l1_limit}
        if identity:
            for k in ("user_account", "user_groups", "tenant_id", "user_name", "tenant_name"):
                if k in identity and identity[k] is not None:
                    args[k] = identity[k]
        res = self.mcp.call_tool("search_graph", args, timeout=20)
        rows = res.get("results", []) if isinstance(res, dict) else []
        triples = []
        for r in rows[: self.cfg.l1_limit]:
            triples.append({
                "from": r.get("from_name", ""),
                "from_cls": r.get("from_cls", ""),
                "rel": r.get("rel", ""),
                "to": r.get("to_name", ""),
                "to_cls": r.get("to_cls", ""),
                "quote": (r.get("quote") or "")[:140],
            })
        return {
            "layer": "L1_GRAPH",
            "topic": topic,
            "n_hits": len(triples),
            "triples": triples,
            "fga_policy_applied": res.get("fga_policy_applied") if isinstance(res, dict) else None,
            "error": res.get("error") if isinstance(res, dict) else None,
            "latency_s": round(time.time() - t0, 3),
        }

    # ---- L2: 主存（文本知识库 + 读后晋升热池） ----
    def _load_local_chunks(self) -> List[Dict]:
        if self._chunks_cache is None:
            p = self.pack.default_chunks_path or (self.cfg.project_root / "assets" / "parsed" / "chunks_all_551.jsonl")
            if p.exists():
                self._chunks_cache = [
                    json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()
                ]
            else:
                self._chunks_cache = []
        return self._chunks_cache

    def _load_promoted_hot_chunks(self) -> List[Dict]:
        hp = self.cfg.state_dir / "hot_promoted_store.jsonl"
        if not hp.exists():
            return []
        rows = []
        for ln in hp.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    continue
        return rows

    def _search_l2_es_live(self, query: str, top_k: int) -> List[Dict]:
        es_pw = read_env_value("ELASTIC_PASSWORD", self.cfg.project_root)
        url = f"{self.cfg.es_url}/{self.cfg.es_index}/_search"
        body = {
            "size": top_k,
            "_source": ["title", "filename", "content", "path_or_url", "process_source"],
            "query": {"multi_match": {"query": query, "fields": ["title^2", "content"]}},
        }
        r = self.http.post(url, json=body, auth=("elastic", es_pw), timeout=15)
        r.raise_for_status()
        out = []
        for h in r.json().get("hits", {}).get("hits", []):
            src = h.get("_source", {})
            out.append({
                "chunk_id": h.get("_id", ""),
                "source_id": src.get("title") or src.get("filename") or "ES",
                "page": 0,
                "text": (src.get("content") or "")[:550],
                "bm25_score": round(float(h.get("_score") or 0.0), 3),
                "is_promoted_hot": src.get("process_source") == "MCP-ingest-pipeline",
            })
        return out

    def fetch_l2_text(self, query: str, keywords: Optional[List[str]] = None) -> Dict:
        t0 = time.time()
        kws = keywords if keywords else _extract_query_terms(query, self.pack)
        hot_rows = self._load_promoted_hot_chunks()

        if self.cfg.l2_backend == "es_live":
            try:
                base_chunks = self._search_l2_es_live(query, self.cfg.l2_top_k)
            except Exception as exc:
                base_chunks = []
                es_err = str(exc)[:150]
            else:
                es_err = None
            # 也叠加沙箱晋升热池命中
            scored_hot = self._score_chunks(hot_rows, kws, boost=1.35)
            merged = (scored_hot[:3] + base_chunks)[: self.cfg.l2_top_k]
            return {
                "layer": "L2_MAIN_ES",
                "keywords": kws,
                "n_hits": len(merged),
                "n_hot_hits": sum(1 for c in merged if c.get("is_promoted_hot")),
                "chunks": merged,
                "error": es_err,
                "latency_s": round(time.time() - t0, 3),
            }

        # local_bench 模式：与原 crag_gate_experiment.py 同源 551 chunks + 读后晋升热池
        base_rows = self._load_local_chunks()
        scored_base = self._score_chunks(base_rows, kws, boost=1.0)
        scored_hot = self._score_chunks(hot_rows, kws, boost=1.35)  # 晋升热页带 Contextual Header 轻度加权

        combined = scored_hot + scored_base
        combined.sort(key=lambda x: -x["_lex_score"])
        top = combined[: self.cfg.l2_top_k]
        return {
            "layer": "L2_MAIN_LOCAL",
            "keywords": kws,
            "n_hits": len(top),
            "n_hot_hits": sum(1 for c in top if c.get("is_promoted_hot")),
            "chunks": top,
            "error": None,
            "latency_s": round(time.time() - t0, 3),
        }

    @staticmethod
    def _score_chunks(rows: List[Dict], keywords: List[str], boost: float = 1.0) -> List[Dict]:
        """长度归一词频 + 覆盖词数双重打分（防止单一高频泛词霸榜，并保留热页完整表结构）。"""
        scored: List[Dict] = []
        for c in rows:
            txt = c.get("text") or ""
            if len(txt) < 40:
                continue
            hit_terms = 0
            raw_cnt = 0
            for k in keywords:
                cnt = txt.count(k)
                if cnt > 0:
                    hit_terms += 1
                    raw_cnt += min(cnt, 5)  # 词频饱和截断，防噪声词垄断
            if raw_cnt == 0:
                continue
            density = raw_cnt / max(math.sqrt(len(txt)), 1.0)
            # 命中多个不同关键词给予显著加分
            score = boost * density * (1.0 + 0.65 * hit_terms)
            snippet_len = 1400 if c.get("is_promoted_hot") else 450
            scored.append({
                "chunk_id": c.get("chunk_id", ""),
                "source_id": c.get("source_id", ""),
                "page": c.get("page", 0),
                "text": txt[:snippet_len],
                "is_promoted_hot": bool(c.get("is_promoted_hot", False)),
                "contextual_header": c.get("contextual_header", ""),
                "_lex_score": round(score, 4),
                "_hit_terms": hit_terms,
            })
        scored.sort(key=lambda x: -x["_lex_score"])
        return scored

    # ---- L3: OS 页表项（PTE 轻量表头）+ CLIP 双副本去重 + 按需 VLM 细读 ----
    def _build_pte_table(self) -> Dict[Tuple[str, int], Dict]:
        """
        构建 OS 页表项（Page Table Entry, PTE）：每个物理扫描页只存一条轻量表头摘要（≤120 字：
        文档标题 + 扫描页首行小标题/表题 + 模态标注），严禁存正文全文，模拟入库时低成本页眉扫表。
        """
        if self._pte_table is not None:
            return self._pte_table
        table: Dict[Tuple[str, int], Dict] = {}
        cache_dir = self.cfg.project_root / "multimodal_ingest" / "vlm_page_cache"
        if cache_dir.exists():
            for fp in sorted(cache_dir.glob("*.json")):
                m = re.match(r"^(SRC-\d+)_P(\d+)\.json$", fp.name)
                if not m:
                    continue
                sid, pno = m.group(1), int(m.group(2))
                try:
                    data = json.loads(fp.read_text(encoding="utf-8"))
                    txt = data.get("text") or ""
                    # 仅抽页首非空标题/表题/节标题（≤120字），绝非正文检索
                    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                    header_lines = []
                    for ln in lines[:18]:
                        if re.match(r"^([一二三四五六七八九十]+、|表\s*\d|附录|\d+\.\d+|注意事项|（[一二三四五]）)", ln) or len(header_lines) < 2:
                            header_lines.append(ln[:45])
                        if sum(len(x) for x in header_lines) >= 120:
                            break
                    header = " | ".join(header_lines)[:140]
                    is_table = ("交换表" in header) or ("表 " in header) or ("|" in "\n".join(lines[:10]))
                    table[(sid, pno)] = {
                        "source_id": sid,
                        "page": pno,
                        "title": self.pack.source_titles.get(sid, SOURCE_TITLES.get(sid, sid)),
                        "header_summary": header,
                        "is_table_page": is_table,
                        "cached_in_l3": True,
                    }
                except Exception:
                    continue
        # 补充 page_texts.jsonl 中已转写页的页首标题（如 DOC-001/DOC-009/DOC-010）
        pt_path = self.cfg.project_root / "experiment_ingest" / "page_texts.jsonl"
        doc_map = self.pack.doc_to_parse_source or DOC_TO_PARSE_SOURCE
        if pt_path.exists():
            for ln in pt_path.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                try:
                    d = json.loads(ln)
                    sid = doc_map.get(d.get("doc_id", ""))
                    pno = int(d.get("page_no", 0))
                    if not sid or pno <= 0 or (sid, pno) in table:
                        continue
                    lines = [x.strip() for x in (d.get("text") or "").splitlines() if x.strip()]
                    header = " | ".join(x[:45] for x in lines[:3])[:140]
                    table[(sid, pno)] = {
                        "source_id": sid,
                        "page": pno,
                        "title": self.pack.source_titles.get(sid, SOURCE_TITLES.get(sid, sid)),
                        "header_summary": header,
                        "is_table_page": d.get("asset_type") in ("table", "chart"),
                        "cached_in_l3": False,
                    }
                except Exception:
                    continue
        self._pte_table = table
        return table

    def locate_l3_candidates(self, query: str, missing_slots: Optional[List[str]] = None) -> Dict:
        """
        三信号混合定页：
          1) 真实 Chinese-CLIP (:8322) 跨模态视觉初筛 (top_k=8)；
          2) 物理同源双副本去重合并（DOC-005S/002 → SRC-004，DOC-003S/003 → SRC-007）；
          3) OS 页表项 PTE 轻量表头关键词匹配 + RRF 融合重排（防纯 CLIP 0.4x 扎堆错页）。
        """
        t0 = time.time()
        # 构造靶向查询（原问题 + 缺失槽位提示）
        targeted_q = query
        if missing_slots:
            targeted_q = f"{query} {' '.join(missing_slots[:2])}"

        # 1) 调真实 CLIP :8322
        clip_raw = []
        clip_err = None
        try:
            r = self.http.post(self.cfg.clip_url, json={"query": targeted_q[:180], "top_k": self.cfg.clip_top_k}, timeout=20)
            r.raise_for_status()
            clip_raw = r.json().get("results", [])
        except Exception as exc:
            clip_err = f"{type(exc).__name__}: {str(exc)[:150]}"

        # 2) 双副本去重：按物理页 (parse_source_id, page) 合并，保留最高 CLIP 分并记录折叠的副本
        dedup_map: Dict[Tuple[str, int], Dict] = {}
        shadow_dedup_count = 0
        doc_map = self.pack.doc_to_parse_source or DOC_TO_PARSE_SOURCE
        for rank, h in enumerate(clip_raw, 1):
            doc_id = h.get("doc_id", "")
            page = int(h.get("page_no") or 0)
            score = float(h.get("score") or 0.0)
            sid = doc_map.get(doc_id)
            if not sid or page <= 0:
                continue
            key = (sid, page)
            if key in dedup_map:
                shadow_dedup_count += 1
                dedup_map[key]["shadow_docs"].append(doc_id)
                if score > dedup_map[key]["clip_score"]:
                    dedup_map[key]["clip_score"] = score
                    dedup_map[key]["clip_rank"] = rank
            else:
                dedup_map[key] = {
                    "source_id": sid,
                    "page": page,
                    "clip_score": round(score, 4),
                    "clip_rank": rank,
                    "shadow_docs": [doc_id],
                    "pte_score": 0.0,
                    "pte_header": "",
                }

        # 3) OS 页表项（PTE 轻量表头）IDF 加权打分 + CLIP 视觉连续融合重排
        pte = self._build_pte_table()
        terms = _extract_query_terms(targeted_q, self.pack)
        # 计算每个词在 PTE 表头集合中的文档频次 df（IDF 抑制高频泛词如“收缩压/等量交换表”，凸显“酒精/肉类/运动”等高特异词）
        n_docs = max(len(pte), 1)
        df_map: Dict[str, int] = {}
        pte_headers: Dict[Tuple[str, int], str] = {}
        for key, meta in pte.items():
            hdr = f"{meta['title']} {meta['header_summary']}"
            pte_headers[key] = hdr
            for t in terms:
                if t in hdr:
                    df_map[t] = df_map.get(t, 0) + 1

        # 从题干提取引号内的核心实体锚点（如「酒精等量交换表」「肉类等量交换表」），若表头精确命中给予特异加成
        exact_anchors = [m.strip() for m in re.findall(r"[「“\"]([^」”\"]+)[」”\"]", query) if 2 <= len(m.strip()) <= 20]
        pte_scores: Dict[Tuple[str, int], float] = {}
        for key, hdr in pte_headers.items():
            s = 0.0
            for t in terms:
                if t in hdr:
                    df = df_map.get(t, 1)
                    idf = math.log((n_docs + 1.0) / (df + 1.0)) + 0.5
                    s += idf * (1.0 + 0.15 * min(len(t), 8))
            for anc in exact_anchors:
                if anc in hdr:
                    s += 6.0  # 表题/锚点精确字面命中
            if s > 0:
                pte_scores[key] = round(s, 3)

        pte_ranked = sorted(pte_scores.items(), key=lambda x: -x[1])
        # 仅当纯 PTE 候选具有高特异度（得分明显高于泛词基线）时才补入候选池，避免泛词页挤掉 CLIP #1
        for rk, (key, ps) in enumerate(pte_ranked[:4], 1):
            if key not in dedup_map and ps >= 4.0:
                dedup_map[key] = {
                    "source_id": key[0],
                    "page": key[1],
                    "clip_score": 0.28,  # 未入 CLIP Top-8 的纯 PTE 高特异候补页
                    "clip_rank": 99,
                    "shadow_docs": ["PTE_INDEX"],
                    "pte_score": ps,
                    "pte_header": pte[key]["header_summary"],
                }

        max_clip_all = max((c["clip_score"] for c in dedup_map.values() if c["clip_rank"] < 90), default=0.4)
        min_clip_all = min((c["clip_score"] for c in dedup_map.values() if c["clip_rank"] < 90), default=0.2)
        clip_span = max(max_clip_all - min_clip_all, 0.05)

        candidates = []
        for key, cand in dedup_map.items():
            ps = pte_scores.get(key, 0.0)
            cand["pte_score"] = ps
            if key in pte:
                cand["pte_header"] = pte[key]["header_summary"]
            # 视觉连续分（入 CLIP Top-8 者 ∈ [0.35, 1.0]，未入者 0.0）
            if cand["clip_rank"] < 90:
                clip_norm = 0.35 + 0.65 * ((cand["clip_score"] - min_clip_all) / clip_span)
            else:
                clip_norm = 0.0
            # PTE 连续饱和分（按绝对特异度映射，保留 8.25 vs 2.25 的真实分差！泛词低分无法逆袭 CLIP #1）
            pte_norm = min(1.0, ps / 10.0)
            cand["fused_score"] = round(0.42 * clip_norm + 0.58 * pte_norm, 4)
            candidates.append(cand)

        candidates.sort(key=lambda x: (-x["fused_score"], -x["clip_score"]))
        max_clip = max((c["clip_score"] for c in candidates), default=0.0)
        return {
            "layer": "L3_LOCATE",
            "targeted_query": targeted_q,
            "clip_raw_count": len(clip_raw),
            "shadow_copies_deduped": shadow_dedup_count,
            "max_clip_score": round(max_clip, 4),
            "candidates": candidates[:5],
            "error": clip_err,
            "latency_s": round(time.time() - t0, 3),
        }

    def read_l3_page(self, source_id: str, page: int, is_table_hint: bool = False) -> Dict:
        """调用真实 MCP parse_scanned_page(source_id, page) 细读物理页，并执行 E4 v1.1 防乱码质检。"""
        t0 = time.time()
        res = self.mcp.call_tool("parse_scanned_page", {"source_id": source_id, "page": int(page)}, timeout=180)
        text = (res.get("text") or "") if isinstance(res, dict) else ""
        err = res.get("error") if isinstance(res, dict) else "parse_error"
        cached = bool(res.get("cached", False)) if isinstance(res, dict) else False

        zh_ratio, n_digits = _zh_and_digit_stats(text)
        # 复用 E4 v1.1 类型感知乱码熔断判定
        garbled = False
        if not text.strip():
            garbled = True
        elif is_table_hint:
            if zh_ratio < self.cfg.garbage_zh_table and n_digits < self.cfg.garbage_min_digits_table:
                garbled = True
        else:
            if zh_ratio < self.cfg.garbage_zh_text and n_digits < self.cfg.garbage_min_digits_table:
                garbled = True

        return {
            "layer": "L3_PAGE_READ",
            "source_id": source_id,
            "title": self.pack.source_titles.get(source_id, SOURCE_TITLES.get(source_id, source_id)),
            "page": int(page),
            "cached": cached,
            "text": text,
            "chars": len(text),
            "zh_ratio": zh_ratio,
            "n_digits": n_digits,
            "garbled_blocked": garbled,
            "error": err,
            "latency_s": round(time.time() - t0, 3),
        }

    def build_retriever_bus(self, ppr_retriever: Optional[PPRGraphRetriever] = None) -> RetrieverBus:
        """将当前 OS 三级存储总线注册为标准 Haystack 风格 RetrieverBus 插件集合。"""
        bus = RetrieverBus()
        parent = self

        class _L1GraphAdapter:
            capability = RetrieverCapability(
                name="l1_mcp_graph",
                tier="L1",
                modalities=("graph",),
                estimated_cost_ms=40.0,
                supports_fga_pushdown=True,
                description="FastMCP Neo4j 领域图谱白名单检索器（支持 FGA 身份透传）",
            )

            def retrieve(self, query: str, keywords=None, top_k: int = 8, identity=None, **kwargs) -> RetrievalResult:
                raw = parent.fetch_l1_graph(query, keywords=keywords, identity=identity)
                hits = [
                    RetrievalHit(
                        tier="L1",
                        retriever=self.capability.name,
                        text=f"({t['from']}:{t['from_cls']}) -[{t['rel']}]-> ({t['to']}:{t['to_cls']}) {t.get('quote', '')}",
                        score=1.0,
                        metadata=t,
                    )
                    for t in raw.get("triples", [])[:top_k]
                ]
                return RetrievalResult(
                    retriever=self.capability.name,
                    tier="L1",
                    hits=hits,
                    latency_s=raw.get("latency_s", 0.0),
                    error=raw.get("error"),
                    extra={"topic": raw.get("topic"), "fga_policy_applied": raw.get("fga_policy_applied")},
                )

        class _L2TextAdapter:
            capability = RetrieverCapability(
                name="l2_text_and_hot_pool",
                tier="L2",
                modalities=("text",),
                estimated_cost_ms=25.0,
                supports_fga_pushdown=False,
                description="L2 主存文本与 Promote-on-Read 热池统一检索器",
            )

            def retrieve(self, query: str, keywords=None, top_k: int = 8, identity=None, **kwargs) -> RetrievalResult:
                raw = parent.fetch_l2_text(query, keywords=keywords)
                hits = [
                    RetrievalHit(
                        tier="L2",
                        retriever=self.capability.name,
                        source_id=str(c.get("source_id") or ""),
                        page=int(c.get("page") or 0),
                        chunk_id=str(c.get("chunk_id") or ""),
                        text=str(c.get("text") or ""),
                        score=float(c.get("_lex_score") or c.get("bm25_score") or 0.5),
                        metadata={"is_promoted_hot": bool(c.get("is_promoted_hot", False))},
                    )
                    for c in raw.get("chunks", [])[:top_k]
                ]
                return RetrievalResult(
                    retriever=self.capability.name,
                    tier="L2",
                    hits=hits,
                    latency_s=raw.get("latency_s", 0.0),
                    error=raw.get("error"),
                    extra={"keywords": raw.get("keywords"), "n_hot_hits": raw.get("n_hot_hits", 0)},
                )

        bus.register(_L1GraphAdapter())
        bus.register(_L2TextAdapter())
        if ppr_retriever is not None:
            bus.register(ppr_retriever)
        return bus
