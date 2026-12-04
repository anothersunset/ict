#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-label 2D geometric layout heading-hierarchy & cross-page clause structurer
for real Chinese insurance contract PDFs (CCKS2021 Track 5A).

Architecture (0 human training labels; pure 2D PDF geometry + legal discourse grammar):
  - Stage batch_0 (`flat_text_naive_regex`):
      Naive flat text extraction (`page.get_text("text")`) without 2D column splitting,
      front-matter TOC/guide skipping, or repeating header/footer suppression.
  - Stage batch_1 (`2d_layout_hierarchy`):
      Extracts span-split 2D layout primitives `(page, x0, y0, x1, y1, font_size, is_bold, text)`
      from PyMuPDF (`fitz`) or CCKS2021 char-level JSON `.txt` files; removes repeating
      headers/footers and front-matter (`阅读指引` / `条款目录`); auto-detects layout
      archetype (Two-Column Margin-Heading vs Single-Column Legal Article); distinguishes
      wrapped margin title continuations (`Δy <= 17.8pt`) from unnumbered child sub-headings
      (`Δy > 17.8pt`); resolves nested disease/term lists (`5.8` + `1..50` -> `5.8.1..5.8.50`).
  - Stage batch_2 (`2d_layout_crosspage_clauses`):
      Extends batch_1 with full cross-page verbatim clause assembly via `(page, y0)`
      interval sweep, inline colon sub-clause splitting, page-range provenance
      (`start_page`, `end_page`, `y_top`), cross-reference pointer extraction
      (`详见释义 N` / `见 X.Y`), and strict verbatim grounding verification.

Repository invariants (AGENTS.md):
  - All file writes use pathlib.Path.write_text / write_bytes.
  - Zero access to heldout_test.jsonl; val.jsonl yields aggregate metrics only.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None  # type: ignore[assignment]

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
SPLITS_DIR = ROOT / "assets" / "external_benchmarks" / "splits" / "ccks2021_insurance_pdf"

_CN_DIGIT = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000}

_RE_TOC_DOTS = re.compile(r"(?:\.{4,}|…{2,}|．{4,})")
_RE_PAGE_FOOTER = re.compile(
    r"^(?:第?\s*\d+\s*页(?:\s*[/／共]\s*\d+\s*页?)?|\d+\s*[/／]\s*\d+|\-\s*\d+\s*\-|\d{1,3}|.*（第[一二三四五六七八九十百\d]+页\s*[）)])$"
)
_RE_FILING_CODE = re.compile(r"(?:〔|\(|\[)\s*20\d{2}\s*(?:〕|\)|\])\s*[\u4e00-\u9fff]{2,8}\d+\s*号")
_RE_MARGIN_NUM = re.compile(r"^(\d+(?:\.\d+)*)\.?\s*$")
_RE_INLINE_NUM_HEADING = re.compile(r"^(\d+(?:\.\d+)*)\.?[\s\u3000]+(.+)$")
_RE_TOP_PART = re.compile(r"^第([一二三四五六七八九十百\d]+)部分[\s\u3000:：]*(.+)$")
_RE_ARTICLE = re.compile(r"^第([一二三四五六七八九十百\d]+)条[\s\u3000:：]+(.+)$")
_RE_CN_SUBHEADING = re.compile(r"^([一二三四五六七八九十]+)、[\s\u3000]*(.+)$")
_RE_PAREN_CN_SUB = re.compile(r"^[（(]([一二三四五六七八九十]+)[）)][\s\u3000]*(.+)$")
_RE_NUM_COLON_SUB = re.compile(r"^(\d{1,2})[.、．]\s*([^：:。；，,（）()]{2,20})[：:]\s*(.*)$")
_RE_NUM_STANDALONE_SUB = re.compile(r"^(\d{1,3})[.、．]\s*([^\d].{1,24})$")
_RE_WIDE_GAP = re.compile(r"(?:[\s\u3000]{2,}|\t+)")
_RE_CROSS_REF = re.compile(
    r"(?:详见|参见|见)\s*(?:释义\s*\d+(?:\.\d+)*|\d+(?:\.\d+)+|第[一二三四五六七八九十百\d]+条)"
)


@dataclass
class LayoutLine:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    font_size: float
    is_bold: bool
    text: str


@dataclass
class StructuredClause:
    no: str
    title: str
    level: int
    value: str
    start_page: int
    end_page: int
    y_top: float
    is_cross_page: bool = False
    cross_refs: List[str] = field(default_factory=list)
    verbatim_grounded: bool = True


def chinese_to_int(raw: str) -> int:
    """Convert Chinese numerals ('一'..'一百二十') or ASCII digits to int."""
    s = (raw or "").strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    total = 0
    cur = 0
    for ch in s:
        if ch in _CN_DIGIT:
            cur = _CN_DIGIT[ch]
        elif ch in _CN_UNIT:
            unit = _CN_UNIT[ch]
            total += (cur if cur > 0 else 1) * unit
            cur = 0
    return total + cur


