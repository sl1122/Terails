"""tests/test_reply_format.py — AI 助手回复结构化渲染的回归测试。

被测对象是前端纯函数 `terails/web/reply_format.js`（无 DOM、无依赖），
因此用 node 执行、pytest 断言：既能在本机跑，也能随 pre-commit 一起拦。

无 node 时整体 skip，不制造假绿。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "terails" / "web" / "reply_format.js"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    NODE is None or not MODULE.exists(), reason="需要 node 与 terails/web/reply_format.js"
)

_JS = """
const R = require(__MODULE__);
const text = __TEXT__;
const f = R.formatAgentReply(text);
console.log(JSON.stringify({
  types: f.blocks.map((b) => b.type),
  lead: f.blocks.findIndex((b) => b.lead === true),
  ordered: f.blocks.filter((b) => b.type === "list").map((b) => b.ordered),
  collapsed: f.collapsed,
  tailTypes: (f.tail || []).map((b) => b.type),
  html: R.renderReplyHtml(text)
}));
"""


def _fmt(text: str) -> dict:
    script = _JS.replace("__MODULE__", json.dumps(str(MODULE).replace("\\", "/"))).replace(
        "__TEXT__", json.dumps(text, ensure_ascii=False)
    )
    proc = subprocess.run(
        [NODE, "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0, f"node 执行失败：{proc.stderr}"
    return json.loads(proc.stdout.strip())


def test_title_and_ordered_list_are_structure_not_one_blob():
    out = _fmt(
        "【结论】桌面端已恢复监听 8766。\n\n"
        "①本轮共 4 笔提交；\n②回归 37 passed；\n\n"
        "仍需他人处理：两项 error 全在 A-02。"
    )
    assert out["types"] == ["title", "list", "para"]
    assert out["ordered"] == [True]
    assert out["lead"] == 0
    # 标题里的编号引用被转成等宽胶囊
    assert "tok-ref" in out["html"]
    assert "reply-title is-lead" in out["html"]


def test_hashes_and_dash_lists():
    out = _fmt("提交如下：\n\n- dfd6c52 代码\n- ec1d270 台账")
    assert out["types"] == ["para", "list"]
    assert out["ordered"] == [False]
    assert out["html"].count('class="tok-commit"') == 2


def test_long_reply_collapses():
    body = "\n\n".join(f"第 {i} 段：" + "这是一段用来撑长度的说明文字。" * 8 for i in range(6))
    out = _fmt(body)
    assert out["collapsed"] is True
    assert out["tailTypes"], "折叠后应有被收进 details 的块"
    assert "展开全文" in out["html"]
    assert "reply-more" in out["html"]


def test_fenced_code_becomes_pre():
    out = _fmt("执行命令：\n\n```bash\ngit push origin main\n```")
    assert "code" in out["types"]
    assert '<pre class="reply-code">' in out["html"]
    assert "language-bash" in out["html"]


def test_html_is_escaped():
    out = _fmt("<script>alert(1)</script> 【标题】")
    assert "<script>" not in out["html"]
    assert "&lt;script&gt;" in out["html"]


def test_plain_text_without_blank_lines_keeps_soft_breaks():
    out = _fmt("第一行\n第二行")
    assert out["types"] == ["para"]
    assert "<br/>" in out["html"]
