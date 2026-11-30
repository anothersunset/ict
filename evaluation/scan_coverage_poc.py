# -*- coding: utf-8 -*-
"""
扫描页覆盖率 PoC（新增带扫描页 PDF 测试的前置验证）
方法：合成扫描件（ground truth 已知）→ VLM 逐字转写 → 与原文页字符对齐率量化
指标：
  - char_recall：原文字符在转写文本中的覆盖率（归一化后 bigram 集合重合）
  - 页级对账：每页转写字符数/原文字符数比率
产出： evaluation/scan_coverage_poc.json
"""
import os
import json
import re
import sys
import datetime
from pathlib import Path

import requests
import fitz

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
DS_KEY = None
for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
    if line.startswith('DEEPSEEK_API_KEY='):
        DS_KEY = line.split('=', 1)[1].strip()

def norm_cn(s):
    """中文文本归一：去空白/标点，只留核心字符"""
    return re.sub(r'[\s，。；：、（）""（）,.;:()\-—·《》【】\d%gmlmLkgcm²/]', '', s or '')

def char_recall(orig, transcribed):
    """字符对齐率：原文 biggram 集合在转写文本中的命中比例"""
    a = norm_cn(orig)
    b = norm_cn(transcribed)
    if len(a) < 2:
        return None
    bigrams = [a[i:i+2] for i in range(len(a) - 1)]
    hit = sum(1 for bg in bigrams if bg in b)
    return round(hit / len(bigrams), 3)

def vlm_transcribe(png_bytes):
    import base64
    s = requests.Session()
    s.trust_env = False
    img_b64 = base64.b64encode(png_bytes).decode('ascii')
    r = s.post('https://api.deepseek.com/v1/chat/completions',
               headers={'Authorization': f'Bearer {DS_KEY}', 'Content-Type': 'application/json'},
               json={'model': 'deepseek-flash', 'max_tokens': 8000, 'effort': 'low',
                     'messages': [{'role': 'user', 'content': [
                         {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{img_b64}'}},
                         {'type': 'text',
                          'text': '请完整逐字转写图片中的所有文字内容（标题、正文、表格），'
                                  '按原文结构用中文输出，表格用 markdown 行列出。不要添加任何解释。'}]}]},
               timeout=240)
    r.raise_for_status()
    return r.json()['choices'][0]['message']['content']

def main():
    # 测试页：WS/T 872 的 P3（血压测量）、P5（随访+转诊）、P6（健康教育+表2）
    src = fitz.open(str(PROJECT_ROOT / 'assets/raw/WS_T_872-2025_基层医疗卫生机构高血压防治管理标准.pdf'))
    pages = [2, 4, 5]  # 0-based：P3/P5/P6
    results = []
    for pno in pages:
        orig_text = src[pno].get_text()
        pix = src[pno].get_pixmap(dpi=150)
        transcribed = vlm_transcribe(pix.tobytes('png'))
        cr = char_recall(orig_text, transcribed)
        ratio = round(len(norm_cn(transcribed)) / max(len(norm_cn(orig_text)), 1), 2)
        results.append({'page': pno + 1, 'orig_chars': len(norm_cn(orig_text)),
                        'transcribed_chars': len(norm_cn(transcribed)),
                        'char_recall': cr, 'char_ratio': ratio,
                        'transcribed_head': transcribed[:150].replace('\n', ' ')})
        print(f"P{pno+1}: char_recall={cr} 字符比={ratio} | 转写头: {transcribed[:80].replace(chr(10),' ')}")

    valid = [r for r in results if r['char_recall'] is not None]
    avg = round(sum(r['char_recall'] for r in valid) / len(valid), 3)
    out = {
        'experiment': '扫描页覆盖率 PoC（合成扫描件，ground truth 已知）',
        'source': 'WS/T 872-2025 合成扫描版（P3/P5/P6 三页抽样）',
        'model': 'deepseek-flash vision（effort=low）',
        'results': results, 'avg_char_recall': avg,
        'interpretation': 'char_recall=原文 bigram 在转写文本中的命中率；≥0.9 视为高质量转写',
        'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    (PROJECT_ROOT / 'evaluation/scan_coverage_poc.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'\n平均字符对齐率: {avg}')
    print('已写 evaluation/scan_coverage_poc.json')

if __name__ == '__main__':
    main()
