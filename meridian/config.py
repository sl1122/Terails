from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = PROJECT_ROOT / ".meridian"
CONFIG_PATH = STATE_DIR / "config.json"


@dataclass
class MeridianConfig:
    """本地配置（不入 Git，支持通过界面实时更新）。"""

    last_workspace: str = ""
    knowledge_dirs: list[str] = field(default_factory=list)
    output_root: str = field(default_factory=lambda: str(PROJECT_ROOT / "outputs"))
    theme: str = "dark"  # dark | light
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_api_key: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["has_api_key"] = bool(self.llm_api_key or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY"))
        d["llm_api_key"] = ""  # 不向前端明文回传密钥
        return d

    def effective_api_key(self) -> str:
        return (
            self.llm_api_key
            or os.environ.get("MERIDIAN_API_KEY", "")
            or os.environ.get("DEEPSEEK_API_KEY", "")
            or os.environ.get("OPENAI_API_KEY", "")
        ).strip()


def load_config() -> MeridianConfig:
    cfg = MeridianConfig()
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            for k, v in raw.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def save_config(cfg: MeridianConfig) -> MeridianConfig:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(asdict(cfg), ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg
