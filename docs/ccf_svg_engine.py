# -*- coding: utf-8 -*-
"""
CCF 顶会级微渐变矢量图渲染引擎（docs/ccf_svg_engine.py）

设计规范：
  1. 统一五色语义色板（中性底座灰 / 科技深蓝 / 创新青绿 / 可信靛紫 / 零信任珊瑚红 <15%）；
  2. 高级感渲染三件套：同色系微渐变（明度差 8%~15%）+ 柔和层级投影（Y:4px, Blur:12px, 7% 透明度）+ 主次饱和度退让；
  3. 丰富语义几何原语：2.5D 圆柱存储体、折叠角文档叠、彩色向量条、微缩节点图谱、槽位勾选矩阵、权限筛减条、双向协议胶囊、线性矢量图标；
  4. 输出标准可编辑 SVG（可直接拖入 Figma / PPT 二次编辑）+ 原生 librsvg2/libcairo 3x 超清 PNG（等效 300+ DPI）。

仓库不变量遵守：
  - 全程使用 pathlib.Path.write_text / write_bytes 写盘，严禁裸 open(..., 'w')。
"""
from __future__ import annotations

import ctypes
import html
import os
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

DOCS_DIR = Path(__file__).resolve().parent
FIG_DIR = DOCS_DIR / "figures"
FC_ROOT = DOCS_DIR / ".svg_fontconfig"

FONT_STACK = "Segoe UI, Noto Sans SC, Microsoft YaHei, Arial, sans-serif"
MONO_STACK = "Consolas, Segoe UI, Noto Sans SC, monospace"

# =====================================================================
# 统一五色语义契约（适配华为 ICT + 医疗可信主题）
# =====================================================================
THEMES: Dict[str, Dict[str, str]] = {
    # 1. 中性底座灰：Nexent 宿主环境、基础组件、普通输入输出
    "neutral": {
        "bg0": "#FFFFFF",
        "bg1": "#F1F5F9",
        "hdr0": "#64748B",
        "hdr1": "#475569",
        "border": "#CBD5E1",
        "strong": "#475569",
        "text": "#1E293B",
        "muted": "#64748B",
        "chip_bg": "#F1F5F9",
        "chip_fg": "#334155",
    },
    # 2. 科技深蓝（主色）：主控编排、MCP 标准协议、标准检索主线
    "blue": {
        "bg0": "#F5F9FF",
        "bg1": "#DBEAFE",
        "hdr0": "#2563EB",
        "hdr1": "#1D4ED8",
        "border": "#60A5FA",
        "strong": "#1D4ED8",
        "text": "#0F172A",
        "muted": "#334155",
        "chip_bg": "#EFF6FF",
        "chip_fg": "#1E40AF",
    },
    # 3. 创新青绿（亮点色）：OS-MemRAG、热池晋升、KGGen-v2、FastMCP-FGA 网关
    "emerald": {
        "bg0": "#F2FDF8",
        "bg1": "#D1FAE5",
        "hdr0": "#059669",
        "hdr1": "#0D9488",
        "border": "#34D399",
        "strong": "#047857",
        "text": "#0F172A",
        "muted": "#1E293B",
        "chip_bg": "#ECFDF5",
        "chip_fg": "#065F46",
    },
    # 4. 可信靛紫（治理/语义色）：双时序仲裁、本体 Schema、槽位闸门、L3 视觉页表
    "indigo": {
        "bg0": "#FAF8FF",
        "bg1": "#EDE9FE",
        "hdr0": "#7C3AED",
        "hdr1": "#6D28D9",
        "border": "#A78BFA",
        "strong": "#6D28D9",
        "text": "#0F172A",
        "muted": "#334155",
        "chip_bg": "#F5F3FF",
        "chip_fg": "#5B21B6",
    },
    # 5. 零信任珊瑚红（警示边界色，全局 < 15%）：V8 护栏、ADR-001、A2A 双签拦截、熔断
    "coral": {
        "bg0": "#FFF5F6",
        "bg1": "#FFE4E6",
        "hdr0": "#E11D48",
        "hdr1": "#BE123C",
        "border": "#FDA4AF",
        "strong": "#BE123C",
        "text": "#0F172A",
        "muted": "#334155",
        "chip_bg": "#FFF1F2",
        "chip_fg": "#9F1239",
    },
}


def esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def ensure_fontconfig() -> None:
    """配置本地混合中英文字体映射，确保 Pango/librsvg2 渲染零缺字且无需修改系统目录。"""
    fonts_dir = FC_ROOT / "fonts"
    cache_dir = FC_ROOT / "cache"
    conf_file = FC_ROOT / "fonts.conf"
    fonts_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    win_fonts = Path("/mnt/c/Windows/Fonts")
    candidates = [
        "Noto Sans SC (TrueType).otf",
        "Noto Sans SC Bold (TrueType).otf",
        "msyh.ttc",
        "msyhbd.ttc",
        "segoeui.ttf",
        "segoeuib.ttf",
        "segoeuisl.ttf",
        "arial.ttf",
        "arialbd.ttf",
        "consola.ttf",
        "consolab.ttf",
    ]
    for name in candidates:
        src = win_fonts / name
        dst = fonts_dir / name
        if src.exists() and not dst.exists():
            try:
                dst.symlink_to(src)
            except OSError:
                dst.write_bytes(src.read_bytes())

    conf_xml = f"""<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <dir>/usr/share/fonts</dir>
  <dir>{fonts_dir.as_posix()}</dir>
  <cachedir>{cache_dir.as_posix()}</cachedir>
</fontconfig>
"""
    if not conf_file.exists() or conf_file.read_text(encoding="utf-8") != conf_xml:
        conf_file.write_text(conf_xml, encoding="utf-8")
    os.environ["FONTCONFIG_FILE"] = str(conf_file)


# Cairo 流式回调签名：将数据块收集至内存列表并通过 Path.write_bytes 落盘
_WRITE_FUNC_T = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint)


def render_svg_to_files(svg_text: str, stem: str, width: int, height: int, scale: float = 3.0, out_dir: Optional[Path] = None) -> Tuple[Path, Path]:
    """同时导出可编辑 W3C 矢量 SVG 与 3x 超采样高清 PNG（严格通过 Path.write_text/write_bytes 写盘）。"""
    ensure_fontconfig()
    target_dir = out_dir or FIG_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    svg_path = target_dir / f"{stem}.svg"
    png_path = target_dir / f"{stem}.png"

    svg_path.write_text(svg_text, encoding="utf-8")
    svg_bytes = svg_text.encode("utf-8")

    rsvg = ctypes.CDLL("librsvg-2.so.2")
    cairo = ctypes.CDLL("libcairo.so.2")
    gobj = ctypes.CDLL("libgobject-2.0.so.0")

    rsvg.rsvg_handle_new_from_data.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
    rsvg.rsvg_handle_new_from_data.restype = ctypes.c_void_p
    rsvg.rsvg_handle_render_cairo.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    rsvg.rsvg_handle_render_cairo.restype = ctypes.c_int

    cairo.cairo_image_surface_create.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    cairo.cairo_image_surface_create.restype = ctypes.c_void_p
    cairo.cairo_create.argtypes = [ctypes.c_void_p]
    cairo.cairo_create.restype = ctypes.c_void_p
    cairo.cairo_scale.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double]
    cairo.cairo_surface_write_to_png_stream.argtypes = [ctypes.c_void_p, _WRITE_FUNC_T, ctypes.c_void_p]
    cairo.cairo_surface_write_to_png_stream.restype = ctypes.c_int
    cairo.cairo_destroy.argtypes = [ctypes.c_void_p]
    cairo.cairo_surface_destroy.argtypes = [ctypes.c_void_p]
    gobj.g_object_unref.argtypes = [ctypes.c_void_p]

    err = ctypes.c_void_p()
    handle = rsvg.rsvg_handle_new_from_data(svg_bytes, len(svg_bytes), ctypes.byref(err))
    if not handle:
        raise RuntimeError(f"librsvg failed to parse SVG for {stem}")

    px_w = int(round(width * scale))
    px_h = int(round(height * scale))
    surface = cairo.cairo_image_surface_create(0, px_w, px_h)  # CAIRO_FORMAT_ARGB32 = 0
    cr = cairo.cairo_create(surface)
    cairo.cairo_scale(cr, float(scale), float(scale))
    ok = rsvg.rsvg_handle_render_cairo(handle, cr)
    if not ok:
        raise RuntimeError(f"librsvg failed to render {stem}")

    chunks: List[bytes] = []

    @_WRITE_FUNC_T
    def _collect(_closure: int, data_ptr: ctypes.POINTER(ctypes.c_ubyte), length: int) -> int:
        chunks.append(ctypes.string_at(data_ptr, length))
        return 0  # CAIRO_STATUS_SUCCESS

    status = cairo.cairo_surface_write_to_png_stream(surface, _collect, None)
    cairo.cairo_destroy(cr)
    cairo.cairo_surface_destroy(surface)
    gobj.g_object_unref(handle)
    if status != 0:
        raise RuntimeError(f"Cairo PNG stream failed with status {status}")

    png_path.write_bytes(b"".join(chunks))
    return png_path, svg_path