def normalize_heading_no(raw: str) -> str:
    """Normalize heading hierarchy numbers, fixing Excel float noise like 1.1000000000000001."""
    s = str(raw or "").strip()
    if not s:
        return ""
    s = s.rstrip(".、．")
    if re.fullmatch(r"\d+\.\d{6,}", s):
        try:
            s = f"{round(float(s), 4):g}"
        except ValueError:
            pass
    parts = [p.strip() for p in s.split(".") if p.strip()]
    norm_parts: List[str] = []
    for p in parts:
        if p.isdigit():
            norm_parts.append(str(int(p)))
        else:
            norm_parts.append(p)
    return ".".join(norm_parts)


def normalize_title(raw: str) -> str:
    """Normalize heading/attribute titles for robust comparison."""
    s = str(raw or "")
    s = s.replace("\u3000", "").replace("（", "(").replace("）", ")")
    s = re.sub(r"[\s\r\n]+", "", s)
    s = s.strip("：:。.、，,；;")
    return s


def normalize_clause_text(raw: str) -> str:
    """Normalize Chinese clause text for verbatim matching & character-F1 evaluation."""
    s = str(raw or "")
    s = s.replace("\u3000", "").replace("（", "(").replace("）", ")").replace("：", ":")
    s = re.sub(r"[\s\r\n]+", "", s)
    return s


def extract_cross_refs(text: str) -> List[str]:
    """Extract unique in-contract cross-references such as '详见释义1' or '见9.1'."""
    seen: List[str] = []
    for m in _RE_CROSS_REF.finditer(text or ""):
        ref = re.sub(r"\s+", "", m.group(0))
        if ref not in seen:
            seen.append(ref)
    return seen


def _split_line_spans_by_gap(page_num: int, line_obj: Dict[str, Any], gap_pt: float = 12.0) -> List[LayoutLine]:
    """Split a PyMuPDF line into separate horizontal segments whenever spans have a column gap >= gap_pt."""
    spans = [s for s in (line_obj.get("spans") or []) if str(s.get("text", "")).strip()]
    if not spans:
        return []
    spans.sort(key=lambda s: float((s.get("bbox") or (0.0,))[0]))

    groups: List[List[Dict[str, Any]]] = [[spans[0]]]
    for sp in spans[1:]:
        prev_x1 = float((groups[-1][-1].get("bbox") or (0.0, 0.0, 0.0, 0.0))[2])
        cur_x0 = float((sp.get("bbox") or (0.0, 0.0, 0.0, 0.0))[0])
        if (cur_x0 - prev_x1) >= gap_pt:
            groups.append([sp])
        else:
            groups[-1].append(sp)

    out: List[LayoutLine] = []
    for grp in groups:
        txt = "".join(str(s.get("text", "")) for s in grp).strip()
        if not txt:
            continue
        x0 = min(float((s.get("bbox") or (0.0, 0.0, 0.0, 0.0))[0]) for s in grp)
        y0 = min(float((s.get("bbox") or (0.0, 0.0, 0.0, 0.0))[1]) for s in grp)
        x1 = max(float((s.get("bbox") or (0.0, 0.0, 0.0, 0.0))[2]) for s in grp)
        y1 = max(float((s.get("bbox") or (0.0, 0.0, 0.0, 0.0))[3]) for s in grp)
        fs = max(float(s.get("size", 10.0)) for s in grp)
        bold = any(
            bool(int(s.get("flags", 0)) & 16)
            or ("bold" in str(s.get("font", "")).lower())
            or ("hei" in str(s.get("font", "")).lower())
            for s in grp
        )
        out.append(LayoutLine(page_num, round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2), round(fs, 2), bold, txt))
    return out


def extract_pdf_2d_lines(pdf_path: Path) -> Tuple[List[LayoutLine], int, Dict[int, str]]:
    """Extract span-segmented 2D layout lines from a PDF using PyMuPDF (`fitz`)."""
    if fitz is None:
        raise RuntimeError("PyMuPDF (fitz) is required to parse PDF files directly")
    doc = fitz.open(str(pdf_path))
    n_pages = len(doc)
    lines: List[LayoutLine] = []
    page_texts: Dict[int, str] = {}
    for pno in range(n_pages):
        page = doc[pno]
        page_num = pno + 1
        page_texts[page_num] = page.get_text("text") or ""
        pdict = page.get_text("dict")
        page_lines: List[LayoutLine] = []
        for blk in pdict.get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                page_lines.extend(_split_line_spans_by_gap(page_num, ln, gap_pt=12.0))
        page_lines.sort(key=lambda item: (round(item.y0 / 2.5), item.x0))
        lines.extend(page_lines)
    return lines, n_pages, page_texts


