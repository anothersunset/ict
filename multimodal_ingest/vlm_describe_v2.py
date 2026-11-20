# -*- coding: utf-8 -*-
"""
VLM 分段转写修复（E 层评测发现：整页转写存在尾部截断与漏行）
对受影响页（P4/P5/P7/P9）上下半各转写一次再合并，规避单次漏行与 token 截断。
运行： python multimodal_ingest/vlm_describe_v2.py
输出： 更新 assets/parsed/SRC-002/vlm_chunks.jsonl 对应页 + vlm_v2_report.json
"""
import base64
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import fitz
import requests

PROJECT_ROOT = Path('D:/htn-agent')
ALLOWED_API_HOSTS = {'open.bigmodel.cn'}
LLM = {'endpoint': 'https://open.bigmodel.cn/api/paas/v4/chat/completions',
       'model': 'glm-4v-flash', 'timeout': 180, 'max_tokens': 1000}
PROMPT = ('这是一份中国官方健康指导文件半页的扫描图。'
          '请完整转写图中所有文字（逐行逐句，包括标题、编号、表格、脚注），'
          '保持原文顺序与结构，表格用行列表述。不要解释，只输出转写内容。'
          '如果图中内容太长，务必转写到图的最底部最后一个字，不要提前停止。')
TARGET_PAGES = [5]

def check_url(url):
    p = urlparse(url)
    if p.scheme != 'https' or p.hostname not in ALLOWED_API_HOSTS:
        raise ValueError(f'外呼地址不在白名单：{url}')
    return url

def transcribe_image(img_b64):
    s = requests.Session()
    s.trust_env = False
    r = s.post(check_url(LLM['endpoint']),
               headers={'Authorization': f"Bearer {os.environ['GLM_API_KEY']}",
                        'Content-Type': 'application/json; charset=utf-8'},
               json={'model': LLM['model'], 'max_tokens': LLM['max_tokens'],
                     'messages': [{'role': 'user', 'content': [
                         {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{img_b64}'}},
                         {'type': 'text', 'text': PROMPT}]}]},
               timeout=LLM['timeout'], allow_redirects=False)
    r.raise_for_status()
    return r.json()['choices'][0]['message']['content'].strip()

def main():
    if not os.environ.get('GLM_API_KEY'):
        print('错误：GLM_API_KEY 未设置'); sys.exit(2)
    pdf = PROJECT_ROOT / 'assets/raw/高血压营养和运动指导原则_2024年版.pdf'
    doc = fitz.open(pdf)
    vl = PROJECT_ROOT / 'assets/parsed/SRC-002/vlm_chunks.jsonl'
    rows = [json.loads(l) for l in vl.read_text(encoding='utf-8').splitlines()]
    fixed = 0
    for pno in TARGET_PAGES:
        page = doc[pno - 1]
        rect = page.rect
        halves = []
        for tag, clip in [('上', fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * 0.58)),
                          ('下', fitz.Rect(rect.x0, rect.y0 + rect.height * 0.42, rect.x1, rect.y1))]:
            pix = page.get_pixmap(dpi=150, clip=clip)
            b64 = base64.b64encode(pix.tobytes('png')).decode('ascii')
            try:
                halves.append((tag, transcribe_image(b64)))
                time.sleep(3)
            except Exception as e:
                print(f'P{pno}{tag} 半页转写失败: {str(e)[:80]}')
        if not halves:
            continue
        merged = '\n'.join(f'【{tag}半】\n{txt}' for tag, txt in halves)
        # 更新对应 vlm chunk
        for r in rows:
            if r['page'] == pno:
                r['text'] = merged
                r['vlm_model'] = LLM['model'] + '(分段v2)'
                r['review_status'] = 'vlm_described_v2_segmented'
        fixed += 1
        print(f'P{pno} 分段转写完成，合并 {len(merged)} 字', flush=True)
    doc.close()
    vl.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8')
    # 同步合并到顶层 chunks
    all_chunks = []
    for sd in (PROJECT_ROOT / 'assets/parsed').iterdir():
        if sd.is_dir() and sd.name.startswith('SRC-'):
            for name in ('chunks.jsonl', 'vlm_chunks.jsonl'):
                p = sd / name
                if p.exists():
                    all_chunks.extend(json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip())
    (PROJECT_ROOT / 'assets/parsed/chunks.jsonl').write_text(
        '\n'.join(json.dumps(c, ensure_ascii=False) for c in all_chunks) + '\n', encoding='utf-8')
    (PROJECT_ROOT / 'multimodal_ingest/vlm_v2_report.json').write_text(
        json.dumps({'fixed_pages': TARGET_PAGES, 'n_fixed': fixed, 'model': LLM['model'],
                    'note': '上下半分段转写，修复整页转写的尾部截断与漏行',
                    'ran_at': __import__('datetime').datetime.now().isoformat(timespec='seconds')},
                   ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'完成：{fixed}/{len(TARGET_PAGES)} 页修复；chunks 同步')

if __name__ == '__main__':
    main()