# =====================================================================
# 公共 SVG <defs>（微渐变 + 柔和投影 + 多色语义箭头）
# =====================================================================
def common_defs(extra_defs: str = "") -> str:
    grads: List[str] = []
    for name, th in THEMES.items():
        grads.append(
            f'<linearGradient id="bg-{name}" x1="0%" y1="0%" x2="100%" y2="100%">'
            f'<stop offset="0%" stop-color="{th["bg0"]}"/>'
            f'<stop offset="100%" stop-color="{th["bg1"]}"/>'
            f"</linearGradient>"
        )
        grads.append(
            f'<linearGradient id="hdr-{name}" x1="0%" y1="0%" x2="100%" y2="0%">'
            f'<stop offset="0%" stop-color="{th["hdr0"]}"/>'
            f'<stop offset="100%" stop-color="{th["hdr1"]}"/>'
            f"</linearGradient>"
        )

    arrow_colors = {
        "slate": "#475569",
        "muted": "#94A3B8",
        "blue": "#2563EB",
        "emerald": "#059669",
        "indigo": "#7C3AED",
        "coral": "#E11D48",
    }
    markers: List[str] = []
    for cname, hex_c in arrow_colors.items():
        markers.append(
            f'<marker id="arr-{cname}" viewBox="0 0 10 10" refX="8.4" refY="5" '
            f'markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
            f'<path d="M 1 1.5 L 9 5 L 1 8.5 z" fill="{hex_c}"/>'
            f"</marker>"
        )

    return f"""<defs>
    <filter id="sh-card" x="-8%" y="-8%" width="116%" height="124%">
      <feDropShadow dx="0" dy="4" stdDeviation="6" flood-color="#0F172A" flood-opacity="0.07"/>
    </filter>
    <filter id="sh-soft" x="-6%" y="-6%" width="112%" height="118%">
      <feDropShadow dx="0" dy="2" stdDeviation="3.5" flood-color="#0F172A" flood-opacity="0.045"/>
    </filter>
    <filter id="sh-glow-emerald" x="-10%" y="-10%" width="120%" height="128%">
      <feDropShadow dx="0" dy="4" stdDeviation="7" flood-color="#059669" flood-opacity="0.14"/>
    </filter>
    <linearGradient id="tray-host" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#F8FAFC"/>
      <stop offset="100%" stop-color="#EEF2F6"/>
    </linearGradient>
    <linearGradient id="tray-innov" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#F8FAFC"/>
      <stop offset="60%" stop-color="#F2FDF9"/>
      <stop offset="100%" stop-color="#EFF6FF"/>
    </linearGradient>
    <linearGradient id="tray-warm" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#F8FAFC"/>
      <stop offset="100%" stop-color="#F5F7FA"/>
    </linearGradient>
    {"".join(grads)}
    {"".join(markers)}
    {extra_defs}
  </defs>"""