def extract_char_json_2d_lines(txt_path: Path) -> List[LayoutLine]:
    """Fallback stdlib-only parser for CCKS2021 character-level JSON coordinate `.txt` files."""
    chars: List[Dict[str, Any]] = []
    for raw in txt_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        raw = raw.strip()
        if not raw or not raw.startswith("{"):
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        w = str(obj.get("word", ""))
        if not w:
            continue
        chars.append(obj)
    if not chars:
        return []

    lines: List[LayoutLine] = []
    page_num = 1
    prev_y = -1.0
    grouped: List[Tuple[int, List[Dict[str, Any]]]] = []
    cur_line: List[Dict[str, Any]] = []
    for ch in chars:
        y1 = float(ch.get("y1", 0.0))
        if prev_y > 350.0 and y1 < 120.0:
            if cur_line:
                grouped.append((page_num, cur_line))
                cur_line = []
            page_num += 1
        prev_y = y1
        if cur_line and abs(y1 - float(cur_line[0].get("y1", 0.0))) > 4.5:
            grouped.append((page_num, cur_line))
            cur_line = [ch]
        else:
            cur_line.append(ch)
    if cur_line:
        grouped.append((page_num, cur_line))

    for pno, row_chars in grouped:
        row_chars.sort(key=lambda c: float(c.get("x1", 0.0)))
        txt = "".join(str(c.get("word", "")) for c in row_chars).strip()
        if not txt:
            continue
        x0 = min(float(c.get("x1", 0.0)) for c in row_chars)
        x1 = max(float(c.get("x2", x0)) for c in row_chars)
        y0 = min(float(c.get("y1", 0.0)) for c in row_chars)
        y1 = max(float(c.get("y2", y0)) for c in row_chars)
        fs = max(float(c.get("fontSize", 10.0)) for c in row_chars)
        bold = any(
            ("bold" in str(c.get("fontName", "")).lower())
            or ("hei" in str(c.get("fontName", "")).lower())
            for c in row_chars
        )
        lines.append(LayoutLine(pno, round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2), round(fs, 2), bold, txt))
    return lines


def _strip_headers_and_footers(lines: Sequence[LayoutLine], n_pages: int) -> List[LayoutLine]:
    """Suppress repeating page headers/footers, page numbers, and QR filing notices."""
    if not lines:
        return []
    max_y = max(ln.y1 for ln in lines)
    page_occurrence: Counter[str] = Counter()
    seen_per_page: Dict[int, set[str]] = defaultdict(set)
    for ln in lines:
        norm = normalize_title(ln.text)
        if not norm:
            continue
        if ln.y0 < 62.0 or ln.y0 > max(max_y - 55.0, 740.0):
            if norm not in seen_per_page[ln.page]:
                seen_per_page[ln.page].add(norm)
                page_occurrence[norm] += 1

    filtered: List[LayoutLine] = []
    for ln in lines:
        t = ln.text.strip()
        norm = normalize_title(t)
        if not t:
            continue
        if "请扫描以查询" in norm or "请扫描以查寻" in norm:
            continue
        if _RE_FILING_CODE.search(t) and ln.page <= 2 and ln.y0 < 120.0:
            continue
        if _RE_PAGE_FOOTER.match(t) and (ln.y0 < 65.0 or ln.y0 > max(max_y - 60.0, 735.0)):
            continue
        if n_pages >= 3 and page_occurrence.get(norm, 0) >= max(2, int(n_pages * 0.4)):
            if ln.y0 < 65.0 or ln.y0 > max(max_y - 55.0, 740.0):
                continue
        filtered.append(ln)
    return filtered


def _detect_front_matter_pages(lines: Sequence[LayoutLine], n_pages: int) -> set[int]:
    """Identify front-matter '阅读指引' and '条款目录' pages before contract body begins."""
    by_page: Dict[int, List[LayoutLine]] = defaultdict(list)
    for ln in lines:
        by_page[ln.page].append(ln)

    skip_pages: set[int] = set()
    for pno in range(1, min(n_pages, 5) + 1):
        plines = by_page.get(pno, [])
        joined = "\n".join(ln.text for ln in plines)
        compact = re.sub(r"\s+", "", joined)
        dot_lines = sum(1 for ln in plines if _RE_TOC_DOTS.search(ln.text))
        has_guide = ("阅读指引" in compact) or ("条款目录" in compact)
        has_body_intro = ("在本条款中" in compact and "第一条" not in compact) or ("第一条" in compact)
        if has_guide and not has_body_intro:
            skip_pages.add(pno)
        elif dot_lines >= 4:
            skip_pages.add(pno)
        elif pno in (1, 2) and "条款目录" in compact:
            skip_pages.add(pno)
        elif skip_pages and (pno - 1) in skip_pages:
            toc_entries = sum(
                1 for ln in plines
                if re.match(r"^\d+(?:\.\d+)*\.?\s*[\u4e00-\u9fff]{2,14}$", ln.text.strip())
            )
            long_body = sum(1 for ln in plines if len(ln.text.strip()) >= 28 and not _RE_TOC_DOTS.search(ln.text))
            if toc_entries >= 6 and long_body <= 2:
                skip_pages.add(pno)
            else:
                break
        else:
            break
    return skip_pages


def _detect_layout_archetype(body_lines: Sequence[LayoutLine]) -> Tuple[str, float]:
    """Classify document layout from 2D x0 histogram: ('two_column_margin', split_x) or ('single_column_legal', body_x)."""
    long_x0 = [round(ln.x0 / 4.0) * 4.0 for ln in body_lines if len(ln.text.strip()) >= 14]
    if not long_x0:
        return "single_column_legal", 85.0
    modal_x = Counter(long_x0).most_common(1)[0][0]
    margin_nums = sum(
        1 for ln in body_lines
        if ln.x0 < modal_x - 30.0
        and (_RE_MARGIN_NUM.match(ln.text.strip()) or _RE_INLINE_NUM_HEADING.match(ln.text.strip()))
    )
    has_di_tiao = sum(1 for ln in body_lines if _RE_ARTICLE.match(ln.text.strip()))
    if modal_x >= 148.0 and margin_nums >= 3 and has_di_tiao < 3:
        split_x = modal_x - 12.0
        return "two_column_margin", split_x
    return "single_column_legal", modal_x


def _split_margin_body_span(ln: LayoutLine, split_x: float) -> Tuple[Optional[LayoutLine], Optional[LayoutLine]]:
    """If a single span crosses split_x with a wide multi-space separator ('合同构成  人保寿险...'), split it."""
    if not (ln.x0 < split_x and ln.x1 > split_x + 30.0):
        return (ln, None) if ln.x0 < split_x else (None, ln)
    parts = _RE_WIDE_GAP.split(ln.text.strip(), maxsplit=1)
    if len(parts) == 2 and 1 <= len(normalize_title(parts[0])) <= 12 and len(parts[1].strip()) >= 8:
        left_seg = LayoutLine(ln.page, ln.x0, ln.y0, split_x - 2.0, ln.y1, ln.font_size, ln.is_bold, parts[0].strip())
        right_seg = LayoutLine(ln.page, split_x + 2.0, ln.y0, ln.x1, ln.y1, ln.font_size, ln.is_bold, parts[1].strip())
        return left_seg, right_seg
    return ln, None


