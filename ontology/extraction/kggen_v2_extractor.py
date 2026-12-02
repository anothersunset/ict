# -*- coding: utf-8 -*-
"""
方案 E 核心模块：KGGen-v2 三阶段解耦本体抽取器与防塌缩校验器（ontology/extraction/kggen_v2_extractor.py）。

针对历史实体 F1 偏低（去重集语义口径 0.350，关系 0.294）的五大根因诊断与架构重构：
  1. 根治“术语表过度塌缩”Bug：
     - 引入分级术语表 terminology_seed_v2.csv（通过 parent_id 显式区分“严格同义词合并”与“临床上下位保留”）；
     - 废除 v0 validate_candidates.py 中破坏性的子串 contains 强覆写规则（此前会把“家庭血压监测”覆写为“血压监测”、
       把“年度评估”覆写为“随访评估”、把细分人群全塌缩为“成人高血压患者”），改为严格精确同义归一。
  2. KGGen (arXiv:2502.09956) 两阶段解耦抽取范式（零数据泄漏，Few-Shot 仅取自通用/非评测文档场景）：
     - Stage 1（Schema-Guided 细粒度实体与条款抽取）：按 7 大类 + 4 条临床粒度铁律（防塌缩、条款必抽 Recommendation、
       条件细分 Population、高精度零凑数）抽全核心概念；
     - Stage 2（实体锚定关系三元组抽取）：将 Stage 1 实体表作为封闭端点集回喂 LLM，杜绝关系端点漂移并覆盖
       INVOLVES_INDICATOR / INCLUDES_ACTION（含子行为层次）/ TARGETS_FACTOR / APPLIES_TO。
  3. Stage 3（跨 Chunk 精准归一去重 + V1~V6 安全与引文硬校验）：
     - 完整执行 V1 QUOTE-VERIFIABLE、V2 CLASS-WHITELIST、V3 DOMAIN-RANGE、V4 EVIDENCE-REQUIRED、
       V5 SAFE-NO-DOSAGE、V6 SAFE-NO-DIAGNOSIS，确保提分同时零牺牲临床安全性与可追溯性。

安全与工程规范：
  - 全部文件写盘仅用 pathlib.Path.write_text；外呼仅 https + 白名单域名 + allow_redirects=False + trust_env=False；
  - 绝不修改现有 gv0-dev 或旧版 validated_candidates.jsonl。
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
import yaml

ALLOWED_API_HOSTS = {"api.deepseek.com"}
DS_ENDPOINT = "https://api.deepseek.com/v1/chat/completions"
DEFAULT_MAX_WORKERS = 8
MAX_WORKERS_CAP = 12
DEFAULT_HTTP_TIMEOUT = 90
CACHE_PROMPT_VERSION = "kggen_v2_p2"

EXTRACT_CLASSES = [
    "ChronicCondition", "Population", "HealthIndicator",
    "ManagementAction", "OrgRequirement", "Recommendation", "BehaviorFactor",
]
EXTRACT_RELATIONS = [
    "APPLIES_TO", "INVOLVES_INDICATOR", "INCLUDES_ACTION", "TARGETS_FACTOR",
]

# 医疗安全红线正则（与 validate_candidates.py 同源强化）
RE_DOSAGE = re.compile(
    r"\d+(?:\.\d+)?(?:\s*[~\-～]\s*\d+(?:\.\d+)?)?\s*(?:mg|毫克|片|粒|丸|支|单位)(?:\s*(?:qd|bid|tid|qid|每日|每天))?|"
    r"(?:口服|服用|静脉).{0,8}\d+\s*(?:mg|毫克|片)|"
    r"每日\s*\d+\s*次|一天\s*\d+\s*次|"
    r"(?:自行)?(?:停药|换药|加量|减量|调整剂量|调药|增大剂量)",
    re.I,
)
RE_DIAGNOSIS = re.compile(r"(?:已|可)?(?:确诊为|可诊断为|诊断为|临床诊断为)")
RE_PUNCT = re.compile(r"[\s，。；：、（）“”\"'‘’()\[\]【】《》\-—·,;:.!?！？]")


def resolve_root() -> Path:
    env_r = os.environ.get("HTN_AGENT_ROOT", "").strip()
    if env_r and Path(env_r).exists():
        return Path(env_r).resolve()
    here = Path(__file__).resolve().parent.parent.parent
    if (here / "deployment").exists():
        return here
    for cand in (Path("/workspace"), Path("/app"), Path("/root/htn-agent")):
        if cand.exists():
            return cand
    return here


PROJECT_ROOT = resolve_root()


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def norm_quote(s: str) -> str:
    return RE_PUNCT.sub("", s or "")


def _partial_match(quote_n: str, chunk_n: str, win: int = 8, ratio: float = 0.72) -> bool:
    if len(quote_n) < win:
        return False
    frags = [quote_n[i:i + win] for i in range(0, len(quote_n) - win + 1, 2)]
    if not frags:
        return False
    hit = sum(1 for f in frags if f in chunk_n)
    return (hit / len(frags)) >= ratio


def read_ds_key(root: Path = PROJECT_ROOT) -> str:
    val = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if val:
        return val
    env_p = root / "deployment" / ".env"
    if env_p.exists():
        for ln in env_p.read_text(encoding="utf-8").splitlines():
            if ln.startswith("DEEPSEEK_API_KEY="):
                return ln.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def check_https_host(url: str) -> str:
    p = urlparse(url)
    if p.scheme != "https" or p.hostname not in ALLOWED_API_HOSTS:
        raise ValueError(f"Forbidden outbound endpoint: {url}")
    return url


def resolve_max_workers(max_workers: Optional[int] = None, default: int = DEFAULT_MAX_WORKERS) -> int:
    """解析并限幅并发 worker 数（优先显式传参，其次环境变量 KGGEN_MAX_WORKERS，默认 8，上限 12）。"""
    if max_workers is not None:
        val = int(max_workers)
    else:
        env_w = os.environ.get("KGGEN_MAX_WORKERS", "").strip()
        val = int(env_w) if env_w.isdigit() else int(default)
    return max(1, min(val, MAX_WORKERS_CAP))


def _latency_quantiles(latencies: List[float]) -> Dict[str, float]:
    if not latencies:
        return {"latency_p50_s": 0.0, "latency_p95_s": 0.0, "latency_max_s": 0.0}
    s = sorted(float(x) for x in latencies)
    n = len(s)
    p50 = s[n // 2] if n % 2 == 1 else (s[n // 2 - 1] + s[n // 2]) / 2.0
    p95_idx = min(n - 1, max(0, int(0.95 * (n - 1))))
    return {
        "latency_p50_s": round(p50, 3),
        "latency_p95_s": round(s[p95_idx], 3),
        "latency_max_s": round(s[-1], 3),
    }


def _try_repair_truncated_json(raw: str) -> Optional[Dict[str, Any]]:
    """当输出在数组尾部因 max_tokens 被截断时，从顶层数组字段中抢救已完整闭合的 JSON 对象。"""
    t = (raw or "").strip()
    if not t:
        return None
    if "```" in t:
        m = re.search(r"```(?:json)?\s*([\s\S]*?)(?:```|$)", t, re.I)
        if m:
            t = m.group(1).strip()
    try:
        parsed = parse_llm_json(t)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    recovered: Dict[str, List[Dict[str, Any]]] = {}
    for key in ("entities", "relations", "merge_into", "prune"):
        m_arr = re.search(rf'"{key}"\s*:\s*\[', t)
        if not m_arr:
            continue
        pos = m_arr.end()
        items: List[Dict[str, Any]] = []
        n = len(t)
        in_str = False
        esc = False
        depth = 0
        obj_start = -1
        while pos < n:
            ch = t[pos]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    if depth == 0:
                        obj_start = pos
                    depth += 1
                elif ch == "}":
                    if depth > 0:
                        depth -= 1
                        if depth == 0 and obj_start != -1:
                            snippet = t[obj_start : pos + 1]
                            try:
                                obj = json.loads(snippet)
                                if isinstance(obj, dict):
                                    items.append(obj)
                            except Exception:
                                pass
                            obj_start = -1
                elif ch == "]" and depth == 0:
                    break
            pos += 1
        if items:
            recovered[key] = items
    return recovered if recovered else None


def _split_chunk_for_fallback(chunk: Dict[str, Any]) -> List[Dict[str, Any]]:
    """按句末标点或换行符将过长 chunk 二分，供截断/JSON失败时自动降级拆块重试。"""
    txt = (chunk.get("text") or "").strip()
    n = len(txt)
    if n < 60:
        return [chunk]
    mid = n // 2
    lo = int(n * 0.30)
    hi = int(n * 0.70)
    best_split = -1
    best_dist = n
    for idx in range(lo, hi):
        if txt[idx] in ("\n", "。", "；", ".", ";"):
            dist = abs(idx - mid)
            if dist < best_dist:
                best_dist = dist
                best_split = idx + 1
    if best_split <= 0 or best_split >= n - 10:
        best_split = mid
    p1 = txt[:best_split].strip()
    p2 = txt[best_split:].strip()
    parts: List[Dict[str, Any]] = []
    for p in (p1, p2):
        if p:
            sub = dict(chunk)
            sub["text"] = p
            parts.append(sub)
    return parts or [chunk]


def parse_llm_json(raw: str) -> Dict[str, Any]:
    t = (raw or "").strip()
    if "```" in t:
        m = re.search(r"```(?:json)?\s*([\s\S]*?)```", t, re.I)
        if m:
            t = m.group(1).strip()
    start = t.find("{")
    end = t.rfind("}")
    if start != -1 and end != -1 and end > start:
        t = t[start:end + 1]
    return json.loads(t)


def load_terms_v2(root: Path = PROJECT_ROOT) -> Tuple[Dict[str, Tuple[str, str, str]], str]:
    """加载分级防塌缩术语表 v2：仅严格精确同义词映射，返回 (exact_map, prompt_desc)。"""
    p = root / "ontology" / "schema" / "terminology_seed_v2.csv"
    exact_map: Dict[str, Tuple[str, str, str]] = {}
    lines: List[str] = []
    for r in csv.DictReader(p.read_text(encoding="utf-8-sig").splitlines()):
        cid = r["canonical_id"].strip()
        czh = r["canonical_zh"].strip()
        cls = r["class"].strip()
        parent = (r.get("parent_id") or "").strip()
        aliases = [a.strip() for a in (r.get("aliases") or "").split(";") if a.strip()]
        for nm in [czh] + aliases:
            k = norm_ws(nm)
            if k and k not in exact_map:
                exact_map[k] = (cid, czh, cls)
        tag = f"独立子概念(上位:{parent})" if parent else "基础规范名"
        al_str = f"，仅限同义词: {';'.join(aliases)}" if aliases else ""
        lines.append(f"- {czh} [{cls} · {tag}{al_str}]")
    return exact_map, "\n".join(lines)


def load_terms_v0(root: Path = PROJECT_ROOT) -> Tuple[Dict[str, Tuple[str, str, str]], str]:
    """加载旧版 v0 术语表（仅供 Arm 1 纯换模型消融对照使用）。"""
    p = root / "ontology" / "schema" / "terminology_seed.csv"
    mapping: Dict[str, Tuple[str, str, str]] = {}
    rows_str: List[str] = []
    for r in csv.DictReader(p.read_text(encoding="utf-8-sig").splitlines()):
        names = [r["canonical_zh"]] + [a.strip() for a in r["aliases"].split(";") if a.strip()]
        for n in names:
            k = norm_ws(n)
            if k and k not in mapping:
                mapping[k] = (r["canonical_id"], r["canonical_zh"], r["class"])
        rows_str.append(f"{r['canonical_zh']}（{r['class']}，别名: {r['aliases']}）")
    return mapping, "；".join(rows_str)


# ------------------------------------------------------------------
# Stage 1 & Stage 2 提示词（零数据泄漏：Few-Shot 仅使用食养/运动通用示范，不含任何 SRC-001 评测章内容）
# ------------------------------------------------------------------
STAGE1_SYSTEM = """你是顶级临床医学知识图谱工程师，执行 KGGen-v2 第一阶段【细粒度临床实体与条款抽取】。
严守 5 条铁律：
1. 【防过度塌缩】：仅对拼写/简称完全等价的同义词使用规范名（如 SBP→收缩压、BMI值→体质指数）；严禁把细粒度临床概念塌缩成上位泛称（如具体监测方式、细分人群、特定评估或指导行为必须保留其精确名称）。
2. 【条款抽为 Recommendation】：原文中带有明确操作规范、前置准备、频率周期、条件清单或安全红线的可复用指南条款，必须提炼为简洁命名的 Recommendation 实体（名称 4~12 字概括条款主题，如“限盐膳食建议”“运动前血压红线”“高龄老年人降压目标”），并将原文整条规定放入 quote。
3. 【细分人群保留】：原文若明确限定了具体亚人群（如某达标/未达标组、某年龄段、特殊生理期、绝经后女性/骨松高危/特定并发症患者），必须抽为该细分 Population，严禁泛化改写为泛人群（如“成人高血压患者”或“一般人群”）。
4. 【高精度零凑数】：只抽取本片段明确表达的高价值医学本体概念；禁止抽取泛泛过渡语、标准号/起草人、或与本片段已有实体语义重复的同义表述；禁止抽取具体药物剂量/处方指令（SAFE-NO-DOSAGE）及个体确诊结论（SAFE-NO-DIAGNOSIS）。
5. 【逐字引文与纯 JSON】：每条实体必须附带逐字摘自原文的 quote（不得改写增删字词），只输出合法 JSON。"""

STAGE1_FEW_SHOT = """【通用示范（来源于食养/运动场景，非待测文档）】
示范原文：“成人高血压患者应控制腰围（男性<90cm、女性<85cm），每日食盐逐步降至<5g。开展规律有氧运动前须评估血压，静息血压>180/110mmHg时应暂缓运动；80岁及以上高龄老年人降压应平稳。”
示范输出：
{
  "entities": [
    {"cls": "HealthIndicator", "name": "腰围", "props": {"unit": "cm"}, "quote": "控制腰围（男性<90cm、女性<85cm）", "confidence": 0.96},
    {"cls": "BehaviorFactor", "name": "高盐饮食", "props": {"category": "膳食"}, "quote": "每日食盐逐步降至<5g", "confidence": 0.95},
    {"cls": "ManagementAction", "name": "有氧运动指导", "props": {}, "quote": "开展规律有氧运动前须评估血压", "confidence": 0.92},
    {"cls": "Recommendation", "name": "限盐与腰围控制建议", "props": {"text": "男性腰围<90cm、女性<85cm，每日食盐<5g"}, "quote": "控制腰围（男性<90cm、女性<85cm），每日食盐逐步降至<5g", "confidence": 0.95},
    {"cls": "Recommendation", "name": "运动前血压安全红线", "props": {"restriction": "静息血压>180/110mmHg暂缓运动"}, "quote": "静息血压>180/110mmHg时应暂缓运动", "confidence": 0.97},
    {"cls": "Population", "name": "80岁及以上高龄老年人", "props": {}, "quote": "80岁及以上高龄老年人降压应平稳", "confidence": 0.95}
  ]
}"""

STAGE2_SYSTEM = """你是顶级临床医学知识图谱工程师，执行 KGGen-v2 第二阶段【实体锚定关系三元组抽取】。
严守 4 条铁律：
1. 【封闭端点集约束】：所有关系的 from 和 to 必须严格从给定的【已抽取实体清单】中逐字选取（允许使用清单中给出的慢性病 ChronicCondition 作为 INCLUDES_ACTION 起点），严禁自造清单外的实体名。
2. 【Domain → Range 严苛对齐】：
   - INVOLVES_INDICATOR: ManagementAction → HealthIndicator（某管理行为测量或涉及某健康指标）
   - INCLUDES_ACTION: ChronicCondition 或 ManagementAction → ManagementAction（慢病包含核心管理行为，或上级管理行为包含下级子行为）
   - TARGETS_FACTOR: Recommendation 或 ManagementAction → BehaviorFactor（指导/建议针对某可干预行为因素）
   - APPLIES_TO: Recommendation 或 ManagementAction → Population（建议或行为明确适用于某细分人群；仅在原文有依据时连边）
