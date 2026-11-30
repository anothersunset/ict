# -*- coding: utf-8 -*-
"""
扫描页 VLM 转写文本 → 知识库补充文档导出（让 RAG 通道覆盖扫描页知识）
运行： python multimodal_ingest/export_vlm_kb.py
输入： assets/parsed/SRC-*/vlm_chunks.jsonl
输出： assets/synthetic/扫描页VLM转写文本_知识库补充.docx
说明：文档按页组织，每段保留"来源页码"标注（检索命中后可溯源到扫描页）。
      上传 Nexent 知识库后，RAG 通道即可覆盖扫描页知识（与图谱通道对称）。
"""
import os
from pathlib import Path

from docx import Document
from docx.shared import Pt, RGBColor

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
OUT = PROJECT_ROOT / 'assets/synthetic/扫描页VLM转写文本_知识库补充.docx'

def main():
    src_dirs = sorted((PROJECT_ROOT / 'assets/parsed').glob('SRC-*'))
    doc = Document()
    title = doc.add_paragraph()
    title.alignment = 1
    r = title.add_run('高血压营养和运动指导原则（2024年版）——扫描页转写全文')
    r.font.size = Pt(16); r.bold = True
    p = doc.add_paragraph()
    p.add_run('本文档为《高血压营养和运动指导原则（2024年版）》PDF 中扫描页的视觉模型逐字转写文本，'
              '按页组织，用于补充该文件在知识库中的可检索内容。每节标题标注原文页码。').font.size = Pt(10)

    n_pages = 0
    for sd in src_dirs:
        vlm_path = sd / 'vlm_chunks.jsonl'
        if not vlm_path.exists():
            continue
        for line in vlm_path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            c = json.loads(line)
            h = doc.add_heading(f"【原文第 {c['page']} 页】{c.get('section_title') or '扫描页转写'}", 2)
            body = doc.add_paragraph()
            body.add_run(c['text']).font.size = Pt(11)
            n_pages += 1

    doc.save(str(OUT))
    print(f'已导出 {n_pages} 个转写页 → {OUT}')
    print('请将此文档上传至 Nexent 知识库「高血压健康管理」')

if __name__ == '__main__':
    import json
    main()