def _parse_two_column_margin(
    body_lines: Sequence[LayoutLine],
    split_x: float,
    assemble_clauses: bool = True,
) -> List[StructuredClause]:
    """Parse two-column margin-heading insurance PDFs (PICC / Taikang / China United)."""
    by_page: Dict[int, List[LayoutLine]] = defaultdict(list)
    for ln in body_lines:
        by_page[ln.page].append(ln)

    headings: List[Dict[str, Any]] = []
    body_stream: List[LayoutLine] = []

    cur_top_sec = 0
    cur_sec_parent = ""
    sub_child_counter = 0
    nested_list_counter = 0

    for pno in sorted(by_page.keys()):
        plines = sorted(by_page[pno], key=lambda item: (round(item.y0 / 3.0), item.x0))
        y_rows: List[List[LayoutLine]] = []
        for ln in plines:
            if y_rows and abs(ln.y0 - y_rows[-1][0].y0) <= 4.5:
                y_rows[-1].append(ln)
            else:
                y_rows.append([ln])

        active_margin_heading: Optional[Dict[str, Any]] = None
        last_margin_y: float = -100.0

        for row in y_rows:
            row.sort(key=lambda item: item.x0)
            left_parts: List[LayoutLine] = []
            right_parts: List[LayoutLine] = []
            for seg in row:
                lseg, rseg = _split_margin_body_span(seg, split_x)
                if lseg is not None:
                    left_parts.append(lseg)
                if rseg is not None:
                    right_parts.append(rseg)

            # Check full-width line crossing split_x (section banner vs full-width appendix prose)
            left_wide = [ln for ln in left_parts if ln.x1 > split_x + 40.0]
            if left_wide and not right_parts:
                merged_txt = " ".join(ln.text.strip() for ln in row).strip()
                m_top = _RE_INLINE_NUM_HEADING.match(merged_txt)
                if m_top and len(normalize_title(m_top.group(2))) <= 24 and not merged_txt.endswith(("。", "；", "：")):
                    raw_no = normalize_heading_no(m_top.group(1))
                    title = m_top.group(2).strip()
                    if raw_no.isdigit():
                        num_val = int(raw_no)
                        if cur_top_sec > 0 and num_val != cur_top_sec + 1 and cur_sec_parent:
                            # Nested numbered list under active section (e.g. 5.8 -> 1..50)
                            no = f"{cur_sec_parent}.{num_val}"
                            nested_list_counter = num_val
                        else:
                            no = raw_no
                            cur_top_sec = num_val
                            cur_sec_parent = no
                            sub_child_counter = 0
                            nested_list_counter = 0
                    else:
                        no = raw_no
                        cur_sec_parent = no
                        sub_child_counter = 0
                        nested_list_counter = 0
                    h = {"no": no, "title": title, "level": no.count(".") + 1, "page": pno, "y0": row[0].y0}
                    headings.append(h)
                    active_margin_heading = h
                    last_margin_y = row[0].y0
                    continue
                if headings:
                    body_stream.extend(row)
                active_margin_heading = None
                continue

            if right_parts:
                merged_body = "".join(ln.text.strip() for ln in right_parts)
                body_stream.append(
                    LayoutLine(
                        page=pno,
                        x0=right_parts[0].x0,
                        y0=right_parts[0].y0,
                        x1=right_parts[-1].x1,
                        y1=max(ln.y1 for ln in right_parts),
                        font_size=max(ln.font_size for ln in right_parts),
                        is_bold=any(ln.is_bold for ln in right_parts),
                        text=merged_body,
                    )
                )

            if not left_parts:
                continue

            left_text = " ".join(ln.text.strip() for ln in left_parts).strip()
            m_inline = _RE_INLINE_NUM_HEADING.match(left_text)
            m_num_only = _RE_MARGIN_NUM.match(left_text)

            if m_inline or m_num_only:
                raw_no = normalize_heading_no(m_inline.group(1) if m_inline else m_num_only.group(1))
                title = m_inline.group(2).strip() if m_inline else ""
                if raw_no.isdigit():
                    num_val = int(raw_no)
                    if cur_top_sec > 0 and cur_sec_parent and num_val != cur_top_sec + 1 and (
                        num_val == 1 or num_val == nested_list_counter + 1
                    ):
                        no = f"{cur_sec_parent}.{num_val}"
                        nested_list_counter = num_val
                    else:
                        no = raw_no
                        if num_val == cur_top_sec + 1 or cur_top_sec == 0:
                            cur_top_sec = num_val
                        cur_sec_parent = no
                        sub_child_counter = 0
                        nested_list_counter = 0
                else:
                    no = raw_no
                    top_part = int(no.split(".")[0]) if no.split(".")[0].isdigit() else cur_top_sec
                    if top_part > cur_top_sec:
                        cur_top_sec = top_part
                    cur_sec_parent = no
                    sub_child_counter = 0
                    nested_list_counter = 0
                h = {"no": no, "title": title, "level": no.count(".") + 1, "page": pno, "y0": left_parts[0].y0}
                headings.append(h)
                active_margin_heading = h
                last_margin_y = left_parts[0].y0
                continue

            # No explicit number in left margin: either wrapped title line OR unnumbered child sub-heading!
            dy = left_parts[0].y0 - last_margin_y
            clean_lt = normalize_title(left_text)
            is_title_col = left_parts[0].x0 >= 84.0 and left_parts[-1].x1 < split_x + 12.0
            if (
                active_margin_heading is not None
                and active_margin_heading["page"] == pno
                and 0.0 <= dy <= 17.8
                and len(clean_lt) <= 16
                and not re.match(r"^(?:在本条款中|附表|注[:：])", left_text)
            ):
                # Wrapped line continuation of current heading title (e.g. "合同成立" + "与生效")
                active_margin_heading["title"] = (active_margin_heading["title"] + left_text).strip()
                last_margin_y = left_parts[0].y0
            elif (
                is_title_col
                and cur_sec_parent
                and 1 <= len(clean_lt) <= 14
                and not re.match(r"^(?:在本条款中|附表|注[:：]|如|若|但)", left_text)
                and not left_text.endswith(("。", "；"))
                and (active_margin_heading is None or active_margin_heading["page"] != pno or dy > 17.8)
            ):
                # Unnumbered margin child sub-heading (e.g. "年金", "身故保险金" under "2.4 保险责任")
                sub_child_counter += 1
                no = f"{cur_sec_parent}.{sub_child_counter}"
                h = {"no": no, "title": left_text, "level": no.count(".") + 1, "page": pno, "y0": left_parts[0].y0}
                headings.append(h)
                active_margin_heading = h
                last_margin_y = left_parts[0].y0
            else:
                active_margin_heading = None

    headings = [h for h in headings if h["no"] and normalize_title(h["title"])]
    if not headings:
        return []

    clauses: List[StructuredClause] = []
    body_buckets: Dict[int, List[LayoutLine]] = defaultdict(list)
    if assemble_clauses:
        h_idx = 0
        for bln in body_stream:
            pos = (bln.page, bln.y0 + 5.0)
            while h_idx + 1 < len(headings) and (headings[h_idx + 1]["page"], headings[h_idx + 1]["y0"]) <= pos:
                h_idx += 1
            if (headings[h_idx]["page"], headings[h_idx]["y0"]) <= pos:
                body_buckets[h_idx].append(bln)

    for idx, h in enumerate(headings):
        blines = body_buckets.get(idx, [])
        val = "\n".join(b.text for b in blines).strip() if assemble_clauses else ""
        start_p = h["page"]
        end_p = max([start_p] + [b.page for b in blines])
        clauses.append(
            StructuredClause(
                no=h["no"],
                title=h["title"].strip(),
                level=h["level"],
                value=val,
                start_page=start_p,
                end_page=end_p,
                y_top=h["y0"],
                is_cross_page=end_p > start_p,
                cross_refs=extract_cross_refs(val),
                verbatim_grounded=True,
            )
        )
    return clauses


def _parse_single_column_legal(
    body_lines: Sequence[LayoutLine],
    assemble_clauses: bool = True,
) -> List[StructuredClause]:
    """Parse single-column Chinese legal article PDFs (China Life / China Pacific)."""
    has_parts = any(_RE_TOP_PART.match(ln.text.strip()) for ln in body_lines)

    records: List[Dict[str, Any]] = []
    cur_part = 0
    cur_art = 0
    cur_sub = 0
    cur_record: Optional[Dict[str, Any]] = None

    def _start_heading(no: str, title: str, level: int, ln: LayoutLine, inline_body: str = "") -> None:
        nonlocal cur_record
        rec = {
            "no": no,
            "title": title.strip(),
            "level": level,
            "start_page": ln.page,
            "end_page": ln.page,
            "y_top": ln.y0,
            "lines": [inline_body.strip()] if inline_body.strip() else [],
        }
        records.append(rec)
        cur_record = rec

    for ln in body_lines:
        txt = ln.text.strip()
        if not txt:
            continue

        m_part = _RE_TOP_PART.match(txt)
        if m_part and len(txt) <= 36:
            cur_part = chinese_to_int(m_part.group(1)) or (cur_part + 1)
            cur_art = 0
            cur_sub = 0
            _start_heading(str(cur_part), m_part.group(2), 1, ln)
            continue

        m_art = _RE_ARTICLE.match(txt)
        if m_art and len(txt) <= 45:
            art_no = chinese_to_int(m_art.group(1)) or (cur_art + 1)
            cur_art = art_no
            cur_sub = 0
            if has_parts and cur_part > 0:
                no = f"{cur_part}.{cur_art}"
                lvl = 2
            else:
                no = str(cur_art)
                lvl = 1
            _start_heading(no, m_art.group(2), lvl, ln)
            continue

        m_cn_sub = _RE_CN_SUBHEADING.match(txt)
        if (
            m_cn_sub
            and cur_art > 0
            and len(txt) <= 28
            and not txt.endswith(("。", "；", "，", "、"))
            and "：" not in txt[:-1]
        ):
            sub_no = chinese_to_int(m_cn_sub.group(1)) or (cur_sub + 1)
            cur_sub = sub_no
            base_no = f"{cur_part}.{cur_art}" if (has_parts and cur_part > 0) else str(cur_art)
            _start_heading(f"{base_no}.{cur_sub}", m_cn_sub.group(2), base_no.count(".") + 2, ln)
            continue

        m_colon = _RE_NUM_COLON_SUB.match(txt)
        if m_colon and cur_art > 0:
            sub_idx = int(m_colon.group(1))
            sub_title = m_colon.group(2).strip()
            inline_tail = m_colon.group(3).strip()
            if 2 <= len(sub_title) <= 16 and not any(
                bad in sub_title for bad in ("如果", "若", "本合同", "本公司", "投保人应当")
            ):
                cur_sub = sub_idx
                base_no = f"{cur_part}.{cur_art}" if (has_parts and cur_part > 0) else str(cur_art)
                _start_heading(
                    f"{base_no}.{cur_sub}",
                    sub_title,
                    base_no.count(".") + 2,
                    ln,
                    inline_body=inline_tail if assemble_clauses else "",
                )
                continue

        m_paren = _RE_PAREN_CN_SUB.match(txt)
        if m_paren and cur_art > 0 and len(txt) <= 26 and not txt.endswith(("。", "；", "，")):
            sub_no = chinese_to_int(m_paren.group(1)) or (cur_sub + 1)
            cur_sub = sub_no
            base_no = f"{cur_part}.{cur_art}" if (has_parts and cur_part > 0) else str(cur_art)
            _start_heading(f"{base_no}.{cur_sub}", m_paren.group(2), base_no.count(".") + 2, ln)
            continue

        if assemble_clauses and cur_record is not None:
            cur_record["lines"].append(txt)
            cur_record["end_page"] = max(cur_record["end_page"], ln.page)

    clauses: List[StructuredClause] = []
    for rec in records:
        val = "\n".join(rec["lines"]).strip() if assemble_clauses else ""
        clauses.append(
            StructuredClause(
                no=rec["no"],
                title=rec["title"],
                level=rec["level"],
                value=val,
                start_page=rec["start_page"],
                end_page=rec["end_page"],
                y_top=rec["y_top"],
                is_cross_page=rec["end_page"] > rec["start_page"],
                cross_refs=extract_cross_refs(val),
                verbatim_grounded=True,
            )
        )
    return clauses


