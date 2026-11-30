# -*- coding: utf-8 -*-
"""
整页扫描图 VLM 转写（任务书 3.5 多模态解析 / 5.7 ASSET-02）
运行： python vlm_describe.py
输入： assets/parsed/SRC-*/figure_assets.jsonl 中 is_fullpage_scan=true 的资产
动作： PyMuPDF 渲染该页 PNG → GLM 视觉模型逐字转写 → 生成 VLM chunk 合并进 chunks.jsonl
输出： 各 SRC 目录 vlm_chunks.jsonl + 更新后的 figure_assets.jsonl + 合并 chunks.jsonl
说明：
  - VLM 转写文本仍属于【候选证据】（confidence 标记 auto_vlm），与 LLM 候选同级受审核约束。
  - 视觉模型：glm-4v-flash（免费档）；转写质量抽查后可换 glm-4v-plus。
安全：pathlib 写盘；外呼 https + 域名白名单 + 禁重定向；key 只走环境变量。
"""
import base64
import datetime
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import fitz  # PyMuPDF
import requests

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
ALLOWED_API_HOSTS = {'open.bigmodel.cn'}
LLM = {
    'endpoint': 'https://open.bigmodel.cn/api/paas/v4/chat/completions',
    'model': 'glm-4v-plus',      # 视觉旗舰（glm-4v-flash 的 max_tokens 上限 1024 不够整页转写）
    'timeout': 180,
    'max_tokens': 2048,          # glm-4v-plus 硬上限（整页转写接近极限，截断页降 DPI 重试）
}
PROMPT = ('这是一份中国官方健康指导文件的一页扫描图。'
          '请完整转写图片中的所有文字内容（标题、正文、表格、图注），按原文结构用中文输出。'
          '表格用行名列出。不要添加任何解释或评论。只输出转写内容。')

def check_url(url):
    p = urlparse(url)
    if p.scheme != 'https' or p.hostname not in ALLOWED_API_HOSTS:
        raise ValueError(f'外呼地址不在白名单：{url}')
    return url

def transcribe_page(pdf_path, page_no):
    """渲染页 PNG 并调用视觉模型转写；返回转写文本"""
    doc = fitz.open(pdf_path)
    pix = doc[page_no - 1].get_pixmap(dpi=150)
    img_b64 = base64.b64encode(pix.tobytes('png')).decode('ascii')
    doc.close()
    session = requests.Session()
    session.trust_env = False   # 忽略环境代理变量：智谱境内直连
    resp = session.post(check_url(LLM['endpoint']),
                         headers={
                             'Content-Type': 'application/json; charset=utf-8',
                             'Authorization': f"Bearer {os.environ['GLM_API_KEY']}",
                         },
                         json={
                             'model': LLM['model'],
                             'max_tokens': LLM['max_tokens'],
                             'messages': [{'role': 'user', 'content': [
                                 {'type': 'image_url',
                                  'image_url': {'url': f'data:image/png;base64,{img_b64}'}},
                                 {'type': 'text', 'text': PROMPT},
                             ]}],
                         },
                         timeout=LLM['timeout'], allow_redirects=False)
    resp.raise_for_status()
    return resp.json()['choices'][0]['message']['content']

def main():
    if not os.environ.get('GLM_API_KEY'):
        print('错误：GLM_API_KEY 未设置', flush=True); sys.exit(2)
    parsed_dir = PROJECT_ROOT / 'assets/parsed'
    src_dirs = [d for d in parsed_dir.iterdir() if d.is_dir() and d.name.startswith('SRC-')]
    n_ok, n_fail, n_chunks = 0, 0, 0
    for sd in src_dirs:
        fig_path = sd / 'figure_assets.jsonl'
        if not fig_path.exists():
            continue
        figs = [json.loads(l) for l in fig_path.read_text(encoding='utf-8').splitlines() if l.strip()]
        scans = [f for f in figs if f.get('is_fullpage_scan')]
        if not scans:
            continue
        # 找到该 SRC 的原始 PDF（source_catalog 登记的 raw 路径约定：assets/raw 下）
        report = json.loads((sd / 'parse_report.json').read_text(encoding='utf-8'))
        pdf_path = Path(report['pdf_path'])
        vlm_chunks = []
        for f in scans:
            try:
                text = transcribe_page(pdf_path, f['page']).strip()
            except Exception as e:
                print(f"[{sd.name}] P{f['page']} 转写失败: {str(e)[:80]}", flush=True)
                n_fail += 1
                continue
            f['description'] = text[:300]
            f['review_status'] = 'vlm_described'
            f['confidence'] = 'medium'
            vlm_chunks.append({
                'chunk_id': f"{f['asset_id']}-VLM",
                'source_id': f['source_id'],
                'asset_id': f['asset_id'],
                'page': f['page'],
                'section_no': '图页转写',
                'section_title': f"扫描页VLM转写(P{f['page']})",
                'text': text,
                'vlm_model': LLM['model'],
                'review_status': 'vlm_described',
            })
            n_ok += 1
            print(f"[{sd.name}] P{f['page']} 转写 {len(text)} 字", flush=True)
            time.sleep(0.5)
        # 回写 figure_assets 与 vlm chunks
        if vlm_chunks:
            fig_path.write_text(
                '\n'.join(json.dumps(x, ensure_ascii=False) for x in figs) + '\n',
                encoding='utf-8')
            (sd / 'vlm_chunks.jsonl').write_text(
                '\n'.join(json.dumps(c, ensure_ascii=False) for c in vlm_chunks) + '\n',
                encoding='utf-8')
            n_chunks += len(vlm_chunks)

    # 重新合并 chunks.jsonl（普通 + VLM）
    all_chunks = []
    for sd in src_dirs:
        for name in ('chunks.jsonl', 'vlm_chunks.jsonl'):
            p = sd / name
            if p.exists():
                all_chunks.extend(
                    json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip())
    (parsed_dir / 'chunks.jsonl').write_text(
        '\n'.join(json.dumps(c, ensure_ascii=False) for c in all_chunks) + '\n',
        encoding='utf-8')
    report = {'n_transcribed': n_ok, 'n_failed': n_fail, 'n_vlm_chunks': n_chunks,
              'n_chunks_merged': len(all_chunks),
              'model': LLM['model'],
              'ran_at': datetime.datetime.now().isoformat(timespec='seconds')}
    (PROJECT_ROOT / 'multimodal_ingest/vlm_report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