# =====================================================================
# 线性语义图标库（Lucide 风格 20×20 坐标系，支持任意缩放与着色）
# =====================================================================
def icon_svg(kind: str, cx: float, cy: float, size: float = 18.0, color: str = "#FFFFFF", sw: float = 1.9) -> str:
    s = size / 24.0
    tx = cx - 12.0 * s
    ty = cy - 12.0 * s
    g_open = (
        f'<g transform="translate({tx:.2f},{ty:.2f}) scale({s:.4f})" '
        f'fill="none" stroke="{color}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round">'
    )
    paths = {
        "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
        "shield_alert": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M12 8v4"/><path d="M12 16h.01"/>',
        "lock": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
        "cpu": '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
        "layers": '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 12 12 17 22 12"/><polyline points="2 17 12 22 22 17"/>',
        "bot": '<rect x="4" y="7" width="16" height="12" rx="3"/><path d="M12 3v4"/><circle cx="9.5" cy="13" r="1.2"/><circle cx="14.5" cy="13" r="1.2"/><path d="M9 16.5h6"/>',
        "users": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
        "user": '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
        "user_plus": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M19 8v6M16 11h6"/>',
        "ban": '<circle cx="12" cy="12" r="9"/><path d="m5.7 5.7 12.6 12.6"/>',
        "gauge": '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>',
        "plug": '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a6 6 0 0 1-12 0V8Z"/>',
        "zap": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
        "search": '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
        "box": '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>',
        "stamp": '<path d="M5 22h14"/><path d="M19.27 13.73A2.5 2.5 0 0 0 17.5 13h-11A2.5 2.5 0 0 0 4 15.5V17a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-1.5c0-.66-.26-1.3-.73-1.77Z"/><path d="M14 13V8.5C14 7 15 7 15 5a3 3 0 0 0-6 0c0 2 1 2 1 3.5V13"/>',
        "check_circle": '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.3 2.3 4.8-4.8"/>',
        "flame": '<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/>',
        "funnel": '<polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/>',
        "git_merge": '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M6 21V9a9 9 0 0 0 9 9"/>',
    }
    body = paths.get(kind, paths["layers"])
    return f"{g_open}{body}</g>"


# =====================================================================
# 高级卡片、容器与标签组件
# =====================================================================
def text_display_width(text: str, font_size: float = 10.5) -> float:
    """按中日韩宽字符与西文窄字符自动估算像素宽度，保证后续改字后胶囊与标签框自动伸缩不溢出。"""
    total = 0.0
    for ch in str(text):
        total += (font_size * 1.03) if ord(ch) > 127 else (font_size * 0.60)
    return total


def pill_badge(
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    bg: str = "#FFFFFF",
    fg: str = "#1E293B",
    border: str = "none",
    bg_opacity: float = 1.0,
    font_size: float = 10.5,
    bold: bool = True,
    mono: bool = False,
    auto_expand: bool = True,
) -> str:
    need_w = text_display_width(text, font_size) + 18.0
    actual_w = max(w, need_w) if auto_expand else w
    # 保持中心点不变微调 x（当文本变长时向两侧均匀延展）
    actual_x = x - (actual_w - w) / 2.0
    rx = h / 2.0
    ff = MONO_STACK if mono else FONT_STACK
    fw = "700" if bold else "500"
    stroke_attr = f' stroke="{border}" stroke-width="1.0"' if border != "none" else ""
    return (
        f'<g>'
        f'<rect x="{actual_x:.1f}" y="{y:.1f}" width="{actual_w:.1f}" height="{h:.1f}" rx="{rx:.1f}" '
        f'fill="{bg}" fill-opacity="{bg_opacity:.2f}"{stroke_attr}/>'
        f'<text x="{actual_x + actual_w / 2:.1f}" y="{y + h / 2 + font_size * 0.35:.1f}" text-anchor="middle" '
        f'font-family="{ff}" font-size="{font_size}" font-weight="{fw}" fill="{fg}">{esc(text)}</text>'
        f'</g>'
    )