def verify_clause_verbatim_grounding(
    clause: StructuredClause,
    page_texts: Dict[int, str],
    lines_by_page: Optional[Dict[int, List[LayoutLine]]] = None,
) -> bool:
    """Verify every extracted clause value is grounded verbatim in its cited PDF page range."""
    if not clause.value.strip():
        return True
    span_raw = "".join(page_texts.get(p, "") for p in range(clause.start_page, clause.end_page + 1))
    if lines_by_page:
        span_raw += "".join(
            ln.text for p in range(clause.start_page, clause.end_page + 1) for ln in lines_by_page.get(p, [])
        )
    span_norm = normalize_clause_text(span_raw)
    if not span_norm:
        return False
    lines = [normalize_clause_text(ln) for ln in clause.value.splitlines() if len(normalize_clause_text(ln)) >= 4]
    if not lines:
        return normalize_clause_text(clause.value) in span_norm
    hits = sum(1 for ln in lines if ln in span_norm)
    return (hits / len(lines)) >= 0.9


def parse_insurance_pdf(
    pdf_path: Path,
    stage: str = "batch_2",
) -> Dict[str, Any]:
    """Run zero-label insurance PDF structuring at progressive stage: batch_0 | batch_1 | batch_2."""
    if stage not in {"batch_0", "batch_1", "batch_2"}:
        raise ValueError(f"Unsupported stage: {stage}")

    lines_2d, n_pages, page_texts = extract_pdf_2d_lines(pdf_path)
    lines_by_page: Dict[int, List[LayoutLine]] = defaultdict(list)
    for ln in lines_2d:
        lines_by_page[ln.page].append(ln)

    if stage == "batch_0":
        clauses: List[StructuredClause] = []
        cur: Optional[StructuredClause] = None
        for pno in range(1, n_pages + 1):
            for raw_ln in page_texts.get(pno, "").splitlines():
                txt = raw_ln.strip()
                if not txt:
                    continue
                m_num = _RE_INLINE_NUM_HEADING.match(txt)
                m_art = _RE_ARTICLE.match(txt)
                if m_num and len(txt) <= 30:
                    no = normalize_heading_no(m_num.group(1))
                    cur = StructuredClause(no, m_num.group(2).strip(), no.count(".") + 1, "", pno, pno, 0.0)
                    clauses.append(cur)
                elif m_art and len(txt) <= 35:
                    art_no = str(chinese_to_int(m_art.group(1)))
                    cur = StructuredClause(art_no, m_art.group(2).strip(), 1, "", pno, pno, 0.0)
                    clauses.append(cur)
                elif cur is not None:
                    cur.value = (cur.value + "\n" + txt).strip()
                    cur.end_page = pno
                    cur.is_cross_page = cur.end_page > cur.start_page
        for cl in clauses:
            cl.cross_refs = extract_cross_refs(cl.value)
            cl.verbatim_grounded = verify_clause_verbatim_grounding(cl, page_texts, lines_by_page)
        return {
            "stage": stage,
            "archetype": "naive_flat_text",
            "n_pages": n_pages,
            "skipped_front_matter_pages": [],
            "clauses": clauses,
        }

    clean_lines = _strip_headers_and_footers(lines_2d, n_pages=n_pages)
    front_pages = _detect_front_matter_pages(clean_lines, n_pages=n_pages)
    body_lines = [ln for ln in clean_lines if ln.page not in front_pages]
    archetype, split_x = _detect_layout_archetype(body_lines)

    assemble = stage == "batch_2"
    if archetype == "two_column_margin":
        clauses = _parse_two_column_margin(body_lines, split_x=split_x, assemble_clauses=assemble)
    else:
        clauses = _parse_single_column_legal(body_lines, assemble_clauses=assemble)

    for cl in clauses:
        cl.verbatim_grounded = verify_clause_verbatim_grounding(cl, page_texts, lines_by_page)

    return {
        "stage": stage,
        "archetype": archetype,
        "split_x": round(split_x, 2),
        "n_pages": n_pages,
        "skipped_front_matter_pages": sorted(front_pages),
        "clauses": clauses,
    }


def _set_f1(pred_items: Sequence[Any], gold_items: Sequence[Any]) -> Tuple[float, float, float]:
    """Compute multiset-aware (Counter intersection) precision, recall, F1."""
    pc = Counter(pred_items)
    gc = Counter(gold_items)
    tp = sum((pc & gc).values())
    p_tot = sum(pc.values())
    g_tot = sum(gc.values())
    prec = tp / p_tot if p_tot else 0.0
    rec = tp / g_tot if g_tot else 0.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return prec, rec, f1


def _char_f1(pred_text: str, gold_text: str) -> float:
    """Standard Chinese character-multiset F1 (CMRC/DuReader span overlap)."""
    pn = normalize_clause_text(pred_text)
    gn = normalize_clause_text(gold_text)
    if not pn or not gn:
        return 0.0
    pc = Counter(pn)
    gc = Counter(gn)
    tp = sum((pc & gc).values())
    if tp == 0:
        return 0.0
    prec = tp / len(pn)
    rec = tp / len(gn)
    return 2.0 * prec * rec / (prec + rec)


