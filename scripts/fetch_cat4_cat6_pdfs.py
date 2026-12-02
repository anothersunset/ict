#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
下载并核验第 4 类（恶性肿瘤，SRC-050..058）与第 6 类（神经与精神疾病，SRC-059..069）
共计 20 份真实公开发布的权威医学指南 PDF。

核验标准：
  - 使用 requests.Session(trust_env=False) 境内直连；
  - 全部通过 pathlib.Path.write_bytes 写盘；
  - 逐一校验 %PDF 文件头、PyMuPDF (fitz) 可打开页数、首页文本与平均每页汉字数，
    自动识别潜在扫描件/坏 CMap 文档，并输出 SHA-256 元数据供登记表复用。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List

import fitz
import requests

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parent.parent)
RAW_DIR = ROOT / "assets" / "raw"
OUT_MANIFEST = ROOT / "assets" / "parsed_ext" / "cat4_cat6_download_manifest.json"

SOURCES: List[Dict[str, str]] = [
    # 第 4 类：恶性肿瘤（SRC-050..058）
    {
        "source_id": "SRC-050",
        "category": "cat4_oncology",
        "asset_id": "ONCO-GDL-2022-DOC-0050",
        "doc_no": "国卫办医函〔2022〕104号",
        "title": "原发性肺癌诊疗指南（2022年版）",
        "publisher": "国家卫生健康委办公厅",
        "publish_date": "2022-04",
        "effective_date": "2022-04",
        "version": "V2022",
        "url": "https://www.hnysfww.com/data/article/1649868965297271278.pdf",
        "file_name": "原发性肺癌诊疗指南_2022.pdf",
        "license": "公开发布（国家卫健委官方指南，药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-051",
        "category": "cat4_oncology",
        "asset_id": "ONCO-GDL-2024-DOC-0051",
        "doc_no": "中华肿瘤杂志2024",
        "title": "中国肺癌免疫治疗规范化应用指南（2024版）",
        "publisher": "肺癌免疫治疗规范化应用指南专家委员会",
        "publish_date": "2024-12",
        "effective_date": "2024-12",
        "version": "V2024",
        "url": "https://www.hnysfww.com/data/article/1734721217270789108.pdf",
        "file_name": "中国肺癌免疫治疗规范化应用指南_2024.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-052",
        "category": "cat4_oncology",
        "asset_id": "ONCO-GDL-2022-DOC-0052",
        "doc_no": "国卫办医函〔2022〕104号",
        "title": "胃癌诊疗指南（2022年版）",
        "publisher": "国家卫生健康委办公厅",
        "publish_date": "2022-04",
        "effective_date": "2022-04",
        "version": "V2022",
        "url": "https://www.hnysfww.com/data/article/1649868754298358852.pdf",
        "file_name": "胃癌诊疗指南_2022.pdf",
        "license": "公开发布（国家卫健委官方指南，药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-053",
        "category": "cat4_oncology",
        "asset_id": "ONCO-GDL-2022-DOC-0053",
        "doc_no": "国卫办医函〔2022〕104号",
        "title": "乳腺癌诊疗指南（2022年版）",
        "publisher": "国家卫生健康委办公厅",
        "publish_date": "2022-04",
        "effective_date": "2022-04",
        "version": "V2022",
        "url": "https://www.hnysfww.com/data/article/1649868578891536786.pdf",
        "file_name": "乳腺癌诊疗指南_2022.pdf",
        "license": "公开发布（国家卫健委官方指南，药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-054",
        "category": "cat4_oncology",
        "asset_id": "ONCO-GDL-2023-DOC-0054",
        "doc_no": "国家卫健委2023修订",
        "title": "中国结直肠癌诊疗规范（2023年版）",
        "publisher": "国家卫生健康委员会",
        "publish_date": "2023-06",
        "effective_date": "2023-06",
        "version": "V2023",
        "url": "https://www.hnysfww.com/data/article/1686700359981765641.pdf",
        "file_name": "中国结直肠癌诊疗规范_2023.pdf",
        "license": "公开发布（国家卫健委官方规范，药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-055",
        "category": "cat4_oncology",
        "asset_id": "ONCO-GDL-2022-DOC-0055",
        "doc_no": "国卫办医函〔2022〕12号",
        "title": "原发性肝癌诊疗指南（2022年版）",
        "publisher": "国家卫生健康委员会",
        "publish_date": "2022-01",
        "effective_date": "2022-01",
        "version": "V2022",
        "url": "https://www.hnysfww.com/data/article/1642401475601352639.pdf",
        "file_name": "原发性肝癌诊疗指南_2022.pdf",
        "license": "公开发布（国家卫健委官方指南，药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-056",
        "category": "cat4_oncology",
        "asset_id": "ONCO-GDL-2024-DOC-0056",
        "doc_no": "国卫办医政函（2024年4月）",
        "title": "原发性肝癌诊疗指南（2024年版）",
        "publisher": "国家卫生健康委员会",
        "publish_date": "2024-04",
        "effective_date": "2024-04",
        "version": "V2024",
        "url": "https://www.hnysfww.com/data/article/1713151944972726364.pdf",
        "file_name": "原发性肝癌诊疗指南_2024.pdf",
        "license": "公开发布（国家卫健委官方指南，药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-057",
        "category": "cat4_oncology",
        "asset_id": "ONCO-EDU-2024-DOC-0057",
        "doc_no": "ISBN 978-7-117-36141-5",
        "title": "恶性肿瘤患者营养治疗指南（2024版）",
        "publisher": "中国临床肿瘤学会（CSCO）/人民卫生出版社",
        "publish_date": "2024-08",
        "effective_date": "2024-08",
        "version": "V2024",
        "url": "https://www.hnysfww.com/data/article/1723766331036267810.pdf",
        "file_name": "恶性肿瘤患者营养治疗指南_2024.pdf",
        "license": "公开发表（药事服务网镜像全文）；PATIENT_PUBLIC角色可用",
        "usage_scope": "仅用于健康教育/营养膳食管理辅助演示；PATIENT_PUBLIC角色可用",
    },
    {
        "source_id": "SRC-058",
        "category": "cat4_oncology",
        "asset_id": "ONCO-GDL-2023-DOC-0058",
        "doc_no": "肿瘤综合治疗电子杂志2023",
        "title": "中国消化道肿瘤免疫治疗不良反应专家共识（2023年版）",
        "publisher": "中国消化道肿瘤免疫治疗不良反应专家组",
        "publish_date": "2023-05",
        "effective_date": "2023-05",
        "version": "V2023",
        "url": "https://www.hnysfww.com/data/article/1684372580847741201.pdf",
        "file_name": "中国消化道肿瘤免疫治疗不良反应专家共识_2023.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    # 第 6 类：神经与精神疾病（SRC-059..069）
    {
        "source_id": "SRC-059",
        "category": "cat6_neuro_psych",
        "asset_id": "NEURO-GDL-2020-DOC-0059",
        "doc_no": "中华神经科杂志2020/国卫办医函〔2020〕945号相关",
        "title": "阿尔茨海默病的诊疗规范（2020年版）",
        "publisher": "国家卫健委/阿尔茨海默病诊疗规范专家组",
        "publish_date": "2020-12",
        "effective_date": "2020-12",
        "version": "V2020",
        "url": "https://www.hnysfww.com/data/article/1618120862926585469.pdf",
        "file_name": "阿尔茨海默病的诊疗规范_2020.pdf",
        "license": "公开发布（国家规范全文，药事服务网镜像）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-060",
        "category": "cat6_neuro_psych",
        "asset_id": "NEURO-GDL-2021-DOC-0060",
        "doc_no": "中华神经科杂志2022",
        "title": "阿尔茨海默病源性轻度认知障碍诊疗中国专家共识（2021）",
        "publisher": "中华医学会神经病学分会痴呆与认知障碍学组",
        "publish_date": "2021-12",
        "effective_date": "2021-12",
        "version": "V2021",
        "url": "https://www.hnysfww.com/data/article/1653112113206731244.pdf",
        "file_name": "阿尔茨海默病源性轻度认知障碍诊疗中国专家共识_2021.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-061",
        "category": "cat6_neuro_psych",
        "asset_id": "NEURO-GDL-2024-DOC-0061",
        "doc_no": "中华神经科杂志2024",
        "title": "阿尔茨海默病源性轻度认知障碍诊疗中国专家共识（2024）",
        "publisher": "中华医学会神经病学分会痴呆与认知障碍学组",
        "publish_date": "2024-07",
        "effective_date": "2024-07",
        "version": "V2024",
        "url": "https://www.hnysfww.com/data/article/1722185905817921227.pdf",
        "file_name": "阿尔茨海默病源性轻度认知障碍诊疗中国专家共识_2024.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-062",
        "category": "cat6_neuro_psych",
        "asset_id": "NEURO-GDL-2026-DOC-0062",
        "doc_no": "中华神经科杂志2026/第五版",
        "title": "中国帕金森病治疗指南（第五版）",
        "publisher": "中华医学会神经病学分会帕金森病及运动障碍学组",
        "publish_date": "2026-06",
        "effective_date": "2026-06",
        "version": "V5.0",
        "url": "https://www.hnysfww.com/data/article/1781192125627546270.pdf",
        "file_name": "中国帕金森病治疗指南_第五版.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-063",
        "category": "cat6_neuro_psych",
        "asset_id": "NEURO-GDL-2023-DOC-0063",
        "doc_no": "第二版专家共识2023",
        "title": "帕金森病血压管理专家共识（第二版）",
        "publisher": "中国医师协会神经内科医师分会等",
        "publish_date": "2023-09",
        "effective_date": "2023-09",
        "version": "V2.0",
        "url": "https://www.hnysfww.com/data/article/1695684439491825860.pdf",
        "file_name": "帕金森病血压管理专家共识_第二版.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-064",
        "category": "cat6_neuro_psych",
        "asset_id": "NEURO-GDL-2023-DOC-0064",
        "doc_no": "抗癫痫发作药物不良反应管理指南2023",
        "title": "抗癫痫发作药物不良反应管理指南（2023）",
        "publisher": "中国抗癫痫协会等",
        "publish_date": "2023-09",
        "effective_date": "2023-09",
        "version": "V2023",
        "url": "https://www.hnysfww.com/data/article/1695363065374895955.pdf",
        "file_name": "抗癫痫发作药物不良反应管理指南_2023.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-065",
        "category": "cat6_neuro_psych",
        "asset_id": "NEURO-GDL-2020-DOC-0065",
        "doc_no": "中华神经科杂志2020",
        "title": "癫痫共患病筛查工具的中国专家共识（2020）",
        "publisher": "中国抗癫痫协会共患病专业委员会",
        "publish_date": "2020-06",
        "effective_date": "2020-06",
        "version": "V2020",
        "url": "https://www.hnysfww.com/data/article/1591988998676136502.pdf",
        "file_name": "癫痫共患病筛查工具的中国专家共识_2020.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-066",
        "category": "cat6_neuro_psych",
        "asset_id": "PSYCH-GDL-2021-DOC-0066",
        "doc_no": "中华全科医师杂志2021",
        "title": "抑郁症基层诊疗指南（2021年）",
        "publisher": "中华医学会/中华医学会杂志社/全科医学分会",
        "publish_date": "2021-12",
        "effective_date": "2021-12",
        "version": "V2021",
        "url": "https://www.hnysfww.com/data/article/1641969912156102880.pdf",
        "file_name": "抑郁症基层诊疗指南_2021.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-067",
        "category": "cat6_neuro_psych",
        "asset_id": "PSYCH-GDL-2021-DOC-0067",
        "doc_no": "中华全科医师杂志2021",
        "title": "广泛性焦虑障碍基层诊疗指南（2021年）",
        "publisher": "中华医学会/中华医学会杂志社/全科医学分会",
        "publish_date": "2021-12",
        "effective_date": "2021-12",
        "version": "V2021",
        "url": "https://www.hnysfww.com/data/article/1642007366175670115.pdf",
        "file_name": "广泛性焦虑障碍基层诊疗指南_2021.pdf",
        "license": "公开发表（药事服务网镜像全文）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-068",
        "category": "cat6_neuro_psych",
        "asset_id": "PSYCH-STD-2020-DOC-0068",
        "doc_no": "国卫办医函〔2020〕945号",
        "title": "精神障碍诊疗规范（2020年版）",
        "publisher": "国家卫生健康委员会办公厅",
        "publish_date": "2020-12",
        "effective_date": "2020-12",
        "version": "V2020",
        "url": "https://www.hnysfww.com/data/article/1607380916714731788.pdf",
        "file_name": "精神障碍诊疗规范_2020.pdf",
        "license": "公开发布（国家卫健委官方规范全文，药事服务网镜像）",
        "usage_scope": "仅用于健康教育/健康管理辅助演示；不用于临床诊断",
    },
    {
        "source_id": "SRC-069",
        "category": "cat6_neuro_psych",
        "asset_id": "PSYCH-ORG-2018-DOC-0069",
        "doc_no": "国卫疾控发〔2018〕13号",
        "title": "严重精神障碍管理治疗工作规范（2018年版）",
        "publisher": "国家卫生健康委员会",
        "publish_date": "2018-05",
        "effective_date": "2018-05",
        "version": "V2018",
        "url": "https://www.hnysfww.com/data/article/1578165149316487605.pdf",
        "file_name": "严重精神障碍管理治疗工作规范_2018.pdf",
        "license": "公开发布（国家卫健委机构管理规范，FGA机构侧隔离测试用）",
        "usage_scope": "仅用于机构/专业随访规范演示与FGA隔离验证；禁止向PATIENT_PUBLIC输出",
    },
]


def _cjk_count(txt: str) -> int:
    return sum(1 for ch in txt if "\u4e00" <= ch <= "\u9fff")


def _pua_count(txt: str) -> int:
    return sum(1 for ch in txt if 0xE000 <= ord(ch) <= 0xF8FF)


def inspect_pdf(pdf_path: Path) -> Dict[str, Any]:
    raw_bytes = pdf_path.read_bytes()
    if not raw_bytes.startswith(b"%PDF"):
        raise ValueError(f"Not a valid %PDF header: {pdf_path}")
    sha = hashlib.sha256(raw_bytes).hexdigest()
    doc = fitz.open(str(pdf_path))
    n_pages = len(doc)
    sample_pages = sorted(set(list(range(min(3, n_pages))) + [max(0, n_pages // 2)]))
    cjk_total = 0
    pua_total = 0
    char_total = 0
    p1_preview = ""
    for i, idx in enumerate(sample_pages):
        txt = doc[idx].get_text("text") or ""
        if i == 0:
            p1_preview = re.sub(r"\s+", " ", txt).strip()[:160]
        cjk_total += _cjk_count(txt)
        pua_total += _pua_count(txt)
        char_total += max(len(txt.strip()), 1)
    doc.close()
    avg_cjk = cjk_total / max(len(sample_pages), 1)
    pua_ratio = pua_total / max(char_total, 1)
    needs_vlm = avg_cjk < 80 or pua_ratio > 0.15
    return {
        "bytes": len(raw_bytes),
        "sha256": sha,
        "n_pages": n_pages,
        "sample_avg_cjk": round(avg_cjk, 1),
        "pua_ratio": round(pua_ratio, 4),
        "needs_vlm": needs_vlm,
        "p1_preview": p1_preview,
    }


def download_all(mirror_dir: str = "") -> List[Dict[str, Any]]:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    OUT_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    m_raw = Path(mirror_dir) / "assets" / "raw" if mirror_dir else None
    if m_raw is not None:
        m_raw.mkdir(parents=True, exist_ok=True)

    s = requests.Session()
    s.trust_env = False
    s.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            )
        }
    )

    results: List[Dict[str, Any]] = []
    for item in SOURCES:
        dst = RAW_DIR / item["file_name"]
        downloaded = False
        if not dst.exists() or dst.stat().st_size < 10240:
            last_err = None
            for attempt in range(3):
                try:
                    resp = s.get(item["url"], timeout=120)
                    resp.raise_for_status()
                    if not resp.content.startswith(b"%PDF"):
                        raise ValueError(f"Non-PDF response for {item['source_id']} ({item['url']})")
                    dst.write_bytes(resp.content)
                    downloaded = True
                    break
                except Exception as exc:
                    last_err = exc
            if not downloaded and (not dst.exists()):
                raise RuntimeError(f"Failed downloading {item['source_id']}: {last_err}")

        info = inspect_pdf(dst)
        if m_raw is not None:
            m_dst = m_raw / item["file_name"]
            if (not m_dst.exists()) or m_dst.stat().st_size != dst.stat().st_size:
                m_dst.write_bytes(dst.read_bytes())

        rec = dict(item)
        rec.update(info)
        rec["modality"] = "scan_image" if info["needs_vlm"] else "text+table+figure"
        rec["downloaded_now"] = downloaded
        results.append(rec)
        tag = "SCAN_VLM" if info["needs_vlm"] else "NATIVE"
        print(
            f"[{rec['source_id']}] {tag:8s} pages={rec['n_pages']:3d} "
            f"avg_cjk={rec['sample_avg_cjk']:6.1f} pua={rec['pua_ratio']:.3f} "
            f"sha={rec['sha256'][:12]} | {rec['file_name']} | p1={rec['p1_preview'][:60]}",
            flush=True,
        )

    OUT_MANIFEST.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SAVED_MANIFEST: {OUT_MANIFEST} ({len(results)} PDFs)", flush=True)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch and verify Cat 4 & Cat 6 authoritative PDFs")
    parser.add_argument("--mirror-dir", default="", help="Optional mirror repo root to copy downloaded PDFs")
    args = parser.parse_args()
    download_all(mirror_dir=args.mirror_dir)


if __name__ == "__main__":
    main()
