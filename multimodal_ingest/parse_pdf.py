# -*- coding: utf-8 -*-
"""
PDF 解析器 v0：把来源 PDF 解析成 TextChunk / TableAsset / FigureAsset（任务书 3.5、6.1 第 2 步）
运行： python parse_pdf.py            （解析目标写在 RUN_CONFIG 常量，换目标改常量）
输出： assets/parsed/chunks.jsonl、table_assets.jsonl、figure_assets.jsonl、parse_report.json
设计：
  - 国标/规范 PDF 结构规整：章节编号（如 8.3.1）独立成行，后面跟正文 → 按编号行切 chunk
  - 每页开头剥掉页眉（标准号 + 页码）
  - 表格用 PyMuPDF find_tables()；勾选矩阵类复杂表标注低置信，转人工核验（任务书 3.5 验收控制）
  - 大量矢量绘图（drawings）+ 文本的页面视为流程图页，登记 FigureAsset，低置信
安全：路径为工程根白名单常量；写盘统一用 pathlib（工程落盘规范）
"""
import datetime
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import fitz  # PyMuPDF

RE_SECTION_NO = re.compile(r'^(\d{1,2}(?:\.\d{1,2}){0,2})$')      # 1 / 4.1 / 8.3.1
RE_PAGE_HEADER = re.compile(r'^WS/T\s*872[—-]2025$')               # 本标准页眉（—或-）
RE_LIST_ITEM = re.compile(r'^[a-h]\)')                             # a) b) c) 列表项
RE_TABLE_CAPTION = re.compile(r'^表\s*(\d+)', re.M)                # 表1 ...（页面级多行匹配）
# Wingdings 勾选符号的私有区编码（PDF 里 ✓ 常以此形式存在）
PUA_CHECK = '\uf050'
RE_APPENDIX = re.compile(r'附录\s*([A-J])$')                      # 附录A（竖排合并后可能带孤立标号 AA）
RE_REFS = re.compile(r'^参考文献$')                                # 参考文献（竖排合并后）

# 工程根（所有路径的唯一起点，白名单常量）
PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])

# 解析目标（多文档列表；换语料改这里。txt 型来源走 REFS 纯文本通道）
DOCS = [
    {
        'type': 'pdf',
        'path': 'assets/raw/WS_T_872-2025_基层医疗卫生机构高血压防治管理标准.pdf',
        'source_id': 'SRC-001',
        'asset_base': 'HTN-STD-2025-DOC-0001',
    },
    {
        'type': 'pdf',
        'path': 'assets/raw/高血压营养和运动指导原则_2024年版.pdf',
        'source_id': 'SRC-002',
        'asset_base': 'HTN-GDL-2024-DOC-0002',
    },
    {
        'type': 'txt',
        'path': 'assets/raw/SRC003_2024基本公共卫生服务通知_正文.txt',
        'source_id': 'SRC-003',
        'asset_base': 'HTN-POL-2024-DOC-0003',
    },
    {
        'type': 'pdf',
        'path': 'assets/raw/国家基层高血压防治管理指南_2025版.pdf',
        'source_id': 'SRC-004',
        'asset_base': 'HTN-GDL-2025-DOC-0004',
    },
    {
        'type': 'pdf',
        'path': 'assets/raw/中国高血压防治指南_2024年修订版.pdf',
        'source_id': 'SRC-005',
        'asset_base': 'HTN-GDL-2024-DOC-0005',
    },
]

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()

def merge_single_char_lines(lines):
    """合并竖排标题：连续的单字符行（如 附/录/A）拼成一行（PDF 竖排排版逐字拆行）"""
    out, buf = [], []
    for ln in lines:
        if len(ln) == 1:
            buf.append(ln)
        else:
            if buf:
                out.append(''.join(buf))
                buf = []
            out.append(ln)
    if buf:
        out.append(''.join(buf))
    return out

def strip_page_header(lines):
    """剥页眉：首行匹配标准号，随后 1 行页码；返回剩余行"""
    if lines and RE_PAGE_HEADER.match(lines[0]):
        rest = lines[1:]
        if rest and re.fullmatch(r'\d+', rest[0].strip()):
            rest = rest[1:]
        return rest
    return lines