def tray_container(
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    subtitle_pill: str = "",
    fill: str = "url(#tray-warm)",
    border: str = "#CBD5E1",
    dashed: bool = False,
    accent: str = "#334155",
    pill_bg: str = "#E2E8F0",
    pill_fg: str = "#334155",
    rx: float = 16.0,
) -> str:
    dash_attr = ' stroke-dasharray="6,4"' if dashed else ""
    parts = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx:.1f}" '
        f'fill="{fill}" stroke="{border}" stroke-width="1.35"{dash_attr}/>'
    ]
    # 顶部标题与右侧定位胶囊
    parts.append(
        f'<text x="{x + 18:.1f}" y="{y + 26:.1f}" font-family="{FONT_STACK}" '
        f'font-size="13.5" font-weight="700" fill="{accent}">{esc(title)}</text>'
    )
    if subtitle_pill:
        pw = max(72.0, text_display_width(subtitle_pill, 10.2) + 20.0)
        parts.append(pill_badge(x + w - pw - 14, y + 10, pw, 22, subtitle_pill, bg=pill_bg, fg=pill_fg, font_size=10.2, auto_expand=False))
    parts.append(
        f'<line x1="{x + 16:.1f}" y1="{y + 38:.1f}" x2="{x + w - 16:.1f}" y2="{y + 38:.1f}" '
        f'stroke="{border}" stroke-width="0.9" stroke-opacity="0.75"/>'
    )
    return "\n".join(parts)


def header_card(
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    theme: str = "emerald",
    icon: str = "shield",
    badge: str = "",
    chips: Sequence[str] = (),
    subline: str = "",
    rx: float = 12.0,
    hdr_h: float = 34.0,
    glow: bool = False,
) -> str:
    th = THEMES[theme]
    flt = "sh-glow-emerald" if glow else "sh-card"
    parts = [
        f'<g filter="url(#{flt})">',
        f'  <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx:.1f}" '
        f'fill="url(#bg-{theme})" stroke="{th["border"]}" stroke-width="1.25"/>',
        f'  <path d="M {x:.1f} {y + rx:.1f} Q {x:.1f} {y:.1f} {x + rx:.1f} {y:.1f} '
        f'L {x + w - rx:.1f} {y:.1f} Q {x + w:.1f} {y:.1f} {x + w:.1f} {y + rx:.1f} '
        f'L {x + w:.1f} {y + hdr_h:.1f} L {x:.1f} {y + hdr_h:.1f} Z" fill="url(#hdr-{theme})"/>',
        f"</g>",
        icon_svg(icon, x + 20, y + hdr_h / 2.0, size=16.5, color="#FFFFFF", sw=2.0),
        f'<text x="{x + 36:.1f}" y="{y + hdr_h / 2 + 4.5:.1f}" font-family="{FONT_STACK}" '
        f'font-size="13.0" font-weight="700" fill="#FFFFFF">{esc(title)}</text>',
    ]
    if badge:
        bw = max(54.0, text_display_width(badge, 10.0) + 18.0)
        parts.append(
            pill_badge(
                x + w - bw - 10,
                y + (hdr_h - 20) / 2.0,
                bw,
                20,
                badge,
                bg="#FFFFFF",
                fg="#FFFFFF",
                bg_opacity=0.22,
                font_size=10.0,
                mono=badge.startswith(":"),
                auto_expand=False,
            )
        )

    body_top = y + hdr_h
    body_h = h - hdr_h
    if chips:
        # 自动居中排列特性胶囊
        gap = 7.0
        chip_widths = [max(58.0, sum(12.2 if ord(c) > 127 else 6.8 for c in ch) + 18.0) for ch in chips]
        total_w = sum(chip_widths) + gap * (len(chips) - 1)
        # 若超宽则等比缩放内边距
        scale_w = min(1.0, (w - 22.0) / max(total_w, 1.0))
        chip_widths = [cw * scale_w for cw in chip_widths]
        total_w = sum(chip_widths) + gap * (len(chips) - 1)
        cx_cur = x + (w - total_w) / 2.0
        cy_chip = body_top + (body_h * 0.34 if subline else (body_h - 23.0) / 2.0)
        for ch, cw in zip(chips, chip_widths):
            parts.append(
                f'<rect x="{cx_cur:.1f}" y="{cy_chip:.1f}" width="{cw:.1f}" height="23" rx="6.5" '
                f'fill="#FFFFFF" fill-opacity="0.88" stroke="{th["border"]}" stroke-width="0.9"/>'
                f'<text x="{cx_cur + cw / 2:.1f}" y="{cy_chip + 15.2:.1f}" text-anchor="middle" '
                f'font-family="{FONT_STACK}" font-size="10.8" font-weight="600" fill="{th["chip_fg"]}">{esc(ch)}</text>'
            )
            cx_cur += cw + gap
    if subline:
        sy = body_top + (body_h * 0.80 if chips else body_h * 0.56)
        parts.append(
            f'<text x="{x + w / 2:.1f}" y="{sy:.1f}" text-anchor="middle" '
            f'font-family="{FONT_STACK}" font-size="11.0" font-weight="500" fill="{th["muted"]}">{esc(subline)}</text>'
        )
    return "\n".join(parts)


def soft_card(
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    subtitle: str = "",
    theme: str = "neutral",
    icon: str = "",
    badge: str = "",
    left_stripe: Optional[str] = None,
    rx: float = 11.0,
) -> str:
    th = THEMES[theme]
    parts = [
        f'<g filter="url(#sh-soft)">',
        f'  <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx:.1f}" '
        f'fill="url(#bg-{theme})" stroke="{th["border"]}" stroke-width="1.15"/>',
        f"</g>",
    ]
    if left_stripe:
        parts.append(
            f'<path d="M {x:.1f} {y + rx:.1f} Q {x:.1f} {y:.1f} {x + rx:.1f} {y:.1f} '
            f'L {x + 6.5:.1f} {y:.1f} L {x + 6.5:.1f} {y + h:.1f} L {x + rx:.1f} {y + h:.1f} '
            f'Q {x:.1f} {y + h:.1f} {x:.1f} {y + h - rx:.1f} Z" fill="{left_stripe}"/>'
        )
    tx = x + (44.0 if icon else 16.0)
    lines = [ln.strip() for ln in subtitle.split("\n") if ln.strip()] if subtitle else []
    if len(lines) >= 2:
        ty = y + h * 0.30
    elif len(lines) == 1:
        ty = y + h * 0.40
    else:
        ty = y + h * 0.54
    if icon:
        ic_color = left_stripe or th["strong"]
        parts.append(
            f'<circle cx="{x + 24:.1f}" cy="{y + h / 2:.1f}" r="13.5" fill="#FFFFFF" stroke="{th["border"]}" stroke-width="0.9"/>'
        )
        parts.append(icon_svg(icon, x + 24, y + h / 2, size=15.5, color=ic_color, sw=1.9))
    parts.append(
        f'<text x="{tx:.1f}" y="{ty:.1f}" font-family="{FONT_STACK}" '
        f'font-size="12.5" font-weight="700" fill="{th["text"]}">{esc(title)}</text>'
    )
    if len(lines) == 1:
        parts.append(
            f'<text x="{tx:.1f}" y="{y + h * 0.74:.1f}" font-family="{FONT_STACK}" '
            f'font-size="10.7" font-weight="500" fill="{th["muted"]}">{esc(lines[0])}</text>'
        )
    elif len(lines) >= 2:
        parts.append(
            f'<text x="{tx:.1f}" y="{y + h * 0.58:.1f}" font-family="{FONT_STACK}" '
            f'font-size="10.4" font-weight="500" fill="{th["muted"]}">{esc(lines[0])}</text>'
        )
        parts.append(
            f'<text x="{tx:.1f}" y="{y + h * 0.80:.1f}" font-family="{FONT_STACK}" '
            f'font-size="10.4" font-weight="500" fill="{th["muted"]}">{esc(lines[1])}</text>'
        )
    if badge:
        bw = max(52.0, text_display_width(badge, 9.8) + 16.0)
        parts.append(
            pill_badge(
                x + w - bw - 10,
                y + 9,
                bw,
                19,
                badge,
                bg=th["chip_bg"],
                fg=th["chip_fg"],
                border=th["border"],
                font_size=9.8,
                mono=badge.startswith(":"),
                auto_expand=False,
            )
        )
    return "\n".join(parts)


