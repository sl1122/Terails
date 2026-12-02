from __future__ import annotations

import shutil
import subprocess
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from ..config import load_config


@dataclass
class SandboxRunResult:
    run_id: str
    ok: bool
    sandbox_dir: str
    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    outputs: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def prepare_ascii_sandbox(prefix: str = "run") -> Path:
    """创建纯 ASCII 沙箱运行目录，彻底规避中文路径或空格导致的底层 GIS 引擎崩溃。"""
    cfg = load_config()
    base = Path(cfg.sandbox_root)
    # 若项目根目录含非 ASCII 字符，自动回落到系统临时纯 ASCII 目录
    try:
        str(base).encode("ascii")
    except UnicodeEncodeError:
        import tempfile

        base = Path(tempfile.gettempdir()) / "gis_advisor_sandbox"
    run_dir = base / f"{prefix}_{uuid.uuid4().hex[:8]}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def run_in_sandbox(
    command: list[str],
    timeout_seconds: int = 300,
    copy_outputs_to: str | Path | None = None,
    prefix: str = "gis",
) -> SandboxRunResult:
    """在带严格超时熔断的 ASCII 沙箱中执行外部 GIS 命令，防止进程挂死。"""
    sandbox_dir = prepare_ascii_sandbox(prefix=prefix)
    run_id = sandbox_dir.name
    try:
        completed = subprocess.run(
            command,
            cwd=str(sandbox_dir),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
        rc = completed.returncode
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
    except subprocess.TimeoutExpired as exc:
        return SandboxRunResult(
            run_id=run_id,
            ok=False,
            sandbox_dir=str(sandbox_dir),
            command=command,
            returncode=-1,
            stdout=str(exc.stdout or ""),
            stderr=f"执行超时（超过 {timeout_seconds}s），已自动熔断防止死机。",
            outputs=[],
        )
    except OSError as exc:
        return SandboxRunResult(
            run_id=run_id,
            ok=False,
            sandbox_dir=str(sandbox_dir),
            command=command,
            returncode=-2,
            stdout="",
            stderr=f"命令启动失败: {exc}",
            outputs=[],
        )

    produced = [str(p) for p in sorted(sandbox_dir.rglob("*")) if p.is_file()]
    copied: list[str] = produced
    if copy_outputs_to and rc == 0:
        dest = Path(copy_outputs_to)
        dest.mkdir(parents=True, exist_ok=True)
        copied = []
        for src_str in produced:
            src = Path(src_str)
            dst = dest / src.name
            shutil.copy2(src, dst)
            copied.append(str(dst))

    return SandboxRunResult(
        run_id=run_id,
        ok=(rc == 0),
        sandbox_dir=str(sandbox_dir),
        command=command,
        returncode=rc,
        stdout=stdout[-4000:],
        stderr=stderr[-4000:],
        outputs=copied,
    )


def generate_arcpy_template_script(task_title: str, workspace: str, steps: list[str], crs_epsg: int = 4547) -> str:
    """导出标准、可复现、锁定环境变量的 ArcPy 模板脚本，消除网页与 ArcGIS Pro 的割裂感。"""
    step_comments = "\n".join(f"    # Step {i}: {s}" for i, s in enumerate(steps, start=1))
    return f'''# -*- coding: utf-8 -*-
"""
GIS Advisor v2 自动生成可复现 ArcPy 脚本
任务: {task_title}
说明: 已锁定 overwriteOutput 与目标投影坐标系，可直接在 ArcGIS Pro Python 窗口或独立脚本运行。
"""
import arcpy
from pathlib import Path

arcpy.env.overwriteOutput = True
arcpy.env.workspace = r"{workspace}"
arcpy.env.outputCoordinateSystem = arcpy.SpatialReference({crs_epsg})

def run_pipeline():
    print("[GIS Advisor] 开始执行流程: {task_title}")
{step_comments}
    print("[GIS Advisor] 流程模板就绪，请核对【待人工确认】参数后取消注释执行具体工具。")

if __name__ == "__main__":
    run_pipeline()
'''
