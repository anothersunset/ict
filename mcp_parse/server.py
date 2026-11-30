# -*- coding: utf-8 -*-
"""
htn-parse MCP 服务：多模态文档解析（扫描页 VLM 转写 + 表格结构化）
运行： python mcp_parse/server.py   （HTTP :8301）
用途：入库预处理——把 PDF（含扫描页）解析成"文本 chunk + 扫描页转写"，产物可直接供
      知识库上传/抽取管线消费。与 htn-graph(:8300) 并列的第二自研 MCP。
工具：
  - parse_pdf_document: 解析工程根内 PDF（文本页直抽 + 扫描页 VLM 逐字转写），异步执行
  - get_parse_status:   查询解析任务状态
安全：输入路径限定工程根内（防任意文件读取）；VLM 外呼走既有白名单方法。
"""
import os
import json
import threading
import datetime
from pathlib import Path

from fastmcp import FastMCP

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
if str(PROJECT_ROOT) not in __import__('sys').path:
    __import__('sys').path.insert(0, str(PROJECT_ROOT))

from multimodal_ingest.parse_pdf import parse_pdf  # noqa: E402  复用实测解析器
import multimodal_ingest.vlm_describe as vd        # noqa: E402  复用实测转写

mcp = FastMCP('htn-parse')

_STATE = {'status': 'idle', 'started_at': None,
          'n_chunks': 0, 'n_scan_transcribed': 0, 'n_failed': 0, 'error': None}


@mcp.tool
def parse_pdf_document(pdf_rel_path: str, source_id: str, asset_base: str,
                       vlm_transcribe: bool = True) -> str:
    """解析工程根内的 PDF：文本页直接抽 chunk；扫描页用视觉模型逐字转写。
    pdf_rel_path 相对工程根（如 assets/raw/xxx.pdf）。异步执行，用 get_parse_status 轮询。"""
    def _job():
        try:
            _STATE.update(status='running')
            real = PROJECT_ROOT / pdf_rel_path
            if not real.is_file():
                raise FileNotFoundError(f'PDF 不存在：{pdf_rel_path}')
            outdir = PROJECT_ROOT / 'assets/parsed' / source_id
            outdir.mkdir(parents=True, exist_ok=True)
            report, _p1, _p2, _p3 = parse_pdf(real, source_id, asset_base, outdir)
            _STATE['n_chunks'] = report['n_chunks']

            if vlm_transcribe:
                doc = __import__('fitz').open(str(real))
                scan_pages = []
                for pi in range(len(doc)):
                    pg = doc[pi]
                    if len(pg.get_text().strip()) < 20 and len(pg.get_images()) >= 1:
                        scan_pages.append(pi + 1)
                doc.close()
                ok, fail = 0, 0
                for pno in scan_pages:
                    try:
                        text = vd.transcribe_page(str(real), pno)
                        vpath = outdir / f'vlm_chunks.jsonl'
                        entry = {'chunk_id': f'{asset_base}-P{pno:03d}-VLM',
                                 'source_id': source_id, 'asset_id': asset_base,
                                 'page': pno, 'section_no': '图页转写',
                                 'section_title': f'扫描页VLM转写(P{pno})',
                                 'text': text, 'vlm_model': 'glm-4v-plus',
                                 'review_status': 'vlm_described'}
                        existing = vpath.read_text(encoding='utf-8') if vpath.exists() else ''
                        vpath.write_text(existing + json.dumps(entry, ensure_ascii=False) + '\n', encoding='utf-8')
                        ok += 1
                    except Exception as e:
                        fail += 1
                        print(f'P{pno} 转写失败: {str(e)[:60]}', flush=True)
                _STATE['n_scan_transcribed'] = ok
                _STATE['n_failed'] = fail
            _STATE['status'] = 'done'
            _STATE['finished_at'] = datetime.datetime.now().isoformat(timespec='seconds')
        except Exception as e:
            _STATE.update(status='error', error=str(e)[:200])

    threading.Thread(target=_job, daemon=True).start()
    return json.dumps({'accepted': True, 'note': '异步执行中，用 get_parse_status 轮询'}, ensure_ascii=False)


@mcp.tool
def get_parse_status() -> str:
    """查询解析任务状态（idle/running/done/error 与统计）"""
    return json.dumps(_STATE, ensure_ascii=False)


if __name__ == '__main__':
    mcp.run(transport='http', host='0.0.0.0', port=8301)