# =====================================================================
# 语义几何图元（2.5D 数据库圆柱、折叠角文档页、向量色条、微缩图谱、编号圆）
# =====================================================================
def cylinder_db_svg(
    cx: float,
    cy: float,
    w: float = 56.0,
    h: float = 48.0,
    body_c0: str = "#DBEAFE",
    body_c1: str = "#93C5FD",
    top_c: str = "#EFF6FF",
    stroke: str = "#2563EB",
    hot_cap: bool = False,
) -> str:
    ry = 8.5
    x0 = cx - w / 2.0
    y_top = cy - h / 2.0 + ry
    y_bot = cy + h / 2.0 - ry
    gid = f"cyl-{int(cx)}-{int(cy)}"
    parts = [
        f'<defs><linearGradient id="{gid}" x1="0%" y1="0%" x2="100%" y2="0%">'
        f'<stop offset="0%" stop-color="{body_c0}"/><stop offset="55%" stop-color="#FFFFFF" stop-opacity="0.9"/>'
        f'<stop offset="100%" stop-color="{body_c1}"/></linearGradient></defs>',
        f'<path d="M {x0:.1f} {y_top:.1f} L {x0:.1f} {y_bot:.1f} '
        f'A {w / 2:.1f} {ry:.1f} 0 0 0 {x0 + w:.1f} {y_bot:.1f} L {x0 + w:.1f} {y_top:.1f} Z" '
        f'fill="url(#{gid})" stroke="{stroke}" stroke-width="1.35"/>',
        # 中间分层刻度弧线
        f'<path d="M {x0:.1f} {(y_top + y_bot) / 2:.1f} A {w / 2:.1f} {ry:.1f} 0 0 0 {x0 + w:.1f} {(y_top + y_bot) / 2:.1f}" '
        f'fill="none" stroke="{stroke}" stroke-width="0.95" stroke-opacity="0.55"/>',
    ]
    if hot_cap:
        # 顶部高亮翡翠色读后热池盘片
        parts.append(
            f'<path d="M {x0:.1f} {y_top:.1f} L {x0:.1f} {y_top + 11:.1f} '
            f'A {w / 2:.1f} {ry:.1f} 0 0 0 {x0 + w:.1f} {y_top + 11:.1f} L {x0 + w:.1f} {y_top:.1f} Z" '
            f'fill="#A7F3D0" stroke="#059669" stroke-width="1.25"/>'
        )
        parts.append(
            f'<ellipse cx="{cx:.1f}" cy="{y_top:.1f}" rx="{w / 2:.1f}" ry="{ry:.1f}" '
            f'fill="#ECFDF5" stroke="#059669" stroke-width="1.35"/>'
        )
    else:
        parts.append(
            f'<ellipse cx="{cx:.1f}" cy="{y_top:.1f}" rx="{w / 2:.1f}" ry="{ry:.1f}" '
            f'fill="{top_c}" stroke="{stroke}" stroke-width="1.35"/>'
        )
    return "\n".join(parts)


def mini_kg_network_svg(cx: float, cy: float, color: str = "#6D28D9", accent: str = "#059669") -> str:
    pts = [(cx - 16, cy - 10), (cx + 15, cy - 12), (cx - 6, cy + 12), (cx + 18, cy + 10)]
    edges = [(0, 1), (0, 2), (1, 2), (2, 3), (1, 3)]
    lines = [
        f'<line x1="{pts[a][0]:.1f}" y1="{pts[a][1]:.1f}" x2="{pts[b][0]:.1f}" y2="{pts[b][1]:.1f}" '
        f'stroke="{color}" stroke-width="1.3" stroke-opacity="0.65"/>'
        for a, b in edges
    ]
    nodes = [
        f'<circle cx="{pts[0][0]:.1f}" cy="{pts[0][1]:.1f}" r="5.0" fill="#EDE9FE" stroke="{color}" stroke-width="1.4"/>',
        f'<circle cx="{pts[1][0]:.1f}" cy="{pts[1][1]:.1f}" r="4.6" fill="#DBEAFE" stroke="#2563EB" stroke-width="1.4"/>',
        f'<circle cx="{pts[2][0]:.1f}" cy="{pts[2][1]:.1f}" r="5.4" fill="#D1FAE5" stroke="{accent}" stroke-width="1.4"/>',
        f'<circle cx="{pts[3][0]:.1f}" cy="{pts[3][1]:.1f}" r="4.2" fill="#FFE4E6" stroke="#E11D48" stroke-width="1.3"/>',
    ]
    return "\n".join(lines + nodes)