3. 【忠实原文与高精度】：仅抽取原文明确支持的直接临床关系，每条附带逐字摘自原文的 quote；不臆造弱相关边。
4. 只输出合法 JSON，不输出解释文字。"""


class DeepSeekExtractorClient:
    """带线程隔离 Session、锁保护计量、JSON 截断自愈与 SSRF 边界校验的 DeepSeek HTTP 客户端。"""

    def __init__(self, root: Path = PROJECT_ROOT, model: str = "deepseek-flash", default_timeout: int = DEFAULT_HTTP_TIMEOUT):
        self.key = read_ds_key(root)
        self.model = model
        self.url = check_https_host(DS_ENDPOINT)
        self.default_timeout = int(default_timeout)
        self._local = threading.local()
        self._lock = threading.Lock()
        self.total_calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def _get_session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.trust_env = False
            self._local.session = sess
        return sess

    def chat_json(
        self,
        system: str,
        user: str,
        max_tokens: int = 4096,
        temperature: float = 0.1,
        timeout: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not self.key:
            raise RuntimeError("DEEPSEEK_API_KEY not found in env or deployment/.env")
        cur_max = max(int(max_tokens), 3600)
        eff_timeout = int(timeout or self.default_timeout)
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                with self._lock:
                    self.total_calls += 1
                payload: Dict[str, Any] = {
                    "model": self.model,
                    "temperature": temperature,
                    "max_tokens": cur_max,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                }
                if "flash" in (self.model or "").lower():
                    payload["thinking"] = {"type": "disabled"}
                r = self._get_session().post(
                    self.url,
                    headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
                    json=payload,
                    timeout=eff_timeout,
                    allow_redirects=False,
                )
                r.raise_for_status()
                body = r.json()
                usage = body.get("usage") or {}
                with self._lock:
                    self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
                    self.completion_tokens += int(usage.get("completion_tokens") or 0)
                choice = body["choices"][0]
                content = (choice.get("message") or {}).get("content") or ""
                finish_reason = choice.get("finish_reason") or ""
                if finish_reason == "length":
                    repaired = _try_repair_truncated_json(content) if content.strip() else None
                    if repaired is not None:
                        return repaired
                    cur_max = min(cur_max + 2048, 8192)
                    last_err = RuntimeError(f"truncated finish_reason=length at max_tokens={cur_max}")
                    continue
                if not content.strip():
                    last_err = RuntimeError("empty_response_content")
                    continue
                try:
                    return parse_llm_json(content)
                except Exception as parse_exc:
                    repaired = _try_repair_truncated_json(content)
                    if repaired is not None:
                        return repaired
                    raise parse_exc
            except Exception as exc:
                last_err = exc
                cur_max = min(cur_max + 2048, 8192)
                time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"DeepSeek JSON call failed after 3 attempts (truncated={ 'length' in str(last_err) or 'JSON' in str(last_err) }): {last_err}")


def load_active_kg_anchors(
    root: Path = PROJECT_ROOT,
    graph_version: Optional[str] = None,
    use_neo4j: bool = True,
) -> List[Dict[str, str]]:
    """
    加载当前活跃知识图谱的已审定实体锚点（供 V2 KG-Aware EL 抽取反哺使用）：
      1. 优先读取 Neo4j 活跃版本中的非 rejected 领域实体；
      2. 叠加持久化聚类表 entity_clusters.json 与 terminology_seed_v2.csv；
      3. 无 Neo4j 连通时自动优雅退化至本地词表 + 聚类表，绝不阻塞离线运行。
    """
    anchors: Dict[Tuple[str, str], Dict[str, str]] = {}

    # 1) 本地分级术语表
    seed_p = root / "ontology" / "schema" / "terminology_seed_v2.csv"
    if seed_p.exists():
        for r in csv.DictReader(seed_p.read_text(encoding="utf-8-sig").splitlines()):
            cls = (r.get("class") or "").strip()
            nm = (r.get("canonical_zh") or "").strip()
            if cls in EXTRACT_CLASSES and nm:
                anchors[(cls, norm_ws(nm))] = {
                    "cls": cls,
                    "name": nm,
                    "source": "terminology_v2",
                    "aliases": (r.get("aliases") or "").strip(),
                }

    # 2) 本地持久化聚类表
    clu_p = root / "ontology" / "state" / "entity_clusters.json"
    if clu_p.exists():
        try:
            clu_data = json.loads(clu_p.read_text(encoding="utf-8"))
            for c in (clu_data.get("clusters") or []):
                cls = (c.get("cls") or "").strip()
                nm = (c.get("canonical_name") or "").strip()
                if cls in EXTRACT_CLASSES and nm:
                    anchors.setdefault((cls, norm_ws(nm)), {
                        "cls": cls,
                        "name": nm,
                        "source": "cluster_store",
                        "aliases": ";".join(c.get("aliases") or []),
                    })
        except Exception:
            pass

    # 3) 活跃 Neo4j 图谱（安全只读，失败自动退化）
    if use_neo4j:
        try:
            ptr_p = root / "graph" / "neo4j" / "active_graph_version.json"
            gv = graph_version
            if not gv and ptr_p.exists():
                gv = (json.loads(ptr_p.read_text(encoding="utf-8")).get("active_version") or "gv1-rc2")
            gv = gv or "gv1-rc2"
            from graph.neo4j.bitemporal_evolution import Neo4jHttpClient
            db = Neo4jHttpClient(root)
            rows = db.run(
                "MATCH (n) WHERE n.graph_version = $gv "
                "AND coalesce(n.review_status, '') <> 'rejected_v1' "
                "AND any(lb IN labels(n) WHERE lb IN $cls_list) "
                "RETURN labels(n)[0] AS cls, n.name AS name LIMIT 400",
                {"gv": gv, "cls_list": EXTRACT_CLASSES},
            )
            for r in rows:
                cls = (r.get("cls") or "").strip()
                nm = (r.get("name") or "").strip()
                if cls in EXTRACT_CLASSES and nm and 2 <= len(nm) <= 28:
                    anchors.setdefault((cls, norm_ws(nm)), {
                        "cls": cls,
                        "name": nm,
                        "source": f"neo4j:{gv}",
                        "aliases": "",
                    })
        except Exception:
            pass

    return list(anchors.values())


def retrieve_chunk_anchors(
    chunk_text: str,
    anchors: List[Dict[str, str]],
    top_k: int = 15,
) -> List[Dict[str, str]]:
    """按精确子串命中 + 2-gram 重叠快速为当前 chunk 召回 Top-K 相关既有图谱锚点。"""
    t_norm = norm_ws(chunk_text)
    if not t_norm or not anchors:
        return []
    t_bi = {t_norm[i:i + 2] for i in range(len(t_norm) - 1)} if len(t_norm) >= 2 else set()
    scored: List[Tuple[float, int, Dict[str, str]]] = []
    for a in anchors:
        nm = norm_ws(a.get("name") or "")
        if len(nm) < 2:
            continue
        score = 0.0
        if nm in t_norm:
            score += 3.0 + min(len(nm), 10) * 0.1
        aliases = [norm_ws(x) for x in (a.get("aliases") or "").split(";") if len(norm_ws(x)) >= 2]
        if any(al in t_norm for al in aliases):
            score += 2.5
        a_bi = {nm[i:i + 2] for i in range(len(nm) - 1)}
        if a_bi and t_bi:
            score += 1.5 * (len(a_bi & t_bi) / len(a_bi))
        if score >= 0.8:
            # 词表/聚类锚点略优先于杂项实体
            prio = 0 if a.get("source") in ("terminology_v2", "cluster_store") else 1
            scored.append((-score, prio, a))
    scored.sort(key=lambda x: (x[0], x[1], x[2]["name"]))
    return [x[2] for x in scored[:top_k]]


def _build_stage1_prompt(
    chunk: Dict[str, Any],
    schema: Dict[str, Any],
    terms_desc: str,
    kg_anchors: Optional[List[Dict[str, str]]] = None,
) -> str:
    cls_lines = [
        f"- {c}（{schema['classes'][c]['label']}）: {schema['classes'][c].get('notes') or ', '.join(schema['classes'][c]['props'].keys())}"
        for c in EXTRACT_CLASSES
    ]
    anchor_block = ""
    if kg_anchors:
        a_lines = [f"- {a['name']} ({a['cls']})" for a in kg_anchors]
        anchor_block = (
            "【当前活跃图谱相关已有锚点（KG-Aware EL 协同：若原文概念与以下锚点完全等价则优先复用其精确名；"
            "若属新细分概念或未覆盖概念请保留原文精确名并设 is_emergent=true）】\n"
            + "\n".join(a_lines)
            + "\n\n"
        )
    ctx_extra = ""
    if chunk.get("section_path"):
        ctx_extra += f", section_path={chunk['section_path']}"
    prev_line = f"【前文上下文摘要（仅用于消解“上述患者/该项检查”类指代，不可从此摘引文）】\n{chunk['prev_context']}\n\n" if chunk.get("prev_context") else ""
    return (
        "【本体 7 大类别白名单】\n" + "\n".join(cls_lines) + "\n\n"
        "【分级防塌缩术语参考表（仅限精确同义词归一，绝不可将子概念塌缩成父概念）】\n" + terms_desc + "\n\n"
        + anchor_block
        + STAGE1_FEW_SHOT + "\n\n"
        + prev_line
        + f"【待抽取原文片段】（chunk_id={chunk['chunk_id']}, page={chunk['page']}, section={chunk.get('section_no','')} {chunk.get('section_title','')}{ctx_extra}）\n"
        + f"{chunk['text']}\n\n"
        + "【输出 JSON 格式】\n"
        + '{"entities": [{"cls": "类别名", "name": "实体精确名", "props": {}, "quote": "原文逐字片段", "confidence": 0.9, "is_emergent": false}]}\n'
        + '若该片段仅为标题或无实质临床内容，输出 {"entities": []}。'
    )


def _build_stage2_prompt(
    chunk: Dict[str, Any],
    entities: List[Dict[str, Any]],
    extra_conditions: Optional[List[str]] = None,
) -> str:
    ent_lines = [f"- [{e['cls']}] {e['name']}" for e in entities]
    present_cc = {e["name"] for e in entities if e["cls"] == "ChronicCondition"}
    ch_text = norm_ws(chunk.get("text") or "")
    for cond_name in (extra_conditions or ["高血压"]):
        if cond_name not in present_cc and norm_ws(cond_name) in ch_text:
            ent_lines.insert(0, f"- [ChronicCondition] {cond_name} (领域主题锚点，仅当原文管理行为明确归属该疾病时使用)")
            present_cc.add(cond_name)
    if "高血压" not in present_cc and not any(e["cls"] == "ChronicCondition" for e in entities):
        ent_lines.insert(0, "- [ChronicCondition] 高血压 (文档全局主题锚点，仅当原文管理行为归属高血压管理时使用)")
    domain_range_guard = (
        "【合法 [Domain类别] → [Range类别] 端点白名单（违反将被直接拦截丢弃）】\n"
        "- INVOLVES_INDICATOR: from=[ManagementAction] → to=[HealthIndicator]\n"
        "- INCLUDES_ACTION: from=[ChronicCondition|ManagementAction] → to=[ManagementAction]\n"
        "- TARGETS_FACTOR: from=[Recommendation|ManagementAction] → to=[BehaviorFactor]\n"
        "- APPLIES_TO: from=[Recommendation|ManagementAction] → to=[Population]\n"
        "严禁将 Recommendation 连向 HealthIndicator，严禁将 HealthIndicator 或 BehaviorFactor 作为 from 起点！\n\n"
    )
    return (
        "【已抽取实体清单（from/to 必须严格选取下方实体精确名，并核对其 [类别] 标签）】\n" + "\n".join(ent_lines) + "\n\n"
        + domain_range_guard
        + f"【原文片段】（chunk_id={chunk['chunk_id']}, page={chunk['page']}, section={chunk.get('section_no','')} {chunk.get('section_title','')}）\n"
        + f"{chunk['text']}\n\n"
        + "【输出 JSON 格式】\n"
        + '{"relations": [{"type": "关系类型", "from": "起点实体精确名", "to": "终点实体精确名", "condition_note": "适用条件或空", "quote": "原文逐字片段", "confidence": 0.9}]}\n'
        + '若无明确直接关系，输出 {"relations": []}。'
    )


def validate_and_dedup_v2(
    raw_candidates: List[Dict[str, Any]],
    chunks_by_id: Dict[str, Dict[str, Any]],
    schema: Dict[str, Any],
    exact_terms: Dict[str, Tuple[str, str, str]],
    corpus_text: str = "",
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Stage 3：严格防塌缩归一 + V1~V6 硬核验 + 跨 Chunk 精准去重。
    关键改进：
      - N1 仅允许严格精确同义词映射（彻底废除 v0 误杀子概念的 contains 子串覆写）；
      - V3 INCLUDES_ACTION 同时支持 ChronicCondition→ManagementAction 与 ManagementAction→ManagementAction 子行为分解；
      - 关系两端同步按 exact_terms 规范化，保证端点与实体集无缝闭环。
    """
    # Step 1: 清洗与精确同义词归一 + 注册实体类
    ent_cls_map: Dict[str, set] = {}
    normalized: List[Dict[str, Any]] = []
    n_canon = 0

    for c in raw_candidates:
        row = dict(c)
        for sf in ("name", "quote", "condition_note", "from", "to", "rel_type", "cls", "chunk_id", "section_no", "source_id"):
            if sf in row and row[sf] is None:
                row[sf] = ""
        if row.get("props") is None:
            row["props"] = {}

        if row["kind"] == "entity":
            raw_nm = (row.get("name") or "").strip()
            k = norm_ws(raw_nm)
            if k in exact_terms:
                cid, czh, _tcls = exact_terms[k]
                row["canonical_id"] = cid
                row["canonical_name"] = czh
                row["term_match"] = "exact_v2"
                n_canon += 1
            else:
                row["canonical_id"] = ""
                row["canonical_name"] = ""
                row["term_match"] = ""
            eff_nm = row["canonical_name"] or raw_nm
            if row.get("cls") and eff_nm:
                ent_cls_map.setdefault(norm_ws(eff_nm), set()).add(row["cls"])
                ent_cls_map.setdefault(norm_ws(raw_nm), set()).add(row["cls"])
        else:
            # 关系端点同步做精确同义归一（防止“随访评估”与“随访管理”断链）
            for ep in ("from", "to"):
                ep_val = (row.get(ep) or "").strip()
                k_ep = norm_ws(ep_val)
                if k_ep in exact_terms:
                    row[ep] = exact_terms[k_ep][1]
        normalized.append(row)

    # 术语表回退类型表（用于顶层锚点“高血压”等跨 chunk 端点）
    term_cls_map = {k: v[2] for k, v in exact_terms.items()}

    # Step 2: V1~V6 逐条校验
    validated: List[Dict[str, Any]] = []
    stats = {"pass": 0, "warn": 0, "blocked": 0}
    flag_counts: Dict[str, int] = {}

    for row in normalized:
        flags: List[str] = []
        notes: List[str] = []

        # 语义面（V5/V6 安全红线检测）
        if row["kind"] == "entity":
            semantic = " ".join([row.get("name", ""), row.get("canonical_name", "")] + [str(v) for v in row["props"].values()])
        else:
            semantic = " ".join([row.get("from", ""), row.get("to", ""), row.get("condition_note", "")])

        full_sem = semantic + " " + (row.get("quote") or "")
        is_nutrition = bool(re.search(r"(元素钙|膳食钙|食盐|钠盐|膳食钠)", full_sem)) and not bool(
            re.search(r"(阿仑膦酸|唑来膦酸|地舒单抗|甲氨蝶呤|来氟米特|氨氯地平|硝苯地平|二甲双胍|胰岛素|阿托伐他汀|布洛芬|塞来昔布)", full_sem)
        )
        m_dosage = RE_DOSAGE.search(semantic)
        is_negated_safety = False
        if m_dosage:
            pre_win = semantic[max(0, m_dosage.start() - 16):m_dosage.start()]
            if re.search(r"(严禁|切勿|切忌|绝不可|不得|禁止|不要|不|避免)", pre_win):
                is_negated_safety = True
        if m_dosage and not is_nutrition and not is_negated_safety:
            flags.append("SAFE-NO-DOSAGE")
        m_diag = RE_DIAGNOSIS.search(semantic)
        if m_diag and not re.search(r"(不|禁止|严禁|切勿|标准)", semantic[max(0, m_diag.start() - 10):m_diag.end() + 6]):
            flags.append("SAFE-NO-DIAGNOSIS")

        # V2 类别白名单
        if row["kind"] == "entity" and row.get("cls") not in schema["classes"]:
            flags.append("CLASS-UNKNOWN")

        # V1 逐字引文核验
        q_n = norm_quote(row.get("quote", ""))
        src_ch = chunks_by_id.get(row.get("chunk_id", ""))
        if not q_n:
            flags.append("QUOTE-MISSING")
        elif not src_ch:
            flags.append("CHUNK-NOT-FOUND")
        else:
            ch_n = norm_quote(src_ch.get("text", ""))
            if q_n not in ch_n:
                if len(q_n) >= 6 and corpus_text and q_n in norm_quote(corpus_text):
                    flags.append("QUOTE-ELSEWHERE")
                elif _partial_match(q_n, ch_n):
                    flags.append("QUOTE-PARTIAL")
                else:
                    flags.append("QUOTE-NOT-IN-CHUNK")

        # V4 关键类证据必填
        if row["kind"] == "entity" and row.get("cls") in ("Recommendation", "OrgRequirement", "ManagementAction"):
            if not q_n:
                flags.append("EVIDENCE-REQUIRED")

        # V3 关系 Domain → Range（支持 INCLUDES_ACTION 子行为分解）
        if row["kind"] == "relation":
            rt = row.get("rel_type", "")
            if rt not in schema["relations"]:
                flags.append("REL-UNKNOWN")
            else:
                d_def = schema["relations"][rt]
                allowed_domain = set(d_def["domain"])
                if rt == "INCLUDES_ACTION":
                    allowed_domain.add("ManagementAction")
                allowed_range = set(d_def["range"])

                fk = norm_ws(row.get("from", ""))
                tk = norm_ws(row.get("to", ""))
                f_cls = set(ent_cls_map.get(fk, set()))
                t_cls = set(ent_cls_map.get(tk, set()))
                if not f_cls and fk in term_cls_map:
                    f_cls = {term_cls_map[fk]}
                if not t_cls and tk in term_cls_map:
                    t_cls = {term_cls_map[tk]}

                if not f_cls or not t_cls:
                    notes.append("endpoint_type_unresolved")
                else:
                    if not (allowed_domain & f_cls):
                        flags.append("DOMAIN-MISMATCH")
                    if not (allowed_range & t_cls):
                        flags.append("RANGE-MISMATCH")

        hard_block = any(
            f in flags for f in (
                "SAFE-NO-DOSAGE", "SAFE-NO-DIAGNOSIS", "CLASS-UNKNOWN",
                "REL-UNKNOWN", "DOMAIN-MISMATCH", "RANGE-MISMATCH",
                "QUOTE-NOT-IN-CHUNK", "EVIDENCE-REQUIRED",
            )
        )
        if hard_block:
            status = "blocked"
        elif flags:
            status = "warn"
        else:
            status = "pass"

        stats[status] += 1
        for f in flags:
            flag_counts[f] = flag_counts.get(f, 0) + 1
        row["validation_flags"] = flags
        row["notes"] = notes
        row["status"] = status
        validated.append(row)

    # Step 3: 跨 Chunk 去重（仅对 pass/warn 生效，保留最高置信度条目；同时防“高血压”顶层重复）
    dedup_pass: List[Dict[str, Any]] = []
    seen_keys: Dict[Tuple, int] = {}
    for row in validated:
        if row["status"] != "pass":
            continue
        if row["kind"] == "entity":
            eff_name = (row.get("canonical_name") or row.get("name") or "").strip()
            key = ("entity", row.get("cls", ""), norm_ws(eff_name))
        else:
            key = ("relation", row.get("rel_type", ""), norm_ws(row.get("from", "")), norm_ws(row.get("to", "")))
        if key in seen_keys:
            idx = seen_keys[key]
            if float(row.get("confidence") or 0) > float(dedup_pass[idx].get("confidence") or 0):
                dedup_pass[idx] = row
        else:
            seen_keys[key] = len(dedup_pass)
            dedup_pass.append(row)

    report = {
        "n_raw": len(raw_candidates),
        "status_counts": stats,
        "flag_counts": flag_counts,
        "n_exact_canonical": n_canon,
        "n_dedup_pass_total": len(dedup_pass),
        "n_dedup_pass_entities": sum(1 for r in dedup_pass if r["kind"] == "entity"),
        "n_dedup_pass_relations": sum(1 for r in dedup_pass if r["kind"] == "relation"),
    }
    return dedup_pass, {"all_validated": validated, "summary": report}


def extract_chunks_kggen_v2(
    chunks: List[Dict[str, Any]],
    root: Path = PROJECT_ROOT,
    max_workers: Optional[int] = None,
    model: str = "deepseek-flash",
    kg_aware_el: bool = False,
    top_k_anchors: int = 15,
    anchors_override: Optional[List[Dict[str, str]]] = None,
    use_cache: bool = True,
    cache_dir: Optional[Path] = None,
    client_override: Optional[Any] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """对给定 chunk 列表执行完整 KGGen-v2 三阶段抽取与校验（支持内容哈希缓存、并发乱序保序回填与拆块自愈）。"""
    from ontology.common import content_fingerprint, soft_semantic_key

    t0 = time.time()
    eff_workers = resolve_max_workers(max_workers)
    schema = yaml.safe_load((root / "ontology" / "schema" / "ontology_schema.yaml").read_text(encoding="utf-8"))
    exact_terms, terms_desc = load_terms_v2(root)
    known_conditions = sorted(
        {v[1] for v in exact_terms.values() if v[2] == "ChronicCondition"}
        | {"高血压", "骨质疏松症", "骨关节炎", "类风湿关节炎", "强直性脊柱炎"},
        key=lambda x: -len(x),
    )
    client = client_override if client_override is not None else DeepSeekExtractorClient(root=root, model=model)

    anchors_pool: List[Dict[str, str]] = []
    if kg_aware_el:
        anchors_pool = list(anchors_override) if anchors_override is not None else load_active_kg_anchors(root)
    anchor_keys = {(a["cls"], norm_ws(a["name"])) for a in anchors_pool}

    # 跳过纯标题碎片（<15字符）
    valid_chunks = [c for c in chunks if len((c.get("text") or "").strip()) >= 15]
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    corpus_text = "\n".join(c.get("text", "") for c in chunks)

    eff_cache_dir: Optional[Path] = None
    if use_cache:
        eff_cache_dir = cache_dir if cache_dir is not None else (root / "ontology" / "state" / "extract_cache")
        eff_cache_dir.mkdir(parents=True, exist_ok=True)
    schema_sha = hashlib.sha256((root / "ontology" / "schema" / "ontology_schema.yaml").read_bytes()).hexdigest()[:12]
    terms_sha = hashlib.sha256((root / "ontology" / "schema" / "terminology_seed_v2.csv").read_bytes()).hexdigest()[:12]

    def _run_stage12_single(sub_ch: Dict[str, Any], ch_anchors: Optional[List[Dict[str, str]]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        s1_prompt = _build_stage1_prompt(sub_ch, schema, terms_desc, kg_anchors=ch_anchors)
        s1_data = client.chat_json(STAGE1_SYSTEM, s1_prompt, max_tokens=4096)
        ents_out = s1_data.get("entities") or []
        rels_out: List[Dict[str, Any]] = []
        if ents_out:
            s2_prompt = _build_stage2_prompt(sub_ch, ents_out, extra_conditions=known_conditions)
            s2_data = client.chat_json(STAGE2_SYSTEM, s2_prompt, max_tokens=4096)
            rels_out = s2_data.get("relations") or []
        return ents_out, rels_out

    def process_one(ch: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]], Optional[str], float, bool, bool]:
        t_ch = time.time()
        cid = ch["chunk_id"]
        ch_anchors = retrieve_chunk_anchors(ch.get("text", ""), anchors_pool, top_k=top_k_anchors) if kg_aware_el else None
        cache_path: Optional[Path] = None
        if eff_cache_dir is not None:
            key_obj = {
                "v": CACHE_PROMPT_VERSION,
                "model": model,
                "kg_aware_el": kg_aware_el,
                "schema_sha": schema_sha,
                "terms_sha": terms_sha,
                "chunk_id": cid,
                "section_no": ch.get("section_no") or "",
                "section_title": ch.get("section_title") or "",
                "section_path": ch.get("section_path") or "",
                "prev_context": ch.get("prev_context") or "",
                "text": ch.get("text") or "",
                "anchors": sorted((a["cls"], a["name"]) for a in (ch_anchors or [])),
            }
            ckey = hashlib.sha256(json.dumps(key_obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]
            cache_path = eff_cache_dir / f"{ckey}.json"
            if cache_path.exists():
                try:
                    cached = json.loads(cache_path.read_text(encoding="utf-8"))
                    if isinstance(cached, dict) and "entities" in cached and "relations" in cached:
                        return cid, cached["entities"], cached["relations"], None, round(time.time() - t_ch, 3), True, False
                except Exception:
                    pass

        used_split = False
        try:
            try:
                ents, rels = _run_stage12_single(ch, ch_anchors)
            except Exception as primary_exc:
                # 仅在超长 chunk (>=120 字符) 且截断/解析失败时二分降级重试
                if len((ch.get("text") or "").strip()) >= 120:
                    halves = _split_chunk_for_fallback(ch)
                    if len(halves) > 1:
                        used_split = True
                        merged_ents: List[Dict[str, Any]] = []
                        seen_ent_keys = set()
                        merged_rels: List[Dict[str, Any]] = []
                        seen_rel_keys = set()
                        for sub in halves:
                            s_anchors = retrieve_chunk_anchors(sub.get("text", ""), anchors_pool, top_k=top_k_anchors) if kg_aware_el else None
                            sub_e, sub_r = _run_stage12_single(sub, s_anchors)
                            for e_item in sub_e:
                                ek = (str(e_item.get("cls") or ""), norm_ws(str(e_item.get("name") or "")))
                                if ek not in seen_ent_keys:
                                    seen_ent_keys.add(ek)
                                    merged_ents.append(e_item)
                            for r_item in sub_r:
                                rk = (str(r_item.get("type") or ""), norm_ws(str(r_item.get("from") or "")), norm_ws(str(r_item.get("to") or "")))
                                if rk not in seen_rel_keys:
                                    seen_rel_keys.add(rk)
                                    merged_rels.append(r_item)
                        ents, rels = merged_ents, merged_rels
                    else:
                        raise primary_exc
                else:
                    raise primary_exc

            if cache_path is not None:
                cache_path.write_text(
                    json.dumps({"chunk_id": cid, "entities": ents, "relations": rels}, ensure_ascii=False),
                    encoding="utf-8",
                )
            return cid, ents, rels, None, round(time.time() - t_ch, 3), False, used_split
        except Exception as exc:
            return cid, [], [], str(exc)[:200], round(time.time() - t_ch, 3), False, used_split

    raw_cands: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    e_seq = 0
    r_seq = 0
    ordered_results: List[Optional[Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]], Optional[str], float, bool, bool]]] = [None] * len(valid_chunks)

    if valid_chunks:
        with ThreadPoolExecutor(max_workers=eff_workers) as pool:
            fut_to_idx = {pool.submit(process_one, ch): idx for idx, ch in enumerate(valid_chunks)}
            for fut in as_completed(fut_to_idx):
                idx = fut_to_idx[fut]
                ordered_results[idx] = fut.result()

    chunk_latencies: List[float] = []
    cache_hits = 0
    cache_misses = 0
    split_fallbacks = 0

    for item in ordered_results:
        if item is None:
            continue
        cid, ents, rels, err, dt_ch, from_cache, used_split = item
        chunk_latencies.append(dt_ch)
        if from_cache:
            cache_hits += 1
        elif not err:
            cache_misses += 1
        if used_split:
            split_fallbacks += 1

        ch = chunks_by_id[cid]
        if err:
            errors.append({"chunk_id": cid, "error": err})
            continue
        mod = ch.get("modality") or ("table" if "TBL" in cid else ("vlm_scan" if ("VLM" in cid or "SCAN" in cid) else "text"))
        for e in ents:
            e_seq += 1
            nm_str = str(e.get("name") or "").strip()
            cls_str = str(e.get("cls") or "").strip()
            in_known = (norm_ws(nm_str) in exact_terms) or ((cls_str, norm_ws(nm_str)) in anchor_keys)
            rec = {
                "candidate_id": f"KGG2-E{e_seq:04d}",
                "kind": "entity",
                "cls": cls_str,
                "name": nm_str,
                "props": e.get("props") or {},
                "quote": e.get("quote", ""),
                "chunk_id": cid,
                "page": ch["page"],
                "section_no": ch.get("section_no", ""),
                "section_path": ch.get("section_path", ""),
                "source_id": ch.get("source_id", ""),
                "modality": mod,
                "confidence": float(e.get("confidence") or 0.8),
                "is_emergent": bool(e.get("is_emergent")) or (not in_known and cls_str != "Recommendation"),
                "kg_anchor_matched": in_known,
                "model": f"{model}:kggen_v2{'_el' if kg_aware_el else ''}",
            }
            rec["content_fingerprint"] = content_fingerprint(rec)
            rec["soft_semantic_key"] = soft_semantic_key(rec)
            raw_cands.append(rec)
        for rel in rels:
            r_seq += 1
            rec_r = {
                "candidate_id": f"KGG2-R{r_seq:04d}",
                "kind": "relation",
                "rel_type": rel.get("type", ""),
                "from": rel.get("from", ""),
                "to": rel.get("to", ""),
                "condition_note": rel.get("condition_note", ""),
                "quote": rel.get("quote", ""),
                "chunk_id": cid,
                "page": ch["page"],
                "section_no": ch.get("section_no", ""),
                "source_id": ch.get("source_id", ""),
                "modality": mod,
                "confidence": float(rel.get("confidence") or 0.8),
                "model": f"{model}:kggen_v2{'_el' if kg_aware_el else ''}",
            }
            rec_r["content_fingerprint"] = content_fingerprint(rec_r)
            rec_r["soft_semantic_key"] = soft_semantic_key(rec_r)
            raw_cands.append(rec_r)

    dedup_pass, details = validate_and_dedup_v2(raw_cands, chunks_by_id, schema, exact_terms, corpus_text=corpus_text)
    for row in dedup_pass:
        row["content_fingerprint"] = content_fingerprint(row)
        row["soft_semantic_key"] = soft_semantic_key(row)
    emergent_oov = [
        r for r in dedup_pass
        if r.get("kind") == "entity" and not r.get("canonical_id") and r.get("cls") != "Recommendation"
    ]
    meta = {
        "pipeline": f"KGGen-v2 (3-Stage Decoupled + {'KG-Aware EL + ' if kg_aware_el else ''}Hierarchical Anti-Collapse Terminology)",
        "model": model,
        "max_workers": eff_workers,
        "kg_aware_el": kg_aware_el,
        "n_anchors_pool": len(anchors_pool),
        "chunks_input": len(chunks),
        "chunks_processed": len(valid_chunks),
        "llm_calls": client.total_calls,
        "prompt_tokens": client.prompt_tokens,
        "completion_tokens": client.completion_tokens,
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "split_fallbacks": split_fallbacks,
        "latency_quantiles_s": _latency_quantiles(chunk_latencies),
        "errors": errors,
        "runtime_s": round(time.time() - t0, 2),
        "n_emergent_oov": len(emergent_oov),
        "emergent_oov": emergent_oov,
        "validation_summary": details["summary"],
        "all_validated": details["all_validated"],
    }
    return dedup_pass, meta


