from __future__ import annotations

import ast
import json
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "gis_advisor"
WEB_DIR = PKG_DIR / "web"

HARDCODED_PATH_RE = re.compile(
    r"""(?i)(?:[c-z]:\\(?:users|desktop|桌面|文档|qgis|arcgis)|/Users/[A-Za-z0-9_.-]+/)"""
)
ROUTE_DECORATOR_METHODS = {"get", "post", "put", "delete", "patch", "websocket"}


@dataclass
class AuditIssue:
    severity: str  # ERROR | WARN
    rule: str
    file: str
    line: int
    message: str


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(path)


def audit_python_files() -> list[AuditIssue]:
    issues: list[AuditIssue] = []
    if not PKG_DIR.exists():
        return issues

    seen_routes: dict[tuple[str, str], tuple[str, int]] = {}

    for py_file in sorted(PKG_DIR.rglob("*.py")):
        rel = _rel(py_file)
        text = py_file.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()

        # 1. 硬编码个人路径检测（允许 capabilities.py 放通用系统探测目录）
        if py_file.name != "capabilities.py":
            for idx, line in enumerate(lines, start=1):
                if HARDCODED_PATH_RE.search(line) and "audit:allow-path" not in line:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            rule="no-hardcoded-host-path",
                            file=rel,
                            line=idx,
                            message="检测到硬编码本机个人路径，请改用配置或参数传入。",
                        )
                    )

        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError as exc:
            issues.append(
                AuditIssue(
                    severity="ERROR",
                    rule="syntax-error",
                    file=rel,
                    line=exc.lineno or 1,
                    message=f"Python 语法错误: {exc.msg}",
                )
            )
            continue

        # 2. 模块级同名函数/类遮盖检测
        top_symbols: dict[str, int] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name in top_symbols:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            rule="no-symbol-shadowing",
                            file=rel,
                            line=node.lineno,
                            message=f"符号 '{node.name}' 重复定义，遮盖了第 {top_symbols[node.name]} 行的实现。",
                        )
                    )
                else:
                    top_symbols[node.name] = node.lineno

        # 3. 路由重复遮盖 & 异步路由阻塞检测 & subprocess 无超时检测
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                        method = dec.func.attr.lower()
                        if method in ROUTE_DECORATOR_METHODS and dec.args:
                            arg0 = dec.args[0]
                            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                                key = (method.upper(), arg0.value)
                                if key in seen_routes:
                                    prev_file, prev_line = seen_routes[key]
                                    issues.append(
                                        AuditIssue(
                                            severity="ERROR",
                                            rule="no-duplicate-route",
                                            file=rel,
                                            line=node.lineno,
                                            message=f"路由 {key[0]} {key[1]} 重复定义，遮盖了 {prev_file}:{prev_line}。",
                                        )
                                    )
                                else:
                                    seen_routes[key] = (rel, node.lineno)

                # async def 中直接调用 subprocess.run / time.sleep 易致事件循环死机
                if isinstance(node, ast.AsyncFunctionDef):
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                            if sub.func.attr in {"run", "sleep"} and isinstance(sub.func.value, ast.Name):
                                if sub.func.value.id in {"subprocess", "time"}:
                                    issues.append(
                                        AuditIssue(
                                            severity="ERROR",
                                            rule="no-blocking-in-async",
                                            file=rel,
                                            line=sub.lineno,
                                            message=f"异步函数 '{node.name}' 中直接调用了阻塞接口 {sub.func.value.id}.{sub.func.attr}，易导致界面假死，请改用 asyncio.to_thread 或异步任务队列。",
                                        )
                                    )

            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "run" and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                    kw_names = {kw.arg for kw in node.keywords}
                    if "timeout" not in kw_names:
                        issues.append(
                            AuditIssue(
                                severity="ERROR",
                                rule="subprocess-must-have-timeout",
                                file=rel,
                                line=node.lineno,
                                message="subprocess.run 未设置 timeout，存在外部 GIS 工具挂死风险。",
                            )
                        )

    return issues


def audit_web_assets() -> list[AuditIssue]:
    issues: list[AuditIssue] = []
    if not WEB_DIR.exists():
        return issues

    html_files = sorted(WEB_DIR.rglob("*.html"))
    js_files = sorted(WEB_DIR.rglob("*.js"))
    if not html_files or not js_files:
        return issues

    html_ids: set[str] = set()
    for hf in html_files:
        content = hf.read_text(encoding="utf-8", errors="replace")
        html_ids.update(re.findall(r"""\bid=["']([A-Za-z0-9_-]+)["']""", content))

    # 检查 JS 中通过 $() 或 getElementById() 引用却在 HTML 中缺失的 ID（防静默空指针死链）
    id_ref_re = re.compile(r"""(?:getElementById|\$)\(\s*["']([A-Za-z0-9_-]+)["']\s*\)""")
    for jf in js_files:
        rel = _rel(jf)
        lines = jf.read_text(encoding="utf-8", errors="replace").splitlines()
        seen_funcs: dict[str, int] = {}
        for idx, line in enumerate(lines, start=1):
            m_fn = re.match(r"^\s*(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(", line)
            if m_fn:
                fn = m_fn.group(1)
                if fn in seen_funcs:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            rule="no-js-function-shadowing",
                            file=rel,
                            line=idx,
                            message=f"JS 函数 '{fn}' 重复定义，遮盖了第 {seen_funcs[fn]} 行。",
                        )
                    )
                else:
                    seen_funcs[fn] = idx

            for ref_id in id_ref_re.findall(line):
                if ref_id not in html_ids:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            rule="no-dead-dom-id",
                            file=rel,
                            line=idx,
                            message=f"JS 引用了不存在的 DOM ID '#{ref_id}'，可能导致功能失效或脚本中断。",
                        )
                    )

    return issues


def main() -> int:
    issues = audit_python_files() + audit_web_assets()
    errors = [item for item in issues if item.severity == "ERROR"]
    warns = [item for item in issues if item.severity == "WARN"]

    report = {
        "ok": len(errors) == 0,
        "error_count": len(errors),
        "warn_count": len(warns),
        "issues": [asdict(item) for item in issues],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