def doc_stack_with_vectors_svg(cx: float, cy: float, show_vectors: bool = True, diff_highlight: bool = False) -> str:
    """带折角的扫描页叠放图标 + 可选彩色 CLIP 向量条码或块级 Diff 高亮条。"""
    x0, y0 = cx - 20, cy - 22
    fold = 8
    w, h = 32, 40
    parts = [
        # 后置叠页
        f'<rect x="{x0 - 5:.1f}" y="{y0 + 4:.1f}" width="{w}" height="{h}" rx="3" fill="#F1F5F9" stroke="#94A3B8" stroke-width="1.1"/>',
        # 前置带折角纸页
        f'<path d="M {x0:.1f} {y0:.1f} L {x0 + w - fold:.1f} {y0:.1f} L {x0 + w:.1f} {y0 + fold:.1f} '
        f'L {x0 + w:.1f} {y0 + h:.1f} L {x0:.1f} {y0 + h:.1f} Z" fill="#FFFFFF" stroke="#64748B" stroke-width="1.25"/>',
        f'<path d="M {x0 + w - fold:.1f} {y0:.1f} L {x0 + w - fold:.1f} {y0 + fold:.1f} L {x0 + w:.1f} {y0 + fold:.1f}" '
        f'fill="#E2E8F0" stroke="#64748B" stroke-width="1.0"/>',
        # 缩略内容横线
        f'<line x1="{x0 + 5:.1f}" y1="{y0 + 12:.1f}" x2="{x0 + 21:.1f}" y2="{y0 + 12:.1f}" stroke="#94A3B8" stroke-width="1.6" stroke-linecap="round"/>',
        f'<line x1="{x0 + 5:.1f}" y1="{y0 + 18:.1f}" x2="{x0 + 26:.1f}" y2="{y0 + 18:.1f}" stroke="#CBD5E1" stroke-width="1.6" stroke-linecap="round"/>',
    ]
    if diff_highlight:
        parts.append(
            f'<rect x="{x0 + 4:.1f}" y="{y0 + 23:.1f}" width="{w - 8}" height="8" rx="2" fill="#D1FAE5" stroke="#059669" stroke-width="0.9"/>'
        )
        parts.append(
            f'<line x1="{x0 + 5:.1f}" y1="{y0 + 35:.1f}" x2="{x0 + 24:.1f}" y2="{y0 + 35:.1f}" stroke="#CBD5E1" stroke-width="1.6" stroke-linecap="round"/>'
        )
    else:
        # 缩略小网格代表扫描表格
        parts.append(
            f'<rect x="{x0 + 5:.1f}" y="{y0 + 23:.1f}" width="22" height="12" rx="1.5" fill="#F5F3FF" stroke="#7C3AED" stroke-width="0.9"/>'
            f'<line x1="{x0 + 16:.1f}" y1="{y0 + 23:.1f}" x2="{x0 + 16:.1f}" y2="{y0 + 35:.1f}" stroke="#A78BFA" stroke-width="0.8"/>'
            f'<line x1="{x0 + 5:.1f}" y1="{y0 + 29:.1f}" x2="{x0 + 27:.1f}" y2="{y0 + 29:.1f}" stroke="#A78BFA" stroke-width="0.8"/>'
        )

    if show_vectors:
        # 右侧竖排/横排微缩彩色向量格条（顶会 Embedding 经典视觉隐喻）
        vec_colors = ["#7C3AED", "#2563EB", "#059669", "#A78BFA", "#38BDF8", "#10B981"]
        vx = x0 + w + 5
        vy = y0 + 3
        for i, vc in enumerate(vec_colors):
            parts.append(
                f'<rect x="{vx:.1f}" y="{vy + i * 6.0:.1f}" width="6.5" height="4.8" rx="1" fill="{vc}"/>'
            )
    return "\n".join(parts)


def step_circle(cx: float, cy: float, num: str, theme: str = "blue", r: float = 11.0) -> str:
    th = THEMES[theme]
    return (
        f'<g filter="url(#sh-soft)">'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="url(#hdr-{theme})" stroke="#FFFFFF" stroke-width="1.6"/>'
        f'<text x="{cx:.1f}" y="{cy + 3.8:.1f}" text-anchor="middle" font-family="{FONT_STACK}" '
        f'font-size="10.5" font-weight="700" fill="#FFFFFF">{esc(num)}</text>'
        f"</g>"
    )