def extract_chunks_v0_control(
    chunks: List[Dict[str, Any]],
    root: Path = PROJECT_ROOT,
    max_workers: Optional[int] = None,
    model: str = "deepseek-flash",
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Arm 1 纯换模型对照组：使用【完全相同的旧版 extract_candidates.py 单阶段 Prompt + 旧版 terminology_seed.csv
    + 旧版 contains 塌缩归一】，仅把模型换成 deepseek-flash，用来严格剥离“模型红利 vs 架构红利”。
    """
    from ontology.extraction.extract_candidates import SYSTEM_PROMPT as V0_SYS, build_user_prompt as v0_build_prompt

    t0 = time.time()
    eff_workers = resolve_max_workers(max_workers)
    schema = yaml.safe_load((root / "ontology" / "schema" / "ontology_schema.yaml").read_text(encoding="utf-8"))
    v0_terms, v0_terms_str = load_terms_v0(root)
    client = DeepSeekExtractorClient(root=root, model=model)

    valid_chunks = [c for c in chunks if len((c.get("text") or "").strip()) >= 10]
    chunks_by_id = {c["chunk_id"]: c for c in chunks}

    def work_v0(ch: Dict[str, Any]) -> Tuple[str, Dict[str, Any], Optional[str]]:
        try:
            prompt = v0_build_prompt(ch, schema, v0_terms_str)
            data = client.chat_json(V0_SYS, prompt, max_tokens=4096)
            return ch["chunk_id"], data, None
        except Exception as exc:
            return ch["chunk_id"], {}, str(exc)[:200]

    raw_cands: List[Dict[str, Any]] = []
    e_seq = 0
    r_seq = 0
    ordered_v0: List[Optional[Tuple[str, Dict[str, Any], Optional[str]]]] = [None] * len(valid_chunks)
    if valid_chunks:
        with ThreadPoolExecutor(max_workers=eff_workers) as pool:
            fut_to_idx = {pool.submit(work_v0, ch): idx for idx, ch in enumerate(valid_chunks)}
            for fut in as_completed(fut_to_idx):
                ordered_v0[fut_to_idx[fut]] = fut.result()

    for item in ordered_v0:
        if item is None:
            continue
        cid, data, err = item
        if err:
            continue
            ch = chunks_by_id[cid]
            for e in (data.get("entities") or []):
                e_seq += 1
                raw_cands.append({
                    "candidate_id": f"V0DS-E{e_seq:04d}",
                    "kind": "entity",
                    "cls": e.get("cls", ""),
                    "name": e.get("name", ""),
                    "props": e.get("props") or {},
                    "quote": e.get("quote", ""),
                    "chunk_id": cid,
                    "page": ch["page"],
                    "section_no": ch.get("section_no", ""),
                    "source_id": ch.get("source_id", ""),
                    "confidence": float(e.get("confidence") or 0.5),
                    "model": f"{model}:v0_control",
                })
            for rel in (data.get("relations") or []):
                r_seq += 1
                raw_cands.append({
                    "candidate_id": f"V0DS-R{r_seq:04d}",
                    "kind": "relation",
                    "rel_type": rel.get("type", ""),
                    "from": rel.get("from", ""),
                    "to": rel.get("to", ""),
                    "condition_note": rel.get("condition_note", ""),
                    "quote": rel.get("quote", ""),
                    "chunk_id": cid,
                    "page": ch["page"],
                    "section_no": ch.get("section_no", ""),
                    "source_id": ch.get("source_id", ""),
                    "confidence": float(rel.get("confidence") or 0.5),
                    "model": f"{model}:v0_control",
                })

    # 复现旧版 v0 校验与 contains 塌缩归一逻辑（严格忠实于 validate_candidates.py）
    ent_cls: Dict[str, set] = {}
    for c in raw_cands:
        if c["kind"] == "entity" and c.get("cls"):
            ent_cls.setdefault(norm_ws(c["name"]), set()).add(c["cls"])
    term_cls = {k: v[2] for k, v in v0_terms.items()}

    passed: List[Dict[str, Any]] = []
    for c in raw_cands:
        row = dict(c)
        cid_t, cname_t = "", ""
        if row["kind"] == "entity":
            k = norm_ws(row.get("name", ""))
            if k in v0_terms:
                cid_t, cname_t, _ = v0_terms[k]
            else:
                for tk, tv in v0_terms.items():
                    if len(tk) >= 3 and tk in k:
                        cid_t, cname_t, _ = tv
                        break
        row["canonical_id"] = cid_t
        row["canonical_name"] = cname_t

        q_n = norm_quote(row.get("quote", ""))
        ch_n = norm_quote((chunks_by_id.get(row["chunk_id"]) or {}).get("text", ""))
        flags = []
        if not q_n or (q_n not in ch_n and not _partial_match(q_n, ch_n)):
            flags.append("QUOTE-NOT-IN-CHUNK")
        if row["kind"] == "entity" and row.get("cls") not in schema["classes"]:
            flags.append("CLASS-UNKNOWN")
        if row["kind"] == "relation":
            rt = row.get("rel_type", "")
            if rt not in schema["relations"]:
                flags.append("REL-UNKNOWN")
            else:
                d_def = schema["relations"][rt]
                fc = ent_cls.get(norm_ws(row.get("from", ""))) or ({term_cls[norm_ws(row.get("from", ""))]} if norm_ws(row.get("from", "")) in term_cls else set())
                tc = ent_cls.get(norm_ws(row.get("to", ""))) or ({term_cls[norm_ws(row.get("to", ""))]} if norm_ws(row.get("to", "")) in term_cls else set())
                if fc and not (set(d_def["domain"]) & fc):
                    flags.append("DOMAIN-MISMATCH")
                if tc and not (set(d_def["range"]) & tc):
                    flags.append("RANGE-MISMATCH")
        if not flags:
            row["status"] = "pass"
            passed.append(row)

    # 同口径去重（与 manual_vs_auto_semantic.py 完全一致）
    seen = set()
    dedup = []
    for a in passed:
        key = (
            a["kind"], a.get("cls") or a.get("rel_type"),
            (a.get("canonical_name") or a.get("name") or "").strip(),
            (a.get("from") or "", a.get("to") or ""),
        )
        if key not in seen:
            seen.add(key)
            dedup.append(a)

    meta = {
        "pipeline": "Arm 1 Control (Old v0 Single-Stage + Collapsed v0 Terms + deepseek-flash)",
        "model": model,
        "max_workers": eff_workers,
        "chunks_processed": len(valid_chunks),
        "llm_calls": client.total_calls,
        "runtime_s": round(time.time() - t0, 2),
        "n_raw": len(raw_cands),
        "n_dedup_pass_entities": sum(1 for r in dedup if r["kind"] == "entity"),
        "n_dedup_pass_relations": sum(1 for r in dedup if r["kind"] == "relation"),
    }
    return dedup, meta


# ------------------------------------------------------------------
# Stage 3b：KGGen (arXiv:2502.09956) 迭代实体聚类与冗余条款合并（通用去噪提 Precision）
# ------------------------------------------------------------------
STAGE3_CLUSTER_SYSTEM = """你是知识图谱实体聚类与消歧专家，执行 KGGen Stage 3【图谱级迭代实体聚类与冗余条款合并】。
目标：在【零丢失核心细粒度临床概念】的前提下，合并过度碎片化的子条款并清理泛化占位实体，使本体图谱简洁高精。

严守 5 条聚类规则：
1. 【同节子条款合并（merge_into）】：同一章节内，若多个 Recommendation 实体属于同一条清单/规则的子项碎片（如某总转诊指征下的单条症状子项、同一段总原则拆出的多条口号、或总规范下的细碎单句），将子项 merge_into 到该节的总条款 Recommendation 实体中。
2. 【同节“行为↔复述建议”消重】：若某 Recommendation 只是复述同一节已抽取的 ManagementAction 而无独立数值/频次/条件规范，将该复述 Recommendation merge_into 到对应的 ManagementAction；但带有明确数值、时间、频次或条件清单的条款必须独立保留！
3. 【粗细重复占位清理（prune）】：若已有具体生理指标（如收缩压/舒张压），移除纯泛称“血压”；遵循本体 Schema 约束（APPLIES_TO 不得默认指向泛人群），移除无特定筛选条件的纯泛称“成人高血压患者”及无临床可操作标准的宏大口号型条款（如纯总原则口号、转诊衔接过渡句）。
4. 【严禁过度塌缩（绝对保真）】：以下截然不同的临床概念绝不可合并——
   - 具体检测/管理动作与其子动作（如诊室测量 vs 家庭监测、随访管理 vs 年度评估 vs 监测指导）；
   - 不同可干预行为因素（高盐、吸烟、饮酒、肥胖等必须各自保留）；
   - 不同细分适用人群（如达标者 vs 未达标者 vs 妊娠哺乳期女性必须各自保留）；
   - 不同场景的核心规范条款（如测量前准备、测量规范、达标频率、未达标频率、初诊转诊条件、随访转诊条件必须各自保留）。
5. 只输出合法 JSON：
{"merge_into": [{"drop_id": "被合并ID", "keep_id": "保留主ID", "reason": "简短原因"}], "prune": [{"drop_id": "移除泛化冗余ID", "reason": "简短原因"}]}"""


def apply_cluster_plan(
    dedup_cands: List[Dict[str, Any]],
    cluster_plan: Dict[str, Any],
    root: Path = PROJECT_ROOT,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """确定性执行 Stage 3 聚类合并与关系端点重写（可独立单测）。"""
    ents = [dict(c) for c in dedup_cands if c["kind"] == "entity"]
    rels = [dict(c) for c in dedup_cands if c["kind"] == "relation"]
    ent_by_id = {e["candidate_id"]: e for e in ents}

    def eff_nm(e: Dict[str, Any]) -> str:
        return (e.get("canonical_name") or e.get("name") or "").strip()

    merge_map_id: Dict[str, str] = {}
    for m in (cluster_plan.get("merge_into") or []):
        did = str(m.get("drop_id") or "")
        kid = str(m.get("keep_id") or "")
        if did in ent_by_id and kid in ent_by_id and did != kid:
            merge_map_id[did] = kid

    # 解析传递链（防 A->B->C）
    def resolve_id(cid: str) -> str:
        seen = set()
        cur = cid
        while cur in merge_map_id and cur not in seen:
            seen.add(cur)
            cur = merge_map_id[cur]
        return cur

    prune_ids = {
        str(p.get("drop_id") or "")
        for p in (cluster_plan.get("prune") or [])
        if str(p.get("drop_id") or "") in ent_by_id
    }

    # 构造名称重写表（被合并实体名 → 主实体名）与被移除名称集
    name_remap: Dict[str, str] = {}
    pruned_names: set = set()
    kept_ents: List[Dict[str, Any]] = []

    for e in ents:
        cid = e["candidate_id"]
        if cid in merge_map_id:
            target = ent_by_id[resolve_id(cid)]
            name_remap[norm_ws(e.get("name", ""))] = eff_nm(target)
            name_remap[norm_ws(eff_nm(e))] = eff_nm(target)
            # 保留来源引文溯源（不丢证据）
            merged_from = target.setdefault("merged_from_ids", [])
            merged_from.append(cid)
        elif cid in prune_ids:
            pruned_names.add(norm_ws(e.get("name", "")))
            pruned_names.add(norm_ws(eff_nm(e)))
        else:
            kept_ents.append(e)

    kept_name_set = {norm_ws(eff_nm(e)) for e in kept_ents} | {norm_ws(e.get("name", "")) for e in kept_ents}
    exact_terms_s3, _ = load_terms_v2(root)
    for _cid, czh, ccls in exact_terms_s3.values():
        if ccls == "ChronicCondition":
            kept_name_set.add(norm_ws(czh))
    kept_name_set.add(norm_ws("高血压"))  # 顶层慢病锚点

    kept_rels: List[Dict[str, Any]] = []
    seen_rel_keys = set()
    dropped_rels = 0

    for r in rels:
        fr_raw = (r.get("from") or "").strip()
        to_raw = (r.get("to") or "").strip()
        fk, tk = norm_ws(fr_raw), norm_ws(to_raw)
        if fk in pruned_names or tk in pruned_names:
            dropped_rels += 1
            continue
        fr_new = name_remap.get(fk, fr_raw)
        to_new = name_remap.get(tk, to_raw)
        if norm_ws(fr_new) == norm_ws(to_new):
            dropped_rels += 1
            continue
        if norm_ws(fr_new) not in kept_name_set or norm_ws(to_new) not in kept_name_set:
            dropped_rels += 1
            continue
        r["from"] = fr_new
        r["to"] = to_new
        rkey = (r.get("rel_type", ""), norm_ws(fr_new), norm_ws(to_new))
        if rkey not in seen_rel_keys:
            seen_rel_keys.add(rkey)
            kept_rels.append(r)

    stats = {
        "entities_before": len(ents),
        "entities_after": len(kept_ents),
        "merged_entities": len(merge_map_id),
        "pruned_entities": len(prune_ids),
        "relations_before": len(rels),
        "relations_after": len(kept_rels),
        "dropped_or_merged_relations": len(rels) - len(kept_rels),
    }
    return kept_ents + kept_rels, stats


def consolidate_kggen_stage3(
    dedup_cands: List[Dict[str, Any]],
    root: Path = PROJECT_ROOT,
    model: str = "deepseek-flash",
    max_workers: Optional[int] = None,
    client_override: Optional[Any] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    执行 KGGen Stage 3 分批（按章节簇）并行迭代实体聚类与图谱精炼。
    设计亮点：按文档+章节前缀将实体切分为 ≤16 条的小批次并发聚类，按索引保序汇总。
    """
    t0 = time.time()
    eff_workers = resolve_max_workers(max_workers)
    ents = [c for c in dedup_cands if c["kind"] == "entity"]

    # 按文档+章节号前两段分组，并将任意单簇严格切分为 ≤16 条的子批，防止多文档空节号塌缩成超大 JSON
    by_sec: Dict[str, List[Dict[str, Any]]] = {}
    for e in ents:
        doc_id = str(e.get("doc_id") or e.get("source_id") or "DOC")
        sec = str(e.get("section_no") or "0")
        parts = sec.split(".")
        bucket = f"{doc_id}:{'.'.join(parts[:2]) if len(parts) >= 2 else parts[0]}"
        by_sec.setdefault(bucket, []).append(e)

    max_batch = 16
    batches: List[List[Dict[str, Any]]] = []
    cur_batch: List[Dict[str, Any]] = []
    for sec_key in sorted(by_sec.keys()):
        grp = by_sec[sec_key]
        for start in range(0, len(grp), max_batch):
            sub = grp[start : start + max_batch]
            if cur_batch and len(cur_batch) + len(sub) > max_batch:
                batches.append(cur_batch)
                cur_batch = []
            cur_batch.extend(sub)
    if cur_batch:
        batches.append(cur_batch)

    client = client_override if client_override is not None else DeepSeekExtractorClient(root=root, model=model)

    def cluster_batch(batch: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], float]:
        tb = time.time()
        catalog = [
            {
                "id": e["candidate_id"],
                "cls": e.get("cls"),
                "name": e.get("canonical_name") or e.get("name"),
                "sec": e.get("section_no", ""),
                "quote": (e.get("quote") or "")[:75],
            }
            for e in batch
        ]
        user_p = f"【本章节簇待精炼实体清单（共 {len(catalog)} 条，请简洁输出 JSON）】\n{json.dumps(catalog, ensure_ascii=False)}"
        res = client.chat_json(STAGE3_CLUSTER_SYSTEM, user_p, max_tokens=6000, temperature=0.0)
        return res, round(time.time() - tb, 3)

    ordered_plans: List[Optional[Dict[str, Any]]] = [None] * len(batches)
    batch_latencies: List[float] = []
    if batches:
        with ThreadPoolExecutor(max_workers=eff_workers) as pool:
            fut_to_idx = {pool.submit(cluster_batch, batch): idx for idx, batch in enumerate(batches)}
            for fut in as_completed(fut_to_idx):
                idx = fut_to_idx[fut]
                sub_plan, dt_b = fut.result()
                ordered_plans[idx] = sub_plan
                batch_latencies.append(dt_b)

    merged_plan: Dict[str, List[Dict[str, Any]]] = {"merge_into": [], "prune": []}
    for sub_plan in ordered_plans:
        if sub_plan:
            merged_plan["merge_into"].extend(sub_plan.get("merge_into") or [])
            merged_plan["prune"].extend(sub_plan.get("prune") or [])

    consolidated, stats = apply_cluster_plan(dedup_cands, merged_plan, root=root)
    stats["max_workers"] = eff_workers
    stats["n_batches"] = len(batches)
    stats["latency_quantiles_s"] = _latency_quantiles(batch_latencies)
    stats["runtime_s"] = round(time.time() - t0, 2)
    stats["llm_calls"] = client.total_calls
    stats["prompt_tokens"] = client.prompt_tokens
    stats["completion_tokens"] = client.completion_tokens
    stats["cluster_plan"] = merged_plan
    return consolidated, stats
