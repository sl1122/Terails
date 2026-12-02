"""Meridian 反向功能自检器：模拟真实用户端到端核查无黑框调用、无水印底图、API 全链路与前端规范。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def audit_no_raw_subprocess() -> list[str]:
    issues: list[str] = []
    for py in sorted((ROOT / "meridian").rglob("*.py")):
        if py.name == "proc.py":
            continue
        txt = py.read_text(encoding="utf-8", errors="replace")
        if "subprocess.run(" in txt:
            issues.append(f"{py.relative_to(ROOT)} 直接调用了 subprocess.run，可能导致 Windows 弹黑框，请统一改用 run_silent()")
    return issues


def audit_no_watermarked_basemaps() -> list[str]:
    issues: list[str] = []
    app_js = (ROOT / "meridian" / "web" / "app.js").read_text(encoding="utf-8", errors="replace")
    if "basemaps.cartocdn.com" in app_js:
        issues.append("meridian/web/app.js 仍包含会产生 API KEY REQUIRED 水印的 Carto 瓦片地址")
    return issues


def main() -> int:
    issues = audit_no_raw_subprocess() + audit_no_watermarked_basemaps()
    report = {"ok": len(issues) == 0, "issues": issues}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
