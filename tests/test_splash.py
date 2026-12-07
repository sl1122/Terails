"""双主题原生开屏动画与引擎微标点亮单元测试（跨平台隔离，不弹窗）。"""

from __future__ import annotations

import json

from terails import splash as sp


def test_splash_palettes_have_complete_dark_and_light_tokens():
    required = {
        "card_bg",
        "border",
        "glow",
        "grid",
        "arc",
        "contour_inner",
        "contour_outer",
        "trail_glow",
        "trail_core",
        "title",
        "sub",
        "status",
        "track",
        "fill",
        "badge_bg_off",
        "badge_bg_on",
        "badge_border_off",
        "badge_border_on",
        "badge_text_off",
        "badge_text_on",
        "badge_dot_off",
        "badge_dot_on",
        "window_bg_hex",
    }
    for mode in ("dark", "light"):
        assert mode in sp.SPLASH_PALETTES
        assert required.issubset(sp.SPLASH_PALETTES[mode].keys())
    assert sp.SPLASH_PALETTES["dark"]["window_bg_hex"] != sp.SPLASH_PALETTES["light"]["window_bg_hex"]


def test_resolve_splash_theme_priority(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"theme": "light"}), encoding="utf-8")

    # 1. 显式参数最高优先
    monkeypatch.setenv("TERAILS_THEME", "dark")
    assert sp.resolve_splash_theme("light", config_path=cfg) == "light"

    # 2. 环境变量次优先
    assert sp.resolve_splash_theme(None, config_path=cfg) == "dark"

    # 3. 配置文件偏好
    monkeypatch.delenv("TERAILS_THEME", raising=False)
    assert sp.resolve_splash_theme(None, config_path=cfg) == "light"


def test_dummy_splash_engine_badge_state_and_finish_callback():
    dummy = sp._DummySplash(theme="light")
    assert dummy.theme == "light"
    assert set(dummy._engines.keys()) == set(sp.ENGINE_BADGE_ORDER)
    assert dummy._engines["GDAL"] is False
    dummy.set_engine_status("GDAL", True)
    dummy.set_engine_status("MapEngine", True)
    assert dummy._engines["GDAL"] is True
    assert dummy._engines["MapEngine"] is True

    called = []
    dummy.finish(on_done=lambda: called.append(True))
    assert called == [True]
