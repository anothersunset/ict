# -*- coding: utf-8 -*-
"""兼容入口：直接委托至全量纯中文配置驱动版 `docs/build_paper_figures.py`。"""
from __future__ import annotations

from build_paper_figures import build_all_figures

if __name__ == "__main__":
    build_all_figures()
