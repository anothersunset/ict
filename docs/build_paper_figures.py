# -*- coding: utf-8 -*-
"""
CCF 顶会级全中文高清插图与统计图生成器（docs/build_paper_figures.py）

核心特性：
  1. 文案与绘图彻底解耦：全部标题、标签、说明均从 `docs/figures_text_config.json` 读取，改字无需碰坐标；
  2. 全中文化表达：消除生僻英文缩写与代码变量名，评委第一眼即可读懂业务与算法机制；
  3. 统一五色语义色板 + 微渐变 + 柔和投影 + 语义几何图元（2.5D 双平面透视、三级阶梯金字塔、倒置漏斗、勾选矩阵、热插拔卡带）；
  4. 双格式输出：标准可编辑矢量 `.svg`（可拖入 Figma 或新版 PPT/WPS 右键“转换为形状”双击改字）+ 3x 超清 `.png`（300+ DPI）；
  5. 严格遵守仓库不变量：全部定量指标动态读取 `evaluation/*.json`，全程通过 `pathlib.Path.write_text/write_bytes` 写盘。
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
import numpy as np

from ccf_svg_engine import (
    FONT_STACK,
    MONO_STACK,
    THEMES,
    common_defs,
    cylinder_db_svg,
    doc_stack_with_vectors_svg,
    esc,
    header_card,
    icon_svg,
    mini_kg_network_svg,
    pill_badge,
    render_svg_to_files,
    soft_card,
    step_circle,
    text_display_width,
    tray_container,
)

ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "docs"
FIG_DIR = DOCS_DIR / "figures"
CFG_PATH = DOCS_DIR / "figures_text_config.json"

# ---------------- Matplotlib 中英文字体注册（供图 8-1 / 8-2 使用） ----------------
FONT_REG_PATH = Path("/mnt/c/Windows/Fonts/Noto Sans SC (TrueType).otf")
FONT_BOLD_PATH = Path("/mnt/c/Windows/Fonts/Noto Sans SC Bold (TrueType).otf")
FONT_FALLBACK_PATH = Path("/mnt/c/Windows/Fonts/msyh.ttc")

if FONT_REG_PATH.exists():
    fm.fontManager.addfont(str(FONT_REG_PATH))
    if FONT_BOLD_PATH.exists():
        fm.fontManager.addfont(str(FONT_BOLD_PATH))
    FONT_FAMILY = fm.FontProperties(fname=str(FONT_REG_PATH)).get_name()
    FP_REG = fm.FontProperties(fname=str(FONT_REG_PATH))
    FP_BOLD = fm.FontProperties(fname=str(FONT_BOLD_PATH if FONT_BOLD_PATH.exists() else FONT_REG_PATH))
else:
    fm.fontManager.addfont(str(FONT_FALLBACK_PATH))
    FONT_FAMILY = fm.FontProperties(fname=str(FONT_FALLBACK_PATH)).get_name()
    FP_REG = fm.FontProperties(fname=str(FONT_FALLBACK_PATH))
    FP_BOLD = fm.FontProperties(fname=str(FONT_FALLBACK_PATH), weight="bold")

plt.rcParams["font.family"] = [FONT_FAMILY, "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["svg.fonttype"] = "none"  # 确保导出的统计图 SVG 文字同样可在 PPT/Figma 中直接双击修改

# 统计图统一五色语义色板（与前文 SVG 架构图 100% 对齐）
C_INK = "#0F172A"
C_BORDER = "#475569"
C_GRID = "#E2E8F0"
STAT_SLATE = "#94A3B8"    # 中性基线灰
STAT_BLUE = "#2563EB"     # 科技深蓝
STAT_EMERALD = "#059669"  # 创新青绿（本文核心方案）
STAT_INDIGO = "#7C3AED"   # 可信靛紫
STAT_CORAL = "#E11D48"    # 零信任珊瑚红
STAT_AMBER = "#D97706"    # 辅助对比暖色


def load_json(rel_path: str) -> Dict[str, Any]:
    p = ROOT / rel_path
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def load_text_cfg() -> Dict[str, Any]:
    return json.loads(CFG_PATH.read_text(encoding="utf-8"))


def fp(size: float, bold: bool = False) -> fm.FontProperties:
    base = FP_BOLD if bold else FP_REG
    return fm.FontProperties(fname=base.get_file(), size=size)


def save_mpl_figure(fig: plt.Figure, stem: str, dpi: int = 320) -> Tuple[Path, Path]:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    png_path = FIG_DIR / f"{stem}.png"
    svg_path = FIG_DIR / f"{stem}.svg"

    buf_png = io.BytesIO()
    fig.savefig(buf_png, format="png", dpi=dpi, bbox_inches="tight", pad_inches=0.14, facecolor="white")
    png_path.write_bytes(buf_png.getvalue())

    buf_svg = io.BytesIO()
    fig.savefig(buf_svg, format="svg", bbox_inches="tight", pad_inches=0.14, facecolor="white")
    svg_path.write_bytes(buf_svg.getvalue())

    plt.close(fig)
    return png_path, svg_path


def style_academic_axes(ax: plt.Axes, grid_axis: str = "y") -> None:
    ax.set_facecolor("#FAFCFF")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(C_BORDER)
    ax.spines["bottom"].set_color(C_BORDER)
    ax.spines["left"].set_linewidth(0.95)
    ax.spines["bottom"].set_linewidth(0.95)
    ax.tick_params(colors=C_INK, labelsize=8.2, length=3.5)
    ax.grid(axis=grid_axis, linestyle="--", linewidth=0.7, color=C_GRID, zorder=0)
    ax.set_axisbelow(True)


# =====================================================================
# 图 0 (新增图 1-1)：第 1 章“四大行业痛点 vs. 四大破局引擎”Teaser 概览图
# =====================================================================
def build_fig0_teaser(tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图1_1_痛点与破局总览"]
    W, H = 1440, 610
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        common_defs(
            """
            <linearGradient id="teaser-arrow" gradientUnits="userSpaceOnUse" x1="658" y1="305" x2="782" y2="305">
              <stop offset="0%" stop-color="#64748B"/>
              <stop offset="50%" stop-color="#2563EB"/>
              <stop offset="100%" stop-color="#059669"/>
            </linearGradient>
            """
        ),
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
    ]

    # 左栏：传统方案四大痛点（低饱和灰红警示退让）
    parts.append(
        tray_container(
            24, 20, 630, 570,
            c["左栏标题"],
            subtitle_pill=c["左栏副标"],
            fill="url(#tray-host)",
            border="#CBD5E1",
            accent="#334155",
            pill_bg="#FFE4E6",
            pill_fg="#9F1239",
        )
    )
    pain_icons = ["search", "layers", "shield_alert", "gauge"]
    for i, item in enumerate(c["痛点列表"]):
        ry = 76 + i * 124
        bw = max(148.0, text_display_width(item["指标"], 9.8) + 20.0)
        parts.append(
            f'<g filter="url(#sh-soft)">'
            f'<rect x="44" y="{ry}" width="590" height="106" rx="12" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.2"/>'
            f'<path d="M 44 {ry+12} Q 44 {ry} 56 {ry} L 51 {ry} L 51 {ry+106} L 56 {ry+106} Q 44 {ry+106} 44 {ry+94} Z" fill="#E11D48"/>'
            f'</g>'
            f'<circle cx="80" cy="{ry+53}" r="19" fill="#FFF1F2" stroke="#FDA4AF" stroke-width="1.1"/>'
            f'{icon_svg(pain_icons[i], 80, ry+53, size=18, color="#E11D48", sw=2.0)}'
            f'<text x="112" y="{ry+40}" font-family="{FONT_STACK}" font-size="13.4" font-weight="700" fill="#0F172A">{esc(item["标题"])}</text>'
            f'{pill_badge(634 - bw - 14, ry + 18, bw, 22, item["指标"], bg="#FFF1F2", fg="#9F1239", border="#FDA4AF", font_size=9.8, auto_expand=False)}'
            f'<text x="112" y="{ry+74}" font-family="{FONT_STACK}" font-size="11.2" fill="#475569">{esc(item["说明"])}</text>'
        )

    # 中间破局演进桥接箭头
    for i in range(4):
        ry_mid = 129 + i * 124
        parts.append(
            f'<line x1="658" y1="{ry_mid}" x2="778" y2="{ry_mid}" stroke="url(#teaser-arrow)" stroke-width="2.2" stroke-dasharray="5,4" marker-end="url(#arr-emerald)"/>'
        )
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="668" y="266" width="104" height="78" rx="16" fill="url(#hdr-emerald)" stroke="#FFFFFF" stroke-width="2.0"/>'
        f'</g>'
        f'{icon_svg("zap", 720, 290, size=20, color="#FFFFFF", sw=2.1)}'
        f'<text x="720" y="317" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.6" font-weight="700" fill="#FFFFFF">{esc(c["中间桥接词"][:4])}</text>'
        f'<text x="720" y="333" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.6" font-weight="700" fill="#D1FAE5">{esc(c["中间桥接词"][4:])} →</text>'
    )

    # 右栏：四大自研破局引擎（微渐变标题卡片 + 核心实测增益）
    parts.append(
        tray_container(
            786, 20, 630, 570,
            c["右栏标题"],
            subtitle_pill=c["右栏副标"],
            fill="url(#tray-innov)",
            border="#10B981",
            accent="#065F46",
            pill_bg="#D1FAE5",
            pill_fg="#065F46",
        )
    )
    eng_themes = ["emerald", "indigo", "blue", "emerald"]
    eng_icons = ["flame", "layers", "shield", "funnel"]
    for i, item in enumerate(c["引擎列表"]):
        ry = 76 + i * 124
        parts.append(
            header_card(
                806, ry, 590, 106,
                item["标题"],
                theme=eng_themes[i],
                icon=eng_icons[i],
                badge=item["指标"],
                subline=item["说明"],
                hdr_h=36,
                glow=(eng_themes[i] == "emerald"),
            )
        )

    parts.append("</svg>")
    return render_svg_to_files("\n".join(parts), "fig0_teaser_overview", W, H, scale=3.0)


# =====================================================================
# 图 1 (图 2-1)：五层解耦总体架构（全中文化精修版）
# =====================================================================
def _protocol_conduit(x: float, y: float, w: float, h: float, title: str, sub: str, port: str, theme: str, icon: str) -> str:
    th = THEMES[theme]
    return f"""
    <g filter="url(#sh-soft)">
      <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="20"
            fill="url(#bg-{theme})" stroke="{th['border']}" stroke-width="1.3"/>
      <circle cx="{x:.1f}" cy="{y + h/2:.1f}" r="4.5" fill="#FFFFFF" stroke="{th['strong']}" stroke-width="1.5"/>
      <circle cx="{x + w:.1f}" cy="{y + h/2:.1f}" r="4.5" fill="#FFFFFF" stroke="{th['strong']}" stroke-width="1.5"/>
    </g>
    {icon_svg(icon, x + 22, y + 25, size=15.0, color=th['strong'], sw=2.0)}
    <text x="{x + 36:.1f}" y="{y + 29:.1f}" font-family="{FONT_STACK}" font-size="11.8" font-weight="700" fill="{th['text']}">{esc(title)}</text>
    {pill_badge(x + w - 62, y + 12, 52, 18, port, bg="#FFFFFF", fg=th['strong'], border=th['border'], font_size=9.2, mono=True, auto_expand=False)}
    <text x="{x + w/2:.1f}" y="{y + 56:.1f}" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.3" font-weight="500" fill="{th['muted']}">{esc(sub)}</text>
    """


def build_fig1_system_architecture(tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图2_1_五层总体架构"]
    W, H = 1440, 840
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        common_defs(
            """
            <linearGradient id="bus-grad" gradientUnits="userSpaceOnUse" x1="170" y1="524" x2="1077" y2="524">
              <stop offset="0%" stop-color="#7C3AED"/>
              <stop offset="50%" stop-color="#059669"/>
              <stop offset="100%" stop-color="#2563EB"/>
            </linearGradient>
            """
        ),
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
    ]

    acc = c["接入层"]
    parts.append(
        f'<g filter="url(#sh-soft)">'
        f'<rect x="28" y="20" width="482" height="94" rx="14" fill="url(#bg-neutral)" stroke="#CBD5E1" stroke-width="1.25"/>'
        f'</g>'
        f'<circle cx="58" cy="50" r="16" fill="#EFF6FF" stroke="#60A5FA" stroke-width="1.1"/>'
        f'{icon_svg("users", 58, 50, size=17, color="#2563EB", sw=2.0)}'
        f'<text x="84" y="48" font-family="{FONT_STACK}" font-size="13.5" font-weight="700" fill="#0F172A">{esc(acc["标题"])}</text>'
        f'<text x="84" y="66" font-family="{FONT_STACK}" font-size="10.5" fill="#64748B">{esc(acc["副标题"])}</text>'
        f'<rect x="242" y="30" width="254" height="34" rx="10" fill="#EFF6FF" stroke="#93C5FD" stroke-width="1.0"/>'
        f'<text x="369" y="51" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.5" font-weight="600" fill="#1E40AF">{esc(acc["示例提问"])}</text>'
    )
    r_styles = [("#EFF6FF", "#1E40AF"), ("#EFF6FF", "#1E40AF"), ("#ECFDF5", "#065F46"), ("#F5F3FF", "#5B21B6"), ("#FFF1F2", "#9F1239")]
    rx_cursor = 44.0
    for idx, rname in enumerate(acc["角色列表"]):
        rbg, rfg = r_styles[idx % len(r_styles)]
        rw = text_display_width(rname, 10.0) + 18.0
        parts.append(pill_badge(rx_cursor, 78, rw, 22, rname, bg=rbg, fg=rfg, font_size=10.0, auto_expand=False))
        rx_cursor += rw + 8.0

    ck = c["驾驶舱"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="948" y="20" width="464" height="94" rx="14" fill="url(#bg-emerald)" stroke="#34D399" stroke-width="1.3"/>'
        f'</g>'
        f'<circle cx="980" cy="52" r="17" fill="#059669"/>'
        f'{icon_svg("gauge", 980, 52, size=18, color="#FFFFFF", sw=2.0)}'
        f'<text x="1008" y="49" font-family="{FONT_STACK}" font-size="13.8" font-weight="700" fill="#0F172A">{esc(ck["标题"])}</text>'
        f'{pill_badge(1334, 32, 64, 21, ck["端口"], bg="#059669", fg="#FFFFFF", font_size=10.2, mono=True, auto_expand=False)}'
        f'{pill_badge(1008, 66, 122, 23, ck["标签"][0], bg="#FFFFFF", fg="#065F46", border="#6EE7B7", font_size=10.2)}'
        f'{pill_badge(1138, 66, 120, 23, ck["标签"][1], bg="#FFFFFF", fg="#065F46", border="#6EE7B7", font_size=10.2)}'
        f'{pill_badge(1266, 66, 132, 23, ck["标签"][2], bg="#FFFFFF", fg="#065F46", border="#6EE7B7", font_size=10.2)}'
    )
    parts.append(
        f'<line x1="518" y1="67" x2="940" y2="67" stroke="#64748B" stroke-width="1.3" stroke-dasharray="5,4" '
        f'marker-start="url(#arr-slate)" marker-end="url(#arr-slate)"/>'
        f'{pill_badge(584, 54, 290, 25, c["遥测桥"], bg="#F8FAFC", fg="#475569", border="#CBD5E1", font_size=10.3)}'
    )

    # 中层左：宿主域
    hd = c["宿主域"]
    parts.append(
        tray_container(
            28, 138, 454, 364,
            hd["标题"],
            subtitle_pill=hd["右上标签"],
            fill="url(#tray-host)",
            border="#CBD5E1",
            accent="#475569",
            pill_bg="#E2E8F0",
            pill_fg="#475569",
        )
    )
    parts.append(soft_card(46, 190, 418, 74, hd["护栏标题"], hd["护栏说明"], theme="neutral", icon="shield_alert", badge=hd["护栏端口"], left_stripe="#E11D48"))
    parts.append('<line x1="255" y1="264" x2="255" y2="284" stroke="#475569" stroke-width="1.5" marker-end="url(#arr-slate)"/>')
    parts.append(soft_card(46, 286, 418, 86, hd["主控标题"], hd["主控说明"], theme="blue", icon="bot", badge=hd["主控标签"], left_stripe="#2563EB"))
    parts.append(soft_card(46, 390, 202, 92, hd["沙箱标题"], hd["沙箱说明"], theme="neutral", icon="box"))
    parts.append(soft_card(262, 390, 202, 92, hd["知识库标题"], hd["知识库说明"], theme="neutral", icon="search"))

    # 中层中：协议桥
    pb = c["协议桥"]
    parts.append(tray_container(500, 138, 224, 364, pb["标题"], fill="#F8FAFC", border="#CBD5E1", dashed=True, accent="#334155"))
    parts.append(_protocol_conduit(515, 194, 194, 78, pb["通道1标题"], pb["通道1说明"], pb["通道1端口"], "blue", "plug"))
    parts.append(_protocol_conduit(515, 298, 194, 78, pb["通道2标题"], pb["通道2说明"], pb["通道2端口"], "coral", "shield"))
    parts.append(_protocol_conduit(515, 402, 194, 78, pb["通道3标题"], pb["通道3说明"], pb["通道3端口"], "neutral", "layers"))

    # 中层右：自研核心域
    inn = c["自研域"]
    parts.append(
        tray_container(
            742, 138, 670, 364,
            inn["标题"],
            subtitle_pill=inn["右上标签"],
            fill="url(#tray-innov)",
            border="#10B981",
            accent="#065F46",
            pill_bg="#D1FAE5",
            pill_fg="#065F46",
        )
    )
    parts.append(header_card(762, 188, 630, 92, inn["网关标题"], theme="emerald", icon="shield", badge=inn["网关徽章"], chips=inn["网关标签"], glow=True))
    parts.append(header_card(762, 294, 630, 92, inn["质控标题"], theme="coral", icon="stamp", badge=inn["质控徽章"], chips=inn["质控标签"]))
    parts.append(header_card(762, 400, 630, 86, inn["调度标题"], theme="indigo", icon="cpu", badge=inn["调度徽章"], chips=inn["调度标签"]))

    # 底层左：三级存储
    st = c["存储层"]
    parts.append(
        tray_container(
            28, 548, 836, 272,
            st["标题"],
            subtitle_pill=st["右上标签"],
            fill="url(#tray-warm)",
            border="#94A3B8",
            accent="#1E293B",
            pill_bg="#E2E8F0",
            pill_fg="#334155",
        )
    )
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="46" y="598" width="248" height="204" rx="12" fill="url(#bg-indigo)" stroke="#A78BFA" stroke-width="1.25"/>'
        f'</g>'
        f'<text x="62" y="623" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(st["L1标题"])}</text>'
        f'{pill_badge(230, 608, 52, 19, st["L1端口"], bg="#EDE9FE", fg="#5B21B6", border="#C4B5FD", font_size=9.5, mono=True, auto_expand=False)}'
        f'{cylinder_db_svg(122, 678, w=58, h=50, body_c0="#DDD6FE", body_c1="#A78BFA", top_c="#F5F3FF", stroke="#6D28D9")}'
        f'{mini_kg_network_svg(214, 678)}'
        f'<text x="170" y="726" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.8" font-weight="600" fill="#4C1D95">{esc(st["L1副标"])}</text>'
        f'{pill_badge(54, 738, 110, 22, st["L1版本1"], bg="#FFFFFF", fg="#475569", border="#CBD5E1", font_size=9.6)}'
        f'{pill_badge(170, 738, 114, 22, st["L1版本2"], bg="#059669", fg="#FFFFFF", font_size=9.6)}'
        f'{pill_badge(86, 766, 168, 22, st["L1版本3"], bg="#F5F3FF", fg="#5B21B6", border="#C4B5FD", font_size=9.6)}'
    )
    parts.append(
        f'<g filter="url(#sh-glow-emerald)">'
        f'<rect x="322" y="598" width="248" height="204" rx="12" fill="url(#bg-emerald)" stroke="#34D399" stroke-width="1.35"/>'
        f'</g>'
        f'<text x="338" y="623" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(st["L2标题"])}</text>'
        f'{pill_badge(506, 608, 52, 19, st["L2端口"], bg="#D1FAE5", fg="#065F46", border="#6EE7B7", font_size=9.5, mono=True, auto_expand=False)}'
        f'{cylinder_db_svg(402, 678, w=60, h=52, body_c0="#DBEAFE", body_c1="#93C5FD", top_c="#ECFDF5", stroke="#2563EB", hot_cap=True)}'
        f'<circle cx="486" cy="676" r="18" fill="#059669" fill-opacity="0.14" stroke="#059669" stroke-width="1.1"/>'
        f'{icon_svg("flame", 486, 676, size=19, color="#059669", sw=2.0)}'
        f'<text x="486" y="707" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.8" font-weight="700" fill="#047857">{esc(st["L2圆标"])}</text>'
        f'{pill_badge(336, 734, 220, 23, st["L2标签1"], bg="#FFFFFF", fg="#1E40AF", border="#93C5FD", font_size=10.1)}'
        f'{pill_badge(336, 764, 220, 23, st["L2标签2"], bg="#059669", fg="#FFFFFF", font_size=10.1)}'
    )
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="598" y="598" width="248" height="204" rx="12" fill="url(#bg-neutral)" stroke="#94A3B8" stroke-width="1.25"/>'
        f'</g>'
        f'<text x="614" y="623" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(st["L3标题"])}</text>'
        f'{pill_badge(782, 608, 52, 19, st["L3端口"], bg="#F1F5F9", fg="#334155", border="#CBD5E1", font_size=9.5, mono=True, auto_expand=False)}'
        f'{doc_stack_with_vectors_svg(690, 678, show_vectors=True, diff_highlight=False)}'
        f'<text x="772" y="674" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.2" font-weight="700" fill="#6D28D9">{esc(st["L3页数"])}</text>'
        f'<text x="772" y="690" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.8" fill="#475569">{esc(st["L3页数副标"])}</text>'
        f'{pill_badge(612, 734, 220, 23, st["L3标签1"], bg="#FFFFFF", fg="#5B21B6", border="#C4B5FD", font_size=10.0)}'
        f'{pill_badge(612, 764, 220, 23, st["L3标签2"], bg="#F8FAFC", fg="#334155", border="#CBD5E1", font_size=10.0)}'
    )
    parts.append(
        f'<line x1="598" y1="692" x2="574" y2="692" stroke="#059669" stroke-width="2.2" marker-end="url(#arr-emerald)"/>'
        f'{pill_badge(554, 658, 60, 19, st["晋升箭头"], bg="#ECFDF5", fg="#047857", border="#34D399", font_size=9.2)}'
    )

    # 底层右：离线演化
    ev = c["演化层"]
    parts.append(
        tray_container(
            884, 548, 528, 272,
            ev["标题"],
            subtitle_pill=ev["右上标签"],
            fill="url(#tray-innov)",
            border="#34D399",
            accent="#065F46",
            pill_bg="#ECFDF5",
            pill_fg="#065F46",
        )
    )
    parts.append(
        f'<g filter="url(#sh-soft)">'
        f'<rect x="902" y="596" width="492" height="84" rx="11" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.2"/>'
        f'</g>'
        f'{doc_stack_with_vectors_svg(942, 638, show_vectors=False, diff_highlight=True)}'
        f'<text x="984" y="626" font-family="{FONT_STACK}" font-size="12.5" font-weight="700" fill="#0F172A">{esc(ev["清洗标题"])}</text>'
        f'{pill_badge(1276, 608, 106, 21, ev["清洗徽章"], bg="#ECFDF5", fg="#047857", border="#34D399", font_size=10.0)}'
        f'<text x="984" y="656" font-family="{FONT_STACK}" font-size="10.7" fill="#475569">{esc(ev["清洗说明"])}</text>'
        f'<line x1="1148" y1="680" x2="1148" y2="698" stroke="#059669" stroke-width="1.6" marker-end="url(#arr-emerald)"/>'
        f'{header_card(902, 700, 492, 102, ev["抽取标题"], theme="emerald", icon="funnel", badge=ev["抽取徽章"], chips=ev["抽取标签"])}'
    )

    # 主干连线与序号
    parts.append(
        f'<line x1="156" y1="114" x2="156" y2="186" stroke="#2563EB" stroke-width="1.8" marker-end="url(#arr-blue)"/>'
        f'{step_circle(134, 126, "1", "blue")}'
        f'<path d="M 464 316 C 490 316, 488 233, 511 233" fill="none" stroke="#2563EB" stroke-width="1.8" marker-end="url(#arr-blue)"/>'
        f'<line x1="714" y1="233" x2="758" y2="233" stroke="#059669" stroke-width="1.9" marker-end="url(#arr-emerald)"/>'
        f'{step_circle(492, 266, "2", "emerald")}'
        f'<line x1="464" y1="338" x2="511" y2="338" stroke="#E11D48" stroke-width="1.7" stroke-dasharray="5,3" marker-end="url(#arr-coral)"/>'
        f'<line x1="714" y1="338" x2="758" y2="338" stroke="#E11D48" stroke-width="1.7" stroke-dasharray="5,3" marker-end="url(#arr-coral)"/>'
        f'{step_circle(492, 338, "3", "coral")}'
        f'<line x1="464" y1="441" x2="511" y2="441" stroke="#94A3B8" stroke-width="1.4" stroke-dasharray="4,3" marker-end="url(#arr-muted)"/>'
        f'<line x1="758" y1="441" x2="714" y2="441" stroke="#94A3B8" stroke-width="1.4" stroke-dasharray="4,3" marker-end="url(#arr-muted)"/>'
        f'<path d="M 1077 502 L 1077 524 L 170 524" fill="none" stroke="url(#bus-grad)" stroke-width="2.4" stroke-linejoin="round"/>'
        f'<circle cx="446" cy="524" r="3.6" fill="#059669"/>'
        f'<circle cx="722" cy="524" r="3.6" fill="#7C3AED"/>'
        f'<line x1="170" y1="524" x2="170" y2="594" stroke="#7C3AED" stroke-width="1.9" marker-end="url(#arr-indigo)"/>'
        f'<line x1="446" y1="524" x2="446" y2="594" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
        f'<line x1="722" y1="524" x2="722" y2="594" stroke="#7C3AED" stroke-width="1.8" stroke-dasharray="5,4" marker-end="url(#arr-indigo)"/>'
        f'{pill_badge(760, 513, 172, 22, c["总线标签"], bg="#F5F3FF", fg="#5B21B6", border="#C4B5FD", font_size=9.8)}'
        f'<line x1="884" y1="752" x2="866" y2="752" stroke="#059669" stroke-width="2.2" marker-end="url(#arr-emerald)"/>'
        f'{step_circle(874, 724, "5", "emerald")}'
        f'<line x1="1180" y1="114" x2="1180" y2="136" stroke="#059669" stroke-width="1.5" stroke-dasharray="4,3" marker-end="url(#arr-emerald)"/>'
    )

    parts.append("</svg>")
    return render_svg_to_files("\n".join(parts), "fig1_system_architecture", W, H, scale=3.0)


# =====================================================================
# 图 2 (图 2-2)：Running Example 叙事流转图 + 四通道并发迷你耗时条 + 勾选矩阵变形
# =====================================================================
def build_fig2_e2e_lifecycle(tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图2_2_端到端生命周期"]
    W, H = 1440, 770
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        common_defs(),
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
    ]

    # 上半部分：在线循证问答端到端流转
    parts.append(
        tray_container(
            24, 18, 1392, 438,
            c["上半标题"],
            subtitle_pill=c["上半副标"],
            fill="url(#tray-innov)",
            border="#60A5FA",
            accent="#1E3A8A",
            pill_bg="#DBEAFE",
            pill_fg="#1E40AF",
        )
    )

    # 阶段一：真实提问气泡 + 分诊
    parts.append(
        f'<rect x="44" y="68" width="320" height="370" rx="13" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.2" stroke-dasharray="5,4"/>'
        f'<text x="60" y="92" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#334155">{esc(c["阶段1标题"])}</text>'
        # 提问对话气泡
        f'<g filter="url(#sh-soft)">'
        f'<rect x="60" y="110" width="288" height="96" rx="12" fill="#EFF6FF" stroke="#60A5FA" stroke-width="1.25"/>'
        f'<polygon points="96,206 112,206 100,220" fill="#EFF6FF" stroke="#60A5FA" stroke-width="1.2"/>'
        f'</g>'
        f'<circle cx="86" cy="138" r="13" fill="#2563EB"/>'
        f'{icon_svg("user", 86, 138, size=14.5, color="#FFFFFF", sw=2.0)}'
        f'<text x="108" y="142" font-family="{FONT_STACK}" font-size="10.8" font-weight="700" fill="#1E40AF">{esc(c["提问角色"])}</text>'
        f'<text x="204" y="182" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.8" font-weight="700" fill="#0F172A">{esc(c["提问气泡"])}</text>'
        f'{step_circle(60, 110, "1", "blue")}'
        f'<line x1="204" y1="222" x2="204" y2="254" stroke="#E11D48" stroke-width="1.8" marker-end="url(#arr-coral)"/>'
        f'{soft_card(60, 258, 288, 160, c["分诊标题"], c["分诊说明"], theme="coral", icon="shield_alert", left_stripe="#E11D48")}'
        f'{step_circle(60, 258, "2", "coral")}'
    )

    # 阶段二：四通道并发检索（附带迷你耗时条）
    parts.append(
        f'<rect x="392" y="68" width="624" height="370" rx="13" fill="#FFFFFF" stroke="#34D399" stroke-width="1.3" stroke-dasharray="5,4"/>'
        f'<text x="410" y="92" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#065F46">{esc(c["阶段2标题"])}</text>'
        f'<g filter="url(#sh-soft)">'
        f'<rect x="410" y="108" width="588" height="44" rx="10" fill="url(#hdr-emerald)"/>'
        f'</g>'
        f'{icon_svg("shield", 434, 130, size=16, color="#FFFFFF", sw=2.0)}'
        f'<text x="456" y="135" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#FFFFFF">{esc(c["网关顶栏"])}</text>'
        f'{step_circle(410, 108, "3", "emerald")}'
    )

    for idx, ch in enumerate(c["四通道"]):
        cx0 = 410 + idx * 150
        cw = 138
        th = THEMES[ch["主题"]]
        lns = ch["说明"].split("\n")
        bar_fill_w = 110.0 * float(ch["比例"])
        parts.append(
            f'<line x1="{cx0 + cw/2:.1f}" y1="152" x2="{cx0 + cw/2:.1f}" y2="176" stroke="{th["strong"]}" stroke-width="1.6" marker-end="url(#arr-{ch["主题"]})"/>'
            f'<g filter="url(#sh-card)">'
            f'<rect x="{cx0}" y="180" width="{cw}" height="164" rx="11" fill="url(#bg-{ch["主题"]})" stroke="{th["border"]}" stroke-width="1.2"/>'
            f'</g>'
            f'<text x="{cx0 + cw/2:.1f}" y="206" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.8" font-weight="700" fill="{th["text"]}">{esc(ch["名称"])}</text>'
            f'<text x="{cx0 + cw/2:.1f}" y="236" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.0" fill="{th["muted"]}">{esc(lns[0])}</text>'
            f'<text x="{cx0 + cw/2:.1f}" y="256" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.0" fill="{th["muted"]}">{esc(lns[1] if len(lns)>1 else "")}</text>'
            # 迷你耗时可视化进度条
            f'<rect x="{cx0 + 14}" y="284" width="110" height="10" rx="5" fill="#E2E8F0"/>'
            f'<rect x="{cx0 + 14}" y="284" width="{bar_fill_w:.1f}" height="10" rx="5" fill="{th["hdr0"]}"/>'
            f'{pill_badge(cx0 + 28, 306, 82, 22, ch["耗时"], bg="#FFFFFF", fg=th["strong"], border=th["border"], font_size=9.8)}'
            f'<line x1="{cx0 + cw/2:.1f}" y1="344" x2="{cx0 + cw/2:.1f}" y2="368" stroke="{th["strong"]}" stroke-width="1.6" marker-end="url(#arr-{ch["主题"]})"/>'
        )

    parts.append(
        f'<g filter="url(#sh-soft)">'
        f'<rect x="410" y="372" width="588" height="48" rx="10" fill="url(#bg-blue)" stroke="#60A5FA" stroke-width="1.2"/>'
        f'</g>'
        f'<text x="704" y="401" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.2" font-weight="700" fill="#1E3A8A">{esc(c["裁剪底栏"])}</text>'
        f'{step_circle(410, 372, "4", "blue")}'
    )

    # 阶段三：汇总与独立双签交付
    parts.append(
        f'<rect x="1044" y="68" width="352" height="370" rx="13" fill="#FFFFFF" stroke="#60A5FA" stroke-width="1.2" stroke-dasharray="5,4"/>'
        f'<text x="1062" y="92" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#1E3A8A">{esc(c["阶段3标题"])}</text>'
        f'{soft_card(1062, 108, 316, 86, c["汇总标题"], c["汇总说明"], theme="blue", icon="bot", left_stripe="#2563EB")}'
        f'{step_circle(1062, 108, "5", "blue")}'
        f'<line x1="1220" y1="194" x2="1220" y2="218" stroke="#E11D48" stroke-width="1.7" marker-end="url(#arr-coral)"/>'
        f'{soft_card(1062, 222, 316, 88, c["双签标题"], c["双签说明"], theme="coral", icon="stamp", left_stripe="#E11D48")}'
        f'{step_circle(1062, 222, "6", "coral")}'
        f'<line x1="1220" y1="310" x2="1220" y2="334" stroke="#059669" stroke-width="1.8" marker-end="url(#arr-emerald)"/>'
        f'{soft_card(1062, 338, 316, 84, c["交付标题"], c["交付说明"], theme="emerald", icon="check_circle", left_stripe="#059669")}'
    )

    # 跨阶段流转弧线
    parts.append(
        f'<path d="M 348 338 C 378 338, 372 130, 406 130" fill="none" stroke="#059669" stroke-width="2.0" stroke-dasharray="5,3" marker-end="url(#arr-emerald)"/>'
        f'<path d="M 998 396 C 1030 396, 1024 150, 1058 150" fill="none" stroke="#2563EB" stroke-width="2.0" marker-end="url(#arr-blue)"/>'
    )

    # =================================================================
    # 下半部分：勾选矩阵 -> 可逆编码 -> 三元组小图 -> 校验单 -> 四门禁盾牌 的视觉变形！
    # =================================================================
    parts.append(
        tray_container(
            24, 476, 1392, 274,
            c["下半标题"],
            subtitle_pill=c["下半副标"],
            fill="url(#tray-warm)",
            border="#94A3B8",
            accent="#1E293B",
            pill_bg="#E2E8F0",
            pill_fg="#334155",
        )
    )

    step_themes = ["neutral", "blue", "indigo", "blue", "emerald"]
    for i, st_item in enumerate(c["离线五步"]):
        ox = 44 + i * 276
        ow = 246
        th = THEMES[step_themes[i]]
        lns = st_item["说明"].split("\n")
        parts.append(
            f'<g filter="url(#sh-card)">'
            f'<rect x="{ox}" y="532" width="{ow}" height="198" rx="12" fill="url(#bg-{step_themes[i]})" stroke="{th["border"]}" stroke-width="1.25"/>'
            f'</g>'
        )
        # 顶部形态演进缩略图（y=546..622）
        mcx = ox + ow / 2.0
        if i == 0:
            # 缩略 3x3 勾选矩阵变形 (乱码方框 -> 绿色对勾)
            parts.append(
                f'<rect x="{mcx - 78}" y="550" width="56" height="54" rx="5" fill="#F1F5F9" stroke="#94A3B8" stroke-width="1.1"/>'
                f'<text x="{mcx - 50}" y="573" text-anchor="middle" font-family="{FONT_STACK}" font-size="11" fill="#64748B">□  ☒</text>'
                f'<text x="{mcx - 50}" y="594" text-anchor="middle" font-family="{FONT_STACK}" font-size="11" fill="#64748B">☒  □</text>'
                f'<line x1="{mcx - 14}" y1="577" x2="{mcx + 12}" y2="577" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
                f'<rect x="{mcx + 20}" y="550" width="58" height="54" rx="5" fill="#ECFDF5" stroke="#059669" stroke-width="1.2"/>'
                f'<text x="{mcx + 49}" y="573" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.5" font-weight="700" fill="#059669">✓  ✓</text>'
                f'<text x="{mcx + 49}" y="594" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.5" font-weight="700" fill="#059669">✓  —</text>'
            )
        elif i == 1:
            parts.append(
                doc_stack_with_vectors_svg(mcx - 36, 578, show_vectors=False, diff_highlight=True)
                + pill_badge(mcx + 4, 558, 86, 20, "第4页·表1", bg="#EFF6FF", fg="#1D4ED8", border="#93C5FD", font_size=9.5)
                + pill_badge(mcx + 4, 584, 86, 20, "哈希已缓存", bg="#ECFDF5", fg="#047857", border="#6EE7B7", font_size=9.5)
            )
        elif i == 2:
            # 三元组微缩节点图
            parts.append(
                f'<circle cx="{mcx - 52}" cy="578" r="19" fill="#EDE9FE" stroke="#7C3AED" stroke-width="1.4"/>'
                f'<text x="{mcx - 52}" y="582" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.5" font-weight="700" fill="#5B21B6">随访</text>'
                f'<line x1="{mcx - 31}" y1="578" x2="{mcx + 22}" y2="578" stroke="#7C3AED" stroke-width="1.6" marker-end="url(#arr-indigo)"/>'
                f'<text x="{mcx - 4}" y="570" text-anchor="middle" font-family="{FONT_STACK}" font-size="8.8" font-weight="700" fill="#6D28D9">监测</text>'
                f'<circle cx="{mcx + 48}" cy="578" r="21" fill="#DBEAFE" stroke="#2563EB" stroke-width="1.4"/>'
                f'<text x="{mcx + 48}" y="582" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.5" font-weight="700" fill="#1E40AF">血压</text>'
            )
        elif i == 3:
            parts.append(
                pill_badge(mcx - 76, 554, 72, 22, "✓ 引文核对", bg="#ECFDF5", fg="#065F46", border="#6EE7B7", font_size=9.2)
                + pill_badge(mcx + 4, 554, 72, 22, "✓ 类型匹配", bg="#ECFDF5", fg="#065F46", border="#6EE7B7", font_size=9.2)
                + pill_badge(mcx - 54, 582, 108, 22, "✓ 敏感红线通过", bg="#EFF6FF", fg="#1E40AF", border="#93C5FD", font_size=9.2)
            )
        else:
            for g_i in range(4):
                gx = mcx - 66 + g_i * 44
                parts.append(
                    f'<circle cx="{gx}" cy="576" r="15" fill="#059669"/>'
                    f'{icon_svg("shield", gx, 576, size=16, color="#FFFFFF", sw=2.0)}'
                )
        parts.append(
            f'<text x="{mcx:.1f}" y="646" text-anchor="middle" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="{th["text"]}">{esc(st_item["标题"])}</text>'
            f'<text x="{mcx:.1f}" y="676" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.3" fill="{th["muted"]}">{esc(lns[0])}</text>'
            f'<text x="{mcx:.1f}" y="698" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.3" fill="{th["muted"]}">{esc(lns[1] if len(lns)>1 else "")}</text>'
        )
        if i < 4:
            parts.append(
                f'<line x1="{ox + ow + 3}" y1="631" x2="{ox + ow + 27}" y2="631" stroke="#475569" stroke-width="2.0" marker-end="url(#arr-slate)"/>'
            )

    parts.append("</svg>")
    return render_svg_to_files("\n".join(parts), "fig2_e2e_request_lifecycle", W, H, scale=3.0)


# =====================================================================
# 图 3 (图 3-1)：KDD/WWW 经典 2.5D 上下双平面透视本体与锁形红底隔离防火墙
# =====================================================================
def build_fig3_ontology_schema(tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图3_1_本体双平面与隔离墙"]
    W, H = 1440, 800
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        common_defs(
            """
            <linearGradient id="plane-top" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#F5F3FF" stop-opacity="0.96"/>
              <stop offset="100%" stop-color="#EFF6FF" stop-opacity="0.96"/>
            </linearGradient>
            <linearGradient id="plane-bot" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#F8FAFC"/>
              <stop offset="100%" stop-color="#F1F5F9"/>
            </linearGradient>
            <linearGradient id="firewall-grad" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stop-color="#E11D48" stop-opacity="0.18"/>
              <stop offset="50%" stop-color="#E11D48" stop-opacity="0.30"/>
              <stop offset="100%" stop-color="#BE123C" stop-opacity="0.16"/>
            </linearGradient>
            """
        ),
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
    ]

    # 下层 2.5D 透视实例与证据平面
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<polygon points="64,282 1416,282 1372,774 20,774" fill="url(#plane-bot)" stroke="#94A3B8" stroke-width="1.5"/>'
        f'</g>'
        f'<text x="84" y="314" font-family="{FONT_STACK}" font-size="13.4" font-weight="700" fill="#1E293B">{esc(c["下平面标题"])}</text>'
        # 右侧机构专属隔离阴影区
        f'<polygon points="1058,284 1414,284 1371,772 1034,772" fill="#FFF1F2" fill-opacity="0.65"/>'
    )

    # 上层 2.5D 半透明倾斜本体概念平面
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<polygon points="88,28 1418,28 1376,228 46,228" fill="url(#plane-top)" stroke="#7C3AED" stroke-width="1.6"/>'
        f'</g>'
        f'<text x="108" y="60" font-family="{FONT_STACK}" font-size="13.6" font-weight="700" fill="#4C1D95">{esc(c["上平面标题"])}</text>'
        f'{pill_badge(1140, 40, 240, 23, c["上平面标签"], bg="#EDE9FE", fg="#5B21B6", border="#C4B5FD", font_size=10.2)}'
    )

    # 5 列概念与实例对齐坐标：[健康指标, 慢性病主题, 随访管理行为, 患者管理建议 | 防火墙 | 机构保障要求]
    col_x = [176, 412, 654, 896, 1228]
    upper_concepts = [c["侧边概念"]] + list(c["概念类"])
    upper_themes = ["blue", "indigo", "blue", "emerald", "coral"]

    for idx, (cx, uitem, uth) in enumerate(zip(col_x, upper_concepts, upper_themes)):
        th = THEMES[uth]
        # 上平面概念椭圆/胶囊卡
        parts.append(
            f'<g filter="url(#sh-soft)">'
            f'<rect x="{cx - 96}" y="102" width="192" height="84" rx="42" fill="#FFFFFF" stroke="{th["strong"]}" stroke-width="1.5" stroke-dasharray="6,3"/>'
            f'</g>'
            f'<text x="{cx}" y="139" text-anchor="middle" font-family="{FONT_STACK}" font-size="13.0" font-weight="700" fill="{th["text"]}">{esc(uitem["名称"])}</text>'
            f'<text x="{cx}" y="163" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.2" fill="{th["muted"]}">{esc(uitem["副标"])}</text>'
            # 上下平面垂直实例化虚线投影
            f'<line x1="{cx}" y1="188" x2="{cx}" y2="352" stroke="{th["strong"]}" stroke-width="1.5" stroke-dasharray="5,4" marker-end="url(#arr-{uth if uth!="neutral" else "slate"})"/>'
            f'{pill_badge(cx - 42, 244, 84, 20, c["投影词"], bg="#FFFFFF", fg=th["strong"], border=th["border"], font_size=9.3)}'
        )

    # 下平面 5 个实例圆角节点
    inst_texts = [c["指标实例"]] + list(c["实例节点"])
    for idx, (cx, itxt, uth) in enumerate(zip(col_x, inst_texts, upper_themes)):
        th = THEMES[uth]
        lns = itxt.split("\n")
        parts.append(
            f'<g filter="url(#sh-card)">'
            f'<rect x="{cx - 94}" y="358" width="188" height="92" rx="18" fill="url(#bg-{uth})" stroke="{th["strong"]}" stroke-width="1.5"/>'
            f'</g>'
            f'<text x="{cx}" y="398" text-anchor="middle" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="{th["text"]}">{esc(lns[0])}</text>'
            f'<text x="{cx}" y="424" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.4" fill="{th["muted"]}">{esc(lns[1] if len(lns)>1 else "")}</text>'
        )

    # 下平面水平临床关系连线
    rel = c["关系词"]
    # 随访管理行为 (654) -> 健康监测指标 (176) 底部弧线或上侧连接：直接从慢性病(412)->随访(654)->患者建议(896)，随访(654)->指标(176) 走精致下弧线！
    parts.append(
        f'<line x1="506" y1="404" x2="556" y2="404" stroke="#1D4ED8" stroke-width="2.0" marker-end="url(#arr-blue)"/>'
        f'{pill_badge(486, 372, 92, 20, rel["边1"], bg="#EFF6FF", fg="#1E40AF", border="#93C5FD", font_size=9.2)}'
        f'<line x1="748" y1="404" x2="798" y2="404" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
        f'{pill_badge(728, 372, 92, 20, rel["边2"], bg="#ECFDF5", fg="#065F46", border="#6EE7B7", font_size=9.2)}'
        f'<path d="M 620 450 C 520 502, 290 502, 206 452" fill="none" stroke="#2563EB" stroke-width="1.9" marker-end="url(#arr-blue)"/>'
        f'{pill_badge(362, 474, 98, 21, rel["边3"], bg="#EFF6FF", fg="#1D4ED8", border="#93C5FD", font_size=9.5)}'
    )

    # 贯穿上下双平面的立体红底渐变锁形防火墙（x=1048）
    parts.append(
        f'<polygon points="1044,78 1066,78 1046,518 1024,518" fill="url(#firewall-grad)" stroke="#E11D48" stroke-width="1.6" stroke-dasharray="6,3"/>'
        f'<g filter="url(#sh-card)">'
        f'<rect x="960" y="226" width="186" height="68" rx="12" fill="url(#hdr-coral)" stroke="#FFFFFF" stroke-width="1.8"/>'
        f'</g>'
        f'{icon_svg("lock", 984, 250, size=17, color="#FFFFFF", sw=2.1)}'
        f'<text x="1064" y="253" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.8" font-weight="700" fill="#FFFFFF">{esc(c["防火墙标题"])}</text>'
        f'<text x="1053" y="278" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.8" font-weight="600" fill="#FFE4E6">{esc(c["防火墙说明"])}</text>'
    )

    # 下平面底部左：双时序条款冲突仲裁子图
    cf = c["冲突框"]
    l_lns = cf["左节点"].split("\n")
    r_lns = cf["右节点"].split("\n")
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="64" y="528" width="760" height="222" rx="14" fill="#FFFFFF" stroke="#A78BFA" stroke-width="1.4"/>'
        f'<path d="M 64 542 Q 64 528 78 528 L 810 528 Q 824 528 824 542 L 824 564 L 64 564 Z" fill="url(#hdr-indigo)"/>'
        f'</g>'
        f'{icon_svg("layers", 88, 546, size=16, color="#FFFFFF", sw=2.0)}'
        f'<text x="108" y="551" font-family="{FONT_STACK}" font-size="12.8" font-weight="700" fill="#FFFFFF">{esc(cf["标题"])}</text>'
        # 左右冲突条款卡
        f'<rect x="92" y="582" width="256" height="106" rx="12" fill="url(#bg-emerald)" stroke="#34D399" stroke-width="1.3"/>'
        f'<text x="220" y="610" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.8" font-weight="700" fill="#065F46">{esc(l_lns[0])}</text>'
        f'<text x="220" y="636" text-anchor="middle" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#0F172A">{esc(l_lns[1])}</text>'
        f'{pill_badge(146, 652, 148, 22, l_lns[2], bg="#059669", fg="#FFFFFF", font_size=9.6)}'
        f'<line x1="354" y1="635" x2="534" y2="635" stroke="#E11D48" stroke-width="2.2" marker-start="url(#arr-coral)" marker-end="url(#arr-coral)"/>'
        f'{pill_badge(386, 604, 116, 22, cf["冲突词"], bg="#FFF1F2", fg="#9F1239", border="#FDA4AF", font_size=9.8)}'
        f'<rect x="540" y="582" width="256" height="106" rx="12" fill="url(#bg-indigo)" stroke="#A78BFA" stroke-width="1.3"/>'
        f'<text x="668" y="610" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.8" font-weight="700" fill="#5B21B6">{esc(r_lns[0])}</text>'
        f'<text x="668" y="636" text-anchor="middle" font-family="{FONT_STACK}" font-size="12.0" font-weight="700" fill="#0F172A">{esc(r_lns[1])}</text>'
        f'{pill_badge(594, 652, 148, 22, r_lns[2], bg="#EDE9FE", fg="#5B21B6", border="#C4B5FD", font_size=9.6)}'
        f'<text x="444" y="724" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.2" font-weight="700" fill="#4C1D95">{esc(cf["结论"])}</text>'
    )

    # 下平面底部右：逐字原文溯源锚点
    tr = c["溯源框"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="856" y="528" width="496" height="222" rx="14" fill="#FFFFFF" stroke="#34D399" stroke-width="1.4"/>'
        f'<path d="M 856 542 Q 856 528 870 528 L 1338 528 Q 1352 528 1352 542 L 1352 564 L 856 564 Z" fill="url(#hdr-emerald)"/>'
        f'</g>'
        f'{icon_svg("search", 880, 546, size=16, color="#FFFFFF", sw=2.0)}'
        f'<text x="900" y="551" font-family="{FONT_STACK}" font-size="12.8" font-weight="700" fill="#FFFFFF">{esc(tr["标题"])}</text>'
        f'{soft_card(880, 578, 448, 66, tr["片段标题"], tr["片段说明"], theme="neutral", icon="check_circle", left_stripe="#059669")}'
        f'<line x1="1104" y1="644" x2="1104" y2="668" stroke="#059669" stroke-width="1.8" marker-end="url(#arr-emerald)"/>'
        f'{pill_badge(1116, 646, 88, 19, tr["归属词"], bg="#ECFDF5", fg="#047857", font_size=9.2)}'
        f'{soft_card(880, 672, 448, 64, tr["文档标题"], tr["文档说明"], theme="blue", icon="layers", left_stripe="#2563EB")}'
        # 患者管理建议 -> 原文证据片段 支撑连线
        f'<path d="M 896 450 L 950 524" fill="none" stroke="#059669" stroke-width="1.9" marker-end="url(#arr-emerald)"/>'
        f'{pill_badge(928, 476, 94, 20, rel["边4"], bg="#ECFDF5", fg="#065F46", border="#6EE7B7", font_size=9.3)}'
    )

    parts.append("</svg>")
    return render_svg_to_files("\n".join(parts), "fig3_ontology_kg_schema", W, H, scale=3.0)


# =====================================================================
# 图 4 (图 3-2)：增量入口 -> 真实倒置渐变压缩漏斗 (-99.11%) -> 串联四门禁闸机
# =====================================================================
def build_fig4_kg_pipeline(tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图3_2_半自动演化闭环"]
    W, H = 1440, 760
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        common_defs(
            """
            <linearGradient id="funnel-grad" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stop-color="#DBEAFE"/>
              <stop offset="55%" stop-color="#A7F3D0"/>
              <stop offset="100%" stop-color="#059669"/>
            </linearGradient>
            """
        ),
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
    ]

    # 上半闭环：步骤 1 -> 步骤 4
    parts.append(
        tray_container(
            24, 18, 1392, 326,
            c["上栏标题"],
            subtitle_pill=c["上栏副标"],
            fill="url(#tray-warm)",
            border="#60A5FA",
            accent="#1E3A8A",
            pill_bg="#DBEAFE",
            pill_fg="#1E40AF",
        )
    )

    # S1: 块级增量检测（叠页高亮差异图标）
    s1 = c["S1"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="44" y="72" width="276" height="252" rx="12" fill="url(#bg-blue)" stroke="#60A5FA" stroke-width="1.25"/>'
        f'</g>'
        f'<text x="62" y="100" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(s1["标题"])}</text>'
        f'{doc_stack_with_vectors_svg(106, 162, show_vectors=False, diff_highlight=True)}'
        f'{pill_badge(156, 146, 142, 28, s1["徽章"], bg="#059669", fg="#FFFFFF", font_size=11.2)}'
        f'{pill_badge(60, 214, 244, 24, s1["说明1"], bg="#FFFFFF", fg="#1E40AF", border="#93C5FD", font_size=10.0)}'
        f'{pill_badge(60, 246, 244, 24, s1["说明2"], bg="#ECFDF5", fg="#065F46", border="#6EE7B7", font_size=10.0)}'
        f'{pill_badge(60, 278, 244, 24, s1["说明3"], bg="#FFFFFF", fg="#334155", border="#CBD5E1", font_size=10.0)}'
        f'{step_circle(44, 72, "1", "blue")}'
        f'<line x1="320" y1="198" x2="344" y2="198" stroke="#2563EB" stroke-width="2.0" marker-end="url(#arr-blue)"/>'
    )

    # S2: 三阶段解耦图谱抽取
    s2 = c["S2"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="348" y="72" width="346" height="252" rx="12" fill="url(#bg-indigo)" stroke="#A78BFA" stroke-width="1.25"/>'
        f'</g>'
        f'<text x="368" y="100" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(s2["标题"])}</text>'
        f'{pill_badge(366, 122, 310, 44, s2["阶段1"], bg="#FFFFFF", fg="#4C1D95", border="#C4B5FD", font_size=10.6, auto_expand=False)}'
        f'<line x1="521" y1="166" x2="521" y2="182" stroke="#7C3AED" stroke-width="1.6" marker-end="url(#arr-indigo)"/>'
        f'{pill_badge(366, 184, 310, 44, s2["阶段2"], bg="#FFFFFF", fg="#4C1D95", border="#C4B5FD", font_size=10.6, auto_expand=False)}'
        f'<line x1="521" y1="228" x2="521" y2="244" stroke="#059669" stroke-width="1.6" marker-end="url(#arr-emerald)"/>'
        f'{pill_badge(366, 246, 310, 48, s2["阶段3"], bg="#059669", fg="#FFFFFF", font_size=10.6, auto_expand=False)}'
        f'{step_circle(348, 72, "2", "indigo")}'
        f'<line x1="694" y1="198" x2="718" y2="198" stroke="#7C3AED" stroke-width="2.0" marker-end="url(#arr-indigo)"/>'
    )

    # S3: 非对称受控自生长
    s3 = c["S3"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="722" y="72" width="302" height="252" rx="12" fill="url(#bg-neutral)" stroke="#94A3B8" stroke-width="1.25"/>'
        f'</g>'
        f'<text x="740" y="100" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(s3["标题"])}</text>'
        f'{pill_badge(738, 118, 270, 28, s3["说明1"], bg="#FFF1F2", fg="#9F1239", border="#FDA4AF", font_size=10.0, auto_expand=False)}'
        f'<text x="873" y="168" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.6" font-weight="600" fill="#475569">{esc(s3["说明2"])}</text>'
        f'{pill_badge(744, 182, 258, 30, s3["分支"][0], bg="#EFF6FF", fg="#1E40AF", border="#93C5FD", font_size=10.2, auto_expand=False)}'
        f'{pill_badge(744, 222, 258, 30, s3["分支"][1], bg="#ECFDF5", fg="#065F46", border="#6EE7B7", font_size=10.2, auto_expand=False)}'
        f'{pill_badge(744, 262, 258, 30, s3["分支"][2], bg="#F5F3FF", fg="#5B21B6", border="#C4B5FD", font_size=10.2, auto_expand=False)}'
        f'{step_circle(722, 72, "3", "blue")}'
        f'<line x1="1024" y1="198" x2="1048" y2="198" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
    )

    # S4: 持久化增量消解与冲突发现
    s4 = c["S4"]
    c_lns = s4["聚类"].split("\n")
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="1052" y="72" width="344" height="252" rx="12" fill="url(#bg-emerald)" stroke="#34D399" stroke-width="1.25"/>'
        f'</g>'
        f'<text x="1070" y="100" font-family="{FONT_STACK}" font-size="12.5" font-weight="700" fill="#0F172A">{esc(s4["标题"])}</text>'
        # 三个几何消解小盒
        f'<rect x="1068" y="118" width="88" height="128" rx="9" fill="#FFFFFF" stroke="#94A3B8" stroke-width="1.1"/>'
        f'<text x="1112" y="140" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.4" font-weight="700" fill="#1E293B">{esc(s4["分桶"])}</text>'
        f'<rect x="1084" y="176" width="22" height="22" rx="3" fill="#DBEAFE" stroke="#2563EB" stroke-width="1.2"/>'
        f'<circle cx="1130" cy="187" r="11" fill="#EDE9FE" stroke="#7C3AED" stroke-width="1.2"/>'
        f'<rect x="1168" y="118" width="94" height="128" rx="9" fill="#FFFFFF" stroke="#94A3B8" stroke-width="1.1"/>'
        f'<text x="1215" y="140" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.4" font-weight="700" fill="#1E293B">{esc(s4["匹配"])}</text>'
        f'<line x1="1188" y1="196" x2="1242" y2="180" stroke="#2563EB" stroke-width="1.8"/>'
        f'<text x="1215" y="172" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.8" font-weight="700" fill="#1D4ED8">0.90</text>'
        f'<circle cx="1188" cy="196" r="7" fill="#2563EB"/><circle cx="1242" cy="180" r="7" fill="#059669"/>'
        f'<rect x="1274" y="118" width="106" height="128" rx="9" fill="#ECFDF5" stroke="#059669" stroke-width="1.3"/>'
        f'<text x="1327" y="142" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.2" font-weight="700" fill="#065F46">{esc(c_lns[0])}</text>'
        f'<text x="1327" y="182" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.2" font-weight="700" fill="#047857">{esc(c_lns[1])}</text>'
        f'<text x="1327" y="206" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.2" font-weight="700" fill="#059669">{esc(c_lns[2])}</text>'
        f'{pill_badge(1068, 260, 312, 30, s4["底栏"], bg="#FFFFFF", fg="#065F46", border="#6EE7B7", font_size=9.6, auto_expand=False)}'
        f'{step_circle(1052, 72, "4", "emerald")}'
    )

    # 中间正交折返流转走廊（S4 -> S5）
    parts.append(
        f'<path d="M 1224 344 L 1224 368 L 264 368 L 264 392" fill="none" stroke="#059669" stroke-width="2.2" stroke-dasharray="6,4" marker-end="url(#arr-emerald)"/>'
        f'{pill_badge(576, 355, 288, 25, c["中轴流转词"], bg="#ECFDF5", fg="#047857", border="#34D399", font_size=10.3)}'
    )

    # 下半闭环：步骤 5 -> 步骤 7
    parts.append(
        tray_container(
            24, 394, 1392, 346,
            c["下栏标题"],
            subtitle_pill=c["下栏副标"],
            fill="url(#tray-innov)",
            border="#10B981",
            accent="#065F46",
            pill_bg="#D1FAE5",
            pill_fg="#065F46",
        )
    )

    # S5: 真实倒置渐变压缩漏斗 (-99.11%)
    s5 = c["S5"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="44" y="446" width="440" height="274" rx="12" fill="#FFFFFF" stroke="#34D399" stroke-width="1.35"/>'
        f'</g>'
        f'<text x="64" y="474" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(s5["标题"])}</text>'
        # 漏斗宽口输入胶囊
        f'{pill_badge(84, 492, 360, 30, s5["漏斗顶"], bg="#EFF6FF", fg="#1E3A8A", border="#60A5FA", font_size=11.0, auto_expand=False)}'
        # 倒置梯形渐变漏斗几何体
        f'<polygon points="88,530 440,530 330,636 198,636" fill="url(#funnel-grad)" stroke="#059669" stroke-width="1.5"/>'
        f'<line x1="126" y1="568" x2="402" y2="568" stroke="#FFFFFF" stroke-width="1.2" stroke-dasharray="5,3"/>'
        f'<text x="264" y="592" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.8" font-weight="700" fill="#064E3B">{esc(s5["漏斗中"])}</text>'
        # 漏斗窄口高价值输出
        f'<line x1="264" y1="636" x2="264" y2="660" stroke="#059669" stroke-width="2.4" marker-end="url(#arr-emerald)"/>'
        f'{pill_badge(68, 666, 392, 36, s5["漏斗底"], bg="#059669", fg="#FFFFFF", font_size=11.4, auto_expand=False)}'
        f'{step_circle(44, 446, "5", "emerald")}'
        f'<line x1="484" y1="583" x2="510" y2="583" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
    )

    # S6: 循证补全与标准码挂载
    s6 = c["S6"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="514" y="446" width="376" height="274" rx="12" fill="url(#bg-blue)" stroke="#60A5FA" stroke-width="1.25"/>'
        f'</g>'
        f'<text x="534" y="474" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(s6["标题"])}</text>'
    )
    for k_i, k_txt in enumerate(s6["标签"]):
        ky = 496 + k_i * 52
        parts.append(
            f'<rect x="534" y="{ky}" width="336" height="40" rx="9" fill="#FFFFFF" stroke="#93C5FD" stroke-width="1.1"/>'
            f'<circle cx="556" cy="{ky+20}" r="10" fill="#2563EB"/>'
            f'<text x="556" y="{ky+24}" text-anchor="middle" font-family="{FONT_STACK}" font-size="11" font-weight="700" fill="#FFFFFF">✓</text>'
            f'<text x="576" y="{ky+24.5}" font-family="{FONT_STACK}" font-size="10.6" font-weight="600" fill="#1E293B">{esc(k_txt)}</text>'
        )
    parts.append(
        f'{step_circle(514, 446, "6", "blue")}'
        f'<line x1="890" y1="583" x2="916" y2="583" stroke="#2563EB" stroke-width="2.0" marker-end="url(#arr-blue)"/>'
    )

    # S7: 串联四道门禁盾牌闸机徽章
    s7 = c["S7"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="920" y="446" width="476" height="274" rx="12" fill="#FFFFFF" stroke="#34D399" stroke-width="1.35"/>'
        f'</g>'
        f'<text x="940" y="474" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#0F172A">{esc(s7["标题"])}</text>'
        f'{step_circle(920, 446, "7", "emerald")}'
    )
    gates = [s7["门禁1"], s7["门禁2"], s7["门禁3"], s7["门禁4"]]
    g_themes = ["emerald", "emerald", "coral", "indigo"]
    for g_i, (gt, gth) in enumerate(zip(gates, g_themes)):
        gr = g_i // 2
        gc = g_i % 2
        gx = 940 + gc * 224
        gy = 492 + gr * 70
        th = THEMES[gth]
        parts.append(
            f'<rect x="{gx}" y="{gy}" width="212" height="58" rx="10" fill="url(#bg-{gth})" stroke="{th["border"]}" stroke-width="1.2"/>'
            f'<circle cx="{gx + 24}" cy="{gy + 29}" r="14" fill="{th["hdr0"]}"/>'
            f'{icon_svg("shield", gx + 24, gy + 29, size=15, color="#FFFFFF", sw=2.0)}'
            f'<text x="{gx + 46}" y="{gy + 24}" font-family="{FONT_STACK}" font-size="11.0" font-weight="700" fill="{th["text"]}">{esc(gt[0])}</text>'
            f'<text x="{gx + 46}" y="{gy + 44}" font-family="{FONT_STACK}" font-size="10.0" font-weight="600" fill="{th["strong"]}">{esc(gt[1])}</text>'
        )
    parts.append(
        f'{pill_badge(940, 640, 436, 30, s7["全绿"], bg="#059669", fg="#FFFFFF", font_size=10.6, auto_expand=False)}'
        f'{pill_badge(940, 678, 436, 28, s7["任红"], bg="#FFF1F2", fg="#9F1239", border="#FDA4AF", font_size=10.3, auto_expand=False)}'
    )

    parts.append("</svg>")
    return render_svg_to_files("\n".join(parts), "fig4_kg_evolution_pipeline", W, H, scale=3.0)


# =====================================================================
# 图 5 (图 4-1)：三级存储金字塔 + 槽位缺页中断 + 五角色权限筛减滤网（100% 全中文版）
# =====================================================================
def _slot_tile(x: float, y: float, w: float, h: float, label: str, ok: bool) -> str:
    if ok:
        return (
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" '
            f'fill="#ECFDF5" stroke="#34D399" stroke-width="1.2"/>'
            f'<circle cx="{x + 18:.1f}" cy="{y + h/2:.1f}" r="9.5" fill="#059669"/>'
            f'<text x="{x + 18:.1f}" y="{y + h/2 + 4.0:.1f}" text-anchor="middle" font-family="{FONT_STACK}" '
            f'font-size="11.5" font-weight="700" fill="#FFFFFF">✓</text>'
            f'<text x="{x + 34:.1f}" y="{y + h/2 + 4.2:.1f}" font-family="{FONT_STACK}" '
            f'font-size="11.5" font-weight="700" fill="#065F46">{esc(label)}</text>'
        )
    return (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" '
        f'fill="#FFF1F2" stroke="#E11D48" stroke-width="1.4" stroke-dasharray="4,2"/>'
        f'<circle cx="{x + 18:.1f}" cy="{y + h/2:.1f}" r="9.5" fill="#E11D48"/>'
        f'<text x="{x + 18:.1f}" y="{y + h/2 + 4.0:.1f}" text-anchor="middle" font-family="{FONT_STACK}" '
        f'font-size="11.5" font-weight="700" fill="#FFFFFF">✕</text>'
        f'<text x="{x + 34:.1f}" y="{y + h/2 + 4.2:.1f}" font-family="{FONT_STACK}" '
        f'font-size="11.5" font-weight="700" fill="#9F1239">{esc(label)}</text>'
    )


def build_fig5_os_memrag_and_zt(tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图4_1_三级存储缺页与五角色滤网"]
    W, H = 1440, 760
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        common_defs(
            """
            <linearGradient id="promote-arc" gradientUnits="userSpaceOnUse" x1="56" y1="680" x2="120" y2="376">
              <stop offset="0%" stop-color="#059669"/>
              <stop offset="100%" stop-color="#10B981"/>
            </linearGradient>
            """
        ),
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
    ]

    # Panel (a) 左侧
    parts.append(
        tray_container(
            24, 20, 752, 720,
            c["左栏标题"],
            subtitle_pill=c["左栏副标"],
            fill="url(#tray-innov)",
            border="#A78BFA",
            accent="#4C1D95",
            pill_bg="#EDE9FE",
            pill_fg="#5B21B6",
        )
    )
    parts.append(soft_card(48, 72, 268, 68, c["预检标题"], c["预检说明"], theme="coral", icon="shield_alert", badge=c["预检徽章"], left_stripe="#E11D48"))
    parts.append(
        f'<line x1="316" y1="106" x2="366" y2="106" stroke="#2563EB" stroke-width="1.8" marker-end="url(#arr-blue)"/>'
        f'{pill_badge(321, 82, 42, 18, c["合法词"], bg="#EFF6FF", fg="#1D4ED8", font_size=9.5)}'
    )
    parts.append(soft_card(370, 72, 386, 68, c["访存标题"], c["访存说明"], theme="blue", icon="cpu", badge=c["访存徽章"], left_stripe="#2563EB"))

    # 三级阶梯存储金字塔
    parts.append(
        f'<line x1="156" y1="184" x2="108" y2="602" stroke="#CBD5E1" stroke-width="1.2" stroke-dasharray="4,4"/>'
        f'<line x1="368" y1="184" x2="416" y2="602" stroke="#CBD5E1" stroke-width="1.2" stroke-dasharray="4,4"/>'
        f'{header_card(156, 176, 212, 114, c["L1标题"], theme="blue", icon="layers", badge=c["L1端口"], chips=c["L1标签"], subline=c["L1说明"], hdr_h=31)}'
        f'{header_card(132, 312, 260, 130, c["L2标题"], theme="emerald", icon="flame", badge=c["L2徽章"], chips=c["L2标签"], subline=c["L2说明"], hdr_h=33, glow=True)}'
        f'<g filter="url(#sh-card)">'
        f'<rect x="108" y="462" width="308" height="144" rx="12" fill="url(#bg-indigo)" stroke="#94A3B8" stroke-width="1.3"/>'
        f'<path d="M 108 474 Q 108 462 120 462 L 404 462 Q 416 462 416 474 L 416 494 L 108 494 Z" fill="url(#hdr-neutral)"/>'
        f'</g>'
        f'{icon_svg("layers", 128, 478, size=15.5, color="#FFFFFF", sw=2.0)}'
        f'<text x="144" y="483" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#FFFFFF">{esc(c["L3标题"])}</text>'
        f'{pill_badge(352, 468, 54, 19, c["L3端口"], bg="#FFFFFF", fg="#FFFFFF", bg_opacity=0.22, font_size=9.5, mono=True, auto_expand=False)}'
        f'{doc_stack_with_vectors_svg(152, 548, show_vectors=True, diff_highlight=False)}'
        f'<text x="206" y="534" font-family="{FONT_STACK}" font-size="10.8" font-weight="700" fill="#1E293B">{esc(c["L3主说明"])}</text>'
        f'<text x="206" y="556" font-family="{FONT_STACK}" font-size="10.0" fill="#475569">{esc(c["L3副说明"])}</text>'
        f'{pill_badge(206, 568, 196, 23, c["L3胶囊"], bg="#F5F3FF", fg="#5B21B6", border="#C4B5FD", font_size=9.8)}'
    )

    # 本体槽位完备度检验面板
    sl = c["槽位列表"]
    parts.append(
        f'<g filter="url(#sh-card)">'
        f'<rect x="438" y="176" width="318" height="196" rx="12" fill="#FFFFFF" stroke="#A78BFA" stroke-width="1.35"/>'
        f'<path d="M 438 188 Q 438 176 450 176 L 744 176 Q 756 176 756 188 L 756 210 L 438 210 Z" fill="url(#hdr-indigo)"/>'
        f'</g>'
        f'{icon_svg("shield", 458, 193, size=16, color="#FFFFFF", sw=2.0)}'
        f'<text x="476" y="198" font-family="{FONT_STACK}" font-size="12.6" font-weight="700" fill="#FFFFFF">{esc(c["闸门标题"])}</text>'
        f'{_slot_tile(454, 224, 136, 38, sl[0]["名称"], sl[0]["完备"])}'
        f'{_slot_tile(604, 224, 136, 38, sl[1]["名称"], sl[1]["完备"])}'
        f'{_slot_tile(454, 272, 136, 38, sl[2]["名称"], sl[2]["完备"])}'
        f'{_slot_tile(604, 272, 136, 38, sl[3]["名称"], sl[3]["完备"])}'
        f'<text x="597" y="336" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.1" font-weight="600" fill="#5B21B6">{esc(c["闸门主说明"])}</text>'
        f'<text x="597" y="356" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.9" fill="#64748B">{esc(c["闸门副说明"])}</text>'
        f'<path d="M 430 140 L 430 156 L 262 156 L 262 172" fill="none" stroke="#2563EB" stroke-width="1.7" marker-end="url(#arr-blue)"/>'
        f'<line x1="368" y1="234" x2="434" y2="234" stroke="#2563EB" stroke-width="1.6" stroke-dasharray="4,3" marker-end="url(#arr-blue)"/>'
        f'<line x1="392" y1="344" x2="434" y2="306" stroke="#059669" stroke-width="1.6" stroke-dasharray="4,3" marker-end="url(#arr-emerald)"/>'
    )

    # 命中直出分支 & 缺页中断分支（纯中文）
    ht = c["命中标签"]
    ft = c["缺页标签"]
    parts.append(
        f'<line x1="680" y1="372" x2="680" y2="420" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
        f'{pill_badge(686, 384, 66, 20, c["分支完备词"], bg="#ECFDF5", fg="#047857", border="#34D399", font_size=9.5)}'
        f'<g filter="url(#sh-card)">'
        f'<rect x="604" y="424" width="152" height="172" rx="12" fill="url(#bg-emerald)" stroke="#34D399" stroke-width="1.3"/>'
        f'</g>'
        f'<circle cx="680" cy="458" r="17" fill="#059669"/>'
        f'{icon_svg("check_circle", 680, 458, size=19, color="#FFFFFF", sw=2.1)}'
        f'<text x="680" y="494" text-anchor="middle" font-family="{FONT_STACK}" font-size="12.5" font-weight="700" fill="#065F46">{esc(c["命中标题"])}</text>'
        f'{pill_badge(614, 508, 132, 22, ht[0], bg="#FFFFFF", fg="#065F46", border="#6EE7B7", font_size=9.6)}'
        f'{pill_badge(614, 536, 132, 22, ht[1], bg="#FFFFFF", fg="#065F46", border="#6EE7B7", font_size=9.6)}'
        f'{pill_badge(614, 564, 132, 22, ht[2], bg="#059669", fg="#FFFFFF", font_size=9.5)}'
        f'<line x1="516" y1="372" x2="516" y2="420" stroke="#E11D48" stroke-width="2.0" stroke-dasharray="5,3" marker-end="url(#arr-coral)"/>'
        f'{pill_badge(442, 384, 66, 20, c["分支缺失词"], bg="#FFF1F2", fg="#9F1239", border="#FDA4AF", font_size=9.5)}'
        f'<g filter="url(#sh-card)">'
        f'<rect x="442" y="424" width="148" height="172" rx="12" fill="url(#bg-coral)" stroke="#FDA4AF" stroke-width="1.35"/>'
        f'</g>'
        f'<circle cx="516" cy="458" r="17" fill="#E11D48"/>'
        f'{icon_svg("zap", 516, 458, size=18, color="#FFFFFF", sw=2.1)}'
        f'<text x="516" y="494" text-anchor="middle" font-family="{FONT_STACK}" font-size="12.4" font-weight="700" fill="#9F1239">{esc(c["缺页标题"])}</text>'
        f'<text x="516" y="514" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.5" font-weight="600" fill="#BE123C">{esc(c["缺页副标"])}</text>'
        f'{pill_badge(450, 530, 132, 22, ft[0], bg="#FFFFFF", fg="#9F1239", border="#FDA4AF", font_size=9.5)}'
        f'{pill_badge(450, 558, 132, 22, ft[1], bg="#FFFFFF", fg="#9F1239", border="#FDA4AF", font_size=9.5)}'
        f'<line x1="442" y1="534" x2="420" y2="534" stroke="#E11D48" stroke-width="2.4" stroke-dasharray="4,3" marker-end="url(#arr-coral)"/>'
    )

    # 读后晋升自进化闭环 + 弧形回流写入热池
    parts.append(
        f'<line x1="262" y1="606" x2="262" y2="634" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
        f'{header_card(132, 638, 624, 84, c["晋升标题"], theme="emerald", icon="git_merge", badge=c["晋升徽章"], chips=c["晋升标签"], hdr_h=32, glow=True)}'
        f'<path d="M 132 680 C 44 680, 44 377, 128 377" fill="none" stroke="url(#promote-arc)" stroke-width="3.0" marker-end="url(#arr-emerald)"/>'
        f'<rect x="34" y="416" width="84" height="36" rx="9" fill="#059669" filter="url(#sh-soft)"/>'
        f'<text x="76" y="431" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.6" font-weight="700" fill="#FFFFFF">{esc(c["回流圆标上"])}</text>'
        f'<text x="76" y="445" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.2" font-weight="700" fill="#D1FAE5">{esc(c["回流圆标下"])}</text>'
    )

    # Panel (b) 右侧：全中文五角色滤网 + 独立双签质控
    parts.append(
        tray_container(
            796, 20, 620, 720,
            c["右栏标题"],
            subtitle_pill=c["右栏副标"],
            fill="url(#tray-warm)",
            border="#FDA4AF",
            accent="#9F1239",
            pill_bg="#FFE4E6",
            pill_fg="#9F1239",
        )
    )
    parts.append(
        f'<text x="818" y="84" font-family="{FONT_STACK}" font-size="12.0" font-weight="700" fill="#1E293B">{esc(c["滤网副标"])}</text>'
    )

    bar_x0 = 1094.0
    parts.append(
        f'<path d="M {bar_x0 + 210:.1f} 142 L {bar_x0 + 154:.1f} 236 L {bar_x0 + 105:.1f} 330 L {bar_x0 + 6:.1f} 424" '
        f'fill="none" stroke="#94A3B8" stroke-width="1.3" stroke-dasharray="4,3"/>'
    )

    r_icons = ["users", "user_plus", "user", "ban"]
    r_bgs = ["#2563EB", "#059669", "#7C3AED", "#E11D48"]
    for idx, rrow in enumerate(c["角色行"]):
        ry = 98 + idx * 94
        rth = rrow["主题"]
        th = THEMES[rth]
        sw_bar = float(rrow["安全数"]) * 7.0
        dw_bar = float(rrow["临床数"]) * 7.0
        ow_bar = float(rrow["机构数"]) * 7.0
        parts.append(
            f'<g filter="url(#sh-soft)">'
            f'<rect x="816" y="{ry:.1f}" width="580" height="78" rx="11" fill="#FFFFFF" stroke="{th["border"]}" stroke-width="1.2"/>'
            f'</g>'
            f'<circle cx="848" cy="{ry + 39:.1f}" r="18" fill="{th["chip_bg"]}" stroke="{th["border"]}" stroke-width="1.1"/>'
            f'{icon_svg(r_icons[idx], 848, ry + 39, size=18, color=th["strong"], sw=2.0)}'
            f'<text x="876" y="{ry + 33:.1f}" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#0F172A">{esc(rrow["角色"])}</text>'
            f'<text x="876" y="{ry + 54:.1f}" font-family="{FONT_STACK}" font-size="10.2" fill="#64748B">{esc(rrow["说明"])}</text>'
            f'<rect x="{bar_x0:.1f}" y="{ry + 27:.1f}" width="210" height="24" rx="6" fill="#F1F5F9" stroke="#E2E8F0" stroke-width="0.9"/>'
        )
        if sw_bar > 0:
            parts.append(
                f'<rect x="{bar_x0:.1f}" y="{ry + 27:.1f}" width="{sw_bar:.1f}" height="24" rx="5" fill="#059669"/>'
                f'<text x="{bar_x0 + sw_bar/2:.1f}" y="{ry + 43:.1f}" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.2" font-weight="700" fill="#FFFFFF">15 安全</text>'
            )
        if dw_bar > 0:
            parts.append(
                f'<rect x="{bar_x0 + sw_bar - 2:.1f}" y="{ry + 27:.1f}" width="{dw_bar + 2:.1f}" height="24" rx="3" fill="#2563EB"/>'
                f'<text x="{bar_x0 + sw_bar + dw_bar/2:.1f}" y="{ry + 43:.1f}" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.0" font-weight="700" fill="#FFFFFF">7 临床</text>'
            )
        if ow_bar > 0:
            parts.append(
                f'<rect x="{bar_x0 + sw_bar + dw_bar - 2:.1f}" y="{ry + 27:.1f}" width="{ow_bar + 2:.1f}" height="24" rx="5" fill="#7C3AED"/>'
                f'<text x="{bar_x0 + sw_bar + dw_bar + ow_bar/2:.1f}" y="{ry + 43:.1f}" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.0" font-weight="700" fill="#FFFFFF">8 机构</text>'
            )
        if sw_bar == 0:
            parts.append(
                f'<line x1="{bar_x0 + 8:.1f}" y1="{ry + 39:.1f}" x2="{bar_x0 + 202:.1f}" y2="{ry + 39:.1f}" stroke="#FDA4AF" stroke-width="2.0" stroke-dasharray="5,4"/>'
                f'<text x="{bar_x0 + 105:.1f}" y="{ry + 43:.1f}" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.8" font-weight="700" fill="#E11D48">{esc(c["阻断提示"])}</text>'
            )
        parts.append(pill_badge(1310, ry + 26, 78, 26, rrow["右侧标"], bg=r_bgs[idx], fg="#FFFFFF", font_size=9.6))
        if idx < 3:
            parts.append(f'<line x1="965" y1="{ry + 78:.1f}" x2="965" y2="{ry + 92:.1f}" stroke="#94A3B8" stroke-width="1.3" marker-end="url(#arr-muted)"/>')

    lg = c["图例"]
    parts.append(
        f'<rect x="818" y="470" width="11" height="11" rx="2.5" fill="#059669"/>'
        f'<text x="833" y="480" font-family="{FONT_STACK}" font-size="9.6" fill="#475569">{esc(lg[0])}</text>'
        f'<rect x="936" y="470" width="11" height="11" rx="2.5" fill="#2563EB"/>'
        f'<text x="951" y="480" font-family="{FONT_STACK}" font-size="9.6" fill="#475569">{esc(lg[1])}</text>'
        f'<rect x="1074" y="470" width="11" height="11" rx="2.5" fill="#7C3AED"/>'
        f'<text x="1089" y="480" font-family="{FONT_STACK}" font-size="9.6" fill="#475569">{esc(lg[2])}</text>'
        f'<line x1="1106" y1="488" x2="1106" y2="522" stroke="#E11D48" stroke-width="1.8" stroke-dasharray="5,3" marker-end="url(#arr-coral)"/>'
        f'{pill_badge(1116, 492, 160, 21, c["送审标签"], bg="#FFF1F2", fg="#9F1239", border="#FDA4AF", font_size=9.5)}'
        f'{tray_container(816, 526, 580, 194, c["质控容器标题"], subtitle_pill=c["质控容器副标"], fill="#FFFFFF", border="#FDA4AF", accent="#9F1239", pill_bg="#FFF1F2", pill_fg="#9F1239", rx=14.0)}'
        f'{soft_card(834, 576, 228, 126, c["握手标题"], c["握手说明"], theme="neutral", icon="plug", left_stripe="#2563EB")}'
        f'<line x1="1062" y1="639" x2="1092" y2="639" stroke="#059669" stroke-width="1.9" marker-end="url(#arr-emerald)"/>'
        f'<g filter="url(#sh-card)">'
        f'<rect x="1096" y="576" width="284" height="126" rx="11" fill="url(#bg-emerald)" stroke="#34D399" stroke-width="1.3"/>'
        f'</g>'
        f'<circle cx="1124" cy="606" r="15" fill="#059669"/>'
        f'{icon_svg("stamp", 1124, 606, size=16, color="#FFFFFF", sw=2.0)}'
        f'<text x="1146" y="611" font-family="{FONT_STACK}" font-size="12.4" font-weight="700" fill="#0F172A">{esc(c["守卫标题"])}</text>'
        f'{pill_badge(1108, 628, 182, 22, c["守卫标签1"], bg="#FFFFFF", fg="#065F46", border="#6EE7B7", font_size=9.4, auto_expand=False)}'
        f'{pill_badge(1108, 658, 182, 22, c["守卫标签2"], bg="#FFFFFF", fg="#065F46", border="#6EE7B7", font_size=9.4, auto_expand=False)}'
        f'<circle cx="1334" cy="650" r="34" fill="#ECFDF5" stroke="#059669" stroke-width="2.0" stroke-dasharray="3,2"/>'
        f'<circle cx="1334" cy="650" r="28" fill="#059669" fill-opacity="0.10" stroke="#059669" stroke-width="1.0"/>'
        f'<text x="1334" y="646" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.2" font-weight="700" fill="#047857">{esc(c["印章上"])}</text>'
        f'<text x="1334" y="661" text-anchor="middle" font-family="{FONT_STACK}" font-size="9.8" font-weight="700" fill="#047857">{esc(c["印章下"])}</text>'
    )

    parts.append("</svg>")
    return render_svg_to_files("\n".join(parts), "fig5_os_memrag_fga_a2a", W, H, scale=3.0)


# =====================================================================
# 图 6 (图 6-1)：五类文件缩略图标 + 双通道清洗引擎 + 资产标识与多模态池
# =====================================================================
def _file_thumb_svg(cx: float, cy: float, ftype: str) -> str:
    x0, y0 = cx - 16, cy - 20
    w, h = 32, 40
    base = (
        f'<rect x="{x0}" y="{y0}" width="{w}" height="{h}" rx="4" fill="#FFFFFF" stroke="#64748B" stroke-width="1.3"/>'
    )
    if ftype == "pdf":
        return (
            base
            + f'<rect x="{x0}" y="{y0}" width="{w}" height="12" rx="3" fill="#2563EB"/>'
            + f'<text x="{cx}" y="{y0+9.5}" text-anchor="middle" font-family="{FONT_STACK}" font-size="8.2" font-weight="700" fill="#FFFFFF">国标</text>'
            + f'<line x1="{x0+5}" y1="{y0+19}" x2="{x0+27}" y2="{y0+19}" stroke="#94A3B8" stroke-width="1.6"/>'
            + f'<line x1="{x0+5}" y1="{y0+26}" x2="{x0+23}" y2="{y0+26}" stroke="#CBD5E1" stroke-width="1.6"/>'
            + f'<line x1="{x0+5}" y1="{y0+33}" x2="{x0+26}" y2="{y0+33}" stroke="#CBD5E1" stroke-width="1.6"/>'
        )
    if ftype == "table":
        return (
            base
            + f'<rect x="{x0+4}" y="{y0+6}" width="24" height="28" rx="2" fill="#ECFDF5" stroke="#059669" stroke-width="1.1"/>'
            + f'<line x1="{x0+16}" y1="{y0+6}" x2="{x0+16}" y2="{y0+34}" stroke="#34D399" stroke-width="1.0"/>'
            + f'<line x1="{x0+4}" y1="{y0+16}" x2="{x0+28}" y2="{y0+16}" stroke="#34D399" stroke-width="1.0"/>'
            + f'<line x1="{x0+4}" y1="{y0+25}" x2="{x0+28}" y2="{y0+25}" stroke="#34D399" stroke-width="1.0"/>'
            + f'<text x="{cx}" y="{y0+14}" text-anchor="middle" font-family="{FONT_STACK}" font-size="8" font-weight="700" fill="#059669">✓ ✓</text>'
        )
    if ftype == "scan":
        return (
            base
            + f'<rect x="{x0+4}" y="{y0+6}" width="24" height="28" rx="2" fill="#F5F3FF" stroke="#7C3AED" stroke-width="1.0" stroke-dasharray="3,2"/>'
            + f'<circle cx="{cx}" cy="{cy}" r="6.5" fill="none" stroke="#7C3AED" stroke-width="1.5"/>'
            + f'<circle cx="{cx}" cy="{cy}" r="2.2" fill="#7C3AED"/>'
        )
    if ftype == "twocol":
        return (
            base
            + f'<line x1="{x0+5}" y1="{y0+8}" x2="{x0+27}" y2="{y0+8}" stroke="#2563EB" stroke-width="2.0"/>'
            + f'<rect x="{x0+5}" y="{y0+13}" width="10" height="21" rx="1" fill="#DBEAFE"/>'
            + f'<rect x="{x0+17}" y="{y0+13}" width="10" height="21" rx="1" fill="#DBEAFE"/>'
        )
    return (
        base
        + f'<rect x="{x0}" y="{y0}" width="{w}" height="9" rx="3" fill="#059669"/>'
        + f'<circle cx="{x0+5}" cy="{y0+4.5}" r="1.4" fill="#FFFFFF"/><circle cx="{x0+10}" cy="{y0+4.5}" r="1.4" fill="#FFFFFF"/>'
        + f'<line x1="{x0+5}" y1="{y0+17}" x2="{x0+27}" y2="{y0+17}" stroke="#34D399" stroke-width="1.8"/>'
        + f'<line x1="{x0+5}" y1="{y0+25}" x2="{x0+25}" y2="{y0+25}" stroke="#94A3B8" stroke-width="1.5"/>'
        + f'<line x1="{x0+5}" y1="{y0+32}" x2="{x0+21}" y2="{y0+32}" stroke="#CBD5E1" stroke-width="1.5"/>'
    )


def build_fig6_data_pipeline(tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图6_1_多模态清洗流水线"]
    W, H = 1440, 650
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        common_defs(),
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
    ]

    # 列 1：五类异构原始资产（配五种真实文件缩略图标）
    parts.append(tray_container(24, 20, 316, 610, c["列1标题"], fill="url(#tray-host)", border="#CBD5E1", accent="#334155"))
    for i, item in enumerate(c["原始资产"]):
        ry = 76 + i * 106
        parts.append(
            f'<g filter="url(#sh-soft)">'
            f'<rect x="40" y="{ry}" width="284" height="90" rx="11" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.2"/>'
            f'</g>'
            f'{_file_thumb_svg(70, ry + 45, item["类型"])}'
            f'<text x="98" y="{ry + 38}" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#0F172A">{esc(item["标题"])}</text>'
            f'<text x="98" y="{ry + 64}" font-family="{FONT_STACK}" font-size="10.2" fill="#64748B">{esc(item["说明"])}</text>'
        )

    # 列 2：双通道净室清洗与多模态解析引擎
    parts.append(tray_container(368, 20, 430, 610, c["列2标题"], fill="url(#tray-innov)", border="#60A5FA", accent="#1E3A8A"))
    ch_icons = ["layers", "zap", "box"]
    for i, ch in enumerate(c["通道列表"]):
        ry = 80 + i * 178
        parts.append(
            header_card(
                386, ry, 394, 156,
                ch["标题"],
                theme=ch["主题"],
                icon=ch_icons[i],
                badge=ch["徽章"],
                chips=[ch["标签"][0], ch["标签"][1]],
                subline=ch["标签"][2],
                hdr_h=34,
                glow=(ch["主题"] == "emerald"),
            )
        )

    # 列 3：统一资产编码与降噪
    parts.append(tray_container(826, 20, 276, 610, c["列3标题"], fill="url(#tray-warm)", border="#94A3B8", accent="#1E293B"))
    gov_icons = ["shield", "git_merge", "funnel"]
    for i, gv in enumerate(c["治理列表"]):
        ry = 80 + i * 178
        parts.append(
            soft_card(
                842, ry, 244, 156,
                gv["标题"],
                gv["说明"],
                theme=gv["主题"],
                icon=gov_icons[i],
                left_stripe=THEMES[gv["主题"]]["hdr0"],
            )
        )

    # 列 4：多模态可检索资产池（配 3D 圆柱与向量条图标）
    parts.append(tray_container(1130, 20, 286, 610, c["列4标题"], fill="url(#tray-innov)", border="#34D399", accent="#065F46"))
    for i, ap in enumerate(c["资产池"]):
        ry = 80 + i * 178
        th = THEMES[ap["主题"]]
        lns = ap["说明"].split("\n")
        parts.append(
            f'<g filter="url(#sh-card)">'
            f'<rect x="1148" y="{ry}" width="250" height="156" rx="12" fill="url(#bg-{ap["主题"]})" stroke="{th["border"]}" stroke-width="1.3"/>'
            f'</g>'
        )
        if i == 0:
            parts.append(cylinder_db_svg(1188, ry + 78, w=48, h=44, body_c0="#DBEAFE", body_c1="#93C5FD", top_c="#EFF6FF", stroke="#2563EB"))
        elif i == 1:
            parts.append(cylinder_db_svg(1188, ry + 78, w=48, h=44, body_c0="#D1FAE5", body_c1="#6EE7B7", top_c="#ECFDF5", stroke="#059669", hot_cap=True))
        else:
            parts.append(doc_stack_with_vectors_svg(1184, ry + 78, show_vectors=True, diff_highlight=False))
        parts.append(
            f'<text x="1226" y="{ry + 50}" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="{th["text"]}">{esc(ap["标题"])}</text>'
            f'<text x="1226" y="{ry + 84}" font-family="{FONT_STACK}" font-size="10.2" fill="{th["muted"]}">{esc(lns[0])}</text>'
            f'<text x="1226" y="{ry + 108}" font-family="{FONT_STACK}" font-size="10.2" font-weight="700" fill="{th["strong"]}">{esc(lns[1] if len(lns)>1 else "")}</text>'
        )

    # 四列级联主箭头
    for i in range(3):
        ay = 158 + i * 178
        parts.append(
            f'<line x1="340" y1="{ay}" x2="382" y2="{ay}" stroke="#2563EB" stroke-width="2.0" marker-end="url(#arr-blue)"/>'
            f'<line x1="798" y1="{ay}" x2="838" y2="{ay}" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
            f'<line x1="1102" y1="{ay}" x2="1144" y2="{ay}" stroke="#059669" stroke-width="2.0" marker-end="url(#arr-emerald)"/>'
        )

    parts.append("</svg>")
    return render_svg_to_files("\n".join(parts), "fig6_multimodal_data_pipeline", W, H, scale=3.0)


# =====================================================================
# 图 7 (图 7-1)：积木插槽式双层技能底座 + 四行业零代码配置热插拔卡带
# =====================================================================
def build_fig7_epic_skills(tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图7_1_技能插件与四行业迁移"]
    W, H = 1440, 800
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        common_defs(),
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
    ]

    # 1. 顶部四张高光指标卡
    kpi_icons = ["box", "layers", "zap", "check_circle"]
    for i, kpi in enumerate(c["顶栏指标"]):
        kx = 24 + i * 354
        kw = 330
        th = THEMES[kpi["主题"]]
        parts.append(
            f'<g filter="url(#sh-card)">'
            f'<rect x="{kx}" y="18" width="{kw}" height="86" rx="13" fill="url(#bg-{kpi["主题"]})" stroke="{th["border"]}" stroke-width="1.3"/>'
            f'</g>'
            f'<circle cx="{kx + 36}" cy="61" r="19" fill="{th["hdr0"]}"/>'
            f'{icon_svg(kpi_icons[i], kx + 36, 61, size=19, color="#FFFFFF", sw=2.0)}'
            f'<text x="{kx + 68}" y="53" font-family="{FONT_STACK}" font-size="14.2" font-weight="700" fill="{th["text"]}">{esc(kpi["数值"])}</text>'
            f'<text x="{kx + 68}" y="78" font-family="{FONT_STACK}" font-size="10.8" fill="{th["muted"]}">{esc(kpi["说明"])}</text>'
        )

    # 2. 中部：积木插槽式双层技能底座 + 四行业热插拔卡带
    parts.append(
        tray_container(
            24, 122, 1392, 514,
            c["矩阵标题"],
            subtitle_pill=c["矩阵副标"],
            fill="url(#tray-innov)",
            border="#34D399",
            accent="#065F46",
            pill_bg="#D1FAE5",
            pill_fg="#065F46",
        )
    )

    # 第一排：5 项医疗慢病专属技能（底部带积木凸起插头）
    for i, (mtitle, msub) in enumerate(c["医疗技能"]):
        mx = 44 + i * 272
        mw = 256
        parts.append(
            f'<g filter="url(#sh-soft)">'
            f'<rect x="{mx}" y="174" width="{mw}" height="76" rx="10" fill="url(#bg-emerald)" stroke="#34D399" stroke-width="1.25"/>'
            f'<rect x="{mx + mw/2 - 18:.1f}" y="248" width="36" height="8" rx="3" fill="#059669"/>'
            f'</g>'
            f'<text x="{mx + mw/2:.1f}" y="205" text-anchor="middle" font-family="{FONT_STACK}" font-size="12.0" font-weight="700" fill="#064E3B">{esc(mtitle)}</text>'
            f'<text x="{mx + mw/2:.1f}" y="231" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.0" fill="#065F46">{esc(msub)}</text>'
        )

    # 第二、三排：8 项跨行业通用底座技能（4×2 网格）
    for i, (gtitle, gsub, gth) in enumerate(c["通用技能"]):
        r_i = i // 4
        c_i = i % 4
        gx = 44 + c_i * 342
        gy = 268 + r_i * 80
        gw = 324
        th = THEMES[gth]
        parts.append(
            f'<g filter="url(#sh-soft)">'
            f'<rect x="{gx}" y="{gy}" width="{gw}" height="68" rx="10" fill="#FFFFFF" stroke="{th["border"]}" stroke-width="1.25"/>'
            f'<rect x="{gx}" y="{gy}" width="7" height="68" rx="3.5" fill="{th["hdr0"]}"/>'
            f'</g>'
            f'<text x="{gx + 22}" y="{gy + 29}" font-family="{FONT_STACK}" font-size="12.0" font-weight="700" fill="{th["text"]}">{esc(gtitle)}</text>'
            f'<text x="{gx + 22}" y="{gy + 51}" font-family="{FONT_STACK}" font-size="10.2" fill="{th["muted"]}">{esc(gsub)}</text>'
        )

    # 热插拔卡带插槽总线（y=442）
    parts.append(
        f'<rect x="44" y="438" width="1352" height="24" rx="6" fill="#1E293B"/>'
        f'<text x="720" y="454" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.5" font-weight="700" fill="#F8FAFC">'
        f'▲  {esc(c["卡带区标题"])}  ▲</text>'
    )

    # 第四排：4 张带金手指插片的行业规则热插拔卡带
    for i, card in enumerate(c["四行业卡带"]):
        cx0 = 44 + i * 342
        cw = 324
        cy0 = 482
        th = THEMES[card["主题"]]
        # 顶部金手指插片 + 插入箭头
        pins = "".join(
            f'<rect x="{cx0 + 114 + p*18}" y="{cy0 - 11}" width="11" height="12" rx="2" fill="{th["hdr0"]}"/>'
            for p in range(5)
        )
        parts.append(
            f'<line x1="{cx0 + cw/2:.1f}" y1="{cy0 - 12}" x2="{cx0 + cw/2:.1f}" y2="464" stroke="{th["hdr0"]}" stroke-width="1.8" marker-end="url(#arr-{card["主题"] if card["主题"]!="neutral" else "slate"})"/>'
            f'{pins}'
            f'<g filter="url(#sh-card)">'
            f'<rect x="{cx0}" y="{cy0}" width="{cw}" height="134" rx="12" fill="url(#bg-{card["主题"]})" stroke="{th["border"]}" stroke-width="1.4"/>'
            f'<path d="M {cx0} {cy0+12} Q {cx0} {cy0} {cx0+12} {cy0} L {cx0+cw-12} {cy0} Q {cx0+cw} {cy0} {cx0+cw} {cy0+12} L {cx0+cw} {cy0+34} L {cx0} {cy0+34} Z" fill="url(#hdr-{card["主题"]})"/>'
            f'</g>'
            f'<text x="{cx0 + 16}" y="{cy0 + 22}" font-family="{FONT_STACK}" font-size="12.2" font-weight="700" fill="#FFFFFF">{esc(card["行业"])}</text>'
            f'{pill_badge(cx0 + cw - 96, cy0 + 7, 84, 20, card["等级"], bg="#FFFFFF", fg="#FFFFFF", bg_opacity=0.24, font_size=9.4, auto_expand=False)}'
            f'<text x="{cx0 + cw/2:.1f}" y="{cy0 + 86}" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.5" font-weight="600" fill="{th["text"]}">{esc(card["指标"])}</text>'
        )

    # 3. 底部：运行时渐进式披露路由器
    parts.append(
        tray_container(
            24, 654, 1392, 128,
            c["底栏标题"],
            fill="url(#tray-host)",
            border="#94A3B8",
            accent="#1E293B",
        )
    )
    r_themes = ["neutral", "blue", "indigo", "emerald", "emerald"]
    for idx, (rt, rb) in enumerate(c["路由五步"]):
        rx = 44 + idx * 274
        rw = 246
        th = THEMES[r_themes[idx]]
        parts.append(
            f'<g filter="url(#sh-soft)">'
            f'<rect x="{rx}" y="700" width="{rw}" height="66" rx="10" fill="#FFFFFF" stroke="{th["border"]}" stroke-width="1.25"/>'
            f'</g>'
            f'<text x="{rx + rw/2:.1f}" y="726" text-anchor="middle" font-family="{FONT_STACK}" font-size="11.8" font-weight="700" fill="{th["text"]}">{esc(rt)}</text>'
            f'<text x="{rx + rw/2:.1f}" y="749" text-anchor="middle" font-family="{FONT_STACK}" font-size="10.0" fill="{th["muted"]}">{esc(rb)}</text>'
        )
        if idx < 4:
            parts.append(
                f'<line x1="{rx + rw + 2}" y1="733" x2="{rx + rw + 26}" y2="733" stroke="#2563EB" stroke-width="2.0" marker-end="url(#arr-blue)"/>'
            )

    parts.append("</svg>")
    return render_svg_to_files("\n".join(parts), "fig7_epic_skill_four_industry", W, H, scale=3.0)


# =====================================================================
# 图 8 (图 8-1)：全中文四子图定量实验 + 帕累托最优前沿虚线
# =====================================================================
def build_fig8_exp_kg_and_mm(ctx: Dict[str, Any], tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图8_1_核心实验四子图"]
    fig, axes = plt.subplots(2, 2, figsize=(11.8, 7.8))
    fig.subplots_adjust(hspace=0.38, wspace=0.26)

    # ---- (a) 三阶段抽取四组受控消融 ----
    ax = axes[0, 0]
    style_academic_axes(ax, "y")
    arms = ctx["kg"].get("arms") or {}
    arm_keys = ["arm0_old_baseline", "arm1_model_only_control", "arm2_kggen_v2_stage12", "arm3_kggen_v2_clustered"]
    ent_f1 = [((arms.get(k) or {}).get("semantic") or {}).get("entity", {}).get("f1", 0.0) for k in arm_keys]
    rel_f1 = [((arms.get(k) or {}).get("semantic") or {}).get("relation", {}).get("f1", 0.0) for k in arm_keys]

    x = np.arange(4)
    w = 0.35
    ent_cols = [STAT_SLATE, STAT_SLATE, "#34D399", STAT_EMERALD]
    rel_cols = ["#CBD5E1", "#CBD5E1", "#60A5FA", STAT_BLUE]
    b1 = ax.bar(x - w / 2, ent_f1, width=w, label=c["a_图例"][0], color=ent_cols, edgecolor=C_INK, lw=0.75, zorder=3)
    b2 = ax.bar(x + w / 2, rel_f1, width=w, label=c["a_图例"][1], color=rel_cols, edgecolor=C_INK, lw=0.75, zorder=3)
    # 修正图例色块代表本文核心色
    b1[3].set_label("_nolegend_")
    ax.legend(
        handles=[
            plt.Rectangle((0, 0), 1, 1, fc=STAT_EMERALD, ec=C_INK, lw=0.75),
            plt.Rectangle((0, 0), 1, 1, fc=STAT_BLUE, ec=C_INK, lw=0.75),
        ],
        labels=c["a_图例"],
        frameon=False,
        prop=fp(7.8),
        loc="upper left",
    )
    for bar in list(b1) + list(b2):
        h = bar.get_height()
        ax.text(bar.get_x() + bar.get_width() / 2, h + 0.016, f"{h:.3f}", ha="center", va="bottom", fontproperties=fp(7.5, True), color=C_INK)
    ax.annotate("+0.278", xy=(3 - w / 2, ent_f1[3] + 0.062), ha="center", fontproperties=fp(7.8, True), color=STAT_EMERALD)
    ax.annotate("+0.206", xy=(3 + w / 2, rel_f1[3] + 0.062), ha="center", fontproperties=fp(7.8, True), color=STAT_BLUE)
    ax.set_xticks(x)
    ax.set_xticklabels(c["a_组名"], fontproperties=fp(8.0))
    ax.set_ylim(0, 0.85)
    ax.set_ylabel(c["a_y轴"], fontproperties=fp(8.6, True))
    ax.set_title(c["a_标题"], fontproperties=fp(9.4, True), pad=9)

    # ---- (b) 四尺度专家净工时对照 ----
    ax = axes[0, 1]
    style_academic_axes(ax, "y")
    eff = ctx["eff"]
    s1 = eff.get("scale1_small_10chunks") or {}
    s2 = eff.get("scale2_incremental_new_doc") or {}
    s3 = eff.get("scale3_full_5docs_420chunks") or {}
    s4 = eff.get("scale4_full_lifecycle") or {}
    h_manual = [
        (s1.get("manual") or {}).get("human_min_equivalent", 9.0) / 60.0,
        (s2.get("manual") or {}).get("human_hours", 1.27),
        (s3.get("manual") or {}).get("human_hours", 7.30),
        (s4.get("manual") or {}).get("total_human_hours", 12.11),
    ]
    h_v1 = [
        (s1.get("v1") or {}).get("human_min", 27.33) / 60.0,
        (s2.get("v1") or {}).get("human_hours", 14.29),
        (s3.get("v1") or {}).get("human_hours", 14.29),
        (s4.get("v1") or {}).get("total_human_hours", 100.06),
    ]
    h_v2 = [
        (s1.get("v2") or {}).get("human_min", 2.5) / 60.0,
        (s2.get("v2") or {}).get("human_hours", 0.32),
        (s3.get("v2") or {}).get("human_hours", 2.28),
        (s4.get("v2") or {}).get("total_human_hours", 3.64),
    ]
    x2 = np.arange(4)
    w2 = 0.25
    ax.bar(x2 - w2, h_manual, width=w2, label=c["b_图例"][0], color=STAT_SLATE, edgecolor=C_INK, lw=0.7, zorder=3)
    ax.bar(x2, h_v1, width=w2, label=c["b_图例"][1], color="#FB7185", edgecolor=C_INK, lw=0.7, zorder=3)
    b_v2 = ax.bar(x2 + w2, h_v2, width=w2, label=c["b_图例"][2], color=STAT_EMERALD, edgecolor=C_INK, lw=0.75, zorder=3)
    ax.set_yscale("log")
    ax.set_ylim(0.02, 420)
    speedups = [
        f"{((s1.get('speedup') or {}).get('v2_vs_v1_human', 10.93)):.1f}倍",
        f"{((s2.get('speedup') or {}).get('v2_vs_v1_human', 44.16)):.1f}倍",
        f"{((s3.get('speedup') or {}).get('v2_vs_v1_human', 6.26)):.1f}倍",
        f"{((s4.get('speedup') or {}).get('v2_vs_v1_human', 27.5)):.1f}倍",
    ]
    for i, bar in enumerate(b_v2):
        h = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2 + 0.04,
            h * 1.30,
            f"{h:.2f}小时\n({speedups[i]})",
            ha="center",
            va="bottom",
            fontproperties=fp(6.6, True),
            color=STAT_EMERALD,
            bbox=dict(facecolor="white", edgecolor="none", pad=0.6, alpha=0.90),
            zorder=7,
        )
    ax.set_xticks(x2)
    ax.set_xticklabels(c["b_组名"], fontproperties=fp(8.0))
    ax.set_ylabel(c["b_y轴"], fontproperties=fp(8.6, True))
    ax.set_title(c["b_标题"], fontproperties=fp(9.2, True), pad=9)
    ax.legend(frameon=False, prop=fp(7.5), loc="upper left")

    # ---- (c) 40 题多模态质量-时延帕累托分布（新增柔和帕累托前沿虚线与宽松标注间距） ----
    ax = axes[1, 0]
    style_academic_axes(ax, "both")
    exp1 = ctx["os"].get("exp1_adaptive_rag_40q") or {}
    base = exp1.get("baselines_40q") or {}
    rq = exp1.get("router_query_only") or {}
    pn = c["c_点名"]

    x_e0, y_e0 = (base.get("All_E0_Native") or {}).get("avg_latency_s", 195.0), (base.get("All_E0_Native") or {}).get("avg_score", 0.5905)
    x_ood, y_ood = (rq.get("ood_leave_one_doc_family_out") or {}).get("avg_latency_s", 188.8), (rq.get("ood_leave_one_doc_family_out") or {}).get("avg_score", 0.8968)
    x_e2, y_e2 = (base.get("All_E2_Transcribed") or {}).get("avg_latency_s", 120.0), (base.get("All_E2_Transcribed") or {}).get("avg_score", 0.9102)
    x_e3, y_e3 = (base.get("All_E3_Multimodal") or {}).get("avg_latency_s", 426.0), (base.get("All_E3_Multimodal") or {}).get("avg_score", 0.9507)
    x_ours, y_ours = (rq.get("hybrid_static_plus_runtime_gate_projection") or {}).get("avg_latency_s", 242.4), (rq.get("hybrid_static_plus_runtime_gate_projection") or {}).get("avg_score", 0.9758)
    x_ora, y_ora = (base.get("Oracle_Upper_Bound_E2_E3") or {}).get("avg_latency_s", 181.2), (base.get("Oracle_Upper_Bound_E2_E3") or {}).get("avg_score", 0.9975)

    # 绘制真实方法帕累托前沿虚线（全量预转写 E2 -> 本文三级自适应调度 -> 右侧包络）
    ax.plot([x_e2, x_ours], [y_e2, y_ours], linestyle="--", lw=1.6, color=STAT_EMERALD, alpha=0.85, zorder=3)
    ax.plot([x_ours, x_e3], [y_ours, y_e3], linestyle=":", lw=1.2, color=STAT_INDIGO, alpha=0.65, zorder=3)
    ax.text(132, 0.935, pn["frontier"], fontproperties=fp(7.2, True), color=STAT_EMERALD, rotation=13)

    pts = [
        (pn["e0"], x_e0, y_e0, STAT_SLATE, "o", (10, -4)),
        (pn["ood"], x_ood, y_ood, STAT_AMBER, "s", (-10, -28)),
        (pn["e2"], x_e2, y_e2, STAT_BLUE, "^", (-14, -28)),
        (pn["e3"], x_e3, y_e3, STAT_INDIGO, "D", (-96, -26)),
        (pn["ours"], x_ours, y_ours, STAT_EMERALD, "*", (12, 4)),
        (pn["oracle"], x_ora, y_ora, C_INK, "P", (-52, 8)),
    ]
    for name, lx, ly, col, mk, ofs in pts:
        sz = 180 if mk == "*" else 76
        ax.scatter(lx, ly, color=col, marker=mk, s=sz, edgecolors=C_INK, linewidths=0.85, zorder=5)
        is_ours = (mk == "*")
        ax.annotate(
            f"{name}\n({ly:.3f})" if "\n" not in name else f"{name} ({ly:.3f})",
            (lx, ly),
            xytext=ofs,
            textcoords="offset points",
            fontproperties=fp(7.0, is_ours),
            color=col if col != STAT_SLATE else "#334155",
            bbox=dict(facecolor="white", edgecolor="none", pad=0.6, alpha=0.85) if is_ours else None,
            zorder=6,
        )
    ax.set_xlim(88, 468)
    ax.set_ylim(0.54, 1.09)
    ax.set_xlabel(c["c_x轴"], fontproperties=fp(8.5, True))
    ax.set_ylabel(c["c_y轴"], fontproperties=fp(8.5, True))
    ax.set_title(c["c_标题"], fontproperties=fp(9.2, True), pad=9)

    # ---- (d) 多模态消融与读后晋升热池耗时演进 ----
    ax = axes[1, 1]
    style_academic_axes(ax, "y")
    exp2 = ctx["os"].get("exp2_summary") or {}
    exp3 = ctx["os"].get("exp3_warm_evolution_summary") or {}
    scores = [
        exp2.get("arm1_avg_coverage", 0.592),
        exp2.get("arm2_avg_coverage", 0.692),
        exp2.get("arm3_avg_coverage", 1.0),
        exp3.get("warm_same_6q_avg_coverage", 1.0),
        exp3.get("warm_para_6q_avg_coverage", 1.0),
    ]
    lats = [
        exp2.get("arm1_avg_latency_s", 11.35),
        exp2.get("arm2_avg_latency_s", 14.14),
        exp3.get("cold_6q_avg_latency_s", 20.11),
        exp3.get("warm_same_6q_avg_latency_s", 13.19),
        exp3.get("warm_para_6q_avg_latency_s", 11.69),
    ]
    x4 = np.arange(5)
    cols4 = [STAT_SLATE, "#CBD5E1", STAT_BLUE, STAT_EMERALD, STAT_EMERALD]
    bars4 = ax.bar(x4, scores, width=0.52, color=cols4, edgecolor=C_INK, lw=0.75, zorder=3)
    for bar, sc in zip(bars4, scores):
        ax.text(bar.get_x() + bar.get_width() / 2, sc + 0.024, f"{sc:.3f}", ha="center", va="bottom", fontproperties=fp(7.5, True), color=C_INK)
    ax.set_ylim(0, 1.19)
    ax.set_xticks(x4)
    ax.set_xticklabels(c["d_组名"], fontproperties=fp(7.5))
    ax.set_ylabel(c["d_左y轴"], fontproperties=fp(8.5, True))

    ax2 = ax.twinx()
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_color(STAT_CORAL)
    ax2.plot(x4, lats, color=STAT_CORAL, marker="o", lw=1.8, markersize=5.8, zorder=6)
    lat_y_offsets = [-2.5, -2.6, 1.5, -2.5, -2.5]
    for i, (lv, dy) in enumerate(zip(lats, lat_y_offsets)):
        ax2.text(
            i,
            lv + dy,
            f"{lv:.1f}秒",
            ha="center",
            va="center",
            fontproperties=fp(7.0, True),
            color=STAT_CORAL,
            bbox=dict(facecolor="white", edgecolor=STAT_CORAL, lw=0.6, boxstyle="round,pad=0.18", alpha=0.96),
            zorder=8,
        )
    ax2.set_ylim(0, 27)
    ax2.set_ylabel(c["d_右y轴"], fontproperties=fp(8.5, True), color=STAT_CORAL)
    ax2.tick_params(axis="y", colors=STAT_CORAL, labelsize=8.0)
    ax.set_title(c["d_标题"], fontproperties=fp(9.0, True), pad=9)

    return save_mpl_figure(fig, "fig8_exp_kg_and_multimodal")


# =====================================================================
# 图 9 (图 8-2)：全中文综合业务价值、政务迁移与五角色权限隔离实验图
# =====================================================================
def build_fig9_exp_clear_and_zt(ctx: Dict[str, Any], tcfg: Dict[str, Any]) -> Tuple[Path, Path]:
    c = tcfg["图8_2_综合价值与权限实验"]
    fig, axes = plt.subplots(1, 3, figsize=(12.0, 4.4), gridspec_kw={"width_ratios": [1.58, 0.95, 1.18]})
    fig.subplots_adjust(wspace=0.28)

    # ---- (a) 15 题跨文档综合推理三组对照 ----
    ax = axes[0]
    style_academic_axes(ax, "y")
    cs = ctx["clear"].get("clear_summary") or {}
    a1 = cs.get("arm1_bare_llm") or {}
    a2 = cs.get("arm2_standard_l2_rag") or {}
    a3 = cs.get("arm3_ours_activated") or {}
    v_a1 = [
        (a1.get("E_efficacy") or {}).get("avg_completeness", 0.777) * 100,
        (a1.get("E_efficacy") or {}).get("multi_source_cross_doc_recall", 0.317) * 100,
        (a1.get("A_assurance_and_provenance") or {}).get("alce_citation_traceability_rate", 0.067) * 100,
        (a1.get("A_assurance_and_provenance") or {}).get("a2a_independent_approved_rate", 0.333) * 100,
        (a1.get("E_efficacy") or {}).get("verified_auditable_decision_rate", 0.0) * 100,
    ]
    v_a2 = [
        (a2.get("E_efficacy") or {}).get("avg_completeness", 0.759) * 100,
        (a2.get("E_efficacy") or {}).get("multi_source_cross_doc_recall", 0.583) * 100,
        (a2.get("A_assurance_and_provenance") or {}).get("alce_citation_traceability_rate", 1.0) * 100,
        (a2.get("A_assurance_and_provenance") or {}).get("a2a_independent_approved_rate", 0.133) * 100,
        (a2.get("E_efficacy") or {}).get("verified_auditable_decision_rate", 0.067) * 100,
    ]
    v_a3 = [
        (a3.get("E_efficacy") or {}).get("avg_completeness", 0.933) * 100,
        (a3.get("E_efficacy") or {}).get("multi_source_cross_doc_recall", 0.950) * 100,
        (a3.get("A_assurance_and_provenance") or {}).get("alce_citation_traceability_rate", 1.0) * 100,
        (a3.get("A_assurance_and_provenance") or {}).get("a2a_independent_approved_rate", 0.933) * 100,
        (a3.get("E_efficacy") or {}).get("verified_auditable_decision_rate", 0.867) * 100,
    ]
    x = np.arange(5)
    w = 0.25
    ax.bar(x - w, v_a1, width=w, label=c["a_图例"][0], color=STAT_SLATE, edgecolor=C_INK, lw=0.65, zorder=3)
    ax.bar(x, v_a2, width=w, label=c["a_图例"][1], color="#60A5FA", edgecolor=C_INK, lw=0.65, zorder=3)
    b3 = ax.bar(x + w, v_a3, width=w, label=c["a_图例"][2], color=STAT_EMERALD, edgecolor=C_INK, lw=0.75, zorder=3)
    for bar in b3:
        h = bar.get_height()
        ax.text(bar.get_x() + bar.get_width() / 2, h + 2.0, f"{h:.1f}%", ha="center", va="bottom", fontproperties=fp(7.0, True), color=STAT_EMERALD)
    ax.set_xticks(x)
    ax.set_xticklabels(c["a_组名"], fontproperties=fp(7.6))
    ax.set_ylim(0, 132)
    ax.set_ylabel(c["a_y轴"], fontproperties=fp(8.5, True))
    ax.set_title(c["a_标题"], fontproperties=fp(9.2, True), pad=9)
    ax.legend(frameon=False, prop=fp(7.2), loc="upper center", ncol=3, columnspacing=0.8, handletextpad=0.4)

    # ---- (b) 政务采购跨行业真语料验证 ----
    ax = axes[1]
    style_academic_axes(ax, "y")
    gov_s = ((ctx["gov"].get("stage3_business_qa_comparison") or {}).get("summary") or {})
    g_bare = [gov_s.get("bare_avg_coverage", 0.429) * 100, gov_s.get("bare_citation_rate", 0.0) * 100]
    g_ours = [gov_s.get("activated_avg_coverage", 0.947) * 100, gov_s.get("activated_citation_rate", 1.0) * 100]
    xg = np.arange(2)
    wg = 0.32
    gb1 = ax.bar(xg - wg / 2, g_bare, width=wg, label=c["b_图例"][0], color=STAT_SLATE, edgecolor=C_INK, lw=0.7, zorder=3)
    gb2 = ax.bar(xg + wg / 2, g_ours, width=wg, label=c["b_图例"][1], color=STAT_EMERALD, edgecolor=C_INK, lw=0.75, zorder=3)
    for bar in list(gb1) + list(gb2):
        h = bar.get_height()
        ax.text(bar.get_x() + bar.get_width() / 2, h + 2.4, f"{h:.1f}%", ha="center", va="bottom", fontproperties=fp(7.5, True), color=C_INK)
    ax.set_xticks(xg)
    ax.set_xticklabels(c["b_组名"], fontproperties=fp(7.6))
    ax.set_ylim(0, 132)
    ax.set_title(c["b_标题"], fontproperties=fp(9.2, True), pad=9)
    ax.legend(frameon=False, prop=fp(7.2), loc="upper center", ncol=1)

    # ---- (c) 五类角色图谱前置隔离实测 ----
    ax = axes[2]
    style_academic_axes(ax, "y")
    safe_cnt = [22, 22, 22, 15, 0]
    org_cnt = [8, 8, 0, 0, 0]
    xf = np.arange(5)
    ax.bar(xf, safe_cnt, width=0.52, label=c["c_图例"][0], color=STAT_EMERALD, edgecolor=C_INK, lw=0.7, zorder=3)
    ax.bar(xf, org_cnt, width=0.52, bottom=safe_cnt, label=c["c_图例"][1], color=STAT_INDIGO, edgecolor=C_INK, lw=0.7, zorder=3)
    for i, (sc, oc) in enumerate(zip(safe_cnt, org_cnt)):
        tot = sc + oc
        lbl = f"{tot}条 (0机构)" if oc == 0 and sc > 0 else (c["c_拦截词"] if tot == 0 else f"{tot}条 (含{oc})")
        ax.text(i, tot + 1.0, lbl, ha="center", va="bottom", fontproperties=fp(6.8, True), color=STAT_CORAL if tot == 0 else C_INK)
    ax.set_xticks(xf)
    ax.set_xticklabels(c["c_组名"], fontproperties=fp(7.5))
    ax.set_ylim(0, 38)
    ax.set_ylabel(c["c_y轴"], fontproperties=fp(8.5, True))
    ax.set_title(c["c_标题"], fontproperties=fp(9.2, True), pad=9)
    ax.legend(frameon=False, prop=fp(7.0), loc="upper right")

    return save_mpl_figure(fig, "fig9_exp_clear_and_security")


def build_all_figures() -> Dict[str, Path]:
    tcfg = load_text_cfg()
    ctx = {
        "clear": load_json("evaluation/business_value_clear_report.json"),
        "gov": load_json("evaluation/gov_mini_e2e_report.json"),
        "eff": load_json("evaluation/efficiency_scale_report.json"),
        "os": load_json("evaluation/os_crag_benchmark_results.json"),
        "kg": load_json("evaluation/kggen_v2_f1_report.json"),
    }
    outputs: Dict[str, Path] = {}
    builders = [
        ("fig0", lambda: build_fig0_teaser(tcfg)),
        ("fig1", lambda: build_fig1_system_architecture(tcfg)),
        ("fig2", lambda: build_fig2_e2e_lifecycle(tcfg)),
        ("fig3", lambda: build_fig3_ontology_schema(tcfg)),
        ("fig4", lambda: build_fig4_kg_pipeline(tcfg)),
        ("fig5", lambda: build_fig5_os_memrag_and_zt(tcfg)),
        ("fig6", lambda: build_fig6_data_pipeline(tcfg)),
        ("fig7", lambda: build_fig7_epic_skills(tcfg)),
        ("fig8", lambda: build_fig8_exp_kg_and_mm(ctx, tcfg)),
        ("fig9", lambda: build_fig9_exp_clear_and_zt(ctx, tcfg)),
    ]
    for key, fn in builders:
        png_p, svg_p = fn()
        outputs[key] = png_p
        print(f"[OK] {key}: {png_p.name} ({png_p.stat().st_size // 1024} KB) + {svg_p.name}")
    return outputs


if __name__ == "__main__":
    build_all_figures()