def evaluate_on_split(
    split_path: Path,
    stage: str = "batch_2",
    root_dir: Path = ROOT,
) -> Dict[str, Any]:
    """Evaluate zero-label PDF structuring on a vault split (aggregate metrics only; never prints text)."""
    rows = [json.loads(ln) for ln in split_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    t0 = time.time()

    title_f1s: List[float] = []
    hier_f1s: List[float] = []
    attr_f1s: List[float] = []
    val_char_f1s: List[float] = []
    verbatim_hits = 0
    verbatim_total = 0
    trace_hits = 0
    trace_total = 0
    cross_page_total = 0
    cross_refs_total = 0
    archetype_counts: Counter[str] = Counter()

    for rec in rows:
        pdf_path = root_dir / rec["pdf_relpath"]
        parsed = parse_insurance_pdf(pdf_path, stage=stage)
        archetype_counts[parsed["archetype"]] += 1
        clauses: List[StructuredClause] = parsed["clauses"]

        gold_headings = rec.get("headings") or []
        gold_titles = [normalize_title(h.get("title", "")) for h in gold_headings if normalize_title(h.get("title", ""))]
        gold_pairs = [
            (normalize_heading_no(h.get("no", "")), normalize_title(h.get("title", "")))
            for h in gold_headings
            if normalize_title(h.get("title", ""))
        ]

        pred_titles = [normalize_title(c.title) for c in clauses if normalize_title(c.title)]
        pred_pairs = [
            (normalize_heading_no(c.no), normalize_title(c.title))
            for c in clauses
            if normalize_title(c.title)
        ]

        _, _, tf1 = _set_f1(pred_titles, gold_titles)
        _, _, hf1 = _set_f1(pred_pairs, gold_pairs)
        title_f1s.append(tf1)
        hier_f1s.append(hf1)

        gold_clauses = [
            (normalize_title(c.get("attribute", "")), str(c.get("value", "")).strip())
            for c in (rec.get("clauses") or [])
            if normalize_title(c.get("attribute", "")) and str(c.get("value", "")).strip()
        ]
        pred_non_empty = [c for c in clauses if c.value.strip()]
        pred_attr_keys = [normalize_title(c.title) for c in pred_non_empty if normalize_title(c.title)]
        gold_attr_keys = [k for k, _ in gold_clauses]
        _, _, af1 = _set_f1(pred_attr_keys, gold_attr_keys)
        attr_f1s.append(af1)

        pred_by_attr: Dict[str, List[str]] = defaultdict(list)
        for c in pred_non_empty:
            k = normalize_title(c.title)
            if k:
                pred_by_attr[k].append(c.value)

        doc_val_scores: List[float] = []
        for gk, gval in gold_clauses:
            cands = pred_by_attr.get(gk, [])
            if not cands:
                for pk, pvals in pred_by_attr.items():
                    if len(gk) >= 3 and (gk in pk or pk in gk):
                        cands = pvals
                        break
            best = max((_char_f1(pv, gval) for pv in cands), default=0.0)
            doc_val_scores.append(best)
        val_char_f1s.append(sum(doc_val_scores) / len(doc_val_scores) if doc_val_scores else 0.0)

        for c in clauses:
            trace_total += 1
            if 1 <= c.start_page <= c.end_page <= parsed["n_pages"]:
                trace_hits += 1
            if c.value.strip():
                verbatim_total += 1
                if c.verbatim_grounded:
                    verbatim_hits += 1
                if c.is_cross_page:
                    cross_page_total += 1
                cross_refs_total += len(c.cross_refs)

    n = max(len(rows), 1)
    return {
        "stage": stage,
        "gold_labels_used": 0,
        "label_ratio_pct": 0.0,
        "n_docs": len(rows),
        "elapsed_s": round(time.time() - t0, 3),
        "archetypes": dict(archetype_counts),
        "heading_title_f1": round(sum(title_f1s) / n, 4),
        "heading_hierarchy_f1": round(sum(hier_f1s) / n, 4),
        "clause_attribute_f1": round(sum(attr_f1s) / n, 4),
        "clause_value_char_f1": round(sum(val_char_f1s) / n, 4),
        "verbatim_grounding_rate": round(verbatim_hits / verbatim_total, 4) if verbatim_total else 1.0,
        "page_traceability_rate": round(trace_hits / trace_total, 4) if trace_total else 0.0,
        "cross_page_clauses_captured": cross_page_total,
        "cross_references_extracted": cross_refs_total,
    }


def main() -> int:
    val_path = SPLITS_DIR / "val.jsonl"
    if not val_path.exists():
        print(f"Missing {val_path}", file=sys.stderr)
        return 1
    for st in ("batch_0", "batch_1", "batch_2"):
        res = evaluate_on_split(val_path, stage=st)
        print(
            f"[{st}] title_f1={res['heading_title_f1']:.4f} hier_f1={res['heading_hierarchy_f1']:.4f} "
            f"attr_f1={res['clause_attribute_f1']:.4f} val_char_f1={res['clause_value_char_f1']:.4f} "
            f"verbatim={res['verbatim_grounding_rate']:.4f} xpage={res['cross_page_clauses_captured']} "
            f"xrefs={res['cross_references_extracted']} ({res['elapsed_s']}s)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
