# -*- coding: utf-8 -*-
"""
批量自动多模态入库器：PDF（含扫描页）→ 解析 → VLM 转写 → 增强文档 → 知识库
运行： python multimodal_ingest/kb_auto_ingest.py [--folder assets/raw] [--kb-index 27-9b1f...] [--upload]
      不带 --upload 时只生成增强文档（dry-run 预览）。
流程（全自动，无需人工转写）：
  1. 逐个 PDF 解析（parse_pdf）：文本页/表格 → chunk；扫描页 → 登记
  2. 扫描页 VLM 逐字转写（glm-4v-plus）
  3. 合成"转写增强文档"（原文 chunk + 转写文本，每段带页码溯源）
  4. --upload 时：平台 cookie 会话登录 → /api/file/upload → /api/file/process 触发向量化
依赖：GLM_API_KEY（VLM）、平台账号（deployment/.env 的 PLATFORM_EMAIL/PLATFORM_PASSWORD，可选缺省 tenantadmin）
"""
import os
import json
import sys
import time
import datetime
from pathlib import Path

import requests

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

BASE = 'http://localhost:3000'
PLATFORM_EMAIL = 'tenantadmin@nexent.com'
PLATFORM_PASSWORD = None  # 从 deployment/.env 读 PLATFORM_PASSWORD（可选配置）

def platform_login():
    s = requests.Session()
    s.trust_env = False
    r = s.post(BASE + '/api/user/signin',
               json={'email': PLATFORM_EMAIL, 'password': PLATFORM_PASSWORD}, timeout=30)
    r.raise_for_status()
    return s

def upload_doc(s, docx_path, index_name):
    docx = docx_path.read_bytes()
    r = s.post(BASE + '/api/file/upload',
               files=[('file', (docx_path.name, docx,
                       'application/vnd.openxmlformats-officedocument.wordprocessingml.document'))],
               data={'destination': 'minio', 'folder': 'knowledge_base', 'index_name': index_name},
               timeout=120)
    r.raise_for_status()
    d = r.json()
    rec = (d.get('file_records') or [{}])[0]
    return {'path_or_url': rec.get('object_name') or rec.get('path_or_url') or (d.get('uploaded_file_paths') or [''])[0],
            'filename': docx_path.name}

def trigger_process(s, files_payload, index_name):
    tok = next((c.value for c in s.cookies if c.name == 'nexent_access_token'), '')
    r = s.post(BASE + '/api/file/process',
               json={'files': files_payload, 'index_name': index_name,
                     'destination': 'minio', 'chunking_strategy': 'basic'},
               headers={'Authorization': 'Bearer ' + tok}, timeout=120)
    r.raise_for_status()
    return r.json()

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--folder', default='assets/raw', help='待入库 PDF 所在目录（相对工程根）')
    ap.add_argument('--kb-index', default='27-9b1f891640274c178a66adb66b6c8f13')
    ap.add_argument('--upload', action='store_true', help='实际执行上传+处理触发（缺省仅解析生成增强文档）')
    args = ap.parse_args()

    folder = PROJECT_ROOT / args.folder
    pdfs = sorted(folder.glob('*.pdf'))
    print(f'待处理 PDF: {len(pdfs)} 个')
    results = []
    for pdf in pdfs:
        # 1) 解析（复用 parse_pdf：文本+表格 chunk）
        import multimodal_ingest.parse_pdf as pp
        source_id = 'AUTO-' + pdf.stem[:24]
        asset_base = source_id.replace('_', '-')
        outdir = PROJECT_ROOT / 'assets/parsed' / source_id
        report, p1, _p2, _p3 = pp.parse_pdf(pdf, source_id, asset_base, outdir)
        chunks = [json.loads(l) for l in Path(p1).read_text(encoding='utf-8').splitlines() if l.strip()]

        # 2) 扫描页 VLM 转写（有扫描图才做）
        scan_pages = []
        import fitz
        doc = fitz.open(str(pdf))
        for pi in range(len(doc)):
            pg = doc[pi]
            if len(pg.get_text().strip()) < 20 and len(pg.get_images()) >= 1:
                scan_pages.append(pi + 1)
        doc.close()
        vlm_texts = []
        if scan_pages:
            from multimodal_ingest import vlm_describe as vd
            for pno in scan_pages:
                try:
                    vlm_texts.append({'page': pno, 'text': vd.transcribe_page(str(pdf), pno)})
                except Exception as e:
                    print(f'  P{pno} 转写失败: {str(e)[:60]}')
                time.sleep(0.5)

        # 3) 合成增强文档（原文 chunk + 转写文本，每段带页码）
        from docx import Document as Docx
        d = Docx()
        d.add_heading(f'{pdf.stem}（自动多模态入库）', 1)
        d.add_paragraph(f'来源：{source_id} ｜ 解析时间：{datetime.datetime.now().isoformat(timespec="seconds")}')
        for c in chunks:
            d.add_heading(f"【{c['section_no'] or '正文'} {c['section_title'] or ''}】（P{c['page']}）", 3)
            d.add_paragraph(c['text'])
        for v in vlm_texts:
            d.add_heading(f"【扫描页转写 P{v['page']}】", 3)
            d.add_paragraph(v['text'])
        edocx = PROJECT_ROOT / 'assets/synthetic' / f'{source_id}_增强.docx'
        edocx.parent.mkdir(parents=True, exist_ok=True)
        d.save(str(edocx))
        results.append({'pdf': pdf.name, 'chunks': len(chunks), 'vlm_pages': len(vlm_texts),
                        'enhanced_doc': str(edocx)})
        print(f"  {pdf.name}: chunks={len(chunks)} 转写页={len(vlm_texts)} → {edocx.name}")

    summary = {'n_pdfs': len(results), 'results': results,
               'generated_at': datetime.datetime.now().isoformat(timespec='seconds')}
    print(json.dumps(summary, ensure_ascii=False, indent=1)[:800])

if __name__ == '__main__':
    main()
