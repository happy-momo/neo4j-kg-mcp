"""README 守卫测试：防止文档与代码漂移。

工具表必须与 server.py 实际注册的 @mcp.tool 一致——工具数量和名称的
文档漂移会直接误导新用户（v0.2.2 加 4 个工具后 README 仍写 12 个的教训）。
"""
import re
from pathlib import Path

import pytest

from kg_mcp.server import mcp

REPO_ROOT = Path(__file__).resolve().parent.parent


def _registered_tool_names() -> set:
    """从 FastMCP 实例取实际注册的工具名（单一事实来源）"""
    return {t.name for t in mcp._tool_manager.list_tools()}


def _extract_readme_tool_names(readme_text: str) -> set:
    """提取 README 工具表格第一列的工具名。

    匹配形如 | `configure_neo4j` | ... 的表格行，取第一列反引号内容。
    """
    names = set()
    for line in readme_text.splitlines():
        m = re.match(r"^\|\s*`([a-z0-9_]+)`\s*\|", line)
        if m:
            names.add(m.group(1))
    return names


@pytest.mark.parametrize(
    "readme",
    ["README.md", "README.zh-CN.md"],
    ids=["en", "zh"],
)
def test_readme_tool_table_matches_registered_tools(readme: str):
    """README 工具表 ⊆ 实际注册工具，且数量与 16 个注册数一致"""
    registered = _registered_tool_names()
    text = (REPO_ROOT / readme).read_text(encoding="utf-8")
    documented = _extract_readme_tool_names(text)

    missing = registered - documented
    assert not missing, f"{readme} 工具表缺少: {sorted(missing)}"

    stale = documented - registered
    assert not stale, f"{readme} 工具表列出了不存在的工具: {sorted(stale)}"


@pytest.mark.parametrize(
    "readme",
    ["README.md", "README.zh-CN.md"],
    ids=["en", "zh"],
)
def test_readme_tool_count_claim_matches_reality(readme: str):
    """README 中的工具数量声明必须等于实际注册数"""
    registered = _registered_tool_names()
    text = (REPO_ROOT / readme).read_text(encoding="utf-8")

    # 匹配 "12 tools" / "12 个工具" 等数量声明
    claims = re.findall(r"(\d+)\s*(?:tools|个工具)", text)
    assert claims, f"{readme} 未声明工具数量"
    for claim in claims:
        assert int(claim) == len(registered), (
            f"{readme} 声明 {claim} 个工具，实际注册 {len(registered)} 个"
        )


def test_validate_schema_uses_unified_param_name():
    """文档纠错守卫：validate_schema 对外参数名与 start_extraction 统一为 schema。

    两份 README 都不应再教用户 schema_yaml 参数（兼容别名保留在代码中）。
    """
    for readme in ("README.md", "README.zh-CN.md"):
        text = (REPO_ROOT / readme).read_text(encoding="utf-8")
        assert "schema_yaml=" not in text, (
            f"{readme} 仍在使用旧参数名 schema_yaml= 调用示例"
        )