def parse_txt(txt_path, source_id, asset_base):
    """纯文本来源（如网页正文）按段落切 chunk；无表格/图资产"""
    chunks = []
    text = txt_path.read_text(encoding='utf-8')
    # 按空行切段落，聚合到约 400 字一块
    paras = [p.strip() for p in text.replace('\r\n', '\n').split('\n') if p.strip()]
    buf, seq = [], 0
    for p in paras:
        buf.append(p)
        if sum(len(x) for x in buf) >= 400:
            seq += 1
            chunks.append({
                'chunk_id': f'{asset_base}-T{seq:03d}',
                'source_id': source_id,
                'asset_id': asset_base,
                'page': seq,               # txt 无页码概念，用块序号占位溯源
                'section_no': '全文',
                'section_title': '',
                'text': '\n'.join(buf),
            })
            buf = []
    if buf:
        seq += 1
        chunks.append({
            'chunk_id': f'{asset_base}-T{seq:03d}',
            'source_id': source_id, 'asset_id': asset_base, 'page': seq,
            'section_no': '全文', 'section_title': '', 'text': '\n'.join(buf),
        })
    return chunks, [], [], {'pdf_path': str(txt_path), 'sha256': sha256_file(txt_path),
                            'n_pages': 0, 'doc_title': '', 'n_chunks': len(chunks),
                            'n_tables': 0, 'n_figures': 0, 'notes': ['txt 来源：无页码/表格/图']}

