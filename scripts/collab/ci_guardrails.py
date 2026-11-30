#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CI & 本地开发工程门禁脚本（scripts/collab/ci_guardrails.py）。

校验项：
  1. AGENTS.md 写盘规范：AST 扫描全部 .py 文件，禁止裸 open(..., 'w'/'a'/'x') 与 io.open(..., 'w'/'a'/'x')；
  2. 跨平台路径规范：禁止在代码路径中硬编码 Windows 本机盘符路径（core/paths.py 回退表及历史文档描述字符串除外）；
  3. 密钥与跨平台文件名卫生：禁止出现 sk-/ghp_/AIza 明文密钥、禁止残留 Windows 非法 *:WPSSyncID 文件、禁止 .env 被 Git 跟踪；
  4. 图谱演进指针保护：确认 graph/neo4j/active_graph_version.json 存在且 active_version == "gv1-rc2"；
  5. EPIC-Skill 断网沙箱契约：解压全部 13 个 skills/nexent_zips/*.zip 到空白临时目录，
     校验零断网桥接 URL/HTTP 调用，并以 `python3 -I <script> --help`（零 PYTHONPATH）隔离验证。
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import List, Tuple

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]).resolve()

SKIP_DIR_PARTS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "e3x_venv",
    "models",
    "raster_volumes",
    "split_volumes",
    "dist_bundles",
    "nexent-official-docs",
    "nexent-official-docs-v270",
}

WRITE_MODE_CHARS = {"w", "a", "x", "+"}
BINARY_CHUNK_ALLOWLIST = {
    "experiment_ingest/scripts/finish_model_download.py",
    "experiment_ingest/scripts/finish_model_v2.py",
    "experiment_ingest/scripts/finish_tail.py",
    "experiment_ingest/scripts/finish_tail_v2.py",
}
FORBIDDEN_PATH_ALLOWED_FILES = {
    "core/paths.py",
    "docs/build_final_design_docx.py",
    "docs/build_project_outline_docx.py",
}
HARDCODED_PATH_RE = re.compile(r"D:[/\\]{1,2}htn-agent", re.IGNORECASE)
SECRET_RE = re.compile(r"(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{30,})")
SANDBOX_FORBIDDEN_NET_PATTERNS = [
    "127.0.0.1:8309",
    "127.0.0.1:8350",
    "127.0.0.1:8300",
    "urllib.request.urlopen",
    "requests.get(",
    "requests.post(",
]


def _should_skip(path: Path) -> bool:
    return any(part in SKIP_DIR_PARTS for part in path.relative_to(ROOT).parts)


def _check_open_write_ast(py_file: Path) -> List[str]:
    errs: List[str] = []
    src = py_file.read_text(encoding="utf-8", errors="ignore")
    try:
        tree = ast.parse(src, filename=str(py_file))
    except SyntaxError as exc:
        return [f"{py_file.relative_to(ROOT)}:{exc.lineno}: SyntaxError: {exc.msg}"]

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        is_open = isinstance(node.func, ast.Name) and node.func.id == "open"
        is_io_open = (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "io"
            and node.func.attr == "open"
        )
        if not (is_open or is_io_open):
            continue
        mode_node = node.args[1] if len(node.args) >= 2 else None
        if mode_node is None:
            for kw in node.keywords:
                if kw.arg == "mode":
                    mode_node = kw.value
                    break
        if isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str):
            rel = py_file.relative_to(ROOT).as_posix()
            if rel in BINARY_CHUNK_ALLOWLIST and mode_node.value in {"r+b", "ab"}:
                continue
            if any(ch in mode_node.value for ch in WRITE_MODE_CHARS):
                errs.append(f"{rel}:{node.lineno}: forbidden open(..., mode={mode_node.value!r}); use pathlib.Path.write_text/write_bytes")
    return errs


def check_python_rules() -> List[str]:
    errors: List[str] = []
    for p in sorted(ROOT.rglob("*.py")):
        if _should_skip(p):
            continue
        rel = p.relative_to(ROOT).as_posix()
        errors.extend(_check_open_write_ast(p))
        if rel not in FORBIDDEN_PATH_ALLOWED_FILES:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            for idx, line in enumerate(txt.splitlines(), 1):
                if HARDCODED_PATH_RE.search(line):
                    errors.append(f"{rel}:{idx}: hardcoded Windows repo path in code; resolve via HTN_AGENT_ROOT / Path(__file__)")
    return errors


def check_secrets_and_hygiene() -> List[str]:
    errors: List[str] = []
    skip_suffixes = {
        ".png", ".jpg", ".jpeg", ".pdf", ".docx", ".xlsx", ".zip", ".b64",
        ".bin", ".pt", ".pth", ".safetensors", ".onnx", ".npz", ".traineddata", ".pyc",
    }
    for p in sorted(ROOT.rglob("*")):
        if _should_skip(p) or not p.is_file():
            continue
        rel = p.relative_to(ROOT).as_posix()
        if ":WPSSyncID" in p.name:
            errors.append(f"{rel}: Windows-illegal NTFS ADS filename (*:WPSSyncID)")
            continue
        if p.name in (".env", "nb_access_key.txt") or p.name.endswith(".env"):
            continue
        if p.suffix.lower() in skip_suffixes:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for idx, line in enumerate(txt.splitlines(), 1):
            if SECRET_RE.search(line) and "replace-with" not in line and "example" not in line.lower():
                errors.append(f"{rel}:{idx}: potential plaintext API secret detected")

    if (ROOT / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            for tracked in proc.stdout.splitlines():
                t_norm = tracked.strip()
                if t_norm.endswith(".env") or t_norm == "deployment/nb_access_key.txt" or ":WPSSyncID" in t_norm:
                    errors.append(f"git tracked forbidden sensitive/illegal file: {t_norm}")
    return errors


def check_graph_pointer() -> List[str]:
    errors: List[str] = []
    ptr = ROOT / "graph" / "neo4j" / "active_graph_version.json"
    if not ptr.exists():
        return ["missing graph/neo4j/active_graph_version.json"]
    try:
        data = json.loads(ptr.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"invalid JSON in active_graph_version.json: {exc}"]
    if data.get("active_version") != "gv1-rc2":
        errors.append(f"active_graph_version.json active_version={data.get('active_version')!r}, expected 'gv1-rc2'")
    return errors


def check_skill_zips_isolated() -> Tuple[List[str], int, int]:
    errors: List[str] = []
    zips_dir = ROOT / "skills" / "nexent_zips"
    zips = sorted(zips_dir.glob("*.zip"))
    if len(zips) < 13:
        errors.append(f"expected >=13 skill zips in skills/nexent_zips, found {len(zips)}")
        return errors, len(zips), 0

    scripts_tested = 0
    clean_env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "PYTHONNOUSERSITE": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    with tempfile.TemporaryDirectory(prefix="htn_skill_iso_") as tmpdir:
        tmp_path = Path(tmpdir)
        for zp in zips:
            with zipfile.ZipFile(zp, "r") as zf:
                names = zf.namelist()
                if not any(n.endswith("/SKILL.md") or n == "SKILL.md" for n in names):
                    errors.append(f"{zp.name}: missing SKILL.md")
                zf.extractall(tmp_path)

            for py_member in [n for n in names if n.endswith(".py")]:
                script_file = tmp_path / py_member
                code = script_file.read_text(encoding="utf-8")
                for bad in SANDBOX_FORBIDDEN_NET_PATTERNS:
                    if bad in code:
                        errors.append(f"{zp.name}:{py_member}: forbidden offline sandbox network reference {bad!r}")
                proc = subprocess.run(
                    [sys.executable, "-I", str(script_file), "--help"],
                    cwd=str(tmp_path),
                    env=clean_env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                scripts_tested += 1
                if proc.returncode != 0:
                    errors.append(
                        f"{zp.name}:{py_member}: isolated python3 -I --help failed (rc={proc.returncode}): {proc.stderr.strip()}"
                    )
    return errors, len(zips), scripts_tested


def main() -> int:
    print(f"[ci_guardrails] Checking repository root: {ROOT}")
    all_errors: List[str] = []

    py_errs = check_python_rules()
    print(f"  [1/4] Python write & path portability rules: {'PASS' if not py_errs else f'FAIL ({len(py_errs)})'}")
    all_errors.extend(py_errs)

    sec_errs = check_secrets_and_hygiene()
    print(f"  [2/4] Secret hygiene & cross-platform filenames: {'PASS' if not sec_errs else f'FAIL ({len(sec_errs)})'}")
    all_errors.extend(sec_errs)

    gv_errs = check_graph_pointer()
    print(f"  [3/4] Active graph version pointer (gv1-rc2): {'PASS' if not gv_errs else f'FAIL ({len(gv_errs)})'}")
    all_errors.extend(gv_errs)

    zip_errs, n_zips, n_scripts = check_skill_zips_isolated()
    print(
        f"  [4/4] Isolated Skill ZIP contract ({n_zips} zips, {n_scripts} scripts with python3 -I): "
        f"{'PASS' if not zip_errs else f'FAIL ({len(zip_errs)})'}"
    )
    all_errors.extend(zip_errs)

    if all_errors:
        print("\nGuardrail violations:")
        for e in all_errors:
            print(f"  - {e}")
        return 1
    print("\nAll guardrails passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
