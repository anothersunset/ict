# -*- coding: utf-8 -*-
"""
core.paths — 跨平台工程路径解析、安全密钥读取与统一写盘原语。

严守本仓工程红线：
  1. 全部写盘走 pathlib.Path.write_text（严禁 open(..., 'w')）。
  2. 密钥只从环境变量或 deployment/.env 读取，不落盘进代码或日志。
  3. 自动兼容 Linux (/root/htn-agent)、WSL (/mnt/d/htn-agent)、Docker (/workspace, /app) 与 Windows (D:/htn-agent)。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict


def resolve_project_root() -> Path:
    """自动解析工程根目录，兼容本机、容器与多平台克隆路径。"""
    env_root = os.environ.get("HTN_AGENT_ROOT", "").strip()
    if env_root and Path(env_root).exists():
        return Path(env_root)
    here = Path(__file__).resolve().parent.parent
    if (here / "skills").exists() and (here / "workflows").exists():
        return here
    for cand in (
        Path("/root/htn-agent"),
        Path("/workspace"),
        Path("/app"),
        Path("/mnt/d/htn-agent"),
        Path("D:/htn-agent"),
    ):
        if cand.exists() and (cand / "workflows").exists():
            return cand
    return here


PROJECT_ROOT = resolve_project_root()


def read_env_value(key: str, root: Path = PROJECT_ROOT, default: str = "") -> str:
    """优先读环境变量，回退读 deployment/.env（密钥不落盘）。"""
    val = os.environ.get(key)
    if val:
        return val.strip()
    env_path = root / "deployment" / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    return default


def safe_write_text(path: Path, text: str) -> Path:
    """统一 pathlib.Path.write_text 安全写盘，自动建父目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def safe_write_json(path: Path, payload: Any, indent: int = 2) -> Path:
    """统一 JSON 写盘原语。"""
    return safe_write_text(path, json.dumps(payload, ensure_ascii=False, indent=indent))


def safe_append_jsonl(path: Path, record: Dict[str, Any]) -> Path:
    """基于 pathlib.Path.write_text 的 JSONL 追加写盘（遵守工程规范）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    line = json.dumps(record, ensure_ascii=False)
    path.write_text(existing + line + "\n", encoding="utf-8")
    return path