def parse_pdf(pdf_path, source_id, asset_base, outdir):
    doc = fitz.open(pdf_path)
    chunks, tables, figures = [], [], []
    parse_notes = []

    cur_section_no = ''       # 当前章节号，如 8.3.1
    cur_section_title = ''    # 当前章节标题
    cur_lines = []            # 当前 chunk 累积的正文行
    doc_title = ''            # 正文首页大标题

    def flush_chunk(page_no):
        """把累积行落成一个 TextChunk"""
        nonlocal cur_lines
        if not cur_lines:
            return
        text = '\n'.join(cur_lines).strip()
        if len(text) < 2:
            cur_lines = []
            return
        seq = len(chunks) + 1
        chunks.append({
            'chunk_id': f'{asset_base}-P{page_no:03d}-C{seq:03d}',
            'source_id': source_id,
            'asset_id': asset_base,
            'page': page_no,
            'section_no': cur_section_no,
            'section_title': cur_section_title,
            'text': text,
        })
        cur_lines = []

    for page_idx in range(len(doc)):
        page = doc[page_idx]
        page_no = page_idx + 1
        raw_text = page.get_text('text')
        lines = [ln.strip() for ln in raw_text.split('\n') if ln.strip()]
        lines = strip_page_header(lines)
        lines = merge_single_char_lines(lines)

        # --- 表格检测 ---
        try:
            tabs = page.find_tables()
        except Exception as e:  # find_tables 偶发解析异常，不中断整页
            tabs = None
            parse_notes.append(f'P{page_no}: find_tables 异常 {e}')
        if tabs and tabs.tables:
            for t_idx, tab in enumerate(tabs.tables, start=1):
                rows = tab.extract() or []
                # Wingdings 勾选符（\uf050 等 PUA 字符）→ 规范"√"
                rows = [[(str(c).replace(PUA_CHECK, '√') if c else c) for c in r] for r in rows]
                n_rows, n_cols = len(rows), (len(rows[0]) if rows else 0)
                caption = ''
                m = RE_TABLE_CAPTION.search(raw_text)
                if m:
                    after = raw_text[m.end():].strip().split('\n')
                    caption = f'表{m.group(1)} ' + (after[0].strip() if after else '')
                non_empty = sum(1 for r in rows for c in r if c and str(c).strip())
                # 勾选矩阵类：大量空单元格（✓ 符号抽不出）→ 低置信，转人工核验
                density = non_empty / max(n_rows * n_cols, 1)
                tables.append({
                    'asset_id': f'{asset_base}-P{page_no:03d}-T{t_idx:02d}',
                    'source_id': source_id,
                    'parent_asset_id': asset_base,
                    'page': page_no,
                    'caption': caption,
                    'n_rows': n_rows,
                    'n_cols': n_cols,
                    'density': round(density, 3),
                    'confidence': 'low' if density < 0.5 else 'medium',
                    'review_status': 'pending_manual_check',
                    'data': rows,
                })

        # --- 图/流程图检测：矢量绘图多，或 整页图（几乎无文本+嵌入图片），或 含嵌入图片（正文页） ---
        n_drawings = len(page.get_drawings())
        n_images = len(page.get_images())
        is_fullpage_scan = len(raw_text.strip()) < 20 and n_images >= 1   # 扫描型整页图
        if ((n_drawings > 15 or n_images >= 1 and page_no > 2) or is_fullpage_scan) \
                and not (tabs and tabs.tables):
            figures.append({
                'asset_id': f'{asset_base}-P{page_no:03d}-F01',
                'source_id': source_id,
                'parent_asset_id': asset_base,
                'page': page_no,
                'caption': '',
                'n_drawings': n_drawings,
                'n_images': n_images,
                'is_fullpage_scan': is_fullpage_scan,
                'description': '',          # 留给 OCR/VLM 生成（任务书 5.7 ASSET-02）
                'confidence': 'low',
                'review_status': 'pending_manual_check',
            })

        # --- 正文流：按章节编号行切 chunk ---
        just_after_no = False   # 是否处于"编号行的紧邻下一行"位置（只有这里可捕标题）
        for ln in lines:
            if not doc_title and len(ln) > 8 and '高血压' in ln and '标准' in ln:
                doc_title = ln            # 正文首页大标题（含"高血压"的"……标准"长行）
                continue
            m = RE_SECTION_NO.match(ln)
            if m and not RE_LIST_ITEM.match(ln):
                flush_chunk(page_no)          # 新章节开始：先落盘上一段
                cur_section_no = m.group(1)
                cur_section_title = ''
                just_after_no = True
                continue
            ma = RE_APPENDIX.search(ln)       # 附录切换：附录A / AA附录A（竖排合并）
            if ma and len(ln) <= 8:
                flush_chunk(page_no)
                cur_section_no = f'附录{ma.group(1)}'
                cur_section_title = ''
                just_after_no = True
                continue
            if RE_REFS.match(ln):             # 参考文献切换
                flush_chunk(page_no)
                cur_section_no = '参考文献'
                cur_section_title = ''
                just_after_no = True
                continue
            if (just_after_no and cur_section_no and not cur_section_title
                    and not RE_LIST_ITEM.match(ln) and len(ln) <= 30):
                cur_section_title = ln        # 编号行紧邻短行 = 章节标题
                just_after_no = False
            else:
                just_after_no = False
            cur_lines.append(ln)              # 标题行也进正文，chunk.text 保留完整原文
        flush_chunk(page_no)  # 跨页切分，chunk 索引含页码，溯源到页

    flush_chunk(0)  # 兜底

    outdir.mkdir(parents=True, exist_ok=True)
    def dump(name, items):
        path = outdir / name
        payload = '\n'.join(json.dumps(it, ensure_ascii=False) for it in items)
        path.write_text(payload + ('\n' if payload else ''), encoding='utf-8')
        return str(path)

    p1 = dump('chunks.jsonl', chunks)
    p2 = dump('table_assets.jsonl', tables)
    p3 = dump('figure_assets.jsonl', figures)

    report = {
        'pdf_path': str(pdf_path),
        'sha256': sha256_file(pdf_path),
        'n_pages': len(doc),
        'doc_title': doc_title,
        'n_chunks': len(chunks),
        'n_tables': len(tables),
        'n_figures': len(figures),
        'notes': parse_notes,
        'parsed_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    report_path = outdir / 'parse_report.json'
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report, p1, p2, p3

def main():
    # 多文档批处理：每文档独立产物目录，最后合并 chunks.jsonl 供下游抽取
    all_chunks = []
    for doc in DOCS:
        src_dir = PROJECT_ROOT / 'assets/parsed' / doc['source_id']
        src_dir.mkdir(parents=True, exist_ok=True)
        real = PROJECT_ROOT / doc['path']
        if not real.is_file():
            raise FileNotFoundError(f'来源文件不存在：{real}')
        if doc['type'] == 'pdf':
            report, p1, p2, p3 = parse_pdf(real, doc['source_id'], doc['asset_base'], src_dir)
        else:
            chunks, tables, figures, report = parse_txt(real, doc['source_id'], doc['asset_base'])
            p1 = src_dir / 'chunks.jsonl'
            p1.write_text('\n'.join(json.dumps(c, ensure_ascii=False) for c in chunks) + '\n',
                          encoding='utf-8')
            p2 = src_dir / 'table_assets.jsonl'
            p2.write_text('', encoding='utf-8')
            p3 = src_dir / 'figure_assets.jsonl'
            p3.write_text('', encoding='utf-8')
            (src_dir / 'parse_report.json').write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        all_chunks.extend(
            json.loads(l) for l in Path(p1).read_text(encoding='utf-8').splitlines() if l.strip())
        print(f"[{doc['source_id']}] chunks:{report['n_chunks']} tables:{report['n_tables']} "
              f"figures:{report['n_figures']} -> {src_dir}")
    merged = PROJECT_ROOT / 'assets/parsed/chunks.jsonl'
    merged.write_text('\n'.join(json.dumps(c, ensure_ascii=False) for c in all_chunks) + '\n',
                      encoding='utf-8')
    print(f'合并 {len(all_chunks)} chunks -> {merged}')

if __name__ == '__main__':
    sys.exit(main())
