"""Terails 统一符号系统（Symbology）：确保交互地图实时显示与 600 DPI 出版图配色 100% 一致。"""

from __future__ import annotations

from typing import Any

import numpy as np

# 离散五级科研色带（LV: 1=高 -> 5=低；含色盲友好 Cividis 与 Nature Okabe-Ito）
DISCRETE_PALETTES: dict[str, dict[str, Any]] = {
    "dual_eval_lv": {
        "name": "双评价五级 (绿-红)",
        "colors": ["#1a9850", "#91cf60", "#fee08b", "#fc8d59", "#d73027"],
        "labels": ["1 高", "2 较高", "3 一般", "4 较低", "5 低"],
    },
    "water_cap_lv": {
        "name": "水容量五级 (蓝-红)",
        "colors": ["#2166ac", "#67a9cf", "#f7f5bc", "#f4a582", "#b2182b"],
        "labels": ["1 高", "2 较高", "3 一般", "4 较低", "5 低"],
    },
    "cividis_lv": {
        "name": "Cividis 色盲安全五级 (深蓝-金)",
        "colors": ["#00204c", "#414d6b", "#7c7b78", "#bcaf6f", "#ffe945"],
        "labels": ["1 高", "2 较高", "3 一般", "4 较低", "5 低"],
    },
}

# Nature 官方推荐色盲安全分类色板（Okabe-Ito）
OKABE_ITO_COLORS: list[str] = [
    "#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442",
]


def is_discrete_five_level(valid_vals: np.ndarray) -> bool:
    """判断有效像元是否属于 1..5 整数评价等级栅格。"""
    if valid_vals.size == 0:
        return False
    sample = valid_vals if valid_vals.size <= 50000 else valid_vals[:: max(1, valid_vals.size // 50000)]
    rounded = np.round(sample)
    if not np.all(np.abs(sample - rounded) < 1e-4):
        return False
    uniq = set(int(x) for x in np.unique(rounded))
    return len(uniq) >= 1 and uniq.issubset({1, 2, 3, 4, 5})


def get_matplotlib_cmap(cmap_name: str):
    """返回统一 Matplotlib Colormap（优先支持 Terails 离散五级色带）。"""
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    key = (cmap_name or "").strip()
    if key in DISCRETE_PALETTES:
        return ListedColormap(DISCRETE_PALETTES[key]["colors"], name=key)
    try:
        return plt.get_cmap(key or "viridis")
    except Exception:
        return plt.get_cmap("viridis")


def get_discrete_legend_entries(cmap_name: str, present_levels: set[int] | None = None) -> list[tuple[str, str]]:
    """返回离散五级图例项 [(hex_color, label), ...]。"""
    key = cmap_name if cmap_name in DISCRETE_PALETTES else "dual_eval_lv"
    pal = DISCRETE_PALETTES[key]
    out: list[tuple[str, str]] = []
    for idx, (col, lbl) in enumerate(zip(pal["colors"], pal["labels"]), start=1):
        if present_levels is None or idx in present_levels:
            out.append((col, lbl))
    return out
