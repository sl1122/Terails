from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / ".gis_advisor"
CONFIG_FILE = DATA_DIR / "settings.json"


@dataclass
class AdvisorConfig:
    """外置全局配置，严禁在业务代码中硬编码个人本机绝对路径。"""

    knowledge_dirs: list[str] = field(default_factory=list)
    default_output_root: str = field(default_factory=lambda: str(PROJECT_ROOT / "outputs"))
    sandbox_root: str = field(default_factory=lambda: str(PROJECT_ROOT / "sandbox_runs"))
    preferred_software: str = "arcgis_pro"  # arcgis_pro | qgis | hybrid
    theme: str = "atlas-light"  # atlas-light | dark-lab
    llm_provider: str = "deepseek"
    llm_model: str = "deepseek-chat"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_config() -> AdvisorConfig:
    cfg = AdvisorConfig()
    if CONFIG_FILE.exists():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            for k, v in raw.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
        except (OSError, json.JSONDecodeError):
            pass

    # 允许通过环境变量覆盖，便于跨机器与 CI
    env_dirs = os.environ.get("GIS_ADVISOR_KNOWLEDGE_DIRS", "").strip()
    if env_dirs:
        cfg.knowledge_dirs = [p.strip() for p in env_dirs.split(os.pathsep) if p.strip()]
    env_out = os.environ.get("GIS_ADVISOR_OUTPUT_ROOT", "").strip()
    if env_out:
        cfg.default_output_root = env_out
    return cfg


def save_config(cfg: AdvisorConfig) -> AdvisorConfig:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg
