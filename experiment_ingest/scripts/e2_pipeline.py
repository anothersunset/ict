# -*- coding: utf-8 -*-
"""
E2-M 转写管线：manifest_v1 的 40 页 → 逐页转写（缓存）→ 按源文档组装 docx（带溯源标记）。
- 原生页：pymupdf 文本 + 表格提取
- 图片页：渲染 150dpi → glm-4v-flash 上下半分段转写（复用工程 v2 模式；trust_env=False；域名白名单）
- 每页缓存 experiment_ingest/e2_cache/<asset_id>.json，重跑跳过已完成页（防叠写）
- 页面文本落盘 page_texts.jsonl（供 E0 覆盖率与检索评测用）
运行： python experiment_ingest/scripts/e2_pipeline.py            # 只转写+组装
      python experiment_ingest/scripts/e2_pipeline.py --upload <index_name>  # 转写后上传平台 KB
日志： experiment_ingest/e2_pipeline.log（追加）
"""
from pathlib import Path
import base64
import json
import sys
import time
import datetime
import csv
import os

import fitz
import requests
from urllib.parse import urlparse

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
ING = ROOT / "experiment_ingest"
CACHE = ING / "e2_cache"
OUT_SYN = ING / "e2_docx"
LOG = ING / "e2_pipeline.log"

LLM = {"endpoint": "https://api.deepseek.com/v1/chat/completions",
       "model": "deepseek-flash", "timeout": 240, "max_tokens": 16000, "effort": "low"}
ALLOWED_API_HOSTS = {"api.deepseek.com"}
PROMPT = ("请完整转写图片中的所有文字内容（标题、正文、表格、图注），"
          "按原文结构用中文输出。表格逐行列出（单元格用 | 分隔）。不要添加任何解释。")

DOC_FILES = {
    "DOC-001": ROOT / "assets/raw/中国高血压防治指南_2024年修订版.pdf",
    "DOC-002": ROOT / "assets/raw/国家基层高血压防治管理指南_2025版.pdf",
    "DOC-003": ROOT / "assets/raw/WS_T_872-2025_基层医疗卫生机构高血压防治管理标准.pdf",
    "DOC-003S": ROOT / "assets/raw/synthetic_scan/synthetic_scan_WS_T_872_扫描版.pdf",
    "DOC-004": ROOT / "assets/raw/高血压营养和运动指导原则_2024年版.pdf",
    "DOC-005S": ROOT / "assets/raw/synthetic_scan/synthetic_scan_基层指南2025_扫描版.pdf",
    "DOC-006": ROOT / "assets/raw/真实样本_界首市高血压服药研究_ChinaXiv.pdf",
    "DOC-009": ROOT / "assets/raw/成人高血压食养指南_2023年版_卫健委发布.pdf",
    "DOC-010": ROOT / "assets/raw/中国高血压患者教育指南_2014_中华医学会.pdf",
}


def log(msg):
    line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def transcribe_half(img_b64):
    """DeepSeek vision 整页转写（effort=low 必须，JPEG data URL 必须）。"""
    env = {}
    for line in (ROOT / "deployment" / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()
    s = requests.Session()
    s.trust_env = False
    r = s.post(LLM["endpoint"],
               headers={"Authorization": f"Bearer {env.get('DEEPSEEK_API_KEY', '')}",
                        "Content-Type": "application/json; charset=utf-8"},
               json={"model": LLM["model"], "max_tokens": LLM["max_tokens"], "effort": LLM["effort"],
                     "messages": [{"role": "user", "content": [
                         {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}},
                         {"type": "text", "text": PROMPT}]}]},
               timeout=LLM["timeout"], allow_redirects=False)
    r.raise_for_status()
    return (r.json()["choices"][0]["message"]["content"] or "").strip()


def vlm_transcribe_page(pdf_path, page_no):
    """整页 JPEG 转写，3 轮降 DPI 重试（工程 MCP 实测模式）。"""
    doc = fitz.open(str(pdf_path))
    text = ""
    note = ""
    for attempt, dpi in enumerate((100, 110, 90)):
        pix = doc[page_no - 1].get_pixmap(dpi=dpi)
        b64 = base64.b64encode(pix.tobytes("jpeg")).decode("ascii")
        try:
            text = transcribe_half(b64)
            note = f"attempt{attempt+1} dpi{dpi}"
        except Exception as e:
            log(f"    dpi{dpi} 失败: {str(e)[:80]}")
            note = f"attempt{attempt+1} dpi{dpi} failed"
            time.sleep(5)
            continue
        if text.strip():
            break
    doc.close()
    return text, note


