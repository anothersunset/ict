# -*- coding: utf-8 -*-
"""
本体构建 V2 公共基础设施（ontology/common.py）。

职责：
  1. 统一工程根目录解析 resolve_root()（兼容 Windows / WSL / Linux / Docker）；
  2. 统一文本归一化与内容语义指纹 content_fingerprint()（用于跨模型/跨抽取器审核继承与块级变更检测）；
  3. 工程规范落盘封装（强制 pathlib.Path.write_text，绝不使用 open(..., 'w')）；
  4. 进程级文件锁 PipelineFileLock（含 PID 存活核验，根治并发叠写事故）；
  5. 低资源成本与效能追踪器 RunCostTracker（统计 LLM 调用、Token、估算费用 CNY 与各阶段耗时）。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

RE_PUNCT = re.compile(r"[\s，。；：、（）“”\"'‘’()\[\]【】《》\-—·,;:.!?！？]")

# DeepSeek 兼容估算单价（元 / 百万 tokens，低资源成本可观测账单口径）
DEFAULT_PRICE_PER_1M_INPUT_CNY = 1.0
DEFAULT_PRICE_PER_1M_OUTPUT_CNY = 2.0


def resolve_root() -> Path:
    """白名单方式解析工程根目录，兼容宿主机与容器环境。"""
    env_r = os.environ.get("HTN_AGENT_ROOT", "").strip()
    if env_r and Path(env_r).exists():
        return Path(env_r).resolve()
    here = Path(__file__).resolve().parent.parent
    if (here / "ontology" / "schema").exists():
        return here
    for cand in (Path("/workspace"), Path("/app"), Path("/root/htn-agent")):
        if cand.exists() and (cand / "ontology").exists():
            return cand
    return here


PROJECT_ROOT = resolve_root()


def norm_ws(s: Any) -> str:
    """去除所有空白字符并统一 PDF 特殊连字符，兼容 None 输入。"""
    txt = (
        str(s or "")
        .replace("\u2043", "-")
        .replace("\u2011", "-")
        .replace("\u2010", "-")
        .replace("\u2012", "-")
        .replace("\u2013", "-")
        .replace("\u2212", "-")
    )
    return re.sub(r"\s+", "", txt)


def norm_quote(s: Any) -> str:
    """引文核验与语义指纹专用归一化（去空白与常见中英文标点）。"""
    return RE_PUNCT.sub("", str(s or ""))


def sha256_text(text: str, length: int = 16) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:length]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def chunk_content_hash(text: str) -> str:
    """计算 chunk 文本的内容哈希（用于 T2 块级变更检测）。"""
    return "sha256:" + hashlib.sha256(norm_ws(text).encode("utf-8")).hexdigest()[:24]


def content_fingerprint(record: Dict[str, Any]) -> str:
    """
    计算候选实体/关系的内容语义指纹（替代易漂移的递增序号 candidate_id）：
      - 实体：sha256("E|chunk_id|cls|norm(canonical_or_name)|norm_quote(quote)")[:16]
      - 关系：sha256("R|chunk_id|rel_type|norm(from)|norm(to)|norm_quote(quote)")[:16]
    """
    kind = (record.get("kind") or "entity").strip().lower()
    cid = norm_ws(record.get("chunk_id") or "")
    q = norm_quote(record.get("quote") or "")
    if kind == "relation":
        rt = norm_ws(record.get("rel_type") or record.get("type") or "")
        fr = norm_ws(record.get("from") or "")
        to = norm_ws(record.get("to") or "")
        raw = f"R|{cid}|{rt}|{fr}|{to}|{q}"
    else:
        cls = norm_ws(record.get("cls") or "")
        nm = norm_ws(record.get("canonical_name") or record.get("name") or "")
        raw = f"E|{cid}|{cls}|{nm}|{q}"
    return "fp_" + sha256_text(raw, 16)


def soft_semantic_key(record: Dict[str, Any]) -> str:
    """
    宽松语义匹配键（不含引文逐字细节），用于跨抽取器升级时当新模型截取引文起止位略有差异时的二级审核继承。
    """
    kind = (record.get("kind") or "entity").strip().lower()
    cid = norm_ws(record.get("chunk_id") or "")
    if kind == "relation":
        rt = norm_ws(record.get("rel_type") or record.get("type") or "")
        fr = norm_ws(record.get("from") or "")
        to = norm_ws(record.get("to") or "")
        return f"R|{cid}|{rt}|{fr}|{to}"
    cls = norm_ws(record.get("cls") or "")
    nm = norm_ws(record.get("canonical_name") or record.get("name") or "")
    return f"E|{cid}|{cls}|{nm}"


def sanitize_candidate(rec: Dict[str, Any]) -> Dict[str, Any]:
    """统一清洗 LLM 返回中的 None 字段，防止下游 join/strip 崩溃。"""
    row = dict(rec or {})
    str_fields = (
        "candidate_id", "kind", "cls", "rel_type", "name", "from", "to",
        "condition_note", "quote", "chunk_id", "section_no", "section_title",
        "source_id", "canonical_id", "canonical_name", "term_match", "model",
        "modality", "status", "review_action", "reviewer", "review_note",
    )
    for f in str_fields:
        if f in row and row[f] is None:
            row[f] = ""
    if row.get("props") is None:
        row["props"] = {}
    if row.get("validation_flags") is None:
        row["validation_flags"] = []
    if row.get("confidence") is None:
        row["confidence"] = 0.5
    if not row.get("modality"):
        cid = str(row.get("chunk_id") or "")
        if "TBL" in cid or cid.endswith("-TBL"):
            row["modality"] = "table"
        elif "VLM" in cid or "SCAN" in cid:
            row["modality"] = "vlm_scan"
        else:
            row["modality"] = "text"
    if not row.get("content_fingerprint"):
        row["content_fingerprint"] = content_fingerprint(row)
    return row


def safe_write_text(path: Path, text: str, encoding: str = "utf-8") -> Path:
    """工程强制写盘原语：自动建父目录并统一用 pathlib.Path.write_text。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)
    return path


def safe_write_json(path: Path, obj: Any, indent: int = 2) -> Path:
    return safe_write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")


def safe_write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> Path:
    lines = [json.dumps(r, ensure_ascii=False) for r in rows]
    content = ("\n".join(lines) + "\n") if lines else ""
    return safe_write_text(path, content, encoding="utf-8")


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            out.append(json.loads(ln))
    return out


def now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


class PipelineLockError(RuntimeError):
    """并发流水线冲突锁异常。"""


class PipelineFileLock:
    """
    轻量 PID 校验文件锁，防止多进程同时写盘导致候选覆盖事故。
    支持自动清理陈旧死锁（原 PID 已退出时允许接管）。
    """

    def __init__(self, lock_path: Path, run_id: str = ""):
        self.lock_path = lock_path
        self.run_id = run_id or f"pid_{os.getpid()}"
        self._acquired = False

    def acquire(self) -> "PipelineFileLock":
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        if self.lock_path.exists():
            try:
                info = json.loads(self.lock_path.read_text(encoding="utf-8"))
                holder_pid = int(info.get("pid") or -1)
                if holder_pid != os.getpid() and _pid_alive(holder_pid):
                    raise PipelineLockError(
                        f"流水线锁已被活跃进程 PID={holder_pid} (run_id={info.get('run_id')}) 占用: {self.lock_path}"
                    )
            except PipelineLockError:
                raise
            except Exception:
                # 损坏的锁文件视为陈旧锁
                pass
        payload = {
            "pid": os.getpid(),
            "run_id": self.run_id,
            "acquired_at": now_iso(),
        }
        safe_write_json(self.lock_path, payload)
        self._acquired = True
        return self

    def release(self) -> None:
        if not self._acquired:
            return
        try:
            if self.lock_path.exists():
                info = json.loads(self.lock_path.read_text(encoding="utf-8"))
                if int(info.get("pid") or -1) == os.getpid():
                    self.lock_path.unlink(missing_ok=True)
        except Exception:
            pass
        finally:
            self._acquired = False

    def __enter__(self) -> "PipelineFileLock":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class RunCostTracker:
    """低资源构建成本与耗时追踪器（汇总为 run_metrics.json）。"""

    def __init__(
        self,
        run_id: str,
        mode: str = "incremental",
        max_llm_calls: int = 300,
        max_cost_cny: float = 15.0,
    ):
        self.run_id = run_id
        self.mode = mode
        self.max_llm_calls = max_llm_calls
        self.max_cost_cny = max_cost_cny
        self.started_at = now_iso()
        self._t0 = time.time()
        self.stages: Dict[str, Dict[str, Any]] = {}
        self.llm_calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.extra_metrics: Dict[str, Any] = {}

    def record_llm_usage(self, calls: int = 1, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        self.llm_calls += int(calls or 0)
        self.prompt_tokens += int(prompt_tokens or 0)
        self.completion_tokens += int(completion_tokens or 0)

    def estimated_cost_cny(self) -> float:
        in_cost = (self.prompt_tokens / 1_000_000.0) * DEFAULT_PRICE_PER_1M_INPUT_CNY
        out_cost = (self.completion_tokens / 1_000_000.0) * DEFAULT_PRICE_PER_1M_OUTPUT_CNY
        return round(in_cost + out_cost, 4)

    def check_budget(self) -> None:
        if self.llm_calls > self.max_llm_calls:
            raise RuntimeError(f"Budget guard triggered: llm_calls={self.llm_calls} > {self.max_llm_calls}")
        if self.estimated_cost_cny() > self.max_cost_cny:
            raise RuntimeError(
                f"Budget guard triggered: est_cost={self.estimated_cost_cny()} CNY > {self.max_cost_cny} CNY"
            )

    def record_stage(self, stage_id: str, status: str, runtime_s: float, summary: Optional[Dict[str, Any]] = None) -> None:
        self.stages[stage_id] = {
            "status": status,
            "runtime_s": round(runtime_s, 3),
            "summary": summary or {},
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "started_at": self.started_at,
            "finished_at": now_iso(),
            "total_runtime_s": round(time.time() - self._t0, 2),
            "llm_calls": self.llm_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "estimated_cost_cny": self.estimated_cost_cny(),
            "budget_guard": {
                "max_llm_calls": self.max_llm_calls,
                "max_cost_cny": self.max_cost_cny,
            },
            "stages": self.stages,
            "metrics": self.extra_metrics,
        }
