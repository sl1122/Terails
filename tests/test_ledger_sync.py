"""tests/test_ledger_sync.py — 台账导出与校验脚本的回归测试。

覆盖：分区/轮次分级标题解析、代码块内模板不参与解析、轮次断号、
七小节缺项、`Ledger:` trailer 悬空引用、JSONL 导出字段。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import ledger_sync as ls  # noqa: E402

FIXTURE = """# 台账

### 4.0 在册 Agent 名册

| A-09 | TestAgent | 测试 | 本地 | 在册 | 2026-12-05 |

### A-09 TestAgent

**身份与接入**：测试用分区；无 trailer。

#### R1 2026-12-05 第一轮

**本轮改动**：改了 A
**修改位置**：`a.py`
**影响面与回归**：无
**后续安排**：无
**未完成与风险**：无
**证据**：`abc1234`

#### R2 2026-12-05 第二轮

**本轮改动**：改了 B
**修改位置**：`b.py`
**影响面与回归**：无
**后续安排**：无
**未完成与风险**：无
**证据**：`def5678`

### 模板（新增 Agent 复制此段）

```markdown
### A-<序号> <Agent 名>
#### R9 2026-01-01 模板里的假轮次
**本轮改动**：不应被解析
```

## 5. 后续安排

| P0 | 其它 |
"""


def _trailer(commit: str, ledger: str, agent: str = "TestAgent") -> dict[str, str]:
    return {"commit": commit, "author": "t", "subject": "x", "agent": agent, "scope": "", "ledger": ledger}


def test_parse_partitions_and_rounds():
    parsed = ls.parse_ledger(FIXTURE)
    assert [p["partition"] for p in parsed["partitions"]] == ["A-09"]
    part = parsed["partitions"][0]
    assert part["agent"] == "TestAgent"
    assert part["has_identity"] is True
    assert [r["round"] for r in part["rounds"]] == ["R1", "R2"]
    assert part["rounds"][0]["date"] == "2026-12-05"
    assert part["rounds"][0]["title"] == "第一轮"
    assert all(not r["missing"] for r in part["rounds"])


def test_fenced_template_is_ignored():
    parsed = ls.parse_ledger(FIXTURE)
    rounds = [r["round"] for p in parsed["partitions"] for r in p["rounds"]]
    assert "R9" not in rounds
    assert rounds == ["R1", "R2"]


def test_round_numbering_gap_is_error():
    broken = FIXTURE.replace("#### R2 2026-12-05 第二轮", "#### R3 2026-12-05 第二轮")
    result = ls.validate(ls.parse_ledger(broken), [])
    assert any("不连续" in e for e in result["errors"])


def test_missing_section_is_error():
    broken = FIXTURE.replace("**证据**：`abc1234`\n", "")
    result = ls.validate(ls.parse_ledger(broken), [])
    assert any("A-09/R1" in e and "证据" in e for e in result["errors"])


def test_dangling_ledger_trailer_is_error():
    parsed = ls.parse_ledger(FIXTURE)
    ok = ls.validate(parsed, [_trailer("abc1234", "A-09/R1")])
    assert not any("悬空" in e for e in ok["errors"])

    bad = ls.validate(parsed, [_trailer("abc1234", "A-09/R7")])
    assert any("悬空" in e and "A-09/R7" in e for e in bad["errors"])


def test_export_jsonl_fields(tmp_path: Path):
    parsed = ls.parse_ledger(FIXTURE)
    out = tmp_path / "contributions.jsonl"
    count = ls.export_jsonl(parsed, out)
    assert count == 2
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["ref"] == "A-09/R1"
    assert rows[0]["complete"] is True
    assert rows[0]["sections"] == list(ls.ROUND_LABELS)


def test_amendment_round_is_not_a_duplicate():
    """契约允许 `R<n>-修正`；它属于补记，不应被算作 R1 的重复或被要求七小节齐全。"""
    amended = FIXTURE.replace(
        "### 模板（新增 Agent 复制此段）",
        "#### R1-修正 2026-12-05 补记一条失败\n\n**更正原因**：先前漏记了一项失败。\n\n"
        "### 模板（新增 Agent 复制此段）",
    )
    result = ls.validate(ls.parse_ledger(amended), [])
    assert not any("重复" in e for e in result["errors"])
    assert not any("R1 缺小节" in e for e in result["errors"])


def test_real_ledger_is_parseable():
    """真实台账至少能解析出分区与轮次，避免正则被文件结构变化静默打断。"""
    ledger = ROOT / ls.LEDGER_REL
    if not ledger.exists():
        return
    parsed = ls.parse_ledger(ledger.read_text(encoding="utf-8"))
    assert parsed["partitions"], "台账未解析出任何 A-xx 分区"
    assert any(p["rounds"] for p in parsed["partitions"]), "台账未解析出任何 R 轮次"


def test_split_ledger_covers_every_partition_and_round():
    """方案 B 切分：每个分区各自成篇，轮次总数不得丢失。"""
    ledger = ROOT / ls.LEDGER_REL
    if not ledger.exists():
        return
    text = ledger.read_text(encoding="utf-8")
    split = ls.split_ledger(text)

    parsed = ls.parse_ledger(text)
    expect = {p["partition"]: len(p["rounds"]) for p in parsed["partitions"]}
    got = {}
    for p in split["partitions"]:
        own = ls.parse_ledger(p["body"])
        assert own["partitions"], f"{p['id']} 切开后无法独立解析"
        assert own["partitions"][0]["partition"] == p["id"], f"{p['id']} 分区名与标题不符"
        got[p["id"]] = len(own["partitions"][0]["rounds"])
    assert got == expect, f"切分前后轮次不一致：{got} vs {expect}"


def test_build_overview_indexes_all_partitions():
    """总览必须带索引表且链接到分区文件，避免生成后各分区找不到入口。"""
    ledger = ROOT / ls.LEDGER_REL
    if not ledger.exists():
        return
    split = ls.split_ledger(ledger.read_text(encoding="utf-8"))
    overview = ls.build_overview(split)
    assert "## 分区索引" in overview
    for p in split["partitions"]:
        assert f"agents/{p['id']}.md" in overview, f"{p['id']} 未出现在索引表"
    assert "请勿手改" in overview


def test_split_ledger_covers_every_partition_and_round():
    """方案 B 切分：每个分区各自成篇，轮次总数不得丢失。"""
    ledger = ROOT / ls.LEDGER_REL
    if not ledger.exists():
        return
    text = ledger.read_text(encoding="utf-8")
    split = ls.split_ledger(text)

    parsed = ls.parse_ledger(text)
    expect = {p["partition"]: len(p["rounds"]) for p in parsed["partitions"]}
    got = {}
    for p in split["partitions"]:
        own = ls.parse_ledger(p["body"])
        assert own["partitions"], f"{p['id']} 切开后无法独立解析"
        assert own["partitions"][0]["partition"] == p["id"], f"{p['id']} 分区名与标题不符"
        got[p["id"]] = len(own["partitions"][0]["rounds"])
    assert got == expect, f"切分前后轮次不一致：{got} vs {expect}"


def test_build_overview_indexes_all_partitions():
    """总览必须带索引表且链接到分区文件，避免生成后各分区找不到入口。"""
    ledger = ROOT / ls.LEDGER_REL
    if not ledger.exists():
        return
    split = ls.split_ledger(ledger.read_text(encoding="utf-8"))
    overview = ls.build_overview(split)
    assert "## 分区索引" in overview
    for p in split["partitions"]:
        assert f"agents/{p['id']}.md" in overview, f"{p['id']} 未出现在索引表"
    assert "请勿手改" in overview