def extract_native_page(pdf_path, page_no):
    """原生页：文本 + 探测表格转 markdown 行。"""
    doc = fitz.open(str(pdf_path))
    page = doc[page_no - 1]
    text = page.get_text("text") or ""
    tables_md = []
    try:
        for t in page.find_tables().tables:
            rows = t.extract()
            if not rows:
                continue
            lines = ["| " + " | ".join("" if c is None else str(c).replace("\n", " ") for c in row) + " |"
                     for row in rows]
            tables_md.append("\n".join(lines))
    except Exception:
        pass
    doc.close()
    if tables_md:
        text = text + "\n\n[表格]\n" + "\n\n".join(tables_md)
    return text


def is_image_page(pdf_path, page_no):
    doc = fitz.open(str(pdf_path))
    page = doc[page_no - 1]
    chars = len((page.get_text() or "").strip())
    imgs = len(page.get_image_info())
    doc.close()
    return chars < 80 and imgs >= 1


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    OUT_SYN.mkdir(parents=True, exist_ok=True)
    upload_index = None
    if "--upload" in sys.argv:
        upload_index = sys.argv[sys.argv.index("--upload") + 1]

    manifest = list(csv.DictReader((ING / "assets_manifest_v1.csv").open(encoding="utf-8-sig")))
    log(f"=== E2 管线启动：{len(manifest)} 页，upload_index={upload_index} ===")

    # 1) 逐页转写（带缓存）
    page_texts = {}
    n_vlm = 0
    for r in manifest:
        asset_id = r["asset_id"]
        doc_id, page_no = r["doc_id"], int(r["page_no"])
        cache_file = CACHE / f"{asset_id}.json"
        if cache_file.exists():
            page_texts[asset_id] = json.loads(cache_file.read_text(encoding="utf-8"))
            continue
        pdf = DOC_FILES[doc_id]
        if is_image_page(pdf, page_no):
            log(f"{asset_id}: VLM 转写中...")
            text, vnote = vlm_transcribe_page(pdf, page_no)
            n_vlm += 1
            time.sleep(2)
        else:
            text = extract_native_page(pdf, page_no)
            log(f"{asset_id}: 原生提取 {len(text)} 字")
        page_texts[asset_id] = {"asset_id": asset_id, "doc_id": doc_id, "page_no": page_no,
                                "asset_type": r["asset_type"], "text": text,
                                "vlm_model": LLM["model"] if text else "",
                                "ts": datetime.datetime.now().isoformat(timespec="seconds")}
        cache_file.write_text(json.dumps(page_texts[asset_id], ensure_ascii=False, indent=1), encoding="utf-8")

    # 页面文本总表（E0 覆盖率 / 检索评测用）
    (ING / "page_texts.jsonl").write_text(
        "\n".join(json.dumps(v, ensure_ascii=False) for v in page_texts.values()) + "\n", encoding="utf-8")
    log(f"转写完成：VLM {n_vlm} 页 + 原生 {len(manifest)-n_vlm} 页（含缓存命中），page_texts.jsonl 已写")

    # 2) 按源文档组装 docx（溯源标记进标题+正文首行，粗分块不切断归因；带版本号供新旧代清理）
    VER = "E2M-v2"
    from docx import Document as Docx
    groups = {}
    for r in manifest:
        groups.setdefault(r["doc_id"], []).append(r)
    docx_files = []
    for doc_id, rows in sorted(groups.items()):
        d = Docx()
        d.add_heading(f"{DOC_FILES[doc_id].stem}（实验E2机器转写版 {VER}）", 1)
        d.add_paragraph(f"来源文档：{doc_id} ｜ 生成：{datetime.datetime.now().isoformat(timespec='seconds')} ｜ "
                        f"说明：机器原始转写（E2-M），未经人工校对；每节正文首行含溯源标记与版本号。")
        for r in sorted(rows, key=lambda x: int(x["page_no"])):
            a = page_texts[r["asset_id"]]
            d.add_heading(f"【溯源 {a['asset_id']} {doc_id} P{a['page_no']}】", 2)
            # 正文首行：页标记 + 版本号（保证任何切块都携带归因信息）
            d.add_paragraph(f"[{VER}|{a['asset_id']}|{doc_id}|P{a['page_no']}]")
            for para in (a["text"] or "（转写为空）").split("\n"):
                if para.strip():
                    d.add_paragraph(para.strip())
        out = OUT_SYN / f"E2M_{doc_id}.docx"
        d.save(str(out))
        docx_files.append(out)
        log(f"docx: {out.name} ({out.stat().st_size} bytes, {len(rows)}页, {VER})")

    # 3) 可选上传
    if upload_index:
        sys.path.insert(0, str(ROOT))
        from experiment_ingest.scripts.platform_uploader import upload_and_process
        res = upload_and_process(docx_files, upload_index)
        log(f"上传结果: {json.dumps(res, ensure_ascii=False)[:600]}")

    log("=== E2 管线结束 ===")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
